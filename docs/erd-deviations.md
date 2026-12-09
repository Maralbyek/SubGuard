# Agreed ERD deviations

The implementation differs from the approved FYP1 ERD in these agreed ways:

- `ANNOTATION.label` accepts `MET`, `NOT_MET`, `PARTIAL`, `N/A`, and `NC`.
  `N/A` means the requirement does not apply to the service; `NC` means it
  applies, but the captured flow does not show that step. `FINDING.verdict`
  remains limited to `MET`, `NOT_MET`, and `PARTIAL`.
- `ANNOTATION` labels a `(flow, requirement)` pair, independently of any
  `FINDING`. Each annotator may provide one label for that pair.
- Each `FINDING` belongs to a `PIPELINE_RUN`, recording the model and whether
  screenshots were enabled. A run can have at most one finding per flow and
  requirement.
- (10 Dec 2026) A `FLOW` may be `sign-up+cancellation`: for evaluation, one
  flow is every captured page of one business, judged together, because that
  is what the two annotators label (annotation guideline v0.8 §2-§3). Its
  `start_url` is `bundle:<flow_id>`. A live check of one URL still stores a
  plain `sign-up` or `cancellation` flow.
- (10 Dec 2026) `FINDING.rationale` keeps the judge's reason with the verdict,
  so every stored finding can be traced and explained (NFR5).
