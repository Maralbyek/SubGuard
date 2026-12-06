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
- **DAT-02 (initial mapping):** `data/requirement-clause-map.json` maps the
  Draft 1.2 checklist rows to extracted clauses. T1-05 is excluded. Tier 1
  applicability depends on the prescribed service categories under the 2014 Order;
  ETT scope for single-vendor sites remains subject to supervisor review.
- **Classifier/retriever (baseline):** a keyword-based public landing-page
  classifier and local TF-IDF clause retriever are implemented. They are
  prototypes, not validated legal or statistical classifiers.
- **BLD-12:** offline evaluator (`subguard-evaluate`). Scores stored finding
  JSON files against two annotators' labels without re-running the pipeline:
  P/R/F1 overall, per tier and per requirement; 3x3 confusion matrix; Cohen's
  kappa from pre-discussion labels. See "Offline evaluation" below.
- **BLD-09:** one self-contained HTML report per flow from its finding JSON
  files (`subguard-report`).
- **BLD-10:** `subguard-pipeline` runs capture, Claude judge, then report.
- **Not implemented yet:** database persistence.

## Repository layout

```text
docs/                         Project report and project documentation
db/schema.sql                PostgreSQL schema for BLD-03
src/subguard/
  flow_capture/               Playwright flow capture implementation
  classifier/                  Public landing-page category baseline
  retriever/                   Requirement mapping and local TF-IDF search
  judge/                      Prompt, finding helpers, and Claude API judge
  reporting/                  Per-flow HTML report generator
  evaluator/                  Offline evaluator (BLD-12)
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

`subguard.classifier.classify_public_page(url)` reads a public landing page's
title, description, and visible text. The keyword rules are only a first-pass
prototype; unknown or mixed categories are marked for manual review.
`subguard.retriever.Retriever` can return the manually mapped clauses for a
requirement or rank the local catalog with TF-IDF cosine similarity. This
small local lexical index is a baseline, not a trained legal embedding model.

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

BLD-03 targets PostgreSQL, hosted on the team's selected provider. Apply the
schema with a PostgreSQL client using the `DATABASE_URL` value in `.env`:

```powershell
psql "$env:DATABASE_URL" -f db/schema.sql
```

The schema does not include credentials. Never commit `.env` or a real
`DATABASE_URL`.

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

Findings are saved as `<flow-folder>__<requirement>.json`, the format the
offline evaluator reads. `run.json` records the model, screenshots on/off and
token usage (for the cost-per-flow test, EVL-04).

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
