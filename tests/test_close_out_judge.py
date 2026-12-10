"""Bundles, API retries, per-flow run records and --resume (close-out, 10 Dec 2026)."""

import io
import json
import urllib.error
from types import SimpleNamespace

import pytest
from PIL import Image

from subguard.judge.bundle import BundleError, combine_flows, flow_id_of, load_bundles
from subguard.judge.claude_judge import (
    ClaudeApiError,
    HttpClaudeClient,
    applicable_requirements,
    screenshot_tiles,
)
from subguard.judge.cli import main
from subguard.judge.judge import load_captured_flow

GOOD = json.dumps({
    "verdict": "MET", "confidence_percent": 90, "rationale": "Shown on screen 1.",
    "page_element": None, "remediation_text": None,
})


def _capture(root, name, flow_type, texts, height=800, relative=False):
    folder = root / name
    screens = []
    for order, text in enumerate(texts, start=1):
        screen = folder / f"screen-{order:03d}"
        screen.mkdir(parents=True)
        (screen / "dom.html").write_text(f"<p>{text}</p>", encoding="utf-8")
        (screen / "visible-text.txt").write_text(text, encoding="utf-8")
        Image.new("RGB", (400, height), "white").save(screen / "screenshot.png")
        prefix = f"elsewhere/{name}/screen-{order:03d}" if relative else str(screen)
        screens.append({"order": order, "url": f"https://x.test/{name}/{order}",
                        "dom_path": f"{prefix}/dom.html",
                        "visible_text_path": f"{prefix}/visible-text.txt",
                        "screenshot_path": f"{prefix}/screenshot.png"})
    (folder / "manifest.json").write_text(json.dumps({
        "source_url": f"https://x.test/{name}", "flow_type": flow_type,
        "output_dir": str(folder), "screens": screens}), encoding="utf-8")
    return folder


class Fake:
    def __init__(self, answer=GOOD, fail=None):
        self.answer, self.fail, self.calls = answer, fail or set(), 0
        self.messages = self

    def create(self, **kwargs):
        self.calls += 1
        if self.calls in self.fail:
            raise ClaudeApiError("Claude API error 529: overloaded (gave up after 5 attempts)")
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=self.answer)],
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5,
                                                     cache_creation_input_tokens=0,
                                                     cache_read_input_tokens=0))


def _definition(tmp_path, bundles):
    path = tmp_path / "bundles.json"
    path.write_text(json.dumps({"bundles": bundles}), encoding="utf-8")
    return path


def test_bundle_puts_signup_first_and_renumbers(tmp_path):
    cancel = load_captured_flow(_capture(tmp_path, "c", "cancellation", ["cancel"]) / "manifest.json")
    signup = load_captured_flow(_capture(tmp_path, "s", "sign-up", ["plans", "pay"]) / "manifest.json")
    flow = combine_flows("biz", [("c", cancel), ("s", signup)])
    assert flow.source_url == "bundle:biz" and flow.flow_type == "sign-up+cancellation"
    assert [s.order for s in flow.screens] == [1, 2, 3]
    assert [s.url.split("/")[-2] for s in flow.screens] == ["s", "s", "c"]
    assert flow_id_of(flow.source_url) == "biz"


def test_bundle_skips_failed_capture_and_lists_it(tmp_path):
    _capture(tmp_path, "ok", "sign-up", ["Monthly plan RM29.90, renews every month until cancelled."])
    bundles = load_bundles(_definition(tmp_path, [
        {"flow_id": "biz", "captures": ["ok", "never-captured"]}]), tmp_path)
    assert bundles[0].missing == ("never-captured",) and bundles[0].flow_types == ("sign-up",)


def test_bundle_with_nothing_captured_is_an_error(tmp_path):
    with pytest.raises(BundleError):
        load_bundles(_definition(tmp_path, [{"flow_id": "x", "captures": ["gone"]}]), tmp_path)


def test_moved_capture_folder_still_loads(tmp_path):
    folder = _capture(tmp_path, "m", "sign-up", ["plans"], relative=True)
    flow = load_captured_flow(folder / "manifest.json")
    assert open(flow.screens[0].visible_text_path, encoding="utf-8").read() == "plans"


def test_combined_flow_gets_rows_of_both_kinds():
    catalog = {"requirements": [
        {"requirement_code": "A", "flow": "sign-up", "tier": "tier-2"},
        {"requirement_code": "B", "flow": "cancellation", "tier": "tier-2"},
        {"requirement_code": "C", "flow": "both", "tier": "tier-1"}]}
    codes = lambda ft, t=None: [r["requirement_code"] for r in applicable_requirements(catalog, ft, t)]
    assert codes("sign-up+cancellation") == ["A", "B", "C"]
    assert codes("sign-up") == ["A", "C"]
    assert codes("sign-up+cancellation", {"tier-2"}) == ["A", "B"]


