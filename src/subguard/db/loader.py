"""Command line: ``subguard-db`` — store runs, findings and annotations in PostgreSQL.

Ch3 (s3.5, s3.6.1) stores businesses, flows, screens, interface elements,
requirements, clauses, findings, annotators, annotations and evaluation runs
in PostgreSQL (Neon free plan). The pipeline writes JSON files first, so a run
never depends on the database being up; this tool then loads those files.
Every command can be repeated safely: rows already present are reused.

    subguard-db init                       # create the tables (db/schema.sql)
    subguard-db load-catalog               # requirements + clauses from the map
    subguard-db load-run --run out/run-sonnet-on \
        --bundles data/evaluation-bundles.json --captures-root captures/comparison-set
    subguard-db load-annotations --annotations out/annotations.csv
    subguard-db save-evaluation --name sonnet-on --metrics out/eval.json
    subguard-db summary

The connection string comes from DATABASE_URL in .env (never commit it).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from typing import Any

SCHEMA = Path(__file__).parents[3] / "db" / "schema.sql"


def connect(url: str | None = None):
    try:
        import psycopg
    except ImportError as error:  # optional dependency
        raise SystemExit("Install the database extra first: pip install -e .[db]") from error
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL in .env (Neon: Dashboard > Connection string).")
    return psycopg.connect(url)


def _load_dotenv(path: Path = Path(".env")) -> None:
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# --------------------------------------------------------------------- schema


MIGRATIONS = SCHEMA.parent / "migrations"


def init_schema(conn) -> bool:
    """Create the tables, or bring an older database up to date; True if created."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('finding')")
        exists = cur.fetchone()[0] is not None
        if not exists:
            cur.execute(SCHEMA.read_text(encoding="utf-8"))
        else:
            for migration in sorted(MIGRATIONS.glob("*.sql")):
                cur.execute(migration.read_text(encoding="utf-8"))
    conn.commit()
    return not exists


def load_catalog(conn, catalog_path: str | Path) -> tuple[int, int]:
    """Insert requirements and their clauses; returns (requirements added, clauses added)."""
    catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    clauses = {c["clause_id"]: c for c in catalog["clauses"]}
    added_req = added_clause = 0
    with conn.cursor() as cur:
        for req in catalog["requirements"]:
            cur.execute("SELECT requirement_id FROM requirement WHERE requirement_code = %s",
                        (req["requirement_code"],))
            row = cur.fetchone()
            if row:
                continue
            sections = "; ".join(dict.fromkeys(
                clauses[c]["section_reference"] for c in req["clause_ids"])) or "-"
            cur.execute(
                "INSERT INTO requirement (requirement_code, tier, act_section, question_text) "
                "VALUES (%s, %s, %s, %s) RETURNING requirement_id",
                (req["requirement_code"], req["tier"], sections, req["question"]),
            )
            requirement_id = cur.fetchone()[0]
            added_req += 1
            for clause_id in req["clause_ids"]:
                clause = clauses[clause_id]
                cur.execute(
                    "INSERT INTO clause (requirement_id, source_name, section_reference, clause_text) "
                    "VALUES (%s, %s, %s, %s)",
                    (requirement_id, clause["source"], clause["section_reference"], clause["clause_text"]),
                )
                added_clause += 1
    conn.commit()
    return added_req, added_clause


# --------------------------------------------------------------------- flows


def _requirement_id(cur, code: str) -> int:
    cur.execute("SELECT requirement_id FROM requirement WHERE requirement_code = %s", (code,))
    row = cur.fetchone()
    if row is None:
        raise SystemExit(f"Requirement {code} is not in the database: run load-catalog first.")
    return row[0]


def _business(cur, name: str, website: str, category: str | None) -> int:
    cur.execute("SELECT business_id FROM business WHERE name = %s", (name,))
    row = cur.fetchone()
    if row:
        if category:
            cur.execute("UPDATE business SET service_category = %s WHERE business_id = %s",
                        (category, row[0]))
        return row[0]
    cur.execute("INSERT INTO business (name, website_url, service_category) VALUES (%s, %s, %s) "
                "RETURNING business_id", (name, website, category))
    return cur.fetchone()[0]


