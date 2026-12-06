"""Offline evaluator (BLD-12, FR8).

Scores stored judge findings against independent human annotations without
re-running the pipeline. Scoring rules agreed by the team on 15 Nov 2026:

- Positive class = NOT_MET or PARTIAL; negative = MET.
- Pairs whose gold label is N/A or NC are excluded from scoring and counted.
- Pairs where the two annotators disagree and no adjudicated label exists are
  "unresolved": excluded and counted. If they exceed 5% of scored pairs, the
  report flags it for the supervisor.
- Cohen's kappa uses the annotators' pre-discussion labels, over the pairs
  both labelled MET / PARTIAL / NOT_MET.
- A 3x3 confusion matrix (gold x predicted) is reported alongside P/R/F1.
"""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

VERDICTS = ("MET", "PARTIAL", "NOT_MET")
EXCLUDED_LABELS = ("N/A", "NC")
ALL_LABELS = VERDICTS + EXCLUDED_LABELS
POSITIVE = {"NOT_MET", "PARTIAL"}
UNRESOLVED_FLAG_SHARE = 0.05

Pair = tuple[str, str]  # (flow_url, requirement_code)


class EvaluationInputError(ValueError):
    """Raised when findings or annotations break the input contract."""


@dataclass(frozen=True)
class RunFindings:
    """Stored findings from one pipeline run, keyed by (flow_url, requirement_code)."""

    name: str
    verdicts: dict[Pair, str]
    rationales: dict[Pair, str] = field(default_factory=dict)


# --------------------------------------------------------------------- loading


def _norm_label(raw: str, *, allowed: Iterable[str], where: str) -> str:
    label = raw.strip().upper().replace(" ", "_")
    if label == "NA":
        label = "N/A"
    if label not in allowed:
        raise EvaluationInputError(f"{where}: unknown label {raw!r}.")
    return label


def load_findings(name: str, findings_dir: str | Path) -> RunFindings:
    """Load every finding JSON written by ``subguard.judge.save_finding``."""
    directory = Path(findings_dir)
    if not directory.is_dir():
        raise EvaluationInputError(f"Findings folder not found: {directory}")
    verdicts: dict[Pair, str] = {}
    rationales: dict[Pair, str] = {}
    for path in sorted(directory.rglob("*.json")):
        if path.name == "run.json":  # run record written by subguard-judge
            continue
        record = json.loads(path.read_text(encoding="utf-8"))
        try:
            pair = (record["flow_url"].strip(), record["requirement_code"].strip())
            raw = record["finding"]["verdict"]
        except (KeyError, TypeError, AttributeError) as error:
            raise EvaluationInputError(f"{path}: not a saved finding record.") from error
        if pair in verdicts:
            raise EvaluationInputError(f"{path}: duplicate finding for {pair}.")
        verdicts[pair] = _norm_label(raw, allowed=VERDICTS, where=str(path))
        rationales[pair] = str(record.get("rationale") or "")
    if not verdicts:
        raise EvaluationInputError(f"No finding JSON files in {directory}.")
    return RunFindings(name=name, verdicts=verdicts, rationales=rationales)


def _read_csv(path: str | Path, required: set[str]) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise EvaluationInputError(f"{path}: missing columns {sorted(missing)}.")
        return list(reader)


def load_annotations(path: str | Path) -> dict[Pair, dict[str, str]]:
    """Load pre-discussion labels: columns flow_url, requirement_code, annotator, label."""
    rows = _read_csv(path, {"flow_url", "requirement_code", "annotator", "label"})
    labels: dict[Pair, dict[str, str]] = defaultdict(dict)
    for number, row in enumerate(rows, start=2):
        pair = (row["flow_url"].strip(), row["requirement_code"].strip())
        annotator = row["annotator"].strip()
        if annotator in labels[pair]:
            raise EvaluationInputError(f"{path} line {number}: {annotator} labelled {pair} twice.")
        labels[pair][annotator] = _norm_label(
            row["label"], allowed=ALL_LABELS, where=f"{path} line {number}"
        )
    annotators = {name for pair_labels in labels.values() for name in pair_labels}
    if len(annotators) != 2:
        raise EvaluationInputError(
            f"Expected exactly two annotators, found {sorted(annotators)}."
        )
    for pair, pair_labels in labels.items():
        if len(pair_labels) != 2:
            raise EvaluationInputError(f"{pair} is labelled by only one annotator.")
    return dict(labels)


