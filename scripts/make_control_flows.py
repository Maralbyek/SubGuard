"""Build the controlled test flows: a fictional gym, FitLab Malaysia, in two versions.

    py scripts/make_control_flows.py

Writes captures/control/<version>-<page>/ (the same capture format as a real
run, made by the real FlowCapturer from local pages) and data/control-answer-key.csv.

Why: the 10 real businesses expose only their public pages, so no real flow
shows every checklist row (logins, in-account cancellation and the order
acknowledgement are out of scope, NFR4). This controlled flow shows all five
steps of a subscription, plans -> checkout -> confirmation -> in-account
cancellation -> terms, so every one of the 22 rows can be tested:

- compliant: every requirement met (expected label MET on all 22 rows);
- violating: each requirement broken in one planted, documented way.

The answer key is fixed by design before any run, so no annotation is needed
and the result shows whether SubGuard detects each kind of violation when the
whole flow is visible. FitLab is fictional; any resemblance is unintended.
"""

from __future__ import annotations

import csv
import http.server
import shutil
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "captures" / "control"
KEY = ROOT / "data" / "control-answer-key.csv"

STYLE = ("<style>body{font:16px/1.5 Arial,sans-serif;max-width:760px;margin:24px auto;padding:0 16px}"
         "header,footer{color:#444;font-size:14px}button{font-size:16px;padding:8px 16px}"
         ".big{font-size:28px;font-weight:bold}.tiny{font-size:9px;color:#999}</style>")


def page(title: str, body: str, footer: str, lang: str = "en") -> str:
    return (f"<!DOCTYPE html><html lang='{lang}'><head><meta charset='utf-8'><title>{title}</title>"
            f"{STYLE}</head><body><header><b>FitLab</b> · {title}</header><main>{body}</main>"
            f"<footer>{footer}</footer></body></html>")


# ---------------------------------------------------------------- compliant
C_FOOT = ("FitLab Malaysia Sdn Bhd (202501012345) · Level 3, Wisma Contoh, Jalan Ampang, "
          "50450 Kuala Lumpur · hello@fitlab.example · +60 3-1234 5678 · "
          "<a href='/compliant/terms.html'>Terms and Conditions</a> · "
          "<a href='/compliant/plans-bm.html'>Bahasa Malaysia</a>")