def ensure_flow(cur, *, start_url: str, flow_type: str, business: str, screens, category=None,
                captured_at: str | None = None) -> int:
    """Find the flow by its start URL (bundle:<id> or a real URL) or create it with its screens."""
    cur.execute("SELECT flow_id FROM flow WHERE start_url = %s", (start_url,))
    row = cur.fetchone()
    if row:
        return row[0]
    business_id = _business(cur, business, screens[0].url if screens else start_url, category)
    cur.execute(
        "INSERT INTO flow (business_id, flow_type, start_url, captured_at) "
        "VALUES (%s, %s, %s, COALESCE(%s::timestamptz, CURRENT_TIMESTAMP)) RETURNING flow_id",
        (business_id, flow_type, start_url, captured_at),
    )
    flow_id = cur.fetchone()[0]
    for screen in screens:
        cur.execute(
            "INSERT INTO screen (flow_id, screen_order, url, dom_path, visible_text_path, screenshot_path) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (flow_id, screen.order, screen.url, screen.dom_path, screen.visible_text_path,
             screen.screenshot_path),
        )
    return flow_id


def load_run(conn, run_dir: str | Path, flows: dict[str, Any]) -> dict[str, int]:
    """Store one judge run: PIPELINE_RUN, its flows and screens, elements and FINDINGs.

    ``flows`` maps a finding's flow_url to (business name, CapturedFlow, category).
    """
    run_dir = Path(run_dir)
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    counts = {"findings": 0, "skipped_existing": 0, "elements": 0}
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pipeline_run WHERE run_id = %s", (record["run_id"],))
        if cur.fetchone() is None:
            cur.execute(
                "INSERT INTO pipeline_run (run_id, model, screenshots_on, created_at) VALUES (%s, %s, %s, %s)",
                (record["run_id"], record["model"], record["screenshots_on"],
                 record["created_at"].replace("+00:00", "")),
            )
        for path in sorted(run_dir.glob("*.json")):
            if path.name == "run.json":
                continue
            finding = json.loads(path.read_text(encoding="utf-8"))
            flow_url = finding["flow_url"]
            if flow_url not in flows:
                raise SystemExit(f"{path.name}: flow {flow_url} is not in the bundle definition.")
            business, flow, category = flows[flow_url]
            flow_id = ensure_flow(cur, start_url=flow_url, flow_type=flow.flow_type, business=business,
                                  screens=flow.screens, category=category,
                                  captured_at=getattr(flow, "captured_at", None))
            requirement_id = _requirement_id(cur, finding["requirement_code"])
            cur.execute("SELECT 1 FROM finding WHERE run_id = %s AND flow_id = %s AND requirement_id = %s",
                        (record["run_id"], flow_id, requirement_id))
            if cur.fetchone():
                counts["skipped_existing"] += 1
                continue
            element_id = None
            element = finding.get("interface_element")
            if element:
                cur.execute("SELECT screen_id FROM screen WHERE flow_id = %s AND screen_order = %s",
                            (flow_id, element["screen_order"]))
                screen = cur.fetchone()
                if screen:
                    cur.execute(
                        "INSERT INTO interface_element (screen_id, selector_xpath, tag_name, text_content, attributes) "
                        "VALUES (%s, %s, %s, %s, %s) RETURNING interface_element_id",
                        (screen[0], element.get("selector_xpath"), element["tag_name"],
                         element.get("text_content"), json.dumps(element.get("attributes") or {})),
                    )
                    element_id = cur.fetchone()[0]
                    counts["elements"] += 1
            result = finding["finding"]
            cur.execute(
                "INSERT INTO finding (run_id, flow_id, requirement_id, interface_element_id, verdict, "
                "confidence_score, remediation_text, rationale) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (record["run_id"], flow_id, requirement_id, element_id, result["verdict"],
                 result.get("confidence_score"), result.get("remediation_text"), finding.get("rationale")),
            )
            counts["findings"] += 1
    conn.commit()
    return counts


