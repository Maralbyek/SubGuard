from types import SimpleNamespace

from subguard import pipeline


def test_pipeline_runs_capture_then_judge_then_reports(tmp_path, monkeypatch):
    events = []

    class FakeCapturer:
        def __init__(self, output_dir):
            events.append(("init-capture", output_dir))

        def capture(self, url, flow_type, selectors, *, ready_selector=None):
            events.append(("capture", url, flow_type, selectors, ready_selector))
            return SimpleNamespace(screens=[1, 2], output_dir="captures/sample")

    def fake_judge(args):
        events.append(("judge", args))
        return 0

    def fake_reports(findings_dir, reports_dir):
        events.append(("reports", findings_dir, reports_dir))
        return [tmp_path / "flow.html"]

    monkeypatch.setattr(pipeline, "FlowCapturer", FakeCapturer)
    monkeypatch.setattr(pipeline, "judge_main", fake_judge)
    monkeypatch.setattr(pipeline, "generate_reports", fake_reports)

    result = pipeline.main(
        [
            "--url", "https://example.test/signup",
            "--flow-type", "sign-up",
            "--next-selector", "button.next",
            "--ready-selector", "main",
            "--capture-dir", "captures/sample",
            "--findings-dir", "out/findings",
            "--reports-dir", "out/reports",
            "--only", "T2-01,T2-02",
        ]
    )

    assert result == 0
    assert [event[0] for event in events] == [
        "init-capture",
        "capture",
        "judge",
        "reports",
    ]
    assert "--only" in events[2][1]
    assert events[3] == ("reports", "out/findings", "out/reports")


def test_pipeline_does_not_make_report_when_judging_fails(monkeypatch, capsys):
    monkeypatch.setattr(
        pipeline,
        "FlowCapturer",
        lambda _output_dir: SimpleNamespace(
            capture=lambda *_args, **_kwargs: SimpleNamespace(screens=[1], output_dir="captures")
        ),
    )
    monkeypatch.setattr(pipeline, "judge_main", lambda _args: 1)
    monkeypatch.setattr(
        pipeline,
        "generate_reports",
        lambda *_args: (_ for _ in ()).throw(AssertionError("report stage should not run")),
    )

    result = pipeline.main(
        ["--url", "https://example.test/signup", "--flow-type", "sign-up"]
    )

    assert result == 1
    assert "report generation was not run" in capsys.readouterr().err
