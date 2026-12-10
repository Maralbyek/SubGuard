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
import socket
import time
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
MAX_TILES_PER_FLOW = 20  # cost guard; a bundle holds every page of one business
RETRY_STATUSES = {408, 409, 429, 500, 502, 503, 504, 529}  # busy, rate-limited or transient
MAX_API_ATTEMPTS = 5


class ClaudeApiError(RuntimeError):
    """The API call failed after every retry (or with an error retrying cannot fix)."""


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

    def __init__(
        self,
        api_key: str,
        *,
        timeout: float = 180.0,
        max_attempts: int = MAX_API_ATTEMPTS,
        sleep: Any = time.sleep,
    ) -> None:
        self.api_key = api_key
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.sleep = sleep
        self.messages = self

    def _post(self, body: bytes) -> Any:
        request = urllib.request.Request(
            self.URL,
            data=body,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return _to_namespace(json.loads(response.read().decode("utf-8")))

    def create(self, **kwargs: Any) -> Any:
        """POST to the Messages API, retrying busy, rate-limit and network errors."""
        body = json.dumps(kwargs).encode("utf-8")
        last = ""
        for attempt in range(1, self.max_attempts + 1):
            wait = min(60.0, 2.0 * 2 ** (attempt - 1))
            try:
                return self._post(body)
            except urllib.error.HTTPError as error:
                detail = error.read().decode("utf-8", "replace")[:500]
                last = f"Claude API error {error.code}: {detail}"
                if error.code not in RETRY_STATUSES:
                    raise ClaudeApiError(last) from error
                retry_after = error.headers.get("retry-after") if error.headers else None
                if retry_after and retry_after.replace(".", "", 1).isdigit():
                    wait = min(120.0, float(retry_after))
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as error:
                last = f"Network error calling Claude: {error}"
            if attempt < self.max_attempts:
                self.sleep(wait)
        raise ClaudeApiError(f"{last} (gave up after {self.max_attempts} attempts)")


@dataclass
class Usage:
    """Token counts summed over a run, for the cost-per-flow test (EVL-04, NFR2)."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    def add(self, usage: Any) -> None:
        """Add one API response's usage block."""
        self.calls += 1
        for name in (
            "input_tokens",
            "output_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
        ):
            setattr(self, name, getattr(self, name) + int(getattr(usage, name, 0) or 0))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class FlowStats:
    """Per-flow tokens and wall-clock time: cost per flow (NFR2) and latency (NFR1)."""

    usage: Usage = field(default_factory=Usage)
    seconds: float = 0.0
    requirements: int = 0
    rejected: int = 0
    failed: int = 0
    screenshot_tiles_sent: int = 0
    screenshot_tiles_dropped: int = 0
    classification: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data = dict(vars(self))
        data["usage"] = vars(self.usage)
        data["seconds"] = round(self.seconds, 2)
        return data


@dataclass
class RunRecord:
    """PIPELINE_RUN: model, screenshots on/off, tokens and time, overall and per flow."""

    model: str
    screenshots_on: bool
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str = field(default_factory=_now)
    finished_at: str | None = None
    complete: bool = False
    usage: Usage = field(default_factory=Usage)
    flows: dict[str, FlowStats] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def flow(self, name: str) -> FlowStats:
        return self.flows.setdefault(name, FlowStats())

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "model": self.model,
            "screenshots_on": self.screenshots_on,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "complete": self.complete,
            "usage": vars(self.usage),
            "seconds": round(sum(f.seconds for f in self.flows.values()), 2),
            "flows": {name: stats.to_dict() for name, stats in self.flows.items()},
            "errors": self.errors,
        }


def screenshot_tiles(
    flow: CapturedFlow, *, max_tiles: int = MAX_TILES_PER_FLOW
) -> tuple[list[tuple[int, str]], int]:
    """Cut each full-page screenshot into PNG tiles.

    Returns ((screen_order, base64) tiles, number of tiles dropped by the cap).
    The tile budget is shared fairly: every screen gets its top tile before any
    screen gets a second one, so a long first page cannot crowd out later pages.
    """
    from PIL import Image  # only needed with screenshots on

    per_screen: list[list[tuple[int, str]]] = []
    for screen in flow.screens:
        cuts: list[tuple[int, str]] = []
        with Image.open(screen.screenshot_path) as image:
            image = image.convert("RGB")
            for top in range(0, image.height, TILE_HEIGHT):
                tile = image.crop((0, top, image.width, min(top + TILE_HEIGHT, image.height)))
                buffer = io.BytesIO()
                tile.save(buffer, format="PNG", optimize=True)
                cuts.append((screen.order, base64.b64encode(buffer.getvalue()).decode("ascii")))
        per_screen.append(cuts)
    total = sum(len(cuts) for cuts in per_screen)
    chosen: list[tuple[int, int, str]] = []  # (screen position, tile index, data)
    depth = 0
    while len(chosen) < min(max_tiles, total):
        for position, cuts in enumerate(per_screen):
            if depth < len(cuts) and len(chosen) < max_tiles:
                chosen.append((position, depth, cuts[depth][1]))
        depth += 1
    chosen.sort()
    tiles = [(per_screen[position][index][0], data) for position, index, data in chosen]
    return tiles, total - len(tiles)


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
        self.tiles: dict[str, tuple[int, int]] = {}  # output_dir -> (sent, dropped)
        self.last_raw_answers: list[str] = []

    def _evidence_blocks(self, flow: CapturedFlow) -> list[dict[str, Any]]:
        key = flow.output_dir
        if key not in self._evidence_cache:
            blocks: list[dict[str, Any]] = []
            if self.run.screenshots_on:
                tiles, dropped = screenshot_tiles(flow)
                self.tiles[key] = (len(tiles), dropped)
                for order, data in tiles:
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

    def judge(
        self, flow: CapturedFlow, clause: Clause, *, stats: FlowStats | None = None
    ) -> JudgeFinding:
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
            if stats is not None:
                stats.usage.add(response.usage)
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
        question_text=requirement["question"]
        + (f" Labelling rule: {requirement['labelling_rule']}" if requirement.get("labelling_rule") else ""),
    )


def applicable_requirements(
    catalog: dict[str, Any], flow_type: str, tiers: set[str] | None = None
) -> list[dict[str, Any]]:
    """Requirements whose 'flow' is 'both' or one of this flow's types, optionally by tier.

    A bundle's flow type is 'sign-up+cancellation' when it holds both kinds of page.
    """
    kinds = {"both", *flow_type.split("+")}
    return [
        req
        for req in catalog["requirements"]
        if req.get("flow") in kinds
        and (tiers is None or req.get("tier") in tiers)
    ]


def write_run_record(run: RunRecord, out_dir: str | Path) -> Path:
    path = Path(out_dir) / "run.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        # A new run (for example a --resume) must not erase an earlier run's record:
        # keep the old one beside it as run-<its run_id>.json.
        try:
            old_id = json.loads(path.read_text(encoding="utf-8")).get("run_id")
        except (ValueError, OSError):
            old_id = None
        if old_id and old_id != run.run_id:
            keep = path.with_name(f"run-{old_id}.json")
            if not keep.exists():
                path.replace(keep)
    path.write_text(json.dumps(run.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path
