"""A small local web page over subguard-pipeline (BLD-13).

Standard library only, so nothing new has to be installed on the laptop. The
server listens on 127.0.0.1 and runs one check at a time: paste a public URL,
pick the flow type, press Check, watch the progress, then read the report on
the same page. Every run keeps its own folders under ``out/web/<job id>``.

Run it with ``py -m subguard.web`` (or ``subguard-web``) and open
http://127.0.0.1:8765.
"""

from __future__ import annotations

import argparse
import contextlib
import html
import io
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from subguard import pipeline
from subguard.flow_capture.capturer import InvalidPublicUrlError, validate_public_url

HOST = "127.0.0.1"
PORT = 8765
JOB_ID = re.compile(r"^[0-9a-f]{12}$")
REPORT_NAME = re.compile(r"^[A-Za-z0-9._-]+\.html$")


class _LiveLog(io.TextIOBase):
    """Collects the pipeline's printed lines while it runs."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._lock = threading.Lock()

    def write(self, text: str) -> int:
        with self._lock:
            self._parts.append(text)
        return len(text)

    def text(self) -> str:
        with self._lock:
            return "".join(self._parts)


@dataclass
class Job:
    job_id: str
    url: str
    flow_type: str
    folder: Path
    status: str = "running"  # running, done, failed
    started: float = field(default_factory=time.time)
    finished: float | None = None
    log: _LiveLog = field(default_factory=_LiveLog)

    @property
    def reports_dir(self) -> Path:
        return self.folder / "reports"

    def reports(self) -> list[str]:
        if not self.reports_dir.is_dir():
            return []
        return sorted(p.name for p in self.reports_dir.glob("*.html"))


class Runner:
    """Starts pipeline runs in the background; one at a time."""

    def __init__(self, base_dir: Path, run: Callable[[list[str]], int] | None = None) -> None:
        self.base_dir = Path(base_dir)
        self._run = run or pipeline.main
        self.jobs: dict[str, Job] = {}
        self._busy = threading.Lock()

    def busy(self) -> bool:
        return any(job.status == "running" for job in self.jobs.values())

    def start(self, url: str, flow_type: str, screenshots: str, auto_tiers: bool) -> Job:
        if flow_type not in {"sign-up", "cancellation"}:
            raise ValueError("Flow type must be sign-up or cancellation.")
        if screenshots not in {"on", "off"}:
            raise ValueError("Screenshots must be on or off.")
        validate_public_url(url)
        if not self._busy.acquire(blocking=False):
            raise RuntimeError("A check is already running. Wait for it to finish.")

        job_id = uuid.uuid4().hex[:12]
        job = Job(job_id, url, flow_type, self.base_dir / job_id)
        self.jobs[job_id] = job
        argv = [
            "--url", url,
            "--flow-type", flow_type,
            "--capture-dir", str(job.folder / "capture"),
            "--findings-dir", str(job.folder / "findings"),
            "--reports-dir", str(job.reports_dir),
            "--screenshots", screenshots,
        ]
        if auto_tiers:
            argv.append("--auto-tiers")
        threading.Thread(target=self._work, args=(job, argv), daemon=True).start()
        return job

    def _work(self, job: Job, argv: list[str]) -> None:
        try:
            # One run at a time, so redirecting the process-wide streams is safe here.
            with contextlib.redirect_stdout(job.log), contextlib.redirect_stderr(job.log):
                code = self._run(argv)
            job.status = "done" if code == 0 else "failed"
        except Exception as error:  # noqa: BLE001 - shown to the user, never swallowed
            job.log.write(f"error: {error}\n")
            job.status = "failed"
        finally:
            job.finished = time.time()
            self._busy.release()


STYLE = """
body{font-family:Segoe UI,Arial,sans-serif;max-width:900px;margin:32px auto;padding:0 16px;color:#1d2430}
h1{font-size:22px;margin-bottom:4px}p.sub{color:#56657A;margin-top:0}
form{display:grid;gap:12px;background:#F4F5F7;padding:16px;border-radius:8px}
label{font-weight:600}input[type=url]{width:100%;padding:8px;font-size:15px;box-sizing:border-box}
button{background:#2F6DB5;color:#fff;border:0;padding:10px 18px;border-radius:6px;font-size:15px;cursor:pointer;justify-self:start}
pre{background:#ECEFF3;padding:12px;border-radius:6px;white-space:pre-wrap;max-height:320px;overflow:auto}
.err{background:#fbebeb;padding:10px;border-radius:6px}.ok{color:#2E7D4F}.bad{color:#b3261e}
iframe{width:100%;height:900px;border:1px solid #ccd;border-radius:6px}
small{color:#56657A}
"""


def _page(title: str, body: str, refresh: bool = False) -> bytes:
    meta = '<meta http-equiv="refresh" content="2">' if refresh else ""
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title>{meta}<style>{STYLE}</style></head>"
        f"<body>{body}</body></html>"
    ).encode("utf-8")


def form_page(error: str = "", busy: bool = False) -> bytes:
    notice = f"<p class='err'>{html.escape(error)}</p>" if error else ""
    if busy:
        notice += "<p class='err'>A check is already running. Wait for it to finish.</p>"
    return _page(
        "SubGuard",
        "<h1>SubGuard</h1><p class='sub'>Compliance self-check for a public subscription "
        "page under Malaysian consumer law. A preliminary indication, not legal advice.</p>"
        f"{notice}<form method='post' action='/run'>"
        "<label for='url'>Public page URL</label>"
        "<input id='url' name='url' type='url' required placeholder='https://example.com/plans'>"
        "<label>Flow type</label><div>"
        "<label><input type='radio' name='flow_type' value='sign-up' checked> Sign-up</label> "
        "<label><input type='radio' name='flow_type' value='cancellation'> Cancellation</label></div>"
        "<label><input type='checkbox' name='auto_tiers' value='1' checked> "
        "Detect the service category (Tier 1 rules only for prescribed services)</label>"
        "<label><input type='checkbox' name='screenshots' value='on' checked> "
        "Send screenshots to the judge</label>"
        "<button type='submit'>Check</button></form>"
        "<p><small>Public pages only: no logins, forms or payments. "
        "A check takes about one to three minutes.</small></p>",
    )


def job_page(job: Job) -> bytes:
    seconds = int((job.finished or time.time()) - job.started)
    state = {
        "running": f"Checking… {seconds} s",
        "done": f"<span class='ok'>Finished in {seconds} s</span>",
        "failed": f"<span class='bad'>Stopped after {seconds} s</span>",
    }[job.status]
    body = (
        f"<h1>SubGuard</h1><p class='sub'>{html.escape(job.flow_type)} · "
        f"{html.escape(job.url)}</p><p>{state}</p>"
        f"<pre>{html.escape(job.log.text()) or 'Starting…'}</pre>"
    )
    for name in job.reports():
        src = f"/report/{job.job_id}/{name}"
        body += f"<p><a href='{src}' target='_blank'>Open the report in a new tab</a></p>"
        body += f"<iframe src='{src}' title='Compliance report'></iframe>"
    if job.status != "running":
        body += "<p><a href='/'>Check another page</a></p>"
    return _page("SubGuard: checking", body, refresh=job.status == "running")


def make_handler(runner: Runner) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # keep the console quiet
            return

        def _send(self, status: HTTPStatus, body: bytes, kind: str = "text/html") -> None:
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path == "/":
                return self._send(HTTPStatus.OK, form_page(busy=runner.busy()))
            parts = path.strip("/").split("/")
            if len(parts) == 2 and parts[0] == "job" and JOB_ID.match(parts[1]):
                job = runner.jobs.get(parts[1])
                if job:
                    return self._send(HTTPStatus.OK, job_page(job))
            if (
                len(parts) == 3
                and parts[0] == "report"
                and JOB_ID.match(parts[1])
                and REPORT_NAME.match(parts[2])
            ):
                job = runner.jobs.get(parts[1])
                if job and parts[2] in job.reports():
                    data = (job.reports_dir / parts[2]).read_bytes()
                    return self._send(HTTPStatus.OK, data)
            self._send(HTTPStatus.NOT_FOUND, _page("Not found", "<p>Not found.</p>"))

        def do_POST(self) -> None:  # noqa: N802
            if urlparse(self.path).path != "/run":
                return self._send(HTTPStatus.NOT_FOUND, _page("Not found", "<p>Not found.</p>"))
            length = min(int(self.headers.get("Content-Length") or 0), 10_000)
            fields = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            url = (fields.get("url") or [""])[0].strip()
            flow_type = (fields.get("flow_type") or ["sign-up"])[0]
            screenshots = "on" if fields.get("screenshots") else "off"
            auto_tiers = bool(fields.get("auto_tiers"))
            try:
                job = runner.start(url, flow_type, screenshots, auto_tiers)
            except (InvalidPublicUrlError, ValueError, RuntimeError) as error:
                return self._send(HTTPStatus.BAD_REQUEST, form_page(str(error)))
            self.send_response(HTTPStatus.SEE_OTHER)
            self.send_header("Location", f"/job/{job.job_id}")
            self.end_headers()

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="subguard-web", description="Local web page for the SubGuard pipeline."
    )
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--out", default="out/web", help="Where each check keeps its files.")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((HOST, args.port), make_handler(Runner(Path(args.out))))
    print(f"SubGuard is running at http://{HOST}:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