def load_adjudications(path: str | Path | None) -> dict[Pair, str]:
    """Load agreed labels after discussion: columns flow_url, requirement_code, label."""
    if path is None:
        return {}
    rows = _read_csv(path, {"flow_url", "requirement_code", "label"})
    return {
        (row["flow_url"].strip(), row["requirement_code"].strip()): _norm_label(
            row["label"], allowed=ALL_LABELS, where=f"{path} line {number}"
        )
        for number, row in enumerate(rows, start=2)
    }


# --------------------------------------------------------------------- scoring


def gold_labels(
    annotations: dict[Pair, dict[str, str]], adjudications: dict[Pair, str]
) -> tuple[dict[Pair, str], list[Pair]]:
    """Gold = adjudicated label, else the label both annotators agree on."""
    gold: dict[Pair, str] = {}
    unresolved: list[Pair] = []
    for pair, pair_labels in annotations.items():
        if pair in adjudications:
            gold[pair] = adjudications[pair]
            continue
        first, second = pair_labels.values()
        if first == second:
            gold[pair] = first
        else:
            unresolved.append(pair)
    return gold, sorted(unresolved)


def cohens_kappa(annotations: dict[Pair, dict[str, str]]) -> dict[str, object]:
    """Cohen's kappa over MET / PARTIAL / NOT_MET, pre-discussion labels."""
    pairs = [
        tuple(pair_labels[name] for name in sorted(pair_labels))
        for pair_labels in annotations.values()
        if all(label in VERDICTS for label in pair_labels.values())
    ]
    return _kappa(pairs)


def _kappa(pairs: list[tuple[str, str]]) -> dict[str, object]:
    total = len(pairs)
    if total == 0:
        return {"kappa": None, "pairs": 0, "observed_agreement": None}
    observed = sum(a == b for a, b in pairs) / total
    first = Counter(a for a, _ in pairs)
    second = Counter(b for _, b in pairs)
    expected = sum(first[label] * second[label] for label in VERDICTS) / total**2
    kappa = None if expected == 1 else (observed - expected) / (1 - expected)
    return {
        "kappa": _round(kappa),
        "pairs": total,
        "observed_agreement": _round(observed),
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def _prf(tp: int, fp: int, fn: int) -> dict[str, object]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    if precision is None or recall is None or precision + recall == 0:
        f1 = None if precision is None or recall is None else 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": _round(precision),
        "recall": _round(recall),
        "f1": _round(f1),
    }


def tier_of(requirement_code: str) -> str:
    prefix = requirement_code.split("-", 1)[0].upper()
    return {"T1": "tier-1", "T2": "tier-2"}.get(prefix, "unknown")


