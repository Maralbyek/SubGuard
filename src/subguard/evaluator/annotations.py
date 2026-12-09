"""Command line: ``subguard-annotations`` — turn the two labelling sheets into scoring input.

Each annotator labels in a Google Sheet with the columns of annotation guideline
v0.8 §9 and downloads it as CSV:

    flow_id | business | tier_call | row_id | label | not_captured |
    screen_no | element_or_quote | notes | annotator | date

    subguard-annotations --sheet khalid.csv --sheet mk.csv \
        --out-annotations out/annotations.csv --out-tier-calls out/tier-calls.csv

Checks before anything is scored (each problem is listed with its line):
- label is MET, NOT_MET, PARTIAL or N/A, or blank when not_captured is ticked;
  a label next to a ticked not_captured is an error (§9);
- both sheets cover the same flow x row pairs (§8 step 3);
- Tier 1 rows appear only for flows whose tier call is Tier 1 (§4);
- the practice flow (Viu) is left out unless --include-practice.
Writes the evaluator's annotation CSV (flow_url = bundle:<flow_id>) and, when
the two tier calls of every flow match, the settled tier-call CSV; otherwise it
lists the disagreements to settle together (§8 step 3).
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

LABELS = {"MET", "NOT_MET", "PARTIAL", "N/A"}
TRUE = {"yes", "y", "true", "1", "x", "✓", "nc", "tick", "ticked"}
PRACTICE = {"viu"}
REQUIRED = {"flow_id", "tier_call", "row_id", "label", "not_captured", "annotator"}


def _norm_label(raw: str) -> str:
    label = raw.strip().upper().replace(" ", "_")
    return "N/A" if label in {"NA", "N_A", "N/A"} else label


def _norm_tier(raw: str) -> str | None:
    value = raw.strip().lower().replace(" ", "")
    if value.startswith("unsure"):
        return "unsure"
    if value in {"tier-1", "tier1", "t1", "tier-1+2", "both", "tier1+2"}:
        return "tier-1"
    if value in {"tier-2", "tier2", "t2"}:
        return "tier-2"
    return None


def read_sheet(path: str | Path, *, include_practice: bool = False):
    """Return (labels {(flow, row): label}, tier calls {flow: call}, annotator, problems)."""
    problems: list[str] = []
    labels: dict[tuple[str, str], str] = {}
    tiers: dict[str, str] = {}
    names: set[str] = set()
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        header = {name.strip().lower() for name in reader.fieldnames or []}
        missing = REQUIRED - header
        if missing:
            return {}, {}, "", [f"{path}: missing columns {sorted(missing)}"]
        for number, raw in enumerate(reader, start=2):
            row = {key.strip().lower(): (value or "").strip() for key, value in raw.items() if key}
            if not row.get("flow_id") and not row.get("row_id"):
                continue  # blank line
            where = f"{Path(path).name} line {number}"
            flow, code = row["flow_id"].lower(), row["row_id"].upper()
            if flow in PRACTICE and not include_practice:
                continue
            names.add(row["annotator"].lower())
            tier = _norm_tier(row["tier_call"])
            if tier is None:
                problems.append(f"{where}: tier_call {row['tier_call']!r} is not tier-1, tier-2 or unsure")
            elif tiers.setdefault(flow, tier) != tier:
                problems.append(f"{where}: {flow} has more than one tier call in this sheet")
            not_captured = row["not_captured"].lower() in TRUE
            label = _norm_label(row["label"])
            if not_captured:
                if label:
                    problems.append(f"{where}: {flow} {code} has a label and not_captured ticked; leave label blank")
                    continue
                label = "NC"
            elif label not in LABELS:
                problems.append(f"{where}: {flow} {code} label {row['label']!r} is not MET/NOT_MET/PARTIAL/N/A")
                continue
            if (flow, code) in labels:
                problems.append(f"{where}: {flow} {code} labelled twice")
                continue
            if code.startswith("T1-") and tiers.get(flow) == "tier-2":
                problems.append(f"{where}: {flow} is called Tier 2 but has Tier 1 row {code}")
            labels[(flow, code)] = label
    if len(names) != 1:
        problems.append(f"{path}: expected one annotator name, found {sorted(names) or 'none'}")
    return labels, tiers, (sorted(names) or [""])[0], problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="subguard-annotations", description=__doc__.splitlines()[0])
    parser.add_argument("--sheet", action="append", required=True, help="One annotator's CSV. Give two.")
    parser.add_argument("--out-annotations", required=True)
    parser.add_argument("--out-tier-calls", help="Written only when both tier calls match for every flow.")
    parser.add_argument("--include-practice", action="store_true", help="Keep the Viu rows (calibration).")
    args = parser.parse_args(argv)
    if len(args.sheet) != 2:
        print("error: give exactly two --sheet files, one per annotator.", file=sys.stderr)
        return 2

    sheets = [read_sheet(path, include_practice=args.include_practice) for path in args.sheet]
    problems = [problem for sheet in sheets for problem in sheet[3]]
    (first, first_tiers, first_name, _), (second, second_tiers, second_name, _) = sheets
    if first_name and first_name == second_name:
        problems.append(f"both sheets name the same annotator: {first_name}")
    for pair in sorted(set(first) ^ set(second)):
        owner = first_name if pair in first else second_name
        problems.append(f"{pair[0]} {pair[1]} is in {owner}'s sheet only (§8 step 3: same rows in both)")

    tier_rows, disagreements = [], []
    for flow in sorted(set(first_tiers) | set(second_tiers)):
        a, b = first_tiers.get(flow), second_tiers.get(flow)
        if a == b and a in {"tier-1", "tier-2"}:
            tier_rows.append({"flow_id": flow, "tier_call": a})
        else:
            disagreements.append(f"{flow}: {first_name} {a or '-'} / {second_name} {b or '-'}")
    matched = len(tier_rows)
    print(f"Tier calls: {matched} of {matched + len(disagreements)} flows match.")
    for line in disagreements:
        print(f"  settle together: {line}")

    if problems:
        print(f"{len(problems)} problem(s); nothing written:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1

    Path(args.out_annotations).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_annotations, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["flow_url", "requirement_code", "annotator", "label"])
        for labels, name in ((first, first_name), (second, second_name)):
            for (flow, code), label in sorted(labels.items()):
                writer.writerow([f"bundle:{flow}", code, name, label])
    counts = defaultdict(int)
    for label in first.values():
        counts[label] += 1
    print(f"Wrote {len(first) + len(second)} labels ({len(first)} pairs) to {args.out_annotations}.")
    if args.out_tier_calls:
        if disagreements:
            print("Tier-call file not written: settle the disagreements above first.")
        else:
            with open(args.out_tier_calls, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["flow_id", "tier_call"])
                writer.writeheader()
                writer.writerows(tier_rows)
            print(f"Wrote {len(tier_rows)} settled tier calls to {args.out_tier_calls}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
