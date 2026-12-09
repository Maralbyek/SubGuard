"""Playwright-based capture of public, ordered web flows."""

from __future__ import annotations

import ipaddress
import json
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Browser, Page, sync_playwright

from .models import CapturedFlow, CapturedScreen


class InvalidPublicUrlError(ValueError):
    """Raised when a URL is not clearly a public HTTP(S) URL."""


class PartialCaptureError(RuntimeError):
    """A flow stopped part-way. The screens already taken are kept on disk and
    listed in manifest.json (complete: false), and the flow is attached here."""

    def __init__(self, message: str, flow: CapturedFlow) -> None:
        super().__init__(message)
        self.flow = flow


# Text that means the page is a bot check or an error page, not the business's page.
_BLOCK_MARKERS = (
    "just a moment",
    "verify you are human",
    "checking your browser",
    "attention required",
    "access denied",
    "are you a robot",
    "enable javascript and cookies",
    "403 forbidden",
    "404 not found",
    "page not found",
    "performing security verification",
    "security service to protect",
    "you have been blocked",
    "not authorized to access",
)


def page_warning(http_status: int | None, title: str, text: str) -> str | None:
    """Flag a screen that is probably a bot check or an error page (check by eye)."""
    if http_status is not None and http_status >= 400:
        return f"HTTP {http_status}"
    head = f"{title}\n{text[:2000]}".casefold()
    for marker in _BLOCK_MARKERS:
        if marker in head:
            return f"looks like a bot check or error page ('{marker}')"
    if len(text.strip()) < 40:
        return "almost no visible text"
    return None


class _EvidenceDomParser(HTMLParser):
    """Keep page structure while omitting executable and non-visible payloads."""

    _OMIT_TAGS = {"iframe", "noscript", "script", "style", "template"}
    _VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self._omitted_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._omitted_depth:
            if tag not in self._VOID_TAGS:
                self._omitted_depth += 1
            return
        if tag in self._OMIT_TAGS:
            if tag not in self._VOID_TAGS:
                self._omitted_depth = 1
            return
        if tag == "input" and any(
            name.lower() == "type" and (value or "").lower() == "hidden"
            for name, value in attrs
        ):
            return
        self.parts.append(self.get_starttag_text())

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if self._omitted_depth or tag in self._OMIT_TAGS:
            return
        if tag == "input" and any(
            name.lower() == "type" and (value or "").lower() == "hidden"
            for name, value in attrs
        ):
            return
        self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        if self._omitted_depth:
            if tag not in self._VOID_TAGS:
                self._omitted_depth -= 1
            return
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._omitted_depth:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if not self._omitted_depth:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self._omitted_depth:
            self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        return

    def handle_decl(self, decl: str) -> None:
        self.parts.append(f"<!{decl}>")


def _trim_dom_html(html: str) -> str:
    """Remove scripts, styles, embedded frames and hidden inputs from DOM evidence."""
    parser = _EvidenceDomParser()
    parser.feed(html)
    parser.close()
    return "".join(parser.parts)


def validate_public_url(url: str) -> str:
    """Validate a URL without allowing credentials or obvious private hosts."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise InvalidPublicUrlError("Only public http:// and https:// URLs are allowed.")
    if parsed.username or parsed.password:
        raise InvalidPublicUrlError("URLs containing credentials are not allowed.")

    hostname = parsed.hostname.rstrip(".").lower()
    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
        raise InvalidPublicUrlError("Local hostnames are not allowed.")

    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    if address and (address.is_private or address.is_loopback or address.is_link_local):
        raise InvalidPublicUrlError("Private, loopback, and link-local hosts are not allowed.")
    return url


class FlowCapturer:
    """Capture a public flow by following explicitly supplied next selectors."""

    def __init__(
        self,
        output_dir: str | Path,
        *,
        headless: bool = True,
        timeout_ms: int = 30_000,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.headless = headless
        self.timeout_ms = timeout_ms

    def capture(
        self,
        url: str,
        flow_type: str,
        next_selectors: list[str],
        *,
        ready_selector: str | None = None,
    ) -> CapturedFlow:
        """Capture the initial page and each screen reached by a next selector."""
        source_url = validate_public_url(url)
        if flow_type not in {"sign-up", "cancellation"}:
            raise ValueError("flow_type must be 'sign-up' or 'cancellation'.")

        self.output_dir.mkdir(parents=True, exist_ok=True)
        captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        screens: list[CapturedScreen] = []
        error: Exception | None = None
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=self.headless)
            try:
                self._capture_with_browser(
                    browser, source_url, flow_type, next_selectors, ready_selector, screens
                )
            except Exception as caught:  # keep the screens already saved
                error = caught
            finally:
                browser.close()

        flow = CapturedFlow(
            source_url=source_url,
            flow_type=flow_type,
            output_dir=str(self.output_dir),
            screens=tuple(screens),
            captured_at=captured_at,
            complete=error is None,
            error=None if error is None else f"{type(error).__name__}: {str(error).splitlines()[0][:300] if str(error) else ''}",
            expected_screens=len(next_selectors) + 1,
        )
        (self.output_dir / "manifest.json").write_text(
            json.dumps(flow.to_dict(), indent=2),
            encoding="utf-8",
        )
        if error is not None:
            if not screens:
                raise error
            raise PartialCaptureError(
                f"stopped after {len(screens)} of {len(next_selectors) + 1} screen(s): {flow.error}",
                flow,
            ) from error
        return flow

    def _capture_with_browser(
        self,
        browser: Browser,
        source_url: str,
        flow_type: str,
        next_selectors: list[str],
        ready_selector: str | None,
        screens: list[CapturedScreen],
    ) -> None:
        """Append each screen to ``screens`` as soon as it is saved."""
        context = browser.new_context()
        page = context.new_page()
        page.set_default_timeout(self.timeout_ms)
        status: dict[str, int | None] = {"code": None}

        def remember(response) -> None:
            if response.request.is_navigation_request() and response.frame == page.main_frame:
                status["code"] = response.status

        page.on("response", remember)
        try:
            response = page.goto(source_url, wait_until="load")
            if response is not None:
                status["code"] = response.status
            self._wait_for_ready(page, ready_selector)
            screens.append(self._save_screen(page, 1, status["code"]))
            for order, selector in enumerate(next_selectors, start=2):
                page.locator(selector).first.click()
                page.wait_for_load_state("domcontentloaded")
                self._wait_for_ready(page, ready_selector)
                screens.append(self._save_screen(page, order, status["code"]))
        finally:
            context.close()

    def _wait_for_ready(self, page: Page, ready_selector: str | None) -> None:
        if ready_selector:
            page.locator(ready_selector).first.wait_for(state="visible")

    def _save_screen(self, page: Page, order: int, http_status: int | None = None) -> CapturedScreen:
        screen_dir = self.output_dir / f"screen-{order:03d}"
        screen_dir.mkdir(parents=True, exist_ok=True)
        dom_path = screen_dir / "dom.html"
        text_path = screen_dir / "visible-text.txt"
        screenshot_path = screen_dir / "screenshot.png"

        dom_html = _trim_dom_html(page.content())
        dom_path.write_text(dom_html, encoding="utf-8")
        text = page.locator("body").inner_text()
        text_path.write_text(text, encoding="utf-8")
        page.screenshot(path=str(screenshot_path), full_page=True)
        title = page.title()
        return CapturedScreen(
            order=order,
            url=page.url,
            dom_path=str(dom_path),
            visible_text_path=str(text_path),
            screenshot_path=str(screenshot_path),
            http_status=http_status,
            title=title,
            warning=page_warning(http_status, title, text),
        )

