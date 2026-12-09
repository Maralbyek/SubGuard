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


def test_auto_tiers_limits_confident_non_prescribed_service_to_tier_two(
    tmp_path, monkeypatch
):
    visible_text = tmp_path / "visible-text.txt"
    visible_text.write_text("Watch movies through streaming.", encoding="utf-8")
    judge_args_seen = []

    class FakeCapturer:
        def __init__(self, _output_dir):
            pass

        def capture(self, *_args, **_kwargs):
            return SimpleNamespace(
                screens=[SimpleNamespace(visible_text_path=str(visible_text))],
                output_dir="captures/sample",
            )

    monkeypatch.setattr(pipeline, "FlowCapturer", FakeCapturer)
    monkeypatch.setattr(
        pipeline,
        "judge_main",
        lambda args: judge_args_seen.extend(args) or 0,
    )
    monkeypatch.setattr(pipeline, "generate_reports", lambda *_args: [])

    result = pipeline.main(
        [
            "--url", "https://example.test/signup",
            "--flow-type", "sign-up",
            "--auto-tiers",
        ]
    )

    assert result == 0
    assert judge_args_seen[judge_args_seen.index("--tiers") + 1] == "tier-2"


def test_auto_tiers_keeps_both_tiers_for_unknown_service(tmp_path, monkeypatch, capsys):
    visible_text = tmp_path / "visible-text.txt"
    visible_text.write_text("An online subscription.", encoding="utf-8")
    judge_args_seen = []

    class FakeCapturer:
        def __init__(self, _output_dir):
            pass

        def capture(self, *_args, **_kwargs):
            return SimpleNamespace(
                screens=[SimpleNamespace(visible_text_path=str(visible_text))],
                output_dir="captures/sample",
            )

    monkeypatch.setattr(pipeline, "FlowCapturer", FakeCapturer)
    monkeypatch.setattr(
        pipeline,
        "judge_main",
        lambda args: judge_args_seen.extend(args) or 0,
    )
    monkeypatch.setattr(pipeline, "generate_reports", lambda *_args: [])

    result = pipeline.main(
        [
            "--url", "https://example.test/signup",
            "--flow-type", "sign-up",
            "--auto-tiers",
        ]
    )

    assert result == 0
    assert "--tiers" not in judge_args_seen
    assert "Manual review required; judging both tiers." in capsys.readouterr().out
