"""Command line: ``subguard-judge`` — judge saved captures with Claude.

Evaluation run (one flow per business, as the annotators label it):

    py -m subguard.judge.cli --bundles data/evaluation-bundles.json \
        --captures-root captures/comparison-set --auto-tiers \
        --model claude-sonnet-5-5 --out out/run-sonnet-shots-on

Single capture folder (development):

    py -m subguard.judge.cli --capture captures/comparison-set/06-sooka-signup --out out/dev

Each finding is saved as <flow>__<requirement>.json (the format the offline
evaluator reads). run.json records the model, screenshots on/off, tokens and
seconds overall and per flow (NFR1, NFR2). It is rewritten after every call,
so a stopped run still leaves its token count. A call that fails after all
retries is logged and the run carries on; --resume skips pairs already saved,
so a rerun never pays twice for the same finding.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from subguard.classifier import classify_service
from subguard.judge.bundle import BundleError, load_bundles
from subguard.judge.claude_judge import (
    DEV_MODEL,
    EVAL_MODEL,
    ClaudeApiError,
    ClaudeJudge,
    applicable_requirements,
    clause_for_requirement,
    write_run_record,
)
from subguard.judge.judge import JudgeResponseError, load_captured_flow, save_finding
from subguard.retriever.retriever import DEFAULT_CATALOG, Retriever


def _load_dotenv(path: Path = Path(".env")) -> None:
    import os

    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def tiers_from_text(page_text: str) -> tuple[set[str] | None, dict]:
    """Classify the flow's own text: Tier 2 only when clearly not a prescribed category.

    Unclear cases keep both tiers (the classification is saved, so Ch4 can
    report every case where this happened against the annotators' tier calls).
    """
    result = classify_service(page_text=page_text)
    tiers = {"tier-2"} if result.tier1_applicable is False and not result.needs_manual_review else None
    return tiers, result.to_dict()


def main(argv: list[str] | None = None, *, client=None) -> int:
    parser = argparse.ArgumentParser(prog="subguard-judge", description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--capture", action="append",
                        help="A capture folder containing manifest.json. Repeat for more flows.")
    source.add_argument("--bundles",
                        help="Bundle definition JSON (data/evaluation-bundles.json): one flow per business.")
    parser.add_argument("--captures-root", default="captures/comparison-set",
                        help="Folder holding the capture folders named in --bundles.")
    parser.add_argument("--out", required=True, help="Folder for finding JSON files and run.json.")
    parser.add_argument("--provider", choices=["claude", "gemini"], default="claude",
                        help="gemini = the second judge for the cross-check (needs GEMINI_API_KEY and --model).")
    parser.add_argument("--model", default=None,
                        help=f"Claude default {DEV_MODEL} (development); use {EVAL_MODEL} for evaluation runs. "
                        "Required with --provider gemini.")
    parser.add_argument("--pause", type=float, default=0.0,
                        help="Seconds to wait before each Gemini call (free-tier rate limit).")
    parser.add_argument("--screenshots", choices=["on", "off"], default="on")
    parser.add_argument("--only", help="Comma-separated requirement codes, e.g. T1-01,T2-01.")
    parser.add_argument("--flows", help="Comma-separated flow ids to judge (with --bundles).")
    tier_group = parser.add_mutually_exclusive_group()
    tier_group.add_argument("--tiers", help="Comma-separated, e.g. tier-2. Default: both tiers.")
    tier_group.add_argument("--auto-tiers", action="store_true",
                            help="Classify each flow's captured text; Tier 2 only when clearly not prescribed.")
    parser.add_argument("--include-practice", action="store_true",
                        help="Also judge practice bundles (Viu). Never use them for scoring.")
    parser.add_argument("--resume", action="store_true",
                        help="Skip pairs whose finding file already exists in --out.")
    parser.add_argument("--dry-run", action="store_true", help="List the calls without calling Claude.")
    parser.add_argument(
        "--show-verdicts",
        action="store_true",
        help="Print each verdict. Off by default so annotators stay blind until their labels are frozen.",
    )
    args = parser.parse_args(argv)
    if args.model is None:
        if args.provider == "gemini":
            parser.error("--provider gemini needs --model (copy the model name from Google AI Studio).")
        args.model = DEV_MODEL

    catalog = json.loads(Path(DEFAULT_CATALOG).read_text(encoding="utf-8"))
    retriever = Retriever()
    only = {c.strip() for c in args.only.split(",")} if args.only else None
    fixed_tiers = {t.strip() for t in args.tiers.split(",")} if args.tiers else None
    out = Path(args.out)

    flows: list[tuple[str, object]] = []
    try:
        if args.bundles:
            wanted = {f.strip() for f in args.flows.split(",")} if args.flows else None
            bundles = load_bundles(
                args.bundles, args.captures_root,
                skip_empty=True, include_practice=args.include_practice or bool(wanted),
            )
            for bundle in bundles:
                if wanted is None or bundle.flow_id in wanted:
                    if bundle.missing:
                        print(f"note: {bundle.flow_id}: not captured, left out: {', '.join(bundle.missing)}")
                    flows.append((bundle.flow_id, bundle.flow))
        else:
            for folder in args.capture:
                flows.append((Path(folder).name, load_captured_flow(Path(folder) / "manifest.json")))
    except (BundleError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    plan = []
    classifications: dict[str, dict] = {}
    for name, flow in flows:
        tiers = fixed_tiers
        if args.auto_tiers:
            text = "\n".join(
                Path(s.visible_text_path).read_text(encoding="utf-8") for s in flow.screens
            )
            tiers, classifications[name] = tiers_from_text(text)
            label = "tier-2 only" if tiers else "both tiers"
            print(f"{name}: classified {', '.join(classifications[name]['categories'])} -> {label}")
        for req in applicable_requirements(catalog, flow.flow_type, tiers):
            if only is None or req["requirement_code"] in only:
                if args.resume and (out / f"{name}__{req['requirement_code']}.json").exists():
                    continue
                plan.append((name, flow, req))
    print(f"{len(plan)} judge call(s) planned.")
    if args.dry_run:
        for name, _flow, req in plan:
            print(f"  {name}  {req['requirement_code']}")
        return 0
    if args.provider == "claude" and args.model != EVAL_MODEL:
        print(f"WARNING: model is {args.model}. Evaluation numbers must use --model {EVAL_MODEL}.")

    if client is None:
        _load_dotenv()
        if args.provider == "gemini":
            import os

            from subguard.judge.gemini_client import GeminiClient

            key = os.environ.get("GEMINI_API_KEY")
            if not key:
                print("error: set GEMINI_API_KEY in .env (Google AI Studio).", file=sys.stderr)
                return 2
            client = GeminiClient(key, pause=args.pause)
    try:
        judge = ClaudeJudge(model=args.model, screenshots_on=args.screenshots == "on", client=client)
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    for name, classification in classifications.items():
        judge.run.flow(name).classification = classification

    rejected = failed = 0
    stopped = False
    try:
        for name, flow, req in plan:
            code = req["requirement_code"]
            stats = judge.run.flow(name)
            stats.requirements += 1
            started = time.monotonic()
            try:
                finding = judge.judge(flow, clause_for_requirement(retriever, req), stats=stats)
            except JudgeResponseError as error:
                rejected += 1
                stats.rejected += 1
                folder = out / "rejected"
                folder.mkdir(exist_ok=True)
                (folder / f"{name}__{code}.txt").write_text(
                    "\n\n----- next attempt -----\n\n".join(judge.last_raw_answers), encoding="utf-8"
                )
                print(f"[REJECTED] {name} {code}: {error} (raw answer in {folder})")
                continue
            except ClaudeApiError as error:
                failed += 1
                stats.failed += 1
                judge.run.errors.append(f"{name} {code}: {error}")
                print(f"[FAILED] {name} {code}: {error}")
                if "401" in str(error) or "403" in str(error) or "credit" in str(error).lower():
                    print("Stopping: the key or the credit balance is the problem, not this call.")
                    stopped = True
                    break
                continue
            finally:
                stats.seconds += time.monotonic() - started
                sent, dropped = judge.tiles.get(flow.output_dir, (0, 0))
                stats.screenshot_tiles_sent, stats.screenshot_tiles_dropped = sent, dropped
                write_run_record(judge.run, out)
            save_finding(finding, out / f"{name}__{code}.json", flow_url=flow.source_url, requirement_code=code)
            if args.show_verdicts:
                print(f"[{finding.verdict}] {name} {code} ({finding.confidence_score:.0%})")
            else:
                print(f"[saved] {name} {code}")
        judge.run.complete = not stopped and failed == 0 and rejected == 0
    finally:
        judge.run.finished_at = datetime_now()
        record = write_run_record(judge.run, out)

    usage = judge.run.usage
    saved = len(plan) - rejected - failed
    print(
        f"\nDone: {saved} saved, {rejected} rejected, {failed} failed"
        + (" (stopped early)" if stopped else "")
        + f". Tokens: in {usage.input_tokens}, cache write {usage.cache_creation_input_tokens}, "
        f"cache read {usage.cache_read_input_tokens}, out {usage.output_tokens}. Run record: {record}"
    )
    for name, stats in judge.run.flows.items():
        if stats.screenshot_tiles_dropped:
            print(f"note: {name}: {stats.screenshot_tiles_dropped} screenshot tile(s) over the cap were not sent.")
    return 0 if saved == len(plan) else 1


def datetime_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


if __name__ == "__main__":
    sys.exit(main())
