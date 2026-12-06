import csv
import json

import pytest

from subguard.evaluator import (
    EvaluationInputError,
    cohens_kappa,
    evaluate,
    load_adjudications,
    load_annotations,
    load_findings,
    to_markdown,
)
from subguard.evaluator.cli import main

URL_A = "https://a.example.test/signup"
URL_B = "https://b.example.test/signup"


def _finding(folder, name, url, code, verdict):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(
        json.dumps(
            {
                "flow_url": url,
                "requirement_code": code,
                "finding": {"verdict": verdict, "confidence_score": 0.9},
                "interface_element": None,
                "rationale": "synthetic",
            }
        ),
        encoding="utf-8",
    )


def _csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return path


def _annotations(tmp_path, rows):
    return _csv(
        tmp_path / "annotations.csv",
        ["flow_url", "requirement_code", "annotator", "label"],
        rows,
    )


def _both(url, code, first, second=None):
    return [[url, code, "Khalid", first], [url, code, "MK", second or first]]


def test_scores_positive_class_and_tiers(tmp_path):
    findings = tmp_path / "run"
    _finding(findings, "1", URL_A, "T1-01", "NOT_MET")  # gold NOT_MET -> TP
    _finding(findings, "2", URL_A, "T2-01", "PARTIAL")  # gold MET -> FP
    _finding(findings, "3", URL_B, "T2-01", "MET")  # gold PARTIAL -> FN
    _finding(findings, "4", URL_B, "T1-01", "MET")  # gold MET -> TN
    rows = (
        _both(URL_A, "T1-01", "NOT_MET")
        + _both(URL_A, "T2-01", "MET")
        + _both(URL_B, "T2-01", "PARTIAL")
        + _both(URL_B, "T1-01", "MET")
    )
    result = evaluate(
        [load_findings("on", findings)], load_annotations(_annotations(tmp_path, rows))
    )
    run = result["runs"][0]
    assert run["scored_pairs"] == 4
    assert run["overall"] == {
        "tp": 1, "fp": 1, "fn": 1, "precision": 0.5, "recall": 0.5, "f1": 0.5,
    }
    assert run["by_tier"]["tier-1"]["tp"] == 1
    assert run["by_tier"]["tier-2"]["fp"] == 1 and run["by_tier"]["tier-2"]["fn"] == 1
    matrix = run["confusion_matrix"]["rows_gold_cols_predicted"]
    assert matrix["MET"]["PARTIAL"] == 1 and matrix["PARTIAL"]["MET"] == 1
    assert run["exact_verdict_accuracy"] == 0.5


def test_na_nc_missing_and_unresolved_are_excluded_and_counted(tmp_path):
    findings = tmp_path / "run"
    _finding(findings, "1", URL_A, "T1-01", "MET")
    _finding(findings, "2", URL_A, "T1-02", "MET")
    _finding(findings, "3", URL_A, "T1-03", "NOT_MET")
    _finding(findings, "4", URL_B, "T9-99", "MET")  # never annotated
    rows = (
        _both(URL_A, "T1-01", "N/A")
        + _both(URL_A, "T1-02", "NC")
        + _both(URL_A, "T1-03", "MET", "NOT_MET")  # disagreement, no adjudication
        + _both(URL_A, "T1-04", "MET")  # annotated, no finding
    )
    result = evaluate(
        [load_findings("on", findings)], load_annotations(_annotations(tmp_path, rows))
    )
    run = result["runs"][0]
    assert run["excluded"] == {"N/A": 1, "NC": 1, "no_finding_for_pair": 1}
    assert run["scored_pairs"] == 0
    assert result["unresolved"]["count"] == 1
    assert result["unresolved"]["needs_supervisor_ruling"] is True
    assert run["findings_without_annotation"] == [[URL_B, "T9-99"]]


def test_adjudication_resolves_disagreement(tmp_path):
    findings = tmp_path / "run"
    _finding(findings, "1", URL_A, "T1-03", "NOT_MET")
    rows = _both(URL_A, "T1-03", "MET", "NOT_MET")
    adjudications = _csv(
        tmp_path / "adj.csv",
        ["flow_url", "requirement_code", "label"],
        [[URL_A, "T1-03", "NOT_MET"]],
    )
    result = evaluate(
        [load_findings("on", findings)],
        load_annotations(_annotations(tmp_path, rows)),
        load_adjudications(adjudications),
    )
    assert result["unresolved"]["count"] == 0
    assert result["runs"][0]["overall"]["tp"] == 1


def test_kappa_uses_predicussion_labels_over_three_verdicts():
    annotations = {
        ("u", "1"): {"A": "MET", "B": "MET"},
        ("u", "2"): {"A": "NOT_MET", "B": "NOT_MET"},
        ("u", "3"): {"A": "PARTIAL", "B": "MET"},
        ("u", "4"): {"A": "PARTIAL", "B": "PARTIAL"},
        ("u", "5"): {"A": "N/A", "B": "MET"},  # excluded from kappa
    }
    result = cohens_kappa(annotations)
    assert result["pairs"] == 4
    assert result["observed_agreement"] == 0.75
    # expected = (1*2 + 1*1 + 2*1) / 16 = 0.3125 -> kappa = 0.4375 / 0.6875
    assert result["kappa"] == round(0.4375 / 0.6875, 4)