def score_run(
    run: RunFindings, gold: dict[Pair, str], annotated: set[Pair] | None = None
) -> dict[str, object]:
    """P/R/F1 overall, per tier and per requirement, plus a 3x3 confusion matrix."""
    excluded = Counter()
    missing: list[Pair] = []
    scored: list[tuple[Pair, str, str]] = []
    for pair, gold_label in sorted(gold.items()):
        if gold_label in EXCLUDED_LABELS:
            excluded[gold_label] += 1
            continue
        predicted = run.verdicts.get(pair)
        if predicted is None:
            missing.append(pair)
            continue
        scored.append((pair, gold_label, predicted))

    groups: dict[str, dict[str, list[int]]] = {
        "overall": defaultdict(lambda: [0, 0, 0]),
    }
    counts: dict[str, dict[str, list[int]]] = {"tier": {}, "requirement": {}}
    confusion = {g: {p: 0 for p in VERDICTS} for g in VERDICTS}

    def bump(bucket: dict[str, list[int]], key: str, index: int) -> None:
        bucket.setdefault(key, [0, 0, 0])[index] += 1

    for (_, code), gold_label, predicted in scored:
        confusion[gold_label][predicted] += 1
        gold_pos, pred_pos = gold_label in POSITIVE, predicted in POSITIVE
        index = None
        if gold_pos and pred_pos:
            index = 0
        elif pred_pos:
            index = 1
        elif gold_pos:
            index = 2
        for bucket, key in (
            (groups["overall"], "all"),
            (counts["tier"], tier_of(code)),
            (counts["requirement"], code),
        ):
            bucket.setdefault(key, [0, 0, 0])
            if index is not None:
                bump(bucket, key, index)

    overall = groups["overall"].get("all", [0, 0, 0])
    exact = sum(confusion[label][label] for label in VERDICTS)
    return {
        "run": run.name,
        "scored_pairs": len(scored),
        "exact_verdict_accuracy": _round(exact / len(scored)) if scored else None,
        "overall": _prf(*overall),
        "by_tier": {key: _prf(*value) for key, value in sorted(counts["tier"].items())},
        "by_requirement": {
            key: _prf(*value) for key, value in sorted(counts["requirement"].items())
        },
        "confusion_matrix": {"rows_gold_cols_predicted": confusion},
        "excluded": {
            "N/A": excluded["N/A"],
            "NC": excluded["NC"],
            "no_finding_for_pair": len(missing),
        },
        "pairs_without_finding": [list(pair) for pair in missing],
        "findings_without_annotation": sorted(
            [list(pair) for pair in set(run.verdicts) - (annotated if annotated is not None else set(gold))]
        ),
    }


def judgments(
    runs: list[RunFindings],
    annotations: dict[Pair, dict[str, str]],
    gold: dict[Pair, str],
) -> list[dict[str, str]]:
    """Every (flow, requirement) pair with every human and AI judgment, agreed or not.

    Humans are the ground truth; each AI run is compared against them. The
    'reason' column is left empty for the annotators to fill in after the run.
    """
    annotators = sorted({name for labels in annotations.values() for name in labels})
    pairs = sorted(set(annotations) | {p for run in runs for p in run.verdicts})
    rows: list[dict[str, str]] = []
    for pair in pairs:
        labels = annotations.get(pair, {})
        gold_label = gold.get(pair, "")
        if pair not in annotations:
            status = "not annotated"
        elif not gold_label:
            status = "unresolved"
        elif gold_label in EXCLUDED_LABELS:
            status = f"excluded ({gold_label})"
        else:
            status = "scored"
        row = {"flow_url": pair[0], "requirement_code": pair[1]}
        for name in annotators:
            row[f"label_{name}"] = labels.get(name, "")
        row["gold"] = gold_label
        row["status"] = status
        for run in runs:
            verdict = run.verdicts.get(pair, "")
            if status != "scored" or not verdict:
                outcome = ""
            else:
                gold_pos, pred_pos = gold_label in POSITIVE, verdict in POSITIVE
                outcome = (
                    "good catch" if gold_pos and pred_pos
                    else "false alarm" if pred_pos
                    else "miss" if gold_pos
                    else "correct (fine)"
                )
            row[f"{run.name}_verdict"] = verdict
            row[f"{run.name}_outcome"] = outcome
            row[f"{run.name}_exact_match"] = (
                "" if not outcome else "yes" if verdict == gold_label else "no"
            )
            row[f"{run.name}_rationale"] = run.rationales.get(pair, "")
        row["reason"] = ""
        rows.append(row)
    return rows


def judge_agreement(runs: list[RunFindings]) -> list[dict[str, object]]:
    """Cohen's kappa between every two runs (e.g. Claude vs a second model)."""
    result = []
    for i, first in enumerate(runs):
        for second in runs[i + 1 :]:
            shared = sorted(set(first.verdicts) & set(second.verdicts))
            stats = _kappa([(first.verdicts[p], second.verdicts[p]) for p in shared])
            result.append({"runs": [first.name, second.name], **stats})
    return result