def test_tiles_are_shared_across_screens(tmp_path):
    flow = load_captured_flow(
        _capture(tmp_path, "t", "sign-up", ["a", "b", "c"], height=5000) / "manifest.json")
    tiles, dropped = screenshot_tiles(flow, max_tiles=4)
    assert [order for order, _ in tiles] == [1, 1, 2, 3] and dropped == 8


def _http_error(code, retry_after=None):
    headers = {"retry-after": retry_after} if retry_after else {}
    return urllib.error.HTTPError("u", code, "x", headers, io.BytesIO(b'{"error":"busy"}'))


def test_client_retries_busy_then_succeeds(monkeypatch):
    waits = []
    client = HttpClaudeClient("k", sleep=waits.append)
    replies = [_http_error(529), _http_error(429, "7"), SimpleNamespace(ok=True)]

    def post(body):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(client, "_post", post)
    assert client.create(model="m").ok and waits == [2.0, 7.0]


def test_client_does_not_retry_a_bad_request(monkeypatch):
    client = HttpClaudeClient("k", sleep=lambda s: None)
    monkeypatch.setattr(client, "_post", lambda body: (_ for _ in ()).throw(_http_error(400)))
    with pytest.raises(ClaudeApiError, match="400"):
        client.create(model="m")


def test_failed_call_is_logged_run_continues_and_run_json_is_written(tmp_path, capsys):
    _capture(tmp_path / "cap", "s", "sign-up", ["Monthly plan RM10, billed every month until you cancel."])
    out = tmp_path / "out"
    status = main(["--bundles", str(_definition(tmp_path, [{"flow_id": "biz", "captures": ["s"]}])),
                   "--captures-root", str(tmp_path / "cap"), "--out", str(out),
                   "--only", "T2-01,T2-02,T2-03", "--model", "claude-sonnet-5-5",
                   "--screenshots", "off"], client=Fake(fail={2}))
    assert status == 1
    record = json.loads((out / "run.json").read_text())
    assert record["usage"]["calls"] == 2 and record["complete"] is False
    assert record["flows"]["biz"]["failed"] == 1 and len(record["errors"]) == 1
    assert sorted(p.name for p in out.glob("biz__*.json")) == ["biz__T2-01.json", "biz__T2-03.json"]
    finding = json.loads((out / "biz__T2-01.json").read_text())
    assert finding["flow_url"] == "bundle:biz"

    again = main(["--bundles", str(tmp_path / "bundles.json"), "--captures-root", str(tmp_path / "cap"),
                  "--out", str(out), "--only", "T2-01,T2-02,T2-03", "--model", "claude-sonnet-5-5",
                  "--screenshots", "off", "--resume"], client=Fake())
    assert again == 0 and "1 judge call(s) planned" in capsys.readouterr().out


def test_auto_tiers_keeps_streaming_service_to_tier_2(tmp_path, capsys):
    _capture(tmp_path / "cap", "s", "sign-up", ["Watch movies and TV shows on our streaming plans, billed monthly."])
    main(["--bundles", str(_definition(tmp_path, [{"flow_id": "viu", "captures": ["s"]}])),
          "--captures-root", str(tmp_path / "cap"), "--out", str(tmp_path / "o"),
          "--auto-tiers", "--dry-run"])
    out = capsys.readouterr().out
    assert "tier-2 only" in out and "  viu  T1-" not in out


