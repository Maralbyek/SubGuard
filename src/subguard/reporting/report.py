"""Static HTML reports for saved judge findings."""

from __future__ import annotations

import hashlib
import html
import json
import re
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

_VERDICTS = {"MET", "NOT_MET", "PARTIAL"}


class ReportInputError(ValueError):
    """Raised when saved findings cannot be rendered as a report."""


def _read_findings(findings_dir: str | Path) -> dict[str, list[dict[str, Any]]]:
    directory = Path(findings_dir)
    if not directory.is_dir():
        raise ReportInputError(f"Findings folder not found: {directory}")

    grouped: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str]] = set()
    for path in sorted(directory.rglob("*.json")):
        if path.name == "run.json":
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ReportInputError(f"{path}: could not read finding JSON.") from error
        if not isinstance(record, dict):
            raise ReportInputError(f"{path}: finding must be a JSON object.")

        flow_url = record.get("flow_url")
        requirement_code = record.get("requirement_code")
        finding = record.get("finding")
        if not isinstance(flow_url, str) or not flow_url.strip():
            raise ReportInputError(f"{path}: flow_url must be a non-empty string.")
        if not isinstance(requirement_code, str) or not requirement_code.strip():
            raise ReportInputError(f"{path}: requirement_code must be a non-empty string.")
        if not isinstance(finding, dict) or finding.get("verdict") not in _VERDICTS:
            raise ReportInputError(f"{path}: finding.verdict must be MET, NOT_MET, or PARTIAL.")
        parts = urlsplit(flow_url)
        is_bundle = flow_url.startswith("bundle:") and len(flow_url) > len("bundle:")
        if not is_bundle and (parts.scheme not in {"http", "https"} or not parts.netloc):
            raise ReportInputError(f"{path}: flow_url must be an HTTP(S) URL or bundle:<flow_id>.")

        key = (flow_url, requirement_code)
        if key in seen:
            raise ReportInputError(f"{path}: duplicate finding for {key}.")
        seen.add(key)
        grouped.setdefault(flow_url, []).append(record)

    if not grouped:
        raise ReportInputError(f"No finding JSON files in {directory}.")
    return grouped


def _safe_text(value: Any) -> str:
    return html.escape(str(value) if value is not None else "", quote=True)


def _report_name(flow_url: str) -> str:
    parts = urlsplit(flow_url)
    label = re.sub(r"[^a-z0-9]+", "-", f"{parts.netloc}-{parts.path}".lower()).strip("-")
    digest = hashlib.sha256(flow_url.encode("utf-8")).hexdigest()[:8]
    return f"flow-{label or 'report'}-{digest}.html"


def _element_summary(record: dict[str, Any]) -> str:
    element = record.get("interface_element")
    if not isinstance(element, dict):
        return "Not specified"
    pieces = [
        element.get("description"),
        element.get("text_content"),
        element.get("selector_xpath"),
    ]
    return " · ".join(_safe_text(piece) for piece in pieces if piece)


def _render_html(flow_url: str, findings: list[dict[str, Any]]) -> str:
    rows = []
    for record in sorted(findings, key=lambda item: item["requirement_code"]):
        finding = record["finding"]
        confidence = finding.get("confidence_score")
        confidence_label = (
            f"{float(confidence):.0%}"
            if isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
            else "Not provided"
        )
        remediation = finding.get("remediation_text") or "None provided"
        rows.append(
            "<tr>"
            f"<th scope=\"row\">{_safe_text(record['requirement_code'])}</th>"
            f"<td><span class=\"verdict {_safe_text(finding['verdict'].lower())}\">"
            f"{_safe_text(finding['verdict'])}</span></td>"
            f"<td>{confidence_label}</td>"
            f"<td>{_safe_text(record.get('rationale') or 'None provided')}</td>"
            f"<td>{_element_summary(record)}</td>"
            f"<td>{_safe_text(remediation)}</td>"
            "</tr>"
        )

    escaped_url = _safe_text(flow_url)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>SubGuard report - {escaped_url}</title>
  <style>
    body {{ color: #172033; font: 16px/1.5 system-ui, sans-serif; margin: 2rem auto; max-width: 1200px; padding: 0 1rem; }}
    h1 {{ color: #183b56; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border: 1px solid #ccd5df; padding: .65rem; text-align: left; vertical-align: top; }}
    thead {{ background: #eaf1f7; }}
    .verdict {{ border-radius: .25rem; font-weight: 700; padding: .15rem .4rem; }}
    .met {{ background: #d7f3e3; }} .partial {{ background: #fff0c2; }} .not_met {{ background: #ffe0df; }}
    .note {{ color: #536273; }}
    @media print {{ body {{ margin: 0; max-width: none; }} }}
  </style>
</head>
<body>
  <h1>SubGuard preliminary findings</h1>
  <p><strong>Flow:</strong> {_flow_label(flow_url)}</p>
  <p class="note">This report is an automated research indication, not a legal determination.
  Findings are based only on the captured evidence and are subject to human review.</p>
  <table>
    <thead><tr><th>Requirement</th><th>Verdict</th><th>Confidence</th><th>Rationale</th><th>Page element</th><th>Remediation</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>
</body>
</html>
"""


def _flow_label(flow_url: str) -> str:
    """A link for a real URL; for an evaluation bundle, the business id (all its pages)."""
    escaped = _safe_text(flow_url)
    if flow_url.startswith("bundle:"):
        name = _safe_text(flow_url[len("bundle:"):])
        return f"{name} (every captured sign-up and cancellation page of this business)"
    return f'<a href="{escaped}">{escaped}</a>'


def generate_reports(
    findings_dir: str | Path, output_dir: str | Path
) -> list[Path]:
    """Write one escaped, self-contained HTML report per flow URL."""
    grouped = _read_findings(findings_dir)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    reports = []
    for flow_url, findings in sorted(grouped.items()):
        path = destination / _report_name(flow_url)
        path.write_text(_render_html(flow_url, findings), encoding="utf-8")
        reports.append(path)
    return reports
