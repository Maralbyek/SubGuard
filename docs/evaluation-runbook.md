# Evaluation runbook (BLD-11, EVL-02 to EVL-04)

Exact commands, in order. Run from the repository root on branch
`fix/fyp-close-out` (or `integration/wed-full-run` once it is merged).
Every evaluation run uses `--auto-tiers` and `--model claude-sonnet-5-5`.

## 0. Once per laptop

On Windows with Smart App Control, the `subguard-*.exe` launchers are blocked, so every command here uses `py -m`.

```powershell
git pull
py -m pip install -e ".[dev,db]"
py -m playwright install chromium
py -m pytest -q                      # all tests should pass
```

`.env` (never commit it): `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `DATABASE_URL`.

## 1. Captures

The 6 Dec captures are in the Drive captures folder (zip). Unzip them to
`captures/comparison-set/`. Then recapture the Viu practice pages (the 6 Dec
Viu capture was the homepage only):

```powershell
py scripts/capture_comparison_set.py --only viu
```

Open each new screenshot. `SUSPECT` or `PARTIAL` in `capture-log.csv` means
look before using it. Recapturing other services is optional; a page that
still cannot be captured stays NC for the annotators.

## 2. Count the calls before paying (free)

```powershell
py -m subguard.judge.cli --bundles data/evaluation-bundles.json --auto-tiers `
  --model claude-sonnet-5-5 --out out/run-sonnet-on --dry-run
```

It prints each business's classification and the number of calls. Perk is
left out automatically (none of its pages could be captured).

## 3. Cost test on SMI (measures cost per call)

```powershell
py -m subguard.judge.cli --bundles data/evaluation-bundles.json --flows smi --auto-tiers `
  --model claude-sonnet-5-5 --out out/run-sonnet-on
```

Read the cost on the Console Usage page. Cost per call = that cost / calls in
`out/run-sonnet-on/run.json` (`usage.calls`). Estimate the full run as cost per
call x the dry-run count, add 20% for retries, top up by that amount and raise
the spend limit by the same. Keep every AIU SDN BHD. invoice and receipt plus
the card statement (ADM-02). The SMI findings are kept; step 4 skips them.

## 4. Full run (BLD-11), screenshots on

```powershell
py -m subguard.judge.cli --bundles data/evaluation-bundles.json --auto-tiers `
  --model claude-sonnet-5-5 --out out/run-sonnet-on --resume
py -m subguard.reporting.cli --findings out/run-sonnet-on --out-dir out/reports-sonnet-on
```

If the run stops (network, balance), run the same command again: `--resume`
skips every finding already saved, so nothing is paid twice. `run.json` holds
tokens and seconds per business: that is the measured cost per flow (NFR2) and
time per flow (NFR1) for EVL-04.

## 5. Screenshots off (the with/without comparison, EVL-02)

```powershell
py -m subguard.judge.cli --bundles data/evaluation-bundles.json --auto-tiers `
  --model claude-sonnet-5-5 --screenshots off --out out/run-sonnet-off --resume
```

## 6. Second judge (cross-check, Ch3 s3.1)

```powershell
py -m subguard.judge.cli --bundles data/evaluation-bundles.json --auto-tiers `
  --provider gemini --model <model name from Google AI Studio> --pause 5 `
  --out out/run-gemini --resume
```

The free tier limits requests per minute; `--pause` spaces the calls and the
client retries rate-limit errors. Record the model name used in Ch4.

## 7. Labels (EVL-01), after guideline v1.0 is frozen

Build the annotators' pack first (evidence pages + blank sheet, no verdicts):

```powershell
py scripts/make_annotation_pack.py
```


Each annotator downloads their Google Sheet as CSV (§9 columns). Then:

```powershell
py -m subguard.evaluator.annotations --sheet khalid.csv --sheet mk.csv `
  --out-annotations out/annotations.csv --out-tier-calls out/tier-calls.csv
```

It refuses to write anything while a sheet has a problem, and lists tier-call
disagreements to settle together (guideline §8 step 3) before the tier-call
file is written.

## 8. Scores (EVL-02)

```powershell
py -m subguard.evaluator.cli --run sonnet-on=out/run-sonnet-on --run sonnet-off=out/run-sonnet-off `
  --run gemini=out/run-gemini --annotations out/annotations.csv `
  --adjudications out/adjudications.csv --tier-calls out/tier-calls.csv `
  --json-out out/evaluation.json --markdown-out out/evaluation.md --judgments-out out/judgments.csv
```

`evaluation.md` holds the Ch4 tables: agreement (all-labels, binary and
verdict kappa), P/R/F1 overall, strict, per tier and per requirement, the
confusion matrix, judge-vs-judge kappa and classifier accuracy.

## 9. Database

```powershell
subguard-db init
subguard-db load-catalog
subguard-db load-run --run out/run-sonnet-on
subguard-db load-run --run out/run-sonnet-off
subguard-db load-run --run out/run-gemini
subguard-db load-annotations --annotations out/annotations.csv
subguard-db save-evaluation --name final --metrics out/evaluation.json
subguard-db summary
```

## 9b. Controlled test (all 22 rows, known answers)

A fictional gym, FitLab Malaysia, with a complete flow in a compliant and a
violating version. The answer key is fixed by design, so no labelling is needed.

```powershell
py scripts/make_control_flows.py
py -m subguard.judge.cli --bundles data/control-bundles.json --captures-root captures/control --auto-tiers --model claude-sonnet-5-5 --out out/control-sonnet-on
py -m subguard.evaluator.cli --run control=out/control-sonnet-on --answer-key data/control-answer-key.csv --markdown-out out/control-evaluation.md
```

## 10. Check before anything counts

Send Khalid (for Claude to check) the `out/` folder: every `run.json`, the
reports, and the evaluator outputs. Nothing goes into Ch4 until `run.json`
shows `model: claude-sonnet-5-5` and `complete: true` (or the failed calls are
listed and rerun).

## Demo (presentation)

The one-command live check of a single page, for the demo:

```powershell
subguard-pipeline --url https://sooka.my/plans --flow-type sign-up `
  --ready-selector "text=Buy >> visible=true" --auto-tiers --model claude-sonnet-5-5 `
  --capture-dir captures/demo --findings-dir out/demo --reports-dir out/demo-reports
```