def test_two_runs_compare_screenshots_on_and_off(tmp_path):
    on, off = tmp_path / "on", tmp_path / "off"
    _finding(on, "1", URL_A, "T2-01", "NOT_MET")
    _finding(off, "1", URL_A, "T2-01", "MET")
    rows = _both(URL_A, "T2-01", "NOT_MET")
    result = evaluate(
        [load_findings("screenshots-on", on), load_findings("screenshots-off", off)],
        load_annotations(_annotations(tmp_path, rows)),
    )
    assert [r["overall"]["recall"] for r in result["runs"]] == [1.0, 0.0]
    assert "## Run: screenshots-off" in to_markdown(result)


def test_input_contract_errors(tmp_path):
    with pytest.raises(EvaluationInputError, match="exactly two annotators"):
        load_annotations(
            _annotations(tmp_path, [[URL_A, "T1-01", "Khalid", "MET"]])
        )
    with pytest.raises(EvaluationInputError, match="unknown label"):
        load_annotations(
            _annotations(
                tmp_path,
                [[URL_A, "T1-01", "Khalid", "MAYBE"], [URL_A, "T1-01", "MK", "MET"]],
            )
        )
    with pytest.raises(EvaluationInputError, match="No finding"):
        (tmp_path / "empty").mkdir()
        load_findings("x", tmp_path / "empty")


def test_cli_writes_json_and_markdown(tmp_path, capsys):
    findings = tmp_path / "run"
    _finding(findings, "1", URL_A, "T1-01", "NOT_MET")
    annotations = _annotations(tmp_path, _both(URL_A, "T1-01", "NOT_MET"))
    out_json, out_md = tmp_path / "m.json", tmp_path / "m.md"
    code = main(
        [
            "--run", f"on={findings}",
            "--annotations", str(annotations),
            "--json-out", str(out_json),
            "--markdown-out", str(out_md),
        ]
    )
    assert code == 0
    assert json.loads(out_json.read_text(encoding="utf-8"))["runs"][0]["overall"]["f1"] == 1.0
    assert "| Overall | 1 | 0 | 0 |" in out_md.read_text(encoding="utf-8")
    assert main(["--run", f"on={tmp_path / 'missing'}", "--annotations", str(annotations)]) == 2


def test_judgments_keep_every_pair_agreed_or_not(tmp_path):
    claude, second = tmp_path / "claude", tmp_path / "gemini"
    _finding(claude, "1", URL_A, "T2-01", "PARTIAL")  # gold MET -> false alarm
    _finding(claude, "2", URL_B, "T2-01", "MET")  # gold NOT_MET -> miss
    _finding(claude, "3", URL_A, "T1-01", "NOT_MET")  # gold PARTIAL -> good catch
    _finding(second, "1", URL_A, "T2-01", "MET")  # correct (fine)
    rows = (
        _both(URL_A, "T2-01", "MET")
        + _both(URL_B, "T2-01", "NOT_MET")
        + _both(URL_A, "T1-01", "PARTIAL")
        + _both(URL_B, "T1-01", "N/A")
    )
    result = evaluate(
        [load_findings("claude", claude), load_findings("gemini", second)],
        load_annotations(_annotations(tmp_path, rows)),
    )
    table = {(r["flow_url"], r["requirement_code"]): r for r in result["judgments"]}
    assert len(table) == 4  # every annotated pair is kept, agreed or not
    assert table[(URL_A, "T2-01")]["claude_outcome"] == "false alarm"
    assert table[(URL_A, "T2-01")]["gemini_outcome"] == "correct (fine)"
    assert table[(URL_B, "T2-01")]["claude_outcome"] == "miss"
    assert table[(URL_A, "T1-01")]["claude_outcome"] == "good catch"
    assert table[(URL_A, "T1-01")]["claude_exact_match"] == "no"
    assert table[(URL_B, "T1-01")]["status"] == "excluded (N/A)"
    assert table[(URL_A, "T2-01")]["label_Khalid"] == "MET"
    assert all(r["reason"] == "" for r in result["judgments"])


def test_judge_agreement_between_two_models(tmp_path):
    claude, second = tmp_path / "claude", tmp_path / "second"
    for i, (a, b) in enumerate([("MET", "MET"), ("NOT_MET", "NOT_MET"), ("PARTIAL", "MET"), ("PARTIAL", "PARTIAL")]):
        _finding(claude, str(i), URL_A, f"T2-0{i}", a)
        _finding(second, str(i), URL_A, f"T2-0{i}", b)
    rows = [r for i in range(4) for r in _both(URL_A, f"T2-0{i}", "MET")]
    result = evaluate(
        [load_findings("claude", claude), load_findings("second-model", second)],
        load_annotations(_annotations(tmp_path, rows)),
    )
    agreement = result["judge_agreement"][0]
    assert agreement["runs"] == ["claude", "second-model"]
    assert agreement["pairs"] == 4 and agreement["observed_agreement"] == 0.75
    assert "## Judge vs judge" in to_markdown(result)


def test_cli_writes_judgments_csv(tmp_path):
    findings = tmp_path / "run"
    _finding(findings, "1", URL_A, "T1-01", "MET")
    annotations = _annotations(tmp_path, _both(URL_A, "T1-01", "NOT_MET"))
    out = tmp_path / "j.csv"
    assert main(["--run", f"on={findings}", "--annotations", str(annotations), "--judgments-out", str(out)]) == 0
    text = out.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].endswith(",reason") and ",miss," in text


def test_run_record_file_is_ignored(tmp_path):
    findings = tmp_path / "run"
    _finding(findings, "1", URL_A, "T1-01", "MET")
    (findings / "run.json").write_text('{"model": "x"}', encoding="utf-8")
    assert len(load_findings("on", findings).verdicts) == 1
