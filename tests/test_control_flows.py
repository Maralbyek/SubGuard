"""Controlled FitLab flows: answer key complete, bundles usable, scoring by key."""

import csv
import json
from pathlib import Path

from subguard.evaluator.cli import main as evaluate_main
from subguard.judge.bundle import load_bundles

ROOT = Path(__file__).parents[1]
KEY = ROOT / "data" / "control-answer-key.csv"
CATALOG = json.loads((ROOT / "data" / "requirement-clause-map.json").read_text(encoding="utf-8"))
CODES = {r["requirement_code"] for r in CATALOG["requirements"]}


def _key():
    return list(csv.DictReader(open(KEY, encoding="utf-8")))


def test_answer_key_covers_all_22_rows_for_both_versions():
    rows = _key()
    compliant = {r["requirement_code"]: r["label"] for r in rows if r["flow_url"] == "bundle:control-compliant"}
    violating = {r["requirement_code"]: r["label"] for r in rows if r["flow_url"] == "bundle:control-violating"}
    assert set(compliant) == set(violating) == CODES and len(CODES) == 22
    assert set(compliant.values()) == {"MET"}
    assert "MET" not in violating.values()


def test_controlled_captures_load_with_no_page_dropped():
    root = ROOT / "captures" / "control"
    if not root.exists():
        import pytest
        pytest.skip("run scripts/make_control_flows.py first")
    bundles = {b.flow_id: b for b in load_bundles(ROOT / "data" / "control-bundles.json", root)}
    assert bundles["control-compliant"].missing == () and len(bundles["control-compliant"].flow.screens) == 6
    assert bundles["control-violating"].missing == () and len(bundles["control-violating"].flow.screens) == 5
    assert bundles["control-violating"].flow_types == ("sign-up", "cancellation")


def test_scoring_against_the_answer_key(tmp_path, capsys):
    run = tmp_path / "run"
    run.mkdir()
    for row in _key():
        flow = row["flow_url"].split(":", 1)[1]
        (run / f"{flow}__{row['requirement_code']}.json").write_text(json.dumps({
            "flow_url": row["flow_url"], "requirement_code": row["requirement_code"],
            "finding": {"verdict": row["label"]}, "rationale": "x"}))
    metrics = tmp_path / "m.json"
    assert evaluate_main(["--run", f"perfect={run}", "--answer-key", str(KEY), "--json-out", str(metrics)]) == 0
    assert "fixed answer key" in capsys.readouterr().out
    overall = json.loads(metrics.read_text())["runs"][0]["overall"]
    assert (overall["precision"], overall["recall"], overall["f1"]) == (1.0, 1.0, 1.0)
