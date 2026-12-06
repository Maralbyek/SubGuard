"""LLMJudge with the real Claude call (BLD-07, FR5/FR6).

One API call per (flow, requirement). The answer carries the verdict, the
confidence, the responsible page element and, for NOT_MET / PARTIAL, the
remediation: the RemediationGenerator is merged into the judge (design
change agreed 6 Dec 2026; recorded in Ch4).

The evidence block (instructions, page text, DOM and optional screenshots) is
identical for every requirement of one flow, so it is sent first and marked
for prompt caching; only the clause differs between calls.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from subguard.flow_capture.models import CapturedFlow
from subguard.judge.judge import (
    Clause,
    JudgeFinding,
    JudgeResponseError,
    build_clause_text,
    build_evidence_text,
    parse_judge_answer,
)

EVAL_MODEL = "claude-sonnet-5-5"  # all evaluation numbers (DEC-04)
DEV_MODEL = "claude-haiku-5-5"  # development and testing (DEC-04)

TILE_HEIGHT = 1600  # px; tall full-page screenshots are cut into readable tiles
MAX_TILES_PER_FLOW = 12  # cost guard


class MessagesClient(Protocol):
    def create(self, **kwargs: Any) -> Any: ...


def _to_namespace(value: Any) -> Any:
    from types import SimpleNamespace

    if isinstance(value, dict):
        return SimpleNamespace(**{k: _to_namespace(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_to_namespace(v) for v in value]
    return value


class HttpClaudeClient:
    """Minimal Messages API client on the standard library.

    Used instead of the anthropic SDK because Windows Smart App Control blocks
    one of the SDK's compiled dependencies (jiter) on some laptops.
    """

    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str, *, timeout: float = 120.0) -> None:
        self.api_key = api_key
        self.timeout = timeout
        self.messages = self

    def create(self, **kwargs: Any) -> Any:
        request = urllib.request.Request(
            self.URL,
            data=json.dumps(kwargs).encode("utf-8"),
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return _to_namespace(json.loads(response.read().decode("utf-8")))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(f"Claude API error {error.code}: {detail}") from error


@dataclass
class Usage:
    """Token counts summed over a run, for the cost-per-flow test (EVL-04, NFR2)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    def add(self, usage: Any) -> None:
        self.calls += 1
        for name in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ):
            setattr(self, name, getattr(self, name) + int(getattr(usage, name, 0) or 0))


@dataclass
class RunRecord:
    """PIPELINE_RUN: which model and whether screenshots were on."""

    model: str
    screenshots_on: bool
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    usage: Usage = field(default_factory=Usage)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "model": self.model,
            "screenshots_on": self.screenshots_on,
            "created_at": self.created_at,
            "usage": vars(self.usage),
        }


def screenshot_tiles(flow: CapturedFlow, *, max_tiles: int = MAX_TILES_PER_FLOW) -> list[tuple[int, str]]:
    """Cut each full-page screenshot into PNG tiles; returns (screen_order, base64)."""
    from PIL import Image  # only needed with screenshots on

    tiles: list[tuple[int, str]] = []
    for screen in flow.screens:
        with Image.open(screen.screenshot_path) as image:
            image = image.convert("RGB")
            for top in range(0, image.height, TILE_HEIGHT):
                if len(tiles) >= max_tiles:
                    return tiles
                tile = image.crop((0, top, image.width, min(top + TILE_HEIGHT, image.height)))
                buffer = io.BytesIO()
                tile.save(buffer, format="PNG", optimize=True)
                tiles.append((screen.order, base64.b64encode(buffer.getvalue()).decode("ascii")))
    return tiles


def extract_json_object(text: str) -> str:
    """Return the first JSON object in the answer, tolerating ```json fences."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        return fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise JudgeResponseError("Judge answer contains no JSON object.")
    return text[start : end + 1]


class ClaudeJudge:
    """Ask Claude for one verdict per (flow, clause), with caching and one retry."""

    def __init__(
        self,
        *,
        model: str = DEV_MODEL,
        screenshots_on: bool = True,
        client: Any | None = None,
        max_tokens: int = 4096,
    ) -> None:
        if client is None:
            api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("LLM_API_KEY")
            if not api_key:
                raise RuntimeError("Set ANTHROPIC_API_KEY (or LLM_API_KEY) in .env first.")
            client = HttpClaudeClient(api_key)
        self.client = client
        self.run = RunRecord(model=model, screenshots_on=screenshots_on)
        self.max_tokens = max_tokens
        self._evidence_cache: dict[str, list[dict[str, Any]]] = {}
        self.last_raw_answers: list[str] = []

    def _evidence_blocks(self, flow: CapturedFlow) -> list[dict[str, Any]]:
        key = flow.output_dir
        if key not in self._evidence_cache:
            blocks: list[dict[str, Any]] = []
            if self.run.screenshots_on:
                for order, data in screenshot_tiles(flow):
                    blocks.append({"type": "text", "text": f"Screenshot, screen {order}:"})
                    blocks.append(
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": "image/png", "data": data},
                        }
                    )
            blocks.append(
                {
                    "type": "text",
                    "text": build_evidence_text(flow),
                    "cache_control": {"type": "ephemeral"},
                }
            )
            self._evidence_cache[key] = blocks
        return self._evidence_cache[key]

    def judge(self, flow: CapturedFlow, clause: Clause) -> JudgeFinding:
        content = self._evidence_blocks(flow) + [
            {"type": "text", "text": build_clause_text(clause)}
        ]
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        last_error: JudgeResponseError | None = None
        self.last_raw_answers = []
        for _attempt in range(2):  # one retry if the answer breaks the contract
            response = self.client.messages.create(
                model=self.run.model, max_tokens=self.max_tokens, messages=messages
            )
            self.run.usage.add(response.usage)
            text = "".join(
                getattr(block, "text", "") for block in response.content
            )
            self.last_raw_answers.append(text)
            if getattr(response, "stop_reason", None) == "max_tokens":
                last_error = JudgeResponseError(
                    f"Answer cut off at max_tokens={self.max_tokens}."
                )
                messages = messages + [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": "Your answer was cut off. Return only the JSON object, "
                        "with a rationale of at most 80 words.",
                    },
                ]
                continue
            try:
                return parse_judge_answer(
                    extract_json_object(text), screen_count=len(flow.screens)
                )
            except JudgeResponseError as error:
                last_error = error
                messages = messages + [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": f"That answer was rejected: {error} Return only the corrected JSON object.",
                    },
                ]
        assert last_error is not None
        raise last_error


def clause_for_requirement(retriever: Any, requirement: dict[str, Any]) -> Clause:
    """Join the requirement's mapped clauses (direct lookup, DEC-01 as built) into one Clause."""
    found = retriever.retrieve_for_requirement(requirement["requirement_code"])
    return Clause(
        requirement_code=requirement["requirement_code"],
        source_name="; ".join(dict.fromkeys(c.source for c in found)),
        section_reference="; ".join(c.section_reference for c in found),
        clause_text="\n\n".join(f"[{c.section_reference}] {c.clause_text}" for c in found),
        question_text=requirement["question"],
    )


def applicable_requirements(
    catalog: dict[str, Any], flow_type: str, tiers: set[str] | None = None
) -> list[dict[str, Any]]:
    """Requirements whose 'flow' is 'both' or this flow type, optionally limited by tier."""
    return [
        req
        for req in catalog["requirements"]
        if req.get("flow") in {"both", flow_type}
        and (tiers is None or req.get("tier") in tiers)
    ]


def write_run_record(run: RunRecord, out_dir: str | Path) -> Path:
    path = Path(out_dir) / "run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path
