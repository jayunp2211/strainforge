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


def _dxf(lines, poly=False, units=4):
    import io

    import ezdxf
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = units
    msp = doc.modelspace()
    if poly:
        msp.add_lwpolyline(lines)
    else:
        for a, b in zip(lines, lines[1:]):
            msp.add_line(a, b)
    s = io.StringIO()
    doc.write(s)
    return s.getvalue()


def test_dxf_half_section_and_full_outline():
    half = [(0, 0), (0, 10), (5, 10), (5, 5), (40, 5), (40, 0)]
    assert P.import_drawing("a.dxf", _dxf(half))["profile"] == "20x5 10x35"
    # shank first and mirrored around the axis: read as a full outline and turned head-up
    full = [(0, -5), (35, -5), (35, -10), (40, -10), (40, 10), (35, 10), (35, 5), (0, 5), (0, -5)]
    assert P.import_drawing("b.dxf", _dxf(full))["profile"] == "20x5 10x35"


def test_dxf_vertical_polyline_and_csv():
    txt = _dxf([(0, 0), (6, 0), (6, -4), (4, -4), (4, -30), (0, -30)], poly=True)
    assert P.import_drawing("c.dxf", txt)["profile"] == "12x4 8x26"
    inch = P.import_drawing("i.dxf", _dxf([(0, 0), (0, 0.5), (0.25, 0.5), (0.25, 0.2), (2, 0.2), (2, 0)], units=1))
    assert inch["profile"] == "25.4x6.35 10.16x44.45"
    assert P.import_drawing("p.csv", "13,hex,7\n10,40\n")["profile"] == "13hx7 10x40"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")


def test_dxf_sheet_with_frame_dims_and_end_view():
    import io
    import math

    import ezdxf
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.layers.add("CL", linetype="CENTER")
    msp = doc.modelspace()
    msp.add_lwpolyline([(-50, -80), (250, -80), (250, 120), (-50, 120)], close=True)  # sheet frame
    msp.add_lwpolyline([(150, -80), (250, -80), (250, -40), (150, -40)], close=True)  # title block
    msp.add_text("PART 123", dxfattribs={"height": 3}).set_placement((155, -55))
    prof, z, top = [(15, 7), (21, 2.5), (10, 12), (8.9, 28)], 0.0, [(0, 0)]
    for d, l in prof:
        top += [(z, d / 2), (z + l, d / 2)]
        z += l
    top.append((z, 0))
    msp.add_lwpolyline(top)
    msp.add_lwpolyline([(x, -y) for x, y in top])
    msp.add_line((-5, 0), (z + 5, 0), dxfattribs={"layer": "CL"})
    msp.add_linear_dim(base=(0, 30), p1=(0, 10), p2=(z, 5)).render()
    msp.add_lwpolyline([(-25 + 7.5 * math.cos(math.radians(60 * k)), 60 + 7.5 * math.sin(math.radians(60 * k)))
                        for k in range(6)], close=True)  # end view
    msp.add_circle((-25, 60), 10.5)
    buf = io.BytesIO()
    s = io.StringIO()
    doc.write(s)
    r = P.import_drawing("sheet.dxf", s.getvalue())
    assert r["profile"] == "15x7 21x2.5 10x12 8.9x28"
    doc2 = ezdxf.new("R2010")
    doc2.modelspace().add_lwpolyline(top)
    doc2.modelspace().add_lwpolyline([(x, -y) for x, y in top])
    doc2.write(buf, fmt="bin")
    assert P.import_drawing("bin.dxf", buf.getvalue())["profile"] == "15x7 21x2.5 10x12 8.9x28"


def test_step_models():
    import pathlib
    here = pathlib.Path(__file__).parent / "data"
    bolt = P.import_drawing("bolt.step", (here / "bolt.step").read_bytes())
    assert bolt["profile"] == "13hx7 21x2.5 10x12 8.9x27.2 8.9>7.3x0.8"
    pin = P.import_drawing("pin.stp", (here / "pin.step").read_bytes())
    assert pin["profile"] == "16x10 16>10x4 10x26"


def test_dwg_is_refused_with_a_way_out():
    import pytest
    with pytest.raises(ValueError, match="DXF"):
        P.import_drawing("part.dwg", b"AC1032\x00\x00binary")


def test_trim_station_and_finish_trim():
    r = run(stations=6, trim_at="5,6")
    assert r["layout"][4:] == ["trim", "trim2"] and r["verdict"]["ok"]
    r = run(stations=6, trim_at="6")
    assert r["layout"][-1] == "trim" and r["layout"].count("trim") == 1


def test_says_no_when_not_possible():
    for kw in ({"stations": 2}, {"stations": 6, "trim_at": "2"}, {"stations": 4, "trim_at": "7"}, {"d0": 6},
               {"capacity": 100}):
        r = run(**kw)
        assert r["verdict"]["ok"] is False and r["verdict"]["reasons"], kw
        assert r["kpis"][0]["text"] == "No"
    assert run()["verdict"]["ok"]


def test_workspace_material_values_are_used():
    a, b = run(material="Mine", mat_C=900, mat_n=0.2), run()
    assert a["kpis"][0]["value"] > b["kpis"][0]["value"]
    assert "C 900" in a["auto"]["hints"]["material"]


def test_station_links_open_the_force_calculator():
    links = [l for row in run()["tables"][0]["rows"] if isinstance(row[-1], list) for l in row[-1]]
    assert links and all(l["href"].startswith("/calculator?") and "p=" in l["href"] for l in links)


def test_octagon_nut_step_reads_flats_and_hole():
    data = (Path(__file__).parent / "data" / "nut8.step").read_bytes()
    out = P.import_drawing("nut8.step", data)
    segs = P.parse_profile(out["profile"])
    poly = [s for s in segs if s.get("hex")]
    assert poly and poly[0].get("sides") == 8 and abs(poly[0]["d"] - 27.79) < 0.05
    assert abs(out["bore"] - 13.1) < 0.05
    assert P.format_profile(segs) == out["profile"]


def test_nut_progression_upset_form_pierce():
    prof = "26.269>30.08x1.1 27.79p8x9.7 28.369x0.7 21.4x2.969 14.977>21.137x0.127"
    for n, ops in ((3, ["nupset", "nform+nfinish", "pierce"]), (4, ["nupset", "nform", "nfinish", "pierce"])):
        r = run(part_type="Nut", profile=prof, bore=13.1, stations=n, trim_at="")
        assert r["layout"] == ops and r["verdict"]["ok"]
    r = run(part_type="Nut", profile=prof, bore=13.1, stations=2, trim_at="")
    assert not r["verdict"]["ok"]
    # spare stations are shown as one "not needed" row, not as empty stations
    r = run(part_type="Nut", profile=prof, bore=13.1, stations=6, trim_at="", d0=24)
    assert r["layout"][-1] == "pierce"


def test_short_head_gets_no_needless_preform():
    r = run(profile="16x3 10x30", stations=5, trim_at="")
    assert "preform" not in r["layout"]
    assert any("Not needed" in str(row[1]) for row in r["tables"][0]["rows"])
