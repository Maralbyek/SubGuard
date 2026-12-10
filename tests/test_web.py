import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from subguard import web


def fake_pipeline(argv):
    args = dict(zip(argv[::2], argv[1::2]))
    print("Captured 2 screen(s)")
    reports = web.Path(args["--reports-dir"])
    reports.mkdir(parents=True)
    (reports / "flow-example-1234.html").write_text("<html>report</html>", encoding="utf-8")
    return 0


@pytest.fixture
def server(tmp_path):
    runner = web.Runner(tmp_path, run=fake_pipeline)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.make_handler(runner))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", runner
    httpd.shutdown()
    httpd.server_close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(base, **fields):
    data = urllib.parse.urlencode(fields).encode()
    opener = urllib.request.build_opener(NoRedirect)
    try:
        return opener.open(base + "/run", data)
    except urllib.error.HTTPError as error:
        return error


def test_form_page_loads(server):
    base, _ = server
    page = urllib.request.urlopen(base + "/").read().decode()
    assert "Public page URL" in page and "not legal advice" in page


def test_run_shows_progress_then_report(server):
    base, runner = server
    reply = post(base, url="https://example.com/plans", flow_type="sign-up", auto_tiers="1")
    assert reply.status == 303
    job_path = reply.headers["Location"]
    for _ in range(50):
        job = next(iter(runner.jobs.values()))
        if job.status != "running":
            break
        time.sleep(0.05)
    assert job.status == "done"
    page = urllib.request.urlopen(base + job_path).read().decode()
    assert "Captured 2 screen(s)" in page and "flow-example-1234.html" in page
    report = urllib.request.urlopen(f"{base}/report/{job.job_id}/flow-example-1234.html").read()
    assert report == b"<html>report</html>"


@pytest.mark.parametrize("url", ["http://localhost/x", "http://192.168.1.1/", "ftp://example.com", "https://u:p@example.com"])
def test_private_or_bad_urls_are_refused(server, url):
    base, runner = server
    reply = post(base, url=url, flow_type="sign-up")
    assert reply.status == 400 and not runner.jobs


def test_report_paths_cannot_escape_the_job_folder(server):
    base, _ = server
    for path in ["/report/../../etc/passwd", "/report/abcdefabcdef/..%2Fsecret.html", "/job/nothere"]:
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(base + path)
        assert error.value.code == 404


def test_one_check_at_a_time(tmp_path):
    release = threading.Event()

    def slow(argv):
        release.wait(2)
        return 0

    runner = web.Runner(tmp_path, run=slow)
    runner.start("https://example.com", "sign-up", "on", True)
    with pytest.raises(RuntimeError):
        runner.start("https://example.org", "sign-up", "on", True)
    release.set()


def test_page_text_is_escaped(tmp_path):
    job = web.Job("abcdefabcdef", "https://example.com/<script>", "sign-up", tmp_path)
    job.log.write("<b>x</b>")
    page = web.job_page(job).decode()
    assert "<script>" not in page and "&lt;b&gt;" in page
