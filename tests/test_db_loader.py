"""Database loader against a real PostgreSQL (skipped when SUBGUARD_TEST_DATABASE_URL is unset)."""

import json
import os
import uuid

import pytest

from subguard.db import loader
from subguard.judge.bundle import combine_flows
from subguard.judge.judge import load_captured_flow

URL = os.environ.get("SUBGUARD_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set SUBGUARD_TEST_DATABASE_URL to run")


@pytest.fixture
def conn():
    import psycopg

    schema = f"t_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
    connection = psycopg.connect(URL, options=f"-c search_path={schema}")
    yield connection
    connection.close()
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(f"DROP SCHEMA {schema} CASCADE")


def _flow(tmp_path):
    screen = tmp_path / "s" / "screen-001"
    screen.mkdir(parents=True)
    for name in ("dom.html", "visible-text.txt", "screenshot.png"):
        (screen / name).write_text("x")
    (tmp_path / "s" / "manifest.json").write_text(json.dumps({
        "source_url": "https://x.test", "flow_type": "sign-up", "output_dir": "s",
        "screens": [{"order": 1, "url": "https://x.test/plans", "dom_path": str(screen / "dom.html"),
                     "visible_text_path": str(screen / "visible-text.txt"),
                     "screenshot_path": str(screen / "screenshot.png")}]}))
    flow = load_captured_flow(tmp_path / "s" / "manifest.json")
    return combine_flows("sooka", [("s", flow)])


def test_full_load_is_repeatable(conn, tmp_path):
    assert loader.init_schema(conn) is True
    assert loader.init_schema(conn) is False  # second time: migrations only
    assert loader.load_catalog(conn, loader.SCHEMA.parents[1] / "data" / "requirement-clause-map.json")[0] == 22
    flow = _flow(tmp_path)
    run = tmp_path / "run"
    run.mkdir()
    run_id = str(uuid.uuid4())
    (run / "run.json").write_text(json.dumps({"run_id": run_id, "model": "claude-sonnet-5-5",
                                              "screenshots_on": True, "created_at": "2026-12-10T01:00:00+00:00"}))
    (run / "sooka__T2-01.json").write_text(json.dumps({
        "flow_url": "bundle:sooka", "requirement_code": "T2-01",
        "finding": {"verdict": "PARTIAL", "confidence_score": 0.8, "remediation_text": "Show the total."},
        "interface_element": {"screen_order": 1, "description": "price", "tag_name": "div",
                              "selector_xpath": None, "text_content": "RM29.60", "attributes": {}},
        "rationale": "Tax excluded, no total."}))
    flows = {"bundle:sooka": ("sooka", flow, "digital_entertainment")}
    assert loader.load_run(conn, run, flows) == {"findings": 1, "skipped_existing": 0, "elements": 1}
    assert loader.load_run(conn, run, flows)["skipped_existing"] == 1
    annotations = tmp_path / "a.csv"
    annotations.write_text("flow_url,requirement_code,annotator,label\n"
                           "bundle:sooka,T2-01,khalid,PARTIAL\nbundle:sooka,T2-16,mk,NC\n")
    assert loader.load_annotations(conn, annotations, flows) == 2
    assert loader.load_annotations(conn, annotations, flows) == 0
    metrics = tmp_path / "m.json"
    metrics.write_text(json.dumps({"runs": [], "judgments": [{"big": 1}]}))
    loader.save_evaluation(conn, "sonnet-on", metrics)
    counts = loader.summary(conn)
    assert (counts["flow"], counts["screen"], counts["finding"], counts["annotation"],
            counts["evaluation_run"]) == (1, 1, 1, 2, 1)
    row = conn.execute("SELECT f.flow_type, x.rationale FROM flow f JOIN finding x USING (flow_id)").fetchone()
    assert row == ("sign-up", "Tax excluded, no total.")


def test_migration_upgrades_an_old_database(conn):
    old = loader.SCHEMA.read_text().replace(
        "'sign-up', 'cancellation', 'sign-up+cancellation'", "'sign-up', 'cancellation'"
    ).replace("    rationale TEXT,\n", "")
    conn.execute(old)
    conn.commit()
    assert loader.init_schema(conn) is False
    conn.execute("INSERT INTO business (name, website_url) VALUES ('b', 'u')")
    conn.execute("INSERT INTO flow (business_id, flow_type, start_url) "
                 "SELECT business_id, 'sign-up+cancellation', 'bundle:b' FROM business")
    columns = [r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'finding' "
        "AND table_schema = current_schema()")]
    assert "rationale" in columns