def load_annotations(conn, csv_path: str | Path, flows: dict[str, Any]) -> int:
    """Store ANNOTATOR and ANNOTATION rows from the evaluator's annotation CSV."""
    added = 0
    with conn.cursor() as cur, open(csv_path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            flow_url = row["flow_url"].strip()
            if flow_url not in flows:
                raise SystemExit(f"Annotation for unknown flow {flow_url}.")
            business, flow, category = flows[flow_url]
            flow_id = ensure_flow(cur, start_url=flow_url, flow_type=flow.flow_type, business=business,
                                  screens=flow.screens, category=category)
            name = row["annotator"].strip()
            cur.execute("SELECT annotator_id FROM annotator WHERE name = %s", (name,))
            found = cur.fetchone()
            if found:
                annotator_id = found[0]
            else:
                cur.execute("INSERT INTO annotator (name) VALUES (%s) RETURNING annotator_id", (name,))
                annotator_id = cur.fetchone()[0]
            requirement_id = _requirement_id(cur, row["requirement_code"].strip())
            cur.execute(
                "INSERT INTO annotation (flow_id, req_id, annotator_id, label) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (flow_id, req_id, annotator_id) DO NOTHING",
                (flow_id, requirement_id, annotator_id, row["label"].strip()),
            )
            added += cur.rowcount
    conn.commit()
    return added


def save_evaluation(conn, name: str, metrics_path: str | Path) -> int:
    metrics = json.loads(Path(metrics_path).read_text(encoding="utf-8"))
    metrics.pop("judgments", None)  # per-pair rows stay in the CSV; keep the summary here
    with conn.cursor() as cur:
        cur.execute("INSERT INTO evaluation_run (run_name, metrics) VALUES (%s, %s) RETURNING evaluation_run_id",
                    (name, json.dumps(metrics)))
        new_id = cur.fetchone()[0]
    conn.commit()
    return new_id


def summary(conn) -> dict[str, int]:
    tables = ("business", "flow", "screen", "interface_element", "requirement", "clause",
              "pipeline_run", "finding", "annotator", "annotation", "evaluation_run")
    with conn.cursor() as cur:
        counts = {}
        for table in tables:
            cur.execute(f"SELECT count(*) FROM {table}")  # table names are fixed above
            counts[table] = cur.fetchone()[0]
    return counts


def _flows_from_bundles(bundles_path: str, captures_root: str) -> dict[str, Any]:
    from subguard.judge.bundle import load_bundles

    return {
        bundle.flow.source_url: (bundle.business, bundle.flow, None)
        for bundle in load_bundles(bundles_path, captures_root, skip_empty=True)
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="subguard-db", description=__doc__.splitlines()[0])
    parser.add_argument("--database-url", help="Defaults to DATABASE_URL in .env.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    catalog = sub.add_parser("load-catalog")
    catalog.add_argument("--catalog", default=str(Path(__file__).parents[3] / "data" / "requirement-clause-map.json"))
    for name in ("load-run", "load-annotations"):
        command = sub.add_parser(name)
        command.add_argument("--bundles", default="data/evaluation-bundles.json")
        command.add_argument("--captures-root", default="captures/comparison-set")
    sub.choices["load-run"].add_argument("--run", required=True, help="A judge output folder with run.json.")
    sub.choices["load-annotations"].add_argument("--annotations", required=True)
    evaluation = sub.add_parser("save-evaluation")
    evaluation.add_argument("--name", required=True)
    evaluation.add_argument("--metrics", required=True, help="JSON written by subguard-evaluate --json-out.")
    sub.add_parser("summary")
    args = parser.parse_args(argv)

    _load_dotenv()
    with connect(args.database_url) as conn:
        if args.command == "init":
            print("Tables created." if init_schema(conn) else "Tables already exist.")
        elif args.command == "load-catalog":
            requirements, clauses = load_catalog(conn, args.catalog)
            print(f"Added {requirements} requirement(s) and {clauses} clause(s).")
        elif args.command == "load-run":
            counts = load_run(conn, args.run, _flows_from_bundles(args.bundles, args.captures_root))
            print(f"Stored {counts['findings']} finding(s), {counts['elements']} element(s); "
                  f"{counts['skipped_existing']} already stored.")
        elif args.command == "load-annotations":
            added = load_annotations(conn, args.annotations, _flows_from_bundles(args.bundles, args.captures_root))
            print(f"Stored {added} new annotation(s).")
        elif args.command == "save-evaluation":
            print(f"Saved evaluation run {save_evaluation(conn, args.name, args.metrics)}.")
        else:
            for table, count in summary(conn).items():
                print(f"{table:18} {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