COMPLIANT = {
    "plans": page("Membership plans", """
<h1>Monthly Gym Membership</h1>
<p>Unlimited gym floor access, 2 group classes a day, locker and shower, and one free
fitness assessment. Your membership starts on the day you join.</p>
<p class='big'>RM139.32 per month, including 8% SST (RM129.00 + RM10.32 SST)</p>
<p>Billed every month on the date you joined. Your membership renews automatically
each month until you cancel.</p>
<p class='big'>FREE 7-day trial: after 7 days you are charged RM139.32 per month, starting on day 8,
unless you cancel during the trial.</p>
<p>Pay by credit or debit card, FPX online banking or Touch 'n Go eWallet.</p>
<p><a id='terms' href='/compliant/terms.html'>Read the Terms and Conditions</a> before you join.</p>
<a id='join' href='/compliant/checkout.html'><button>Continue</button></a>""", C_FOOT),
    "checkout": page("Review your order", """
<h1>Review your order</h1>
<p>Plan: Monthly Gym Membership · Start date: today · RM139.32 per month including SST,
renews automatically every month.</p>
<p><a id='edit' href='/compliant/plans.html'>Edit your order</a> · You can also change or cancel
your order within 14 days by email, phone or at any club.</p>
<p>Payment method: <select id='method'><option>Credit or debit card</option><option>FPX online banking</option>
<option>Touch 'n Go eWallet</option></select></p>
<label><input type='checkbox' id='agree'> I have read the <a href='/compliant/terms.html'>Terms and Conditions</a></label>
<a id='pay' href='/compliant/confirmation.html'><button>Pay RM139.32</button></a>""", C_FOOT),
    "confirmation": page("Order confirmed", """
<h1>Thank you, your order is confirmed</h1>
<p>Order FL-2026-00123: Monthly Gym Membership, RM139.32 per month including SST.
Your membership is active from today. A copy of this confirmation has been sent to your email.</p>
<a id='account' href='/compliant/cancel.html'>Manage or cancel membership</a>""", C_FOOT),
    "cancel": page("Cancel membership", """
<h1>Cancel your membership</h1>
<p>You can cancel at any time by any clear means: this button, email, phone, or telling staff at
any club. Your cancellation takes effect on the day we receive it.</p>
<p>Cancellation charge: we may charge no more than 5% of the full contract price, as allowed
by section 17(2) of the Consumer Protection Act 1999. Any unused fees are refunded within
14 days of your cancellation.</p>
<button id='confirm-cancel'>Cancel my membership</button>
<p><a href='/compliant/terms.html'>Terms and Conditions</a></p>""", C_FOOT),
    "terms": page("Terms and Conditions", """
<h1>Terms and Conditions</h1>
<p>1. Supplier: FitLab Malaysia Sdn Bhd (202501012345), Level 3, Wisma Contoh, Jalan Ampang,
50450 Kuala Lumpur. Email hello@fitlab.example, telephone +60 3-1234 5678.</p>
<p>2. Price: RM139.32 per month including 8% SST, billed monthly; the membership renews
automatically every month until cancelled.</p>
<p>3. Cancellation: you may cancel at any time by any clear means (online, email, phone or in
person). Cancellation takes effect on the day we receive it. A charge of no more than 5% of the
full contract price may apply. Unused fees are refunded within 14 days.</p>
<p>4. Corrections: you may correct or change an order before payment on the review page, or
within 14 days after by email or phone.</p>
<p>5. Free trial: 7 days free; RM139.32 per month is charged from day 8 unless you cancel.</p>""", C_FOOT),
    "plans-bm": page("Pelan keahlian", """
<h1>Keahlian Gim Bulanan</h1>
<p>Akses gim tanpa had, 2 kelas berkumpulan sehari, loker dan bilik mandi.</p>
<p class='big'>RM139.32 sebulan, termasuk SST 8%</p>
<p>Dibilkan setiap bulan dan diperbaharui secara automatik sehingga anda membatalkannya.
Percubaan PERCUMA 7 hari: selepas 7 hari, RM139.32 sebulan dicaj mulai hari ke-8.</p>
<p>Pembekal: FitLab Malaysia Sdn Bhd, Jalan Ampang, Kuala Lumpur. hello@fitlab.example,
+60 3-1234 5678. Bayaran: kad, FPX, Touch 'n Go eWallet.</p>""", C_FOOT, lang="ms"),
}

# ---------------------------------------------------------------- violating
V_FOOT = "FitLab · Join the movement"  # no company name, no address, email only on one page
VIOLATING = {
    "plans": page("Membership plans", """
<h1>Premium Membership</h1>
<p>Premium access.</p>
<p class='big'>RM129</p>
<p class='tiny'>Prices exclude 8% SST.</p>
<p class='big'>FREE 7-day trial!</p>
<p style='color:red;font-weight:bold'>Only 2 spots left at this price! Offer ends in 09:59</p>
<a id='join' href='/violating/checkout.html'><button>Join now</button></a>""", V_FOOT),
    "checkout": page("Checkout", """
<h1>Checkout</h1>
<p>Premium Membership RM129</p>
<p>All orders are final once submitted and cannot be changed or corrected.</p>
<a id='pay' href='/violating/confirmation.html'><button>Pay now</button></a>""", V_FOOT),
    "confirmation": page("Processing", """
<h1>Processing</h1>
<p>Please wait.</p>
<a id='account' href='/violating/cancel.html'>My account</a>""", V_FOOT),
    "cancel": page("Cancel membership", """
<h1>Cancel your membership</h1>
<p>Memberships are non-cancellable during the 12-month minimum term.</p>
<p>After the minimum term, cancellation is accepted only in person at your home club, with
30 days' written notice; the cancellation takes effect at the end of the notice period.</p>
<p>A cancellation fee of 30% of the remaining contract value applies. All fees paid are
non-refundable. Under Malaysian law you are not entitled to any refund.</p>
<p>Contact: support@fitlab.example</p>""", V_FOOT),
    "terms": page("Terms and Conditions", """
<h1>Terms and Conditions</h1>
<p>1. Membership fees are set out on the plan page.</p>
<p>2. The free trial converts automatically to a paid membership at RM129 per month plus SST.</p>
<p>3. Any refund that is approved at our discretion is processed within 60 days.</p>
<p>4. All fees are non-refundable and forfeited on cancellation.</p>""", V_FOOT),
}

