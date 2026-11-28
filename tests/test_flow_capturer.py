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

