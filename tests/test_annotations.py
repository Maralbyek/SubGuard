"""Converter from the guideline's §9 labelling sheets to scoring input."""

from subguard.evaluator.annotations import main

HEADER = "flow_id,business,tier_call,row_id,label,not_captured,screen_no,element_or_quote,notes,annotator,date\n"


def _sheet(tmp_path, name, rows):
    path = tmp_path / f"{name}.csv"
    path.write_text(HEADER + "".join(
        f"{f},B,{t},{r},{l},{nc},1,q,,{name},10 Dec\n" for f, t, r, l, nc in rows), encoding="utf-8")
    return path


GOOD = [("sooka", "tier-2", "T2-01", "PARTIAL", ""), ("sooka", "tier-2", "T2-16", "", "yes"),
        ("viu", "tier-2", "T2-01", "MET", "")]


def test_good_sheets_convert_and_drop_practice(tmp_path, capsys):
    out = tmp_path / "a.csv"
    tiers = tmp_path / "t.csv"
    status = main(["--sheet", str(_sheet(tmp_path, "khalid", GOOD)), "--sheet",
                   str(_sheet(tmp_path, "mk", GOOD)), "--out-annotations", str(out),
                   "--out-tier-calls", str(tiers)])
    assert status == 0
    lines = out.read_text().splitlines()
    assert "bundle:sooka,T2-16,khalid,NC" in lines and not any("viu" in line for line in lines)
    assert tiers.read_text().splitlines() == ["flow_id,tier_call", "sooka,tier-2"]


def test_label_with_not_captured_and_uneven_rows_are_refused(tmp_path, capsys):
    bad = [("sooka", "tier-2", "T2-01", "MET", "yes")]
    status = main(["--sheet", str(_sheet(tmp_path, "khalid", bad)), "--sheet",
                   str(_sheet(tmp_path, "mk", GOOD)), "--out-annotations", str(tmp_path / "a.csv")])
    err = capsys.readouterr().err
    assert status == 1 and "leave label blank" in err and "mk's sheet only" in err
    assert not (tmp_path / "a.csv").exists()


def test_tier_1_row_for_a_tier_2_call_is_refused(tmp_path, capsys):
    bad = GOOD + [("sooka", "tier-2", "T1-03", "MET", "")]
    status = main(["--sheet", str(_sheet(tmp_path, "khalid", bad)), "--sheet",
                   str(_sheet(tmp_path, "mk", bad)), "--out-annotations", str(tmp_path / "a.csv")])
    assert status == 1 and "has Tier 1 row T1-03" in capsys.readouterr().err


def test_tier_call_disagreement_blocks_only_the_tier_file(tmp_path, capsys):
    other = [(f, "tier-1" if f == "sooka" else t, r, l, nc) for f, t, r, l, nc in GOOD]
    tiers = tmp_path / "t.csv"
    status = main(["--sheet", str(_sheet(tmp_path, "khalid", GOOD)), "--sheet",
                   str(_sheet(tmp_path, "mk", other)), "--out-annotations", str(tmp_path / "a.csv"),
                   "--out-tier-calls", str(tiers)])
    out = capsys.readouterr().out
    assert status == 0 and "0 of 1 flows match" in out and not tiers.exists()
