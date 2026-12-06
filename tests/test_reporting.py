import json

import pytest

from subguard.reporting import ReportInputError, generate_reports


def _write_finding(folder, name, url, code, verdict="MET", rationale="evidence"):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.json").write_text(
        json.dumps(
            {
                "flow_url": url,
                "requirement_code": code,
                "finding": {
                    "verdict": verdict,
                    "confidence_score": 0.75,
                    "remediation_text": "Use <clear> wording.",
                },
                "interface_element": {
                    "description": "price card",
                    "text_content": "RM29.60",
                    "selector_xpath": "//div[@class='price']",
                },
                "rationale": rationale,
            }
        ),
        encoding="utf-8",
    )


def test_generates_one_escaped_html_report_per_flow(tmp_path):
    findings = tmp_path / "findings"
    _write_finding(findings, "one", "https://example.test/a?x=1&y=2", "T2-01", "PARTIAL", "<script>")
    _write_finding(findings, "two", "https://example.test/a?x=1&y=2", "T2-02")
    _write_finding(findings, "three", "https://other.test/signup", "T2-01")
    (findings / "run.json").write_text('{"model":"test"}', encoding="utf-8")

    reports = generate_reports(findings, tmp_path / "reports")

    assert len(reports) == 2
    content = next(
        path.read_text(encoding="utf-8")
        for path in reports
        if "example-test" in path.name
    )
    assert "T2-01" in content and "T2-02" in content
    assert "&lt;script&gt;" in content
    assert "<script>" not in content
    assert "not a legal determination" in content


def test_rejects_duplicate_flow_requirement_pairs(tmp_path):
    findings = tmp_path / "findings"
    _write_finding(findings, "one", "https://example.test/a", "T2-01")
    _write_finding(findings, "two", "https://example.test/a", "T2-01")

    with pytest.raises(ReportInputError, match="duplicate finding"):
        generate_reports(findings, tmp_path / "reports")


def test_rejects_non_http_flow_url(tmp_path):
    findings = tmp_path / "findings"
    _write_finding(findings, "one", "javascript:alert(1)", "T2-01")

    with pytest.raises(ReportInputError, match="HTTP"):
        generate_reports(findings, tmp_path / "reports")
