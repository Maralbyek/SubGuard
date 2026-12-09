"""One-command capture, judge, and report workflow."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from subguard.classifier import classify_service
from subguard.flow_capture.capturer import FlowCapturer
from subguard.judge.claude_judge import DEV_MODEL
from subguard.judge.cli import main as judge_main
from subguard.reporting.report import ReportInputError, generate_reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="subguard-pipeline",
        description="Capture a public flow, judge it with Claude, and create its report.",
    )
    parser.add_argument("--url", required=True, help="Public sign-up or cancellation URL.")
    parser.add_argument(
        "--flow-type", required=True, choices=("sign-up", "cancellation")
    )
    parser.add_argument(
        "--next-selector",
        action="append",
        default=[],
        help="Visible selector to advance one screen; repeat in screen order.",
    )
    parser.add_argument("--ready-selector", help="Visible selector confirming a screen is ready.")
    parser.add_argument("--capture-dir", default="captures/pipeline-flow")
    parser.add_argument("--findings-dir", default="out/pipeline-findings")
    parser.add_argument("--reports-dir", default="out/reports")
    parser.add_argument("--model", default=DEV_MODEL, help=f"Defaults to {DEV_MODEL}.")
    parser.add_argument("--screenshots", choices=("on", "off"), default="on")
    parser.add_argument("--only", help="Optional comma-separated requirement codes.")
    tier_options = parser.add_mutually_exclusive_group()
    tier_options.add_argument("--tiers", help="Optional comma-separated tiers.")
    tier_options.add_argument(
        "--auto-tiers",
        action="store_true",
        help="Classify captured page text; use both tiers if classification is uncertain.",
    )
    args = parser.parse_args(argv)

    try:
        flow = FlowCapturer(args.capture_dir).capture(
            args.url,
            args.flow_type,
            args.next_selector,
            ready_selector=args.ready_selector,
        )
        print(f"Captured {len(flow.screens)} screen(s) in {flow.output_dir}")
        auto_tiers = None
        if args.auto_tiers:
            page_text = "\n".join(
                Path(screen.visible_text_path).read_text(encoding="utf-8")
                for screen in flow.screens
            )
            classification = classify_service(page_text=page_text)
            print(
                f"Classification: {', '.join(classification.categories)} "
                f"(confidence {classification.confidence:.0%})"
            )
            if classification.needs_manual_review:
                print("Manual review required; judging both tiers.")
            elif classification.tier1_applicable is False:
                auto_tiers = "tier-2"

        judge_args = [
            "--capture",
            args.capture_dir,
            "--out",
            args.findings_dir,
            "--model",
            args.model,
            "--screenshots",
            args.screenshots,
        ]
        if args.only:
            judge_args.extend(["--only", args.only])
        if args.tiers:
            judge_args.extend(["--tiers", args.tiers])
        elif auto_tiers:
            judge_args.extend(["--tiers", auto_tiers])
        judge_status = judge_main(judge_args)
        if judge_status:
            print(
                f"error: judge stage failed with exit code {judge_status}; "
                "report generation was not run.",
                file=sys.stderr,
            )
            return judge_status
        reports = generate_reports(args.findings_dir, args.reports_dir)
    except (OSError, ValueError, ReportInputError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    for report in reports:
        print(f"Report: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
