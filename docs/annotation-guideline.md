# Annotation guideline: where it lives

The annotation guideline is kept in one place only: the team FYP folder on
Google Drive (`2026-12-10-subguard-annotation-guideline-v0.8.md`; frozen as
v1.0 after the Viu calibration). This file used to hold an earlier short
version; it now only points there, so there is never a second copy to drift.

What the code relies on from it:

- Labels: `MET`, `NOT_MET`, `PARTIAL`, `N/A`, and `NC` (not captured, label left blank).
- One flow per business: every captured page of that business
  (`data/evaluation-bundles.json`, `flow_id` column).
- Sheet columns (§9): `flow_id | business | tier_call | row_id | label |
  not_captured | screen_no | element_or_quote | notes | annotator | date`;
  `subguard-annotations` converts and checks the two sheets.
- Scoring (§8 step 6, §10): positive = `NOT_MET` or `PARTIAL`; both-NC pairs
  excluded; all-labels and binary kappa from labels made before discussion.
- T2-01: base price with a tax-excluded note and no total = `PARTIAL`.
  T1-03: a charge within any one s.17(2) limit is allowed.
- Viu is the practice flow: calibration only, never scored.
