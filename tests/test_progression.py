"""Progression generator: part reading, station layout, loads, tools and templates."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from strainforge import progression as P  # noqa: E402
from strainforge.builtin import clean_values  # noqa: E402
from strainforge.builtin import progression as BP  # noqa: E402

M10 = dict(BP.EXAMPLE)


def run(**kw):
    return BP.calculate(dict(M10, **kw))


def test_profile_round_trip_and_volume():
    segs = P.parse_profile("13hx7 21x2.5 10>8x2")
    assert P.format_profile(segs) == "13hx7 21x2.5 10>8x2"
    assert math.isclose(P.seg_volume(segs[0]), math.sqrt(3) / 2 * 169 * 7)
    assert math.isclose(P.seg_volume(segs[2]), math.pi * 2 * (100 + 80 + 64) / 12)


def test_m10_flange_bolt_layout():
    r = run()
    assert not r["warnings"]
    assert r["layout"] == ["extrude", "preform", "head", "trim"]
    vals = {v["label"]: v["value"] for v in r["values"]}
    assert vals["Wire Ø d0"] == 10  # the body, not the longer thread blank
    # cut-off length = blank volume / wire area
    assert math.isclose(vals["Cut-off length L0"], vals["Blank volume"] / (math.pi * 25))
    assert all(c["state"] == "ok" for c in r["checks"])


def test_spare_station_squares_and_too_few_combines():
    assert run(stations=5)["layout"][0] == "square"
    r = run(stations=3)
    assert r["layout"] == ["extrude+preform", "head", "trim"]
    r = run(stations=3, combine="no")
    assert r["warnings"] and next(c for c in r["checks"] if c["title"] == "Stations")["state"] == "bad"


def test_long_head_needs_more_blows_and_big_ratio_fails():
    r = run(profile="30x10 10x40", hexmethod="form")
    assert sum(o.count("preform") for o in r["layout"]) >= 2
    r = run(profile="40x10 10x40", stations=6)
    assert any(c["title"] == "Upset ratio" and c["state"] == "bad" for c in r["checks"])


def test_recess_and_trapped_extrusion():
    r = run(part_type="Socket head screw", profile="13x8 8x10 6.9x20", recess="hex", rd=6, rdepth=4, stations=5)
    assert "recess" in r["layout"] and not r["warnings"]
    r = run(profile="12x20 10x30 6x15", stations=3)
    assert "extrude2" in r["layout"]


def test_template_reuses_non_perishable_tools():
    tpl = dict(run()["template"], name="M10", id="t1")
    r = run(profile="16hx8.5 26x3 12x15 10.7x35", tpl=json.dumps(tpl))
    assert r["layout"] == tpl["layout"]
    rows = r["tables"][1]["rows"]
    reused = [x for x in rows if x[4] == "Reuse"]
    assert reused and all(x[3] == "Non-perishable" for x in reused)
    assert any(x[1] == "Die case" for x in reused)
    # the same part from its own template reuses everything
    r = run(tpl=json.dumps(tpl))
    assert all(x[4] == "Reuse" for x in r["tables"][1]["rows"])


def test_template_with_different_operations_is_not_forced():
    tpl = dict(run()["template"], name="M10", id="t1")
    r = run(profile="12x20 10x30", tpl=json.dumps(tpl))
    assert any(c["title"] == "Template layout" for c in r["checks"])


def test_bad_template_json_is_ignored():
    assert P.read_template("{not json") is None
    assert P.read_template(json.dumps({"layout": ["rm -rf"]})) is None
    assert not run(tpl='{"layout": 5}')["warnings"]


def test_long_profile_survives_cleaning():
    long = " ".join(["10x1"] * 30)
    assert clean_values(BP.TOOL, {"profile": long, "junk": 1})["profile"] == long


def _dxf(lines, extra=()):
    out = ["0", "SECTION", "2", "ENTITIES"]
    for a, b in zip(lines, lines[1:]):
        out += ["0", "LINE", "8", "0", "10", str(a[0]), "20", str(a[1]), "11", str(b[0]), "21", str(b[1])]
    out += list(extra) + ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out)


def test_dxf_half_section_and_full_outline():
    half = [(0, 0), (0, 10), (5, 10), (5, 5), (40, 5), (40, 0)]
    assert P.import_drawing("a.dxf", _dxf(half))["profile"] == "20x5 10x35"
    # shank first and mirrored around the axis: read as a full outline and turned head-up
    full = [(0, -5), (35, -5), (35, -10), (40, -10), (40, 10), (35, 10), (35, 5), (0, 5), (0, -5)]
    assert P.import_drawing("b.dxf", _dxf(full))["profile"] == "20x5 10x35"


def test_dxf_vertical_polyline_and_csv():
    lw = ["0", "LWPOLYLINE", "8", "0", "70", "0"] + sum([["10", str(x), "20", str(y)] for x, y in
                                                          [(0, 0), (6, 0), (6, -4), (4, -4), (4, -30), (0, -30)]], [])
    txt = "\n".join(["0", "SECTION", "2", "ENTITIES"] + lw + ["0", "ENDSEC", "0", "EOF"])
    assert P.import_drawing("c.dxf", txt)["profile"] == "12x4 8x26"
    assert P.import_drawing("p.csv", "13,hex,7\n10,40\n")["profile"] == "13hx7 10x40"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
