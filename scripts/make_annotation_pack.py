"""Build the annotators' pack: one evidence page per business + a blank labelling sheet.

    py scripts/make_annotation_pack.py                # all 11 flows + Viu
    py scripts/make_annotation_pack.py --only viu     # the practice flow only

Writes out/annotation-pack/:
  index.html            links to every business page
  <flow_id>.html        every captured screen of that business, in the order the
                        judge sees them (sign-up first), numbered 1..N, with its
                        screenshot and visible text; pages that were not captured
                        or are bot-check / error pages are listed as NC
  blank-sheet.csv       annotation guideline v0.8 s9 columns, one row per
                        flow x checklist row, labels empty

Nothing from SubGuard's findings is read or shown (guideline s3, decision 1).
Each page is self-contained (screenshots embedded), so it can be shared as it is.
"""

from __future__ import annotations

import argparse
import base64
import csv
import html
import json
from pathlib import Path

from subguard.flow_capture.capturer import page_warning
from subguard.judge.bundle import FLOW_ORDER
from subguard.judge.judge import load_captured_flow

ROOT = Path(__file__).resolve().parents[1]
SIGN_UP_ONLY = {"netflix", "spotify"}  # Comparison Set v1.1: no cancellation page by design
CANCELLATION_ONLY_ROWS = {"T1-02", "T1-07", "T2-05"}
COLUMNS = ["flow_id", "business", "tier_call", "row_id", "label", "not_captured",
           "screen_no", "element_or_quote", "notes", "annotator", "date"]


def _flow_type_of(folder: Path) -> str | None:
    manifest = folder / "manifest.json"
    if manifest.exists():
        return json.loads(manifest.read_text(encoding="utf-8")).get("flow_type")
    return None


def build(only: set[str] | None, captures: Path, out: Path) -> list[str]:
    definition = json.loads((ROOT / "data" / "evaluation-bundles.json").read_text(encoding="utf-8"))
    catalog = json.loads((ROOT / "data" / "requirement-clause-map.json").read_text(encoding="utf-8"))
    rows_by_code = {r["requirement_code"]: r for r in catalog["requirements"]}
    out.mkdir(parents=True, exist_ok=True)
    written, sheet_rows, index_items = [], [], []
    for entry in definition["bundles"]:
        flow_id = entry["flow_id"]
        if only and flow_id not in only:
            continue
        parts, screen_no = [], 0
        folders = sorted(
            entry["captures"],
            key=lambda name: FLOW_ORDER.index(_flow_type_of(captures / name) or "cancellation"),
        )
        for name in folders:
            folder = captures / name
            manifest = folder / "manifest.json"
            if not manifest.exists():
                parts.append(f"<section class='nc'><h2>{html.escape(name)}</h2>"
                             "<p><b>Not captured</b> (the capture run could not reach it). "
                             "Rows whose answer belongs here are NC.</p></section>")
                continue
            flow = load_captured_flow(manifest)
            for screen in sorted(flow.screens, key=lambda s: s.order):
                text = Path(screen.visible_text_path).read_text(encoding="utf-8")
                warning = page_warning(None, "", text)
                if warning:
                    parts.append(
                        f"<section class='nc'><h2>{html.escape(name)} (screen {screen.order})</h2>"
                        f"<p><b>Not usable:</b> {html.escape(warning)}. Treat as not captured (NC).</p>"
                        f"<p class='url'>{html.escape(screen.url)}</p></section>")
                    continue
                screen_no += 1
                data = base64.b64encode(Path(screen.screenshot_path).read_bytes()).decode("ascii")
                image = f"data:image/png;base64,{data}"
                parts.append(
                    f"<section><h2>Screen {screen_no} <span>{html.escape(flow.flow_type)} · "
                    f"{html.escape(name)}</span></h2><p class='url'>{html.escape(screen.url)}</p>"
                    f"<details open><summary>Visible text</summary><pre>{html.escape(text)}</pre></details>"
                    f"<details><summary>Screenshot</summary><img src='{html.escape(image)}' "
                    f"alt='Screenshot of screen {screen_no}'></details></section>")
        business = entry.get("business", flow_id)
        page = out / f"{flow_id}.html"
        page.write_text(
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            f"<title>{html.escape(flow_id)}: evidence for labelling</title><style>"
            "body{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px}"
            "section{border:1px solid #bbb;border-radius:8px;padding:12px 16px;margin:16px 0}"
            ".nc{background:#fff4e5}h2 span{font-weight:400;color:#555;font-size:14px}"
            ".url{color:#555;word-break:break-all;font-size:13px}pre{white-space:pre-wrap;"
            "background:#f6f6f6;padding:8px;max-height:500px;overflow:auto}img{max-width:100%}"
            "</style></head><body>"
            f"<h1>{html.escape(business)}</h1><p>flow_id <b>{html.escape(flow_id)}</b>. "
            "Screens in the order to read them; use the screen number in the screen_no column. "
            "No SubGuard verdicts are shown here.</p>" + "".join(parts) + "</body></html>",
            encoding="utf-8")
        written.append(str(page))
        index_items.append(f"<li><a href='{html.escape(flow_id)}.html'>{html.escape(business)}</a>"
                           f" ({screen_no} usable screen(s))</li>")
        for code in rows_by_code:
            if flow_id in SIGN_UP_ONLY and code in CANCELLATION_ONLY_ROWS:
                continue
            sheet_rows.append({"flow_id": flow_id, "business": business, "row_id": code})
    (out / "index.html").write_text(
        "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Annotation pack</title></head>"
        "<body style='font:15px system-ui;max-width:800px;margin:24px auto'>"
        "<h1>SubGuard annotation pack</h1><p>Follow annotation guideline v0.8 (FYP folder). "
        "Viu is practice only.</p><ul>" + "".join(index_items) + "</ul></body></html>",
        encoding="utf-8")
    with open(out / "blank-sheet.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for row in sheet_rows:
            writer.writerow({column: row.get(column, "") for column in COLUMNS})
    written.append(str(out / "blank-sheet.csv"))
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="Comma-separated flow ids, e.g. viu")
    parser.add_argument("--captures", default=str(ROOT / "captures" / "comparison-set"))
    parser.add_argument("--out", default=str(ROOT / "out" / "annotation-pack"))
    args = parser.parse_args(argv)
    only = {f.strip() for f in args.only.split(",")} if args.only else None
    for path in build(only, Path(args.captures), Path(args.out)):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
