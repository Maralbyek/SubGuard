"""Guideline v0.8 agreement measures, strict scoring and classifier accuracy (10 Dec 2026)."""

import json

import pytest

from subguard.evaluator.cli import main
from subguard.evaluator.evaluator import (
    EvaluationInputError,
    RunFindings,
    all_labels_kappa,
    binary_kappa,
    classifier_accuracy,
    evaluate,
    load_tier_calls,
)


def _ann(*rows):
    return {(f, r): {"khalid": a, "mk": b} for f, r, a, b in rows}


def test_all_labels_kappa_counts_one_sided_nc_and_drops_both_nc():
    annotations = _ann(
        ("f", "R1", "MET", "MET"),
        ("f", "R2", "NC", "NOT_MET"),     # one-sided NC: a disagreement
        ("f", "R3", "NC", "NC"),          # both NC: left out
        ("f", "R4", "N/A", "N/A"),
    )
    result = all_labels_kappa(annotations)
    assert result["pairs"] == 3 and result["excluded_both_nc"] == 1
    assert result["observed_agreement"] == round(2 / 3, 4)
    # expected = (MET 1*1 + N/A 1*1 + NC 1*0 + NOT_MET 0*1) / 9 = 2/9
    assert result["kappa"] == round((2 / 3 - 2 / 9) / (1 - 2 / 9), 4)


def test_binary_kappa_treats_partial_as_positive_and_drops_na_nc():
    annotations = _ann(
        ("f", "R1", "PARTIAL", "NOT_MET"),  # both positive: agreement
        ("f", "R2", "MET", "MET"),
        ("f", "R3", "MET", "PARTIAL"),
        ("f", "R4", "N/A", "MET"),          # dropped, not counted as agreement
    )
    result = binary_kappa(annotations)
    assert result["pairs"] == 3 and result["dropped_nc_or_na"] == 1
    assert result["observed_agreement"] == round(2 / 3, 4)


def test_strict_score_counts_a_missing_positive_as_a_miss():
    annotations = _ann(("f", "R1", "NOT_MET", "NOT_MET"), ("f", "R2", "NOT_MET", "NOT_MET"),
                       ("f", "R3", "MET", "MET"))
    run = RunFindings("r", {("f", "R1"): "NOT_MET", ("f", "R3"): "MET"})
    scored = evaluate([run], annotations)["runs"][0]
    assert scored["overall"]["recall"] == 1.0
    assert scored["overall_strict"]["recall"] == 0.5
    assert scored["overall_strict"]["missing_counted_as_miss"] == 1


def test_classifier_accuracy_against_settled_tier_calls(tmp_path):
    record = {"flows": {
        "fitnessfirst": {"classification": {"tier1_applicable": True, "needs_manual_review": False,
                                            "categories": ["fitness_health"]}},
        "netflix": {"classification": {"tier1_applicable": False, "needs_manual_review": False,
                                       "categories": ["digital_entertainment"]}},
        "coway": {"classification": {"tier1_applicable": None, "needs_manual_review": True,
                                     "categories": ["unclassified"]}},
    }}
    calls_path = tmp_path / "tiers.csv"
    calls_path.write_text("flow_id,tier_call\nfitnessfirst,Tier-1\nnetflix,tier-1\ncoway,tier-1\nsmi,tier-1\n")
    result = classifier_accuracy(record, load_tier_calls(calls_path))
    assert (result["correct"], result["wrong"], result["unclear"], result["not_classified"]) == (1, 1, 1, 1)
    assert result["accuracy_over_all_flows"] == 0.25


def test_bad_tier_call_is_rejected(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("flow_id,tier_call\nx,maybe\n")
    with pytest.raises(EvaluationInputError):
        load_tier_calls(path)


def test_cli_end_to_end_with_bundle_findings(tmp_path, capsys):
    run = tmp_path / "run"
    run.mkdir()
    for code, verdict in (("T2-01", "PARTIAL"), ("T2-02", "MET")):
        (run / f"sooka__{code}.json").write_text(json.dumps({
            "flow_url": "bundle:sooka", "requirement_code": code,
            "finding": {"verdict": verdict}, "rationale": "x"}))
    (run / "run.json").write_text(json.dumps({"flows": {"sooka": {"classification": {
        "tier1_applicable": False, "needs_manual_review": False, "categories": ["digital_entertainment"]}}}}))
    annotations = tmp_path / "a.csv"
    annotations.write_text(
        "flow_url,requirement_code,annotator,label\n"
        "bundle:sooka,T2-01,khalid,PARTIAL\nbundle:sooka,T2-01,mk,PARTIAL\n"
        "bundle:sooka,T2-02,khalid,MET\nbundle:sooka,T2-02,mk,MET\n")
    tiers = tmp_path / "t.csv"
    tiers.write_text("flow_id,tier_call\nsooka,tier-2\n")
    assert main(["--run", f"sonnet={run}", "--annotations", str(annotations),
                 "--tier-calls", str(tiers)]) == 0
    out = capsys.readouterr().out
    assert "All labels" in out and "Strict overall" in out and "1 of 1 correct" in out
