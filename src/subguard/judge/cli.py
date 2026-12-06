"""Command line: ``subguard-judge`` — judge saved captures with Claude.

Example (development model, screenshots on, two flows):

    py -m subguard.judge.cli --capture captures/comparison-set/06-sooka-signup \
        --capture captures/comparison-set/00-smi-signup-en --out out/run-dev

Each finding is saved as <flow-folder>__<requirement>.json (the format the
offline evaluator reads); run.json records the model, screenshots on/off and
token usage for the cost-per-flow test.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from subguard.judge.claude_judge import (
    DEV_MODEL,
    EVAL_MODEL,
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


def main(argv: list[str] | None = None, *, client=None) -> int:
    parser = argparse.ArgumentParser(prog="subguard-judge", description=__doc__.splitlines()[0])
    parser.add_argument("--capture", action="append", required=True,
                        help="A capture folder containing manifest.json. Repeat for more flows.")
    parser.add_argument("--out", required=True, help="Folder for finding JSON files and run.json.")
    parser.add_argument("--model", default=DEV_MODEL,
                        help=f"Default {DEV_MODEL} (development). Use {EVAL_MODEL} for evaluation runs.")
    parser.add_argument("--screenshots", choices=["on", "off"], default="on")
    parser.add_argument("--only", help="Comma-separated requirement codes, e.g. T1-01,T2-01.")
    parser.add_argument("--tiers", help="Comma-separated, e.g. tier-2. Default: both tiers.")
    parser.add_argument("--dry-run", action="store_true", help="List the calls without calling Claude.")
    args = parser.parse_args(argv)

    catalog = json.loads(Path(DEFAULT_CATALOG).read_text(encoding="utf-8"))
    retriever = Retriever()
    only = {c.strip() for c in args.only.split(",")} if args.only else None
    tiers = {t.strip() for t in args.tiers.split(",")} if args.tiers else None

    plan = []
    for folder in args.capture:
        flow = load_captured_flow(Path(folder) / "manifest.json")
        for req in applicable_requirements(catalog, flow.flow_type, tiers):
            if only is None or req["requirement_code"] in only:
                plan.append((Path(folder).name, flow, req))
    print(f"{len(plan)} judge call(s) planned.")
    if args.dry_run:
        for name, _flow, req in plan:
            print(f"  {name}  {req['requirement_code']}")
        return 0

    if client is None:
        _load_dotenv()
    judge = ClaudeJudge(model=args.model, screenshots_on=args.screenshots == "on", client=client)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failures = 0
    for name, flow, req in plan:
        code = req["requirement_code"]
        try:
            finding = judge.judge(flow, clause_for_requirement(retriever, req))
        except JudgeResponseError as error:
            failures += 1
            rejected = out / "rejected"
            rejected.mkdir(exist_ok=True)
            (rejected / f"{name}__{code}.txt").write_text(
                "\n\n----- next attempt -----\n\n".join(judge.last_raw_answers), encoding="utf-8"
            )
            print(f"[REJECTED] {name} {code}: {error} (raw answer in {rejected})")
            continue
        save_finding(finding, out / f"{name}__{code}.json", flow_url=flow.source_url, requirement_code=code)
        print(f"[{finding.verdict}] {name} {code} ({finding.confidence_score:.0%})")
    record = write_run_record(judge.run, out)
    usage = judge.run.usage
    print(
        f"\nDone: {len(plan) - failures} saved, {failures} rejected. "
        f"Tokens: in {usage.input_tokens}, cache write {usage.cache_creation_input_tokens}, "
        f"cache read {usage.cache_read_input_tokens}, out {usage.output_tokens}. Run record: {record}"
    )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
