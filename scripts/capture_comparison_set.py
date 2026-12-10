"""Capture the SMI anchor flow (DAT-04) and the Comparison Set v1.1 flows (DAT-05) with FlowCapturer.

Public pages only: no logins, no form filling, no payments (NFR4).
Run from the repository root after `git pull`:

    py scripts/capture_comparison_set.py              # all targets
    py scripts/capture_comparison_set.py --only sooka # one service
    py scripts/capture_comparison_set.py --only smi   # SMI anchor only
    py scripts/capture_comparison_set.py --dry-run    # list targets only

Each target is written to captures/comparison-set/<id>/ (screen-001/, ...,
manifest.json). If a target folder already exists from an earlier run, it is
moved to captures/comparison-set/_previous/<id>-<timestamp>/ first, so old
screens never mix with new ones and nothing is deleted.
A failed target does not stop the others; every outcome is
appended to captures/comparison-set/capture-log.csv:
  OK       every screen captured and none looks like an error page
  SUSPECT  captured, but a screen looks like a bot check or error page: open it
  PARTIAL  stopped part-way; the screens already taken are kept (manifest complete: false)
  FAILED   nothing captured
Open each screenshot afterwards anyway and check it shows the expected page.
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from subguard.flow_capture.capturer import FlowCapturer, PartialCaptureError

OUT_ROOT = Path("captures/comparison-set")

# (id, service, flow type, start URL, next selectors in order, ready selector, note)
# Source: SubGuard_ComparisonSet_Specification_v1.1, Table 11a (links checked 25 Nov 2026).
TARGETS: list[tuple[str, str, str, str, list[str], str | None, str]] = [
    # 0 SMI anchor flow (DAT-04). Scope: approval letter SMI-APP-001-2026, section 5.1.
    # Public pages only; nothing typed, no account, no payment. No public cancellation
    # or refund page was found on 2 Dec; record that absence as evidence, do not log in.
    ("00-smi-signup-en", "SMI (anchor)", "sign-up",
     "https://smi-platform.org/en/register", [], None, "English enrolment page. Letter s5.1(a)."),
    ("00-smi-signup-ar", "SMI (anchor)", "sign-up",
     "https://smi-platform.org/register", [], None, "Arabic enrolment page. Letter s5.1(b)."),
    ("00-smi-pay", "SMI (anchor)", "sign-up",
     "https://pay.smi-platform.org/pay/course", [], None,
     "Course payment page, captured as shown; nothing entered. Letter s5.1(c)."),
    # 1 Fitness First (Tier 1)
    ("01-fitnessfirst-signup", "Fitness First", "sign-up",
     "https://fitnessfirst.exerp.site/join/center?country=MY",
     ["button:has-text('Select')", "button:has-text('Next')"],
     None,  # FlowCapturer waits for the ready selector on every screen, incl. the club step
     "Club step -> select first club -> plan step. Stops before Your Details (personal data). "
     "Check screen-003 shows Your Plan."),
    ("01-fitnessfirst-cancel-faq", "Fitness First", "cancellation",
     "https://www.fitnessfirst.com/my/en/faqs", [], None, "Cancellation and self-service entries."),
    ("01-fitnessfirst-cancel-membership", "Fitness First", "cancellation",
     "https://www.fitnessfirst.com/my/en/membership", [], None, "Notice period and minimum term."),
    ("01-fitnessfirst-cancel-clubrules", "Fitness First", "cancellation",
     "https://www.fitnessfirst.com/my/en/club-rules", [], None, "Full terms are a download; page only."),
    # 2 Coway (Tier 1)
    ("02-coway-signup", "Coway Malaysia", "sign-up",
     "https://emall.coway.com.my/product/villaem3-white", [], "text=Add To Cart",
     "Rental package selector and Add To Cart. Do not add to cart."),
    ("02-coway-cancel-terms", "Coway Malaysia", "cancellation",
     "https://emall.coway.com.my/content/checkout-terms-and-conditions/checkout-terms-and-conditions",
     [], None, "Section B cl. 9A and 10A."),
    # 3 Pandai (Tier 1)
    ("03-pandai-signup", "Pandai Premium", "sign-up",
     "https://my.pandai.org/parents/pricing/", [], None, "Yearly auto-debit prices."),
    ("03-pandai-cancel", "Pandai Premium", "cancellation",
     "https://support.pandai.org/article/can-i-cancel-my-subscription-to-pandai-premium",
     [], None, ""),
    # 4 Astro
    ("04-astro-signup", "Astro", "sign-up",
     "https://www.astro.com.my/shop/entertainment-12-pack/sign-up", [], "text=Your selection",
     "Account form is captured empty; nothing is typed."),
    ("04-astro-cancel-terms", "Astro", "cancellation",
     "https://www.astro.com.my/general-terms-and-conditions-for-astro-subscribers", [], None, ""),
    # 5 Unifi
    ("05-unifi-signup", "Unifi", "sign-up",
     "https://unifi.com.my/fibre-broadband", [], None, ""),
    ("05-unifi-cancel-faq", "Unifi", "cancellation",
     "https://unifi.com.my/support/faq/products-services?question=terminate", [], None,
     "Refused automated browsers on 25 Nov (HTTP 403). If it fails again, log as an NFR4 (scope limits) case; "
     "the official FAQ PDF (Q77, Q84) cannot go through FlowCapturer."),
    # 6 sooka
    ("06-sooka-signup", "sooka", "sign-up",
     "https://sooka.my/plans", [], "text=Buy >> visible=true",
     "JavaScript page; plan cards are images (prices not in DOM text), so wait for the Buy buttons."),
    ("06-sooka-cancel", "sooka", "cancellation",
     "https://support.sooka.my/hc/en-us/articles/360004068815-How-do-I-change-OR-cancel-my-subscription",
     [], None, ""),
    # 7 illy
    ("07-illy-signup", "illy Malaysia", "sign-up",
     "https://illy.my/product/ground-coffee-subscription-250g-cans/", [], None, ""),
    ("07-illy-cancel-terms", "illy Malaysia", "cancellation",
     "https://illy.my/illy-coffee-subscription-plan-terms-and-conditions/", [], None, ""),
    # 8 Perk
    ("08-perk-signup", "Perk Coffee", "sign-up",
     "https://perkcoffee.co/my/get-started/", [], None,
     "Cloudflare blocked an automated browser on 25 Nov; check the screenshot."),
    ("08-perk-cancel", "Perk Coffee", "cancellation",
     "https://support.perkcoffee.co/hc/en-my/articles/360051107213-How-do-I-pause-or-cancel-my-subscription",
     [], None, ""),
    # 9-10 sign-up only (cancellation is behind login)
    ("09-netflix-signup", "Netflix Malaysia", "sign-up",
     "https://www.netflix.com/my/", [], None, "Sign-up only."),
    ("10-spotify-signup", "Spotify Malaysia", "sign-up",
     "https://www.spotify.com/my-en/premium/", [], None, "Sign-up only."),
    # 11 CHi Fitness (added 10 Dec, Comparison Set v1.2): the complete-coverage candidate
    # from the 10 Dec search. Gym (prescribed). Public pages only; the PerfectGym sign-up
    # behind "BUY NOW" is not walked (NFR4), so T2-13, T2-15 and T2-16 stay NC.
    ("11-chi-signup-membership", "CHi Fitness Malaysia", "sign-up",
     "https://chi-fitness.com/membership/", [], None, "Plans, RM150/Mo, 'Price excluding tax', company number."),
    ("11-chi-signup-freetrial", "CHi Fitness Malaysia", "sign-up",
     "https://chi-fitness.com/free-trial/", [], None, "Free trial terms (T2-04)."),
    ("11-chi-signup-enquiries", "CHi Fitness Malaysia", "sign-up",
     "https://chi-fitness.com/enquiries/", [], None, "Phone 1300-222-348 (T2-08)."),
    ("11-chi-signup-club", "CHi Fitness Malaysia", "sign-up",
     "https://chi-fitness.com/clubs/starling/", [], None, "Club address and phone (T2-09)."),
    ("11-chi-cancel-clubrules", "CHi Fitness Malaysia", "cancellation",
     "https://chi-fitness.com/club-rules/", [], None, "Departure fee, walk-in cancellation, notice period."),
    ("11-chi-cancel-terms", "CHi Fitness Malaysia", "cancellation",
     "https://chi-fitness.com/terms-and-conditions/", [], None, "Refund policy, comfort guarantee."),
    ("11-chi-cancel-faq", "CHi Fitness Malaysia", "cancellation",
     "https://chi-fitness.com/faq/", [], None, "Cancellation Q&A."),
    # Practice flow (annotator calibration only, not scored).
    # 10 Dec: the 6 Dec Viu capture was the homepage only (no plan page), so 11 of 16
    # rows were NC. Added the Premium plan page (its plans show only after login, so it
    # stays NC); the copyright-statement T&C URL served the same page as /all/terms, so it was dropped.
    ("P-viu-signup", "Viu (practice)", "sign-up",
     "https://www.viu.com/ott/my/en/", [], None, "Practice only. Homepage."),
    ("P-viu-premium", "Viu (practice)", "sign-up",
     "https://www.viu.com/ott/my/en/premium", [], "text=/RM\\s?\\d/",
     "Practice only. Plans load after the page: wait for an RM price (10 Dec: without it the "
     "screenshot was the loading spinner)."),
    ("P-viu-cancel-terms", "Viu (practice)", "cancellation",
     "https://www.viu.com/ott/my/en/all/terms", [], None, "Practice only. Check the page before relying on it."),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="Run only targets whose id contains this text.")
    parser.add_argument("--dry-run", action="store_true", help="List targets without capturing.")
    parser.add_argument("--headed", action="store_true", help="Show the browser window.")
    parser.add_argument("--pause", type=float, default=3.0, help="Seconds between targets.")
    args = parser.parse_args()

    targets = [t for t in TARGETS if not args.only or args.only.lower() in t[0].lower()]
    if not targets:
        print("No targets match --only.")
        return 1

    if args.dry_run:
        for target_id, _service, flow_type, url, *_rest in targets:
            print(f"{target_id:36} {flow_type:12} {url}")
        return 0

    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    log_path = OUT_ROOT / "capture-log.csv"
    new_log = not log_path.exists()
    failures = 0
    with log_path.open("a", newline="", encoding="utf-8") as log_file:
        log = csv.writer(log_file)
        if new_log:
            log.writerow(["timestamp", "id", "service", "flow_type", "url",
                          "status", "screens", "detail", "note"])
        for target_id, service, flow_type, url, nexts, ready, note in targets:
            out_dir = OUT_ROOT / target_id
            started = datetime.now().isoformat(timespec="seconds")
            if out_dir.exists():
                archive = OUT_ROOT / "_previous" / f"{target_id}-{started.replace(':', '')}"
                archive.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(out_dir), str(archive))
            try:
                flow = FlowCapturer(out_dir, headless=not args.headed).capture(
                    url, flow_type, nexts, ready_selector=ready
                )
                screens = len(flow.screens)
                if flow.warnings:
                    failures += 1
                    status, detail = "SUSPECT", "; ".join(flow.warnings)[:300]
                else:
                    status, detail = "OK", str(out_dir)
            except PartialCaptureError as error:
                failures += 1
                status, screens, detail = "PARTIAL", len(error.flow.screens), str(error)[:300]
            except Exception as error:  # keep going; record the failure
                failures += 1
                status, screens = "FAILED", 0
                first_line = (str(error).splitlines() or [""])[0]
                detail = f"{type(error).__name__}: {first_line[:300]}"
            log.writerow([started, target_id, service, flow_type, url, status, screens, detail, note])
            log_file.flush()
            print(f"[{status}] {target_id} ({screens} screen(s)) {detail if status != 'OK' else ''}")
            time.sleep(args.pause)

    print(f"\nDone: {len(targets) - failures} OK, {failures} need a look. Log: {log_path}")
    return 0 if failures == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
