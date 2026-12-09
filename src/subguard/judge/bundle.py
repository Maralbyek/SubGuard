"""Evaluation bundles: all captured pages of one business, judged as one flow.

The annotators label one business against each checklist row, using every
captured page of that business (sign-up screens, linked terms, cancellation
help pages). Judging each page alone would let the judge report information as
missing when it sits on another page of the same business, and would leave no
defined way to compare several page verdicts with one human label. A bundle
gives the judge exactly what the annotators see, so the two are comparable
(annotation guideline §2-§3; FYP2 report Ch4, evaluation unit).

Sign-up pages come first, then cancellation pages, each kept in capture order.
Screens are renumbered 1..N across the bundle; each screen keeps its real URL.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from subguard.flow_capture.capturer import page_warning
from subguard.flow_capture.models import CapturedFlow, CapturedScreen
from subguard.judge.judge import load_captured_flow

BUNDLE_PREFIX = "bundle:"
FLOW_ORDER = ("sign-up", "cancellation")


class BundleError(ValueError):
    """Raised when a bundle definition or its capture folders are unusable."""


@dataclass(frozen=True)
class Bundle:
    """One business's captured pages, merged into a single ordered flow."""

    flow_id: str
    business: str
    flow: CapturedFlow
    flow_types: tuple[str, ...]
    sources: tuple[str, ...]
    missing: tuple[str, ...]


def combine_flows(flow_id: str, flows: list[tuple[str, CapturedFlow]]) -> CapturedFlow:
    """Merge captured flows (folder name, flow) into one renumbered flow."""
    if not flows:
        raise BundleError(f"{flow_id}: no captured flows to combine.")
    ordered = sorted(
        enumerate(flows),
        key=lambda item: (FLOW_ORDER.index(item[1][1].flow_type), item[0]),
    )
    screens: list[CapturedScreen] = []
    for _, (_, flow) in ordered:
        for screen in sorted(flow.screens, key=lambda s: s.order):
            screens.append(
                CapturedScreen(
                    order=len(screens) + 1,
                    url=screen.url,
                    dom_path=screen.dom_path,
                    visible_text_path=screen.visible_text_path,
                    screenshot_path=screen.screenshot_path,
                )
            )
    if not screens:
        raise BundleError(f"{flow_id}: the captured flows contain no screens.")
    types = sorted({flow.flow_type for _, flow in flows}, key=FLOW_ORDER.index)
    return CapturedFlow(
        source_url=BUNDLE_PREFIX + flow_id,
        flow_type="+".join(types),
        output_dir=f"{BUNDLE_PREFIX}{flow_id}",
        screens=tuple(screens),
    )


def _blocked(screen: CapturedScreen) -> bool:
    """A bot-check, error or empty page is not the business's page: leave it out.

    Re-checked from the saved text, so captures made before the capture-time
    check (6 Dec) are filtered too. Their rows are NC for the annotators.
    """
    try:
        text = Path(screen.visible_text_path).read_text(encoding="utf-8")
    except OSError:
        return True
    return page_warning(None, "", text) is not None


def load_bundles(
    definition_path: str | Path,
    captures_root: str | Path,
    *,
    skip_empty: bool = False,
    include_practice: bool = True,
) -> list[Bundle]:
    """Read data/evaluation-bundles.json and load each business's capture folders.

    A folder that is missing or has no manifest (a failed capture) is skipped
    and listed in ``missing``. A bundle with no usable folder at all is an
    error, or with ``skip_empty`` is left out with a printed note (e.g. Perk,
    whose pages all refused the capture browser on 6 Dec).
    """
    definition = json.loads(Path(definition_path).read_text(encoding="utf-8"))
    root = Path(captures_root)
    bundles: list[Bundle] = []
    seen: set[str] = set()
    for entry in definition.get("bundles", []):
        flow_id = entry["flow_id"]
        if entry.get("practice") and not include_practice:
            continue
        if flow_id in seen:
            raise BundleError(f"Duplicate flow_id in bundle definition: {flow_id}")
        seen.add(flow_id)
        loaded: list[tuple[str, CapturedFlow]] = []
        missing: list[str] = []
        for folder in entry["captures"]:
            manifest = root / folder / "manifest.json"
            if not manifest.exists():
                missing.append(folder)
                continue
            flow = load_captured_flow(manifest)
            usable = tuple(s for s in flow.screens if not _blocked(s))
            if not usable:
                missing.append(folder)
                continue
            if len(usable) < len(flow.screens):
                missing.extend(
                    f"{folder} screen {s.order}" for s in flow.screens if s not in usable
                )
            loaded.append((folder, replace(flow, screens=usable)))
        if not loaded:
            message = f"{flow_id}: none of its capture folders exist under {root}."
            if skip_empty:
                print(f"note: {message} Left out of this run (all its rows are NC).")
                continue
            raise BundleError(message)
        bundles.append(
            Bundle(
                flow_id=flow_id,
                business=entry.get("business", flow_id),
                flow=combine_flows(flow_id, loaded),
                flow_types=tuple(
                    sorted({f.flow_type for _, f in loaded}, key=FLOW_ORDER.index)
                ),
                sources=tuple(name for name, _ in loaded),
                missing=tuple(missing),
            )
        )
    return bundles


def flow_id_of(flow_url: str) -> str:
    """'bundle:sooka' -> 'sooka'; other URLs are returned unchanged."""
    return flow_url[len(BUNDLE_PREFIX):] if flow_url.startswith(BUNDLE_PREFIX) else flow_url
