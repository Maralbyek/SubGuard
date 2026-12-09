import json
from types import SimpleNamespace

import pytest
from PIL import Image

from subguard.judge.claude_judge import (
    ClaudeJudge,
    applicable_requirements,
    clause_for_requirement,
    extract_json_object,
    screenshot_tiles,
)
from subguard.judge.cli import main
from subguard.judge.judge import (
    Clause,
    JudgeResponseError,
    build_clause_text,
    build_evidence_text,
    build_judge_question,
    load_captured_flow,
)
from subguard.retriever.retriever import Retriever

GOOD = {
    "verdict": "PARTIAL",
    "confidence_percent": 80,
    "rationale": "Price shown without tax on the plan card.",
    "page_element": {
        "screen_order": 1, "description": "Plan card price", "tag_name": "div",
        "selector_xpath": None, "text_content": "RM 29.60", "attributes": {},
    },
    "remediation_text": "Show the tax-inclusive price on each plan card.",
}


class FakeClient:
    """Stands in for anthropic.Anthropic().messages; records every call."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        text = self.answers.pop(0)
        stop = "max_tokens" if text == "CUT" else "end_turn"
        return SimpleNamespace(
            stop_reason=stop,
            content=[SimpleNamespace(type="text", text=text)],
            usage=SimpleNamespace(input_tokens=100, output_tokens=50,
                                  cache_creation_input_tokens=900, cache_read_input_tokens=0),
        )


def _capture(tmp_path, height=3500, flow_type="sign-up"):
    screen = tmp_path / "screen-001"
    screen.mkdir(parents=True)
    (screen / "dom.html").write_text("<div>RM 29.60</div>", encoding="utf-8")
    (screen / "visible-text.txt").write_text("RM 29.60 Buy", encoding="utf-8")
    Image.new("RGB", (1280, height), "white").save(screen / "screenshot.png")
    (tmp_path / "manifest.json").write_text(json.dumps({
        "source_url": "https://example.test/plans", "flow_type": flow_type,
        "output_dir": str(tmp_path), "screen_count": 1,
        "screens": [{"order": 1, "url": "https://example.test/plans",
                     "dom_path": str(screen / "dom.html"),
                     "visible_text_path": str(screen / "visible-text.txt"),
                     "screenshot_path": str(screen / "screenshot.png")}],
    }), encoding="utf-8")
    return tmp_path


CLAUSE = Clause("T2-01", "Synthetic test source", "s.1", "Synthetic clause.", "Is the price clear?")


def test_question_split_keeps_original_prompt(tmp_path):
    flow = load_captured_flow(_capture(tmp_path) / "manifest.json")
    assert build_judge_question(flow, CLAUSE) == build_evidence_text(flow) + build_clause_text(CLAUSE)


def test_tall_screenshot_is_tiled(tmp_path):
    flow = load_captured_flow(_capture(tmp_path, height=3500) / "manifest.json")
    tiles, dropped = screenshot_tiles(flow)
    assert len(tiles) == 3 and dropped == 0  # 1600 + 1600 + 300


def test_judge_sends_evidence_first_cached_then_clause(tmp_path):
    flow = load_captured_flow(_capture(tmp_path) / "manifest.json")
    client = FakeClient([json.dumps(GOOD), json.dumps(GOOD)])
    judge = ClaudeJudge(client=client, screenshots_on=True)
    finding = judge.judge(flow, CLAUSE)
    judge.judge(flow, CLAUSE)
    assert finding.verdict == "PARTIAL" and finding.remediation_text
    content = client.calls[0]["messages"][0]["content"]
    assert [b["type"] for b in content].count("image") == 3
    cached = [b for b in content if "cache_control" in b]
    assert len(cached) == 1 and "Captured page evidence" in cached[0]["text"]
    assert content[-1]["text"].startswith("\n\nLegal clause")
    # the same evidence blocks are reused for the second requirement
    assert client.calls[1]["messages"][0]["content"][:-1] == content[:-1]
    assert judge.run.usage.calls == 2 and judge.run.usage.cache_creation_input_tokens == 1800


def test_screenshots_off_sends_no_images(tmp_path):
    flow = load_captured_flow(_capture(tmp_path) / "manifest.json")
    client = FakeClient([json.dumps(GOOD)])
    ClaudeJudge(client=client, screenshots_on=False).judge(flow, CLAUSE)
    assert all(b["type"] == "text" for b in client.calls[0]["messages"][0]["content"])


def test_one_retry_on_broken_answer_then_error(tmp_path):
    flow = load_captured_flow(_capture(tmp_path) / "manifest.json")
    broken = dict(GOOD, remediation_text=None)
    client = FakeClient(["no json here", "```json\n" + json.dumps(GOOD) + "\n```"])
    assert ClaudeJudge(client=client).judge(flow, CLAUSE).verdict == "PARTIAL"
    assert len(client.calls[1]["messages"]) == 3  # original, bad answer, correction request
    client = FakeClient([json.dumps(broken), json.dumps(broken)])
    with pytest.raises(JudgeResponseError, match="remediation"):
        ClaudeJudge(client=client).judge(flow, CLAUSE)


def test_extract_json_object():
    assert json.loads(extract_json_object('Sure: {"a": 1} done'))["a"] == 1
    with pytest.raises(JudgeResponseError):
        extract_json_object("nothing")


def test_clauses_come_from_the_map_by_direct_lookup():
    retriever = Retriever()
    catalog = json.loads(retriever.catalog_path.read_text(encoding="utf-8"))
    req = next(r for r in catalog["requirements"] if r["requirement_code"] == "T1-01")
    clause = clause_for_requirement(retriever, req)
    assert clause.requirement_code == "T1-01"
    assert clause.section_reference.count(";") == len(req["clause_ids"]) - 1
    cancellation = applicable_requirements(catalog, "cancellation")
    assert all(r["flow"] in {"both", "cancellation"} for r in cancellation)


def test_cli_writes_findings_and_run_record(tmp_path):
    capture = _capture(tmp_path / "06-test-signup")
    out = tmp_path / "out"
    client = FakeClient([json.dumps(GOOD)] * 2)
    code = main(["--capture", str(capture), "--out", str(out), "--only", "T2-01,T2-02"], client=client)
    assert code == 0
    saved = sorted(p.name for p in out.glob("*__*.json"))
    assert saved == ["06-test-signup__T2-01.json", "06-test-signup__T2-02.json"]
    record = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert record["model"] == "claude-haiku-5-5" and record["screenshots_on"] is True
    assert record["usage"]["calls"] == 2


def test_http_client_builds_messages_request(monkeypatch):
    from subguard.judge import claude_judge

    seen = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({
                "content": [{"type": "text", "text": "{}"}],
                "usage": {"input_tokens": 1, "output_tokens": 2},
            }).encode()

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        seen["headers"] = {k.lower(): v for k, v in request.header_items()}
        seen["body"] = json.loads(request.data)
        return FakeResponse()

    monkeypatch.setattr(claude_judge.urllib.request, "urlopen", fake_urlopen)
    client = claude_judge.HttpClaudeClient("test-key")
    response = client.messages.create(model="m", max_tokens=5, messages=[])
    assert seen["url"].endswith("/v1/messages")
    assert seen["headers"]["x-api-key"] == "test-key"
    assert seen["body"]["model"] == "m"
    assert response.content[0].text == "{}" and response.usage.output_tokens == 2


def test_cut_off_answer_is_retried_and_saved(tmp_path):
    capture = _capture(tmp_path / "06-cut-signup")
    out = tmp_path / "out"
    client = FakeClient(["CUT", json.dumps(GOOD), "CUT", "CUT"])
    code = main(["--capture", str(capture), "--out", str(out), "--only", "T2-01,T2-02"], client=client)
    assert code == 1  # T2-01 saved after retry, T2-02 cut off twice
    assert (out / "06-cut-signup__T2-01.json").exists()
    assert "CUT" in (out / "rejected" / "06-cut-signup__T2-02.txt").read_text(encoding="utf-8")