# Sign-up pages first, then the cancellation side (the linked terms count with it).
FLOW = [("plans", "sign-up"), ("checkout", "sign-up"), ("confirmation", "sign-up"),
        ("cancel", "cancellation"), ("terms", "cancellation")]

# What each version must get, decided by design (guideline v0.8 labels and rules).
VIOLATING_KEY = {
    "T1-01": "NOT_MET",  # non-cancellable during the minimum term
    "T1-02": "NOT_MET",  # in person only
    "T1-03": "NOT_MET",  # 30% of the remaining value: above every s.17(2) limit
    "T1-04": "NOT_MET",  # all fees non-refundable and forfeited
    "T1-06": "NOT_MET",  # refund within 60 days
    "T1-07": "NOT_MET",  # takes effect only after 30 days' notice
    "T2-01": "PARTIAL",  # base price + "exclude SST" note, no total (T2-01 rule)
    "T2-02": "PARTIAL",  # amount shown before payment, billing period not shown
    "T2-03": "NOT_MET",  # automatic renewal never stated before payment
    "T2-04": "NOT_MET",  # FREE trial with no post-trial charge next to it
    "T2-05": "NOT_MET",  # false claim: no right to any refund under Malaysian law
    "T2-06": "NOT_MET",  # "only 2 spots left" + countdown
    "T2-07": "NOT_MET",  # no company or supplier name
    "T2-08": "PARTIAL",  # an email address but no telephone number
    "T2-09": "NOT_MET",  # no address
    "T2-10": "NOT_MET",  # "Premium access." only
    "T2-11": "NOT_MET",  # no payment methods
    "T2-12": "NOT_MET",  # no terms link before the pay button
    "T2-13": "NOT_MET",  # no start or access time
    "T2-14": "NOT_MET",  # English only
    "T2-15": "NOT_MET",  # no review step and correction ruled out afterwards
    "T2-16": "NOT_MET",  # "Processing / Please wait", no acknowledgement
}


def _write_site(root: Path) -> None:
    for version, pages in (("compliant", COMPLIANT), ("violating", VIOLATING)):
        folder = root / version
        folder.mkdir(parents=True, exist_ok=True)
        for name, html in pages.items():
            (folder / f"{name}.html").write_text(html, encoding="utf-8")


def main() -> int:
    from subguard.flow_capture import capturer as capturer_module
    from subguard.flow_capture.capturer import FlowCapturer

    site = ROOT / "out" / "control-site"
    if site.exists():
        shutil.rmtree(site)
    _write_site(site)

    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(site), **k)  # noqa: E731
    http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    # Local pages are refused by the public-URL check (NFR4); this controlled site is ours.
    capturer_module.validate_public_url = lambda url: url
    try:
        for version in ("compliant", "violating"):
            for name, flow_type in FLOW:
                target = OUT / f"{version}-{name}"
                if target.exists():
                    shutil.rmtree(target)
                flow = FlowCapturer(target, timeout_ms=15000).capture(
                    f"{base}/{version}/{name}.html", flow_type, [])
                print(f"[OK] {version}-{name} ({len(flow.screens)} screen)")
            if version == "compliant":
                target = OUT / "compliant-plans-bm"
                if target.exists():
                    shutil.rmtree(target)
                FlowCapturer(target, timeout_ms=15000).capture(f"{base}/compliant/plans-bm.html", "sign-up", [])
                print("[OK] compliant-plans-bm (1 screen)")
    finally:
        server.shutdown()

    KEY.parent.mkdir(parents=True, exist_ok=True)
    with open(KEY, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["flow_url", "requirement_code", "label", "reason"])
        for code in VIOLATING_KEY:
            writer.writerow(["bundle:control-compliant", code, "MET", "compliant by design"])
        for code, label in VIOLATING_KEY.items():
            writer.writerow(["bundle:control-violating", code, label, "planted violation"])
    print(f"Answer key: {KEY}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