def test_shipped_bundle_file_names_every_capture_target_once():
    import importlib.util
    from pathlib import Path

    root = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location("cap", root / "scripts" / "capture_comparison_set.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    target_ids = {t[0] for t in module.TARGETS}
    definition = json.loads((root / "data" / "evaluation-bundles.json").read_text(encoding="utf-8"))
    named = [c for b in definition["bundles"] for c in b["captures"]]
    assert sorted(named) == sorted(target_ids) and len(named) == len(set(named))
    assert sum(1 for b in definition["bundles"] if not b.get("practice")) == 12


def test_empty_bundle_is_skipped_in_a_run_and_practice_left_out(tmp_path, capsys):
    _capture(tmp_path / "cap", "s", "sign-up", ["Monthly plan RM10, billed every month until you cancel."])
    _capture(tmp_path / "cap", "v", "sign-up", ["Watch movies on our streaming service, billed monthly."])
    definition = _definition(tmp_path, [
        {"flow_id": "biz", "captures": ["s"]},
        {"flow_id": "perk", "captures": ["perk-signup"]},
        {"flow_id": "viu", "practice": True, "captures": ["v"]}])
    main(["--bundles", str(definition), "--captures-root", str(tmp_path / "cap"),
          "--out", str(tmp_path / "o"), "--only", "T2-01", "--dry-run"])
    out = capsys.readouterr().out
    assert "perk: none of its capture folders" in out
    assert "1 judge call(s) planned" in out and "viu" not in out.split("planned")[1]


def test_gemini_translation_keeps_images_roles_and_usage():
    from subguard.judge.gemini_client import from_gemini_response, to_gemini_body

    body = to_gemini_body([
        {"role": "user", "content": [
            {"type": "text", "text": "evidence", "cache_control": {"type": "ephemeral"}},
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAA"}}]},
        {"role": "assistant", "content": "bad"},
        {"role": "user", "content": "fix it"}], 512)
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["contents"][0]["parts"][1] == {"inline_data": {"mime_type": "image/png", "data": "AAA"}}
    reply = from_gemini_response({
        "candidates": [{"content": {"parts": [{"text": GOOD}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 30, "cachedContentTokenCount": 20}})
    assert reply.content[0].text == GOOD and reply.stop_reason == "end_turn"
    assert (reply.usage.input_tokens, reply.usage.cache_read_input_tokens) == (100, 20)


def test_gemini_needs_an_explicit_model(tmp_path):
    with pytest.raises(SystemExit):
        main(["--capture", str(tmp_path), "--out", str(tmp_path / "o"), "--provider", "gemini"])


def test_gemini_run_writes_its_own_findings(tmp_path):
    _capture(tmp_path / "cap", "s", "sign-up", ["Monthly plan RM10, billed every month until you cancel."])
    out = tmp_path / "gemini"
    status = main(["--bundles", str(_definition(tmp_path, [{"flow_id": "biz", "captures": ["s"]}])),
                   "--captures-root", str(tmp_path / "cap"), "--out", str(out), "--only", "T2-01",
                   "--provider", "gemini", "--model", "gemini-test", "--screenshots", "off"],
                  client=Fake())
    assert status == 0 and json.loads((out / "run.json").read_text())["model"] == "gemini-test"


def test_judge_gets_the_same_row_rules_as_the_annotators():
    import json as _json
    from pathlib import Path

    from subguard.judge.claude_judge import clause_for_requirement
    from subguard.retriever.retriever import DEFAULT_CATALOG, Retriever

    catalog = _json.loads(Path(DEFAULT_CATALOG).read_text(encoding="utf-8"))
    by_code = {r["requirement_code"]: r for r in catalog["requirements"]}
    t215 = clause_for_requirement(Retriever(), by_code["T2-15"])
    assert "missing review step alone is PARTIAL" in t215.question_text
    assert "Labelling rule" not in clause_for_requirement(Retriever(), by_code["T2-02"]).question_text
    assert {c for c, r in by_code.items() if r.get("labelling_rule")} == {"T1-03", "T1-04", "T2-01", "T2-14", "T2-15"}


def test_block_pages_are_left_out_of_a_bundle(tmp_path):
    _capture(tmp_path, "good", "sign-up", ["Monthly plan RM29.90, renews every month until cancelled."])
    _capture(tmp_path, "cf", "cancellation", [
        "support.example.my Performing security verification. This website uses a security service "
        "to protect against malicious bots."])
    _capture(tmp_path, "mixed", "sign-up", ["Loading...", "Plan step: RM120 a month, 12-month minimum term."])
    bundles = load_bundles(_definition(tmp_path, [{"flow_id": "biz", "captures": ["good", "cf", "mixed"]}]), tmp_path)
    bundle = bundles[0]
    assert bundle.flow_types == ("sign-up",) and len(bundle.flow.screens) == 2
    assert bundle.missing == ("cf", "mixed screen 1")


def test_compact_dom_keeps_evidence_and_drops_styling():
    from subguard.judge.judge import compact_dom

    html = ('<div class="x y z" style="color:red" data-track="1"><a id="cancel" href="/cancel" '
            'aria-label="Cancel plan" class="btn">Cancel   your\n plan</a></div>')
    assert compact_dom(html) == '<div><a id="cancel" href="/cancel" aria-label="Cancel plan">Cancel your plan</a></div>'


def test_run_record_keeps_earlier_run(tmp_path):
    from subguard.judge.claude_judge import RunRecord, write_run_record
    first = RunRecord(model="m", screenshots_on=True)
    write_run_record(first, tmp_path)
    second = RunRecord(model="m", screenshots_on=True)
    write_run_record(second, tmp_path)
    write_run_record(second, tmp_path)  # same run written again: no extra copy
    assert (tmp_path / f"run-{first.run_id}.json").exists()
    assert len(list(tmp_path.glob("run-*.json"))) == 1
