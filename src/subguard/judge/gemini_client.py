"""Second judge for the cross-check (Ch3 s3.1): Google Gemini through its REST API.

It accepts the same ``messages.create(...)`` call the Claude judge makes and
returns the same shape, so ClaudeJudge's prompt, JSON contract, retry and
validation are reused unchanged; only the transport differs. The prompt-cache
marker is dropped (Gemini caches differently). Keep its findings in their own
output folder; the evaluator reports Claude-vs-Gemini kappa from the two folders.

Key: GEMINI_API_KEY in .env (Google AI Studio, free tier). Pick the model from
the AI Studio model list on the day and pass it with --model; there is no
default, so the model used is always a deliberate, recorded choice.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from types import SimpleNamespace
from typing import Any

from subguard.judge.claude_judge import RETRY_STATUSES, ClaudeApiError

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def to_gemini_body(messages: list[dict[str, Any]], max_tokens: int) -> dict[str, Any]:
    """Translate Anthropic-style messages (text and base64 image blocks) into Gemini contents."""
    contents = []
    for message in messages:
        blocks = message["content"]
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        parts = []
        for block in blocks:
            if block["type"] == "text":
                parts.append({"text": block["text"]})
            elif block["type"] == "image":
                source = block["source"]
                parts.append({"inline_data": {"mime_type": source["media_type"], "data": source["data"]}})
        contents.append({"role": "model" if message["role"] == "assistant" else "user", "parts": parts})
    return {
        "contents": contents,
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0},
    }


def from_gemini_response(data: dict[str, Any]) -> SimpleNamespace:
    """Map a Gemini response onto the fields ClaudeJudge reads."""
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates returned")
        raise ClaudeApiError(f"Gemini returned no answer: {reason}")
    candidate = candidates[0]
    text = "".join(part.get("text", "") for part in (candidate.get("content") or {}).get("parts", []))
    usage = data.get("usageMetadata") or {}
    cached = int(usage.get("cachedContentTokenCount", 0) or 0)
    return SimpleNamespace(
        stop_reason="max_tokens" if candidate.get("finishReason") == "MAX_TOKENS" else "end_turn",
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(
            input_tokens=int(usage.get("promptTokenCount", 0) or 0) - cached,
            output_tokens=int(usage.get("candidatesTokenCount", 0) or 0),
            cache_creation_input_tokens=0,
            cache_read_input_tokens=cached,
        ),
    )


class GeminiClient:
    """``client.messages.create(model=..., max_tokens=..., messages=[...])`` for Gemini."""

    def __init__(self, api_key: str, *, timeout: float = 180.0, max_attempts: int = 6,
                 pause: float = 0.0, sleep: Any = time.sleep) -> None:
        self.api_key = api_key
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.pause = pause  # free tier: requests per minute are limited
        self.sleep = sleep
        self.messages = self

    def _post(self, model: str, body: bytes) -> dict[str, Any]:
        request = urllib.request.Request(
            API.format(model=model), data=body, method="POST",
            headers={"x-goog-api-key": self.api_key, "content-type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def create(self, *, model: str, max_tokens: int, messages: list[dict[str, Any]], **_: Any):
        body = json.dumps(to_gemini_body(messages, max_tokens)).encode("utf-8")
        last = ""
        for attempt in range(1, self.max_attempts + 1):
            if self.pause:
                self.sleep(self.pause)
            try:
                return from_gemini_response(self._post(model, body))
            except urllib.error.HTTPError as error:
                detail = error.read().decode("utf-8", "replace")[:500]
                last = f"Gemini API error {error.code}: {detail}"
                if error.code not in RETRY_STATUSES:
                    raise ClaudeApiError(last) from error
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as error:
                last = f"Network error calling Gemini: {error}"
            if attempt < self.max_attempts:
                self.sleep(min(90.0, 5.0 * 2 ** (attempt - 1)))
        raise ClaudeApiError(f"{last} (gave up after {self.max_attempts} attempts)")
