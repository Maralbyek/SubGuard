"""Command line entry point for ``subguard-report``."""

from __future__ import annotations

import argparse
import sys

from .report import ReportInputError, generate_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="subguard-report",
        description="Generate one HTML report per flow from saved finding JSON files.",
    )
    parser.add_argument("--findings", required=True, help="Folder containing finding JSON files.")
    parser.add_argument("--out-dir", required=True, help="Directory for generated HTML reports.")
    args = parser.parse_args(argv)
    try:
        reports = generate_reports(args.findings, args.out_dir)
    except ReportInputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for report in reports:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
