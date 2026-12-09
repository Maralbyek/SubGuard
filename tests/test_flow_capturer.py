import json

import pytest

from subguard.flow_capture.capturer import (
    FlowCapturer,
    InvalidPublicUrlError,
    _trim_dom_html,
    validate_public_url,
)
from subguard.flow_capture.models import CapturedFlow, CapturedScreen


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "https://user:password@example.com",
    ],
)
def test_validate_public_url_rejects_non_public_urls(url):
    with pytest.raises(InvalidPublicUrlError):
        validate_public_url(url)


def test_validate_public_url_accepts_https():
    assert validate_public_url("https://example.com/signup") == "https://example.com/signup"


def test_flow_manifest_preserves_screen_order(tmp_path):
    screens = (
        CapturedScreen(1, "https://example.com", "1/dom.html", "1/text.txt", "1/shot.png"),
        CapturedScreen(2, "https://example.com/next", "2/dom.html", "2/text.txt", "2/shot.png"),
    )
    flow = CapturedFlow("https://example.com", "sign-up", str(tmp_path), screens)

    manifest = json.loads(json.dumps(flow.to_dict()))

    assert [screen["order"] for screen in manifest["screens"]] == [1, 2]
    assert manifest["screen_count"] == 2


def test_trim_dom_removes_scripts_styles_hidden_inputs_and_comments():
    html = (
        "<!DOCTYPE html><html><head><style>.secret{}</style>"
        "<script>window.privatePayload='not evidence';</script></head>"
        "<body><!--private comment--><main><p>Visible plan text</p>"
        '<input type="hidden" value="csrf-token">'
        '<input type="text" name="public-search"></main></body></html>'
    )

    trimmed = _trim_dom_html(html)

    assert "Visible plan text" in trimmed
    assert 'name="public-search"' in trimmed
    assert "<script" not in trimmed
    assert "<style" not in trimmed
    assert "privatePayload" not in trimmed
    assert "csrf-token" not in trimmed
    assert "private comment" not in trimmed


def test_ready_selector_waits_until_dynamic_screen_is_visible():
    class FakeLocator:
        first = None

        def __init__(self):
            self.first = self
            self.waited_for = None

        def wait_for(self, *, state):
            self.waited_for = state

    class FakePage:
        def __init__(self):
            self.selector = None
            self.locator_result = FakeLocator()

        def locator(self, selector):
            self.selector = selector
            return self.locator_result

    page = FakePage()
    FlowCapturer("unused")._wait_for_ready(page, "main .plan")

    assert page.selector == "main .plan"
    assert page.locator_result.waited_for == "visible"



# ----- close-out (10 Dec 2026): partial captures, status codes, bot-check flags

import http.server
import threading

from subguard.flow_capture import capturer as capturer_module
from subguard.flow_capture.capturer import PartialCaptureError, page_warning

PAGES = {
    "/plans": b"<html><title>Plans</title><body><p>Monthly plan RM29.90, renews every month "
              b"until cancelled.</p><a id='next' href='/pay'>Next</a></body></html>",
    "/pay": b"<html><title>Pay</title><body><p>Payment step: total RM29.90 including tax, "
            b"billed monthly.</p></body></html>",
    "/check": b"<html><title>Just a moment...</title><body>Verify you are human by completing "
              b"the action below.</body></html>",
}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body or b"<html><body>404 Not Found</body></html>")

    def log_message(self, *args):
        pass


@pytest.fixture
def site(monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(capturer_module, "validate_public_url", lambda url: url)
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_full_capture_records_status_date_and_no_warning(site, tmp_path):
    flow = FlowCapturer(tmp_path / "ok", timeout_ms=5000).capture(
        f"{site}/plans", "sign-up", ["#next"])
    manifest = json.loads((tmp_path / "ok" / "manifest.json").read_text())
    assert manifest["complete"] is True and manifest["captured_at"]
    assert [s["http_status"] for s in manifest["screens"]] == [200, 200]
    assert flow.warnings == []


def test_stopped_capture_keeps_the_screens_already_taken(site, tmp_path):
    with pytest.raises(PartialCaptureError) as caught:
        FlowCapturer(tmp_path / "part", timeout_ms=1500).capture(
            f"{site}/plans", "sign-up", ["#next", "#does-not-exist"])
    assert len(caught.value.flow.screens) == 2
    manifest = json.loads((tmp_path / "part" / "manifest.json").read_text())
    assert manifest["complete"] is False and manifest["expected_screens"] == 3
    assert manifest["screen_count"] == 2 and manifest["error"]


def test_bot_check_and_404_pages_are_flagged(site, tmp_path):
    bot = FlowCapturer(tmp_path / "bot", timeout_ms=5000).capture(f"{site}/check", "sign-up", [])
    gone = FlowCapturer(tmp_path / "gone", timeout_ms=5000).capture(f"{site}/missing", "sign-up", [])
    assert "bot check" in bot.screens[0].warning
    assert gone.screens[0].warning == "HTTP 404"


def test_page_warning_ignores_a_normal_page():
    assert page_warning(200, "Plans", "Monthly plan RM29.90 renews every month until cancelled.") is None
