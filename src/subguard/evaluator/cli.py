"""Command line entry point: ``subguard-evaluate``."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from subguard.evaluator.evaluator import (
    EvaluationInputError,
    evaluate,
    load_adjudications,
    load_annotations,
    load_findings,
    load_tier_calls,
    to_markdown,
)


def _parse_run(value: str) -> tuple[str, str]:
    name, sep, folder = value.partition("=")
    if not sep or not name.strip() or not folder.strip():
        raise argparse.ArgumentTypeError("use NAME=FOLDER, e.g. screenshots-on=out/run1")
    return name.strip(), folder.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="subguard-evaluate",
        description="Score stored SubGuard findings against two annotators (offline).",
    )
    parser.add_argument(
        "--run",
        action="append",
        required=True,
        type=_parse_run,
        metavar="NAME=FOLDER",
        help="A pipeline run's findings folder. Repeat for with/without screenshots.",
    )
    parser.add_argument(
        "--annotations",
        required=True,
        help="CSV: flow_url, requirement_code, annotator, label (pre-discussion).",
    )
    parser.add_argument(
        "--adjudications",
        help="Optional CSV: flow_url, requirement_code, label (agreed after discussion).",
    )
    parser.add_argument(
        "--tier-calls",
        help="Optional CSV: flow_id, tier_call (settled). Scores the classifier from each run's run.json.",
    )
    parser.add_argument("--json-out", help="Write the metrics JSON here.")
    parser.add_argument("--markdown-out", help="Write the Markdown tables here.")
    parser.add_argument(
        "--judgments-out",
        help="Write every human and AI judgment per pair, agreed or not (CSV, empty 'reason' column).",
    )
    args = parser.parse_args(argv)

    try:
        runs = [load_findings(name, folder) for name, folder in args.run]
        records = {}
        for name, folder in args.run:
            record_path = Path(folder) / "run.json"
            if record_path.exists():
                records[name] = json.loads(record_path.read_text(encoding="utf-8"))
        result = evaluate(
            runs,
            load_annotations(args.annotations),
            load_adjudications(args.adjudications),
            tier_calls=load_tier_calls(args.tier_calls),
            run_records=records,
        )
    except EvaluationInputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    markdown = to_markdown(result)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    if args.markdown_out:
        Path(args.markdown_out).write_text(markdown + "\n", encoding="utf-8")
    if args.judgments_out:
        rows = result["judgments"]
        fields = list(rows[0]) if rows else ["flow_url", "requirement_code", "reason"]
        with open(args.judgments_out, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
