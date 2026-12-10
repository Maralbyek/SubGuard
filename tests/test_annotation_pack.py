"""The annotators' pack shows evidence only, in judge order, and a blank sheet."""

import csv
import importlib.util
import json
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("pack", ROOT / "scripts" / "make_annotation_pack.py")
pack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pack)


def _capture(root, name, flow_type, text):
    screen = root / name / "screen-001"
    screen.mkdir(parents=True)
    (screen / "dom.html").write_text("<p>x</p>")
    (screen / "visible-text.txt").write_text(text, encoding="utf-8")
    Image.new("RGB", (10, 10)).save(screen / "screenshot.png")
    (root / name / "manifest.json").write_text(json.dumps({
        "source_url": "https://x.test", "flow_type": flow_type, "output_dir": str(root / name),
        "screens": [{"order": 1, "url": f"https://x.test/{name}", "dom_path": str(screen / "dom.html"),
                     "visible_text_path": str(screen / "visible-text.txt"),
                     "screenshot_path": str(screen / "screenshot.png")}]}))


def test_pack_for_sooka_orders_screens_marks_nc_and_has_no_verdicts(tmp_path):
    captures = tmp_path / "cap"
    _capture(captures, "06-sooka-cancel", "cancellation",
             "Performing security verification. This website uses a security service to protect.")
    _capture(captures, "06-sooka-signup", "sign-up",
             "Plans RM29.60 a month. All prices displayed are exclusive of 8% tax.")
    out = tmp_path / "pack"
    pack.build({"sooka"}, captures, out)
    page = (out / "sooka.html").read_text(encoding="utf-8")
    assert page.index("Screen 1") < page.index("Not usable")
    assert "data:image/png;base64," in page and "exclusive of 8% tax" in page and "verdict" not in page.lower().replace("no subguard verdicts", "")
    rows = list(csv.DictReader(open(out / "blank-sheet.csv", encoding="utf-8")))
    assert len(rows) == 22 and rows[0]["label"] == "" and rows[0]["flow_id"] == "sooka"


def test_sign_up_only_flows_leave_out_cancellation_rows(tmp_path):
    captures = tmp_path / "cap"
    _capture(captures, "09-netflix-signup", "sign-up", "Netflix plans from RM 19.90 a month. Cancel anytime online.")
    pack.build({"netflix"}, captures, tmp_path / "pack")
    rows = {r["row_id"] for r in csv.DictReader(open(tmp_path / "pack" / "blank-sheet.csv", encoding="utf-8"))}
    assert len(rows) == 19 and not rows & {"T1-02", "T1-07", "T2-05"}