def evaluate(
    runs: list[RunFindings],
    annotations: dict[Pair, dict[str, str]],
    adjudications: dict[Pair, str] | None = None,
) -> dict[str, object]:
    """Full evaluation: agreement once, then scores per pipeline run."""
    adjudications = adjudications or {}
    unknown = set(adjudications) - set(annotations)
    if unknown:
        raise EvaluationInputError(
            f"Adjudicated pairs with no annotations: {sorted(unknown)}."
        )
    gold, unresolved = gold_labels(annotations, adjudications)
    scorable = sum(label in VERDICTS for label in gold.values())
    share = len(unresolved) / scorable if scorable else 0.0
    return {
        "scoring_rules": {
            "positive": sorted(POSITIVE),
            "excluded_gold_labels": list(EXCLUDED_LABELS),
            "kappa_labels": list(VERDICTS),
            "kappa_basis": "pre-discussion labels",
        },
        "annotated_pairs": len(annotations),
        "agreement": cohens_kappa(annotations),
        "unresolved": {
            "count": len(unresolved),
            "share_of_scored_pairs": _round(share),
            "needs_supervisor_ruling": share > UNRESOLVED_FLAG_SHARE,
            "pairs": [list(pair) for pair in unresolved],
        },
        "runs": [score_run(run, gold, set(annotations)) for run in runs],
        "judge_agreement": judge_agreement(runs),
        "judgments": judgments(runs, annotations, gold),
    }


# --------------------------------------------------------------------- report


def _fmt(value: object) -> str:
    return "–" if value is None else f"{value:.3f}" if isinstance(value, float) else str(value)


def to_markdown(result: dict[str, object]) -> str:
    """Render the result as tables ready to paste into Chapter 4."""
    agreement = result["agreement"]
    unresolved = result["unresolved"]
    lines = [
        "# SubGuard offline evaluation",
        "",
        f"Annotated pairs: {result['annotated_pairs']}. "
        f"Cohen's kappa (pre-discussion, MET/PARTIAL/NOT_MET): "
        f"{_fmt(agreement['kappa'])} over {agreement['pairs']} pairs "
        f"(observed agreement {_fmt(agreement['observed_agreement'])}).",
        f"Unresolved pairs: {unresolved['count']} "
        f"({_fmt(unresolved['share_of_scored_pairs'])} of scored pairs)"
        + (" — over 5%, supervisor to rule." if unresolved["needs_supervisor_ruling"] else "."),
        "",
    ]
    if result.get("judge_agreement"):
        lines += ["## Judge vs judge", "", "| Runs | Shared pairs | Agreement | Kappa |", "|---|---|---|---|"]
        for row in result["judge_agreement"]:
            lines.append(
                f"| {' vs '.join(row['runs'])} | {row['pairs']} | "
                f"{_fmt(row['observed_agreement'])} | {_fmt(row['kappa'])} |"
            )
        lines.append("")
    for run in result["runs"]:
        excluded = run["excluded"]
        lines += [
            f"## Run: {run['run']}",
            "",
            f"Scored pairs: {run['scored_pairs']}; excluded N/A {excluded['N/A']}, "
            f"NC {excluded['NC']}, no finding {excluded['no_finding_for_pair']}. "
            f"Exact verdict accuracy: {_fmt(run['exact_verdict_accuracy'])}.",
            "",
            "| Group | TP | FP | FN | Precision | Recall | F1 |",
            "|---|---|---|---|---|---|---|",
        ]
        rows = [("Overall", run["overall"])]
        rows += [(name, value) for name, value in run["by_tier"].items()]
        rows += [(name, value) for name, value in run["by_requirement"].items()]
        for name, m in rows:
            lines.append(
                f"| {name} | {m['tp']} | {m['fp']} | {m['fn']} | "
                f"{_fmt(m['precision'])} | {_fmt(m['recall'])} | {_fmt(m['f1'])} |"
            )
        matrix = run["confusion_matrix"]["rows_gold_cols_predicted"]
        lines += [
            "",
            "Confusion matrix (rows = gold, columns = SubGuard):",
            "",
            "| Gold \\ SubGuard | " + " | ".join(VERDICTS) + " |",
            "|---|---|---|---|",
        ]
        for gold_label in VERDICTS:
            lines.append(
                f"| {gold_label} | "
                + " | ".join(str(matrix[gold_label][p]) for p in VERDICTS)
                + " |"
            )
        lines.append("")
    return "\n".join(lines)
