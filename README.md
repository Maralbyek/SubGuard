# SubGuard

SubGuard is an on-demand research prototype that checks public Malaysian
subscription sign-up or cancellation flows against the Consumer Protection Act
1999 and produces a compliance indication. It is not a legal determination.

## Current implementation

- **BLD-02:** repository layout, setup documentation, and secret handling.
- **BLD-03:** PostgreSQL schema in [`db/schema.sql`](db/schema.sql), including
  the standalone offline-evaluation summary table.
- **BLD-04:** `FlowCapturer`, which captures an ordered public flow with the DOM,
  visible text, and a screenshot for each screen.
- **BLD-07:** `ClaudeJudge` calls Claude once per (flow, requirement) and
  returns verdict, confidence, responsible page element and, for NOT_MET /
  PARTIAL, the remediation (RemediationGenerator merged into the judge,
  6 Dec 2026). Evidence goes first and is prompt-cached; screenshots on/off;
  one retry if an answer breaks the JSON contract. Clauses come from the
  requirement-to-clause map by direct lookup. CLI: `subguard-judge`.
- **DAT-02 (mapping):** `data/requirement-clause-map.json` maps the
  Draft 1.2 checklist rows to extracted clauses. T1-05 is excluded. Tier 1
  applicability depends on the prescribed service categories under the 2014 Order.
  The ETT Regulations 2024 are treated as covering a supplier's own website
  (team decision, 10 Dec 2026; see the map's metadata).
- **Classifier/retriever:** a keyword-based classifier reads the captured
  text (it is a prototype, scored against the annotators' tier calls), and the
  Retriever reads each requirement's clauses from the map by direct lookup.
- **Evaluation unit (10 Dec 2026):** one flow per business = every captured page
  of that business, judged together, as the annotators label it
  (`data/evaluation-bundles.json`).
- **Second judge:** `--provider gemini` runs the same prompt on Gemini for the
  Claude-vs-Gemini cross-check (Ch3 s3.1).
- **Database:** `subguard-db` stores runs, findings, annotations and evaluation
  summaries in PostgreSQL (Neon) from the JSON files.
- **BLD-12:** offline evaluator (`subguard-evaluate`). Scores stored finding
  JSON files against two annotators' labels without re-running the pipeline:
  P/R/F1 overall, per tier and per requirement; 3x3 confusion matrix; Cohen's
  kappa from pre-discussion labels. See "Offline evaluation" below.
- **BLD-09:** one self-contained HTML report per flow from its finding JSON
  files (`subguard-report`).
- **BLD-10:** `subguard-pipeline` runs capture, Claude judge, then report.
- **BLD-13:** `subguard-web` puts that pipeline behind a local web page.
- **Step-by-step evaluation run:** [`docs/evaluation-runbook.md`](docs/evaluation-runbook.md).

## Repository layout

```text
docs/                         Project report and project documentation
db/schema.sql                PostgreSQL schema for BLD-03
src/subguard/
  flow_capture/               Playwright flow capture implementation
  classifier/                  Public landing-page category baseline
  retriever/                   Requirement-to-clause lookup
  judge/                      Prompt, finding helpers, Claude and Gemini judges, bundles
  db/                         PostgreSQL loader (subguard-db)
  reporting/                  Per-flow HTML report generator
  evaluator/                  Offline evaluator (BLD-12) and labelling-sheet converter
tests/                        Automated tests
```

## Setup

Requires Python 3.10+.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -e ".[dev]"
py -m playwright install chromium
```

Copy `.env.example` to `.env`, then replace the placeholder
`ANTHROPIC_API_KEY` with your own key from the Anthropic Console. Never share
or commit `.env` or a real API key. The capture-only `subguard-capture`
command does not need an API key; judging does.

## Capture one public flow

The capturer does not authenticate, fill forms, or submit personal data. Pass
the public URL and the visible selectors that advance the flow in order:

```powershell
subguard-capture `
  --url https://example.com/signup `
  --flow-type sign-up `
  --next-selector "a[href='/signup/step-2']" `
  --next-selector "button[type='submit']" `
  --output-dir captures/example-signup
```

Each screen is written as `screen-001/`, `screen-002/`, and so on. Every
screen directory contains `dom.html`, `visible-text.txt`, and `screenshot.png`.
The output also includes `manifest.json`, which preserves screen order and
metadata.

Only `http` and `https` URLs are accepted. URLs containing credentials and
obvious local/private hosts are rejected.

The capturer waits for the browser's page-load event and the CLI also supports
`--ready-selector` for pages that render flow content afterwards. The selector
must identify visible content that confirms the screen is ready. Captured DOM
files omit scripts, styles, embedded frames, HTML comments, and hidden inputs;
visible text and screenshots are captured separately.

## Checklist mapping and early pipeline baselines

The current DAT-02 mapping is in
[`data/requirement-clause-map.json`](data/requirement-clause-map.json), with
source notes in [`docs/legal-clause-catalog.md`](docs/legal-clause-catalog.md).
The mapping follows checklist Draft 1.2, excludes dropped row T1-05, and is
not a legal opinion. Tier 1 remains conditional on the prescribed service
categories under the 2014 Order. Applicability
of the 2024 ETT Regulations to single-vendor supplier sites also remains open
for supervisor review.

`subguard.classifier.classify_service(page_text=...)` applies the keyword
rules to captured text (`--auto-tiers`); `classify_public_page(url)` does the
same from a live landing page. Unknown or mixed categories are marked for
manual review and both tiers are judged; every classification is saved in
`run.json` and scored against the annotators' settled tier calls.
`subguard.retriever.Retriever` returns the manually mapped clauses for a
requirement.

## Judge preparation and offline test

The judge helpers combine a saved capture's ordered screens with one manually
selected clause to build a prompt. They also parse Claude's requested JSON
response and save a finding record. No Anthropic API key or API call is needed
for these steps:

```python
from subguard.judge import (
    Clause,
    build_judge_question,
    load_captured_flow,
    parse_judge_answer,
    save_finding,
)

flow = load_captured_flow("captures/example-cancellation/manifest.json")
clause = Clause(
    requirement_code="YOUR-CHECKLIST-CODE",
    source_name="Consumer Protection Act 1999",
    section_reference="YOUR-SECTION",
    clause_text="Paste the verified clause text here.",
    question_text="Paste the checklist question here.",
)
print(build_judge_question(flow, clause))  # supply this prompt to Claude manually

# While the API is unavailable, exercise the parser with a JSON sample answer.
sample_answer = """{
  "verdict": "NOT_MET",
  "confidence_percent": 80,
  "rationale": "Example only; not a legal assessment.",
  "page_element": {
    "screen_order": 1,
    "description": "cancel button",
    "tag_name": "button",
    "selector_xpath": "//button[@id='cancel']",
    "text_content": "Cancel",
    "attributes": {"id": "cancel"}
  },
  "remediation_text": "Example remediation."
}"""
finding = parse_judge_answer(sample_answer, screen_count=len(flow.screens))
save_finding(
    finding,
    "finding.json",
    flow_url=flow.source_url,
    requirement_code=clause.requirement_code,
)
```

The saved JSON groups fields from the `finding` and `interface_element`
tables. It is an intermediate record, not a database insert: the project does
not yet assign database IDs or connect to PostgreSQL. Test clause text must be
clearly marked as synthetic; use only verified legal text for an actual check.

## Database

PostgreSQL (Neon free plan). Put the connection string in `.env` as
`DATABASE_URL`, install the extra once, then load the JSON outputs:

```powershell
py -m pip install -e ".[db]"
subguard-db init            # creates the tables, or upgrades an older database
subguard-db load-catalog
subguard-db load-run --run out/run-sonnet-on
subguard-db load-annotations --annotations out/annotations.csv
subguard-db save-evaluation --name sonnet-on --metrics out/evaluation.json
subguard-db summary
```

Every command can be repeated; rows already stored are reused. The schema does
not include credentials. Never commit `.env` or a real `DATABASE_URL`.

## Tests

```powershell
py -m pytest
```

## Legal and scope note

The system is designed for a compliance indication against Malaysian consumer
law only. Capture only public-facing pages and use test or disposable data.

## Offline evaluation (BLD-12)

Scoring rules agreed 15 Nov 2026: positive = `NOT_MET` or `PARTIAL`; pairs
whose gold label is `N/A` or `NC` are excluded and counted; annotator
disagreements with no adjudicated label are unresolved, excluded and counted
(flagged for the supervisor above 5% of scored pairs); kappa uses the
pre-discussion labels over `MET` / `PARTIAL` / `NOT_MET`.

Added 10 Dec 2026 (annotation guideline v0.8 §8 step 6): the all-labels kappa
(NC and N/A included; pairs both annotators marked NC left out), the binary
kappa on the P/R/F1 split, a strict P/R/F1 that counts a missing finding as a
miss, and classifier accuracy against the settled tier calls (`--tier-calls`).
Turn the two labelling sheets into `annotations.csv` with `subguard-annotations`.

Inputs:

- one folder of finding JSON files per pipeline run (as written by
  `subguard.judge.save_finding`); repeat `--run` to compare screenshots on/off;
- `annotations.csv` with `flow_url, requirement_code, annotator, label`
  (exactly two annotators, labels made before discussion);
- optional `adjudications.csv` with `flow_url, requirement_code, label`.

```powershell
subguard-evaluate `
  --run screenshots-on=out/run-on `
  --run screenshots-off=out/run-off `
  --annotations data/annotations.csv `
  --adjudications data/adjudications.csv `
  --json-out out/evaluation.json `
  --markdown-out out/evaluation.md `
  --judgments-out out/judgments.csv
```

The JSON matches `evaluation_run.metrics`; the Markdown holds the Chapter 4
tables.

- **Second AI judge:** add its findings folder as another `--run` (for
  example `--run gemini=out/run-gemini`). Each run is scored against the
  annotators, and the "Judge vs judge" table gives Cohen's kappa between every
  two runs on the pairs both judged.
- **All judgments kept:** `judgments.csv` has one row per (flow, requirement):
  both annotators' labels, the gold label and its status (scored, excluded,
  unresolved), and for each AI run its verdict, outcome (good catch, false
  alarm, miss, correct), exact match and rationale, agreed or not. The empty
  `reason` column is for the annotators' error analysis; filter on outcome to
  see only the disagreements.

## Judge saved captures with Claude (BLD-07)

Put your own key in `.env` (copy `.env.example`; never commit it):

```text
ANTHROPIC_API_KEY=sk-ant-...
```

```powershell
# list the calls first (free)
py -m subguard.judge.cli --capture captures/comparison-set/06-sooka-signup --out out/run-dev --dry-run
# development run: Haiku, screenshots on, a few requirements
py -m subguard.judge.cli --capture captures/comparison-set/06-sooka-signup --out out/run-dev --only T2-01,T2-02
# evaluation run: Sonnet only (DEC-04)
py -m subguard.judge.cli --capture captures/comparison-set/<flow> --out out/run-on --model claude-sonnet-5-5
```

Findings are saved as `<flow>__<requirement>.json`, the format the
offline evaluator reads. `run.json` records the model, screenshots on/off,
tokens and seconds overall and per flow (NFR1, NFR2); it is rewritten after
every call. Busy, rate-limit and network errors are retried; a call that still
fails is logged and the run continues, and `--resume` skips pairs already saved.
For evaluation runs use `--bundles`, `--auto-tiers` and `--model claude-sonnet-5-5`
(see the runbook).

## Generate a report (BLD-09)

Create one standalone HTML report per flow from its saved findings:

```powershell
subguard-report --findings out/run-dev --out-dir out/reports
```

## Run the complete pipeline (BLD-10)

The one-command pipeline captures the public flow, judges its applicable
requirements with Haiku by default, and writes the HTML report:

```powershell
subguard-pipeline `
  --url https://example.com/signup `
  --flow-type sign-up `
  --next-selector "button[type='submit']" `
  --capture-dir captures/example-signup `
  --findings-dir out/example-findings `
  --reports-dir out/example-reports
```

Use only public pages and test data. API calls incur charges; test with Haiku
and a limited set of requirements using `--only T2-01,T2-02`.
For annotation decisions, see [`docs/annotation-guideline.md`](docs/annotation-guideline.md).

## Local web page (BLD-13)

The same pipeline behind a small page, standard library only:

```powershell
py -m subguard.web
```

Open http://127.0.0.1:8765, paste a public URL, pick sign-up or cancellation
and press Check. Progress shows on the page and the report opens below it when
the run ends. One check runs at a time; each keeps its files in
`out/web/<job id>`. The server listens on this computer only. The page shows
verdicts, so annotators do not run it on the twelve evaluation businesses
before their labels are frozen.


## Capture the comparison set

```powershell
py scripts/capture_comparison_set.py              # all targets
py scripts/capture_comparison_set.py --only viu   # the practice flow only
```

Each outcome goes to `captures/comparison-set/capture-log.csv`: `OK`, `SUSPECT`
(a screen looks like a bot check or an error page: open it), `PARTIAL` (stopped
part-way; screens already taken are kept) or `FAILED`. `manifest.json` records
when the flow was captured, each screen's HTTP status and any warning.
