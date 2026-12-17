"""Progression generator: the station-by-station forming plan for a headed or stepped part.

The page asks a few questions step by step (the part, material and wire, how many stations,
and optionally a template from an earlier part of the same type), then shows the stations,
the loads and the tool list. The engine lives in strainforge/progression.py.
"""
from __future__ import annotations

import json
from urllib.parse import urlencode

from .. import progression as P
from ..calc import DEFAULT_MATERIALS
from ..drawings import Sk

MATS = {m["name"]: m for m in DEFAULT_MATERIALS}
PART_TYPES = ["Nut", "Hex head bolt", "Hex flange bolt", "Socket head screw", "Recess head screw", "Rivet or headed pin",
              "Stepped shaft (no head)", "Other"]

INPUTS = [
    {"key": "part_type", "label": "Type of part", "kind": "select", "options": PART_TYPES, "group": "part",
     "hint": "Templates are grouped by type, so a later part of the same type can start from this one"},
    {"key": "profile", "label": "Final part, head end first", "kind": "profile", "group": "part", "maxlen": 600,
     "hint": "Check the drawing above the list: segment numbers match the rows"},
    {"key": "bore", "label": "Hole through the part", "unit": "mm", "group": "part", "placeholder": "none",
     "hint": "For a nut or any pierced part: the hole Ø after piercing. Read from a STEP model when it has one"},
    {"key": "hexmethod", "label": "Hex made by", "kind": "select", "group": "part",
     "options": [{"value": "trim", "label": "Trimming (upset round, then trim)"}, {"value": "form", "label": "Forming in the die (no trim)"}],
     "hint": "Only used when the part has a hex segment"},
    {"key": "recess", "label": "Recess in the head", "kind": "select", "group": "part",
     "options": [{"value": "none", "label": "None"}, {"value": "hex", "label": "Hex socket"},
                 {"value": "round", "label": "Cross, star or round (equivalent Ø)"}]},
    {"key": "rd", "label": "Recess size", "unit": "mm", "group": "part", "hint": "Across flats for a hex socket, otherwise the equivalent diameter"},
    {"key": "rdepth", "label": "Recess depth", "unit": "mm", "group": "part"},
    {"key": "d0", "label": "Wire Ø you run now", "unit": "mm", "group": "mat", "placeholder": "auto",
     "hint": "Enter the wire you already use for this part. Leave it empty to have it worked out (the body diameter)"},
    {"key": "material", "label": "Material", "kind": "material", "group": "mat", "dynHint": True, "maxlen": 80,
     "hint": "Your workspace's own materials are listed first"},
    {"key": "mat_C", "label": "Material C", "kind": "hidden", "group": "mat"},
    {"key": "mat_n", "label": "Material n", "kind": "hidden", "group": "mat"},
    {"key": "mat_Rm", "label": "Material Rm", "kind": "hidden", "group": "mat"},
    {"key": "phi0", "label": "Wire pre-strain φ0", "unit": "", "group": "mat", "hint": "From drawing the wire (0.05 if unknown)"},
    {"key": "mu", "label": "Friction µ", "unit": "", "group": "mat", "hint": "0.1 for phosphated and soaped wire"},
    {"key": "stations", "label": "Stations wanted", "unit": "", "group": "st", "dynHint": True,
     "hint": "Forming dies on the header, not counting the cut-off"},
    {"key": "trim_at", "label": "Trimming station", "kind": "stationlist", "group": "st", "maxlen": 20,
     "hint": "Which station trims the hex on your header: 6, or 5,6 for a trim and a finish trim. Empty: the last station"},
    {"key": "square", "label": "Square the ends first", "kind": "select", "group": "st",
     "options": [{"value": "auto", "label": "If a station is free"}, {"value": "yes", "label": "Always"}, {"value": "no", "label": "No"}]},
    {"key": "combine", "label": "Combine operations to fit", "kind": "select", "group": "st",
     "options": [{"value": "yes", "label": "Yes, when there are too few stations"}, {"value": "no", "label": "No, one operation per station"}]},
    {"key": "capacity", "label": "Header capacity", "unit": "kN", "group": "st", "placeholder": "optional",
     "hint": "Total press force of the machine, to check the sum of the station loads"},
    {"key": "s_free", "label": "Free upset ratio per blow", "unit": "", "group": "lim", "hint": "Unsupported length / Ø (2.3)"},
    {"key": "s_guided", "label": "Guided preform ratio", "unit": "", "group": "lim", "hint": "Stock length / Ø a cone preform can gather (4.5)"},
    {"key": "phi_open", "label": "Open extrusion limit φ", "unit": "", "group": "lim", "hint": "Without trapping the wire (0.35)"},
    {"key": "phi_trap", "label": "Trapped extrusion limit φ", "unit": "", "group": "lim", "hint": "Per station (1.2)"},
    {"key": "xi_max", "label": "Head surface expansion limit", "unit": "%", "group": "lim", "hint": "Free edge cracking limit (75 %)"},
    {"key": "tpl", "label": "Start from", "kind": "template", "group": "tpl", "maxlen": 20000, "noUrl": True,
     "hint": "A template keeps its station layout and reuses its non-perishable tools where the new sizes fit"},
]
EXAMPLE = {"part_type": "Hex flange bolt", "profile": "13hx7 21x2.5 10x12 8.9x28", "hexmethod": "trim", "recess": "none",
           "bore": None, "rd": None, "rdepth": None, "material": "23B2", "mat_C": None, "mat_n": None, "mat_Rm": None, "d0": None, "phi0": 0.05, "mu": 0.1, "stations": 4, "trim_at": "",
           "square": "auto", "combine": "yes", "capacity": None, "s_free": 2.3, "s_guided": 4.5, "phi_open": 0.35,
           "phi_trap": 1.2, "xi_max": 75, "tpl": ""}
GROUPS = [
    {"key": "part", "title": "Final part"},
    {"key": "mat", "title": "Material and wire"},
    {"key": "st", "title": "Stations"},
    {"key": "lim", "title": "Forming limits", "drawer": True},
    {"key": "tpl", "title": "Template"},
]
STEPS = [
    {"title": "Final part", "groups": ["part"], "q": "What does the finished part look like?"},
    {"title": "Material and wire", "groups": ["mat"], "q": "What is it made of?"},
    {"title": "Stations", "groups": ["st", "lim"], "q": "How many stations do you want to use?"},
    {"title": "Template", "groups": ["tpl"], "q": "Start from a template of the same type of part?"},
]
EQUATIONS = [
    "V = Σ segment volumes ;  L0 = V / (π·d0²/4)   (cut-off length, trim scrap included)",
    "Upset ratio s = h0 / d0 ;  1 blow if s ≤ 2.3, 2 if ≤ 4.5, 3 if ≤ 6.5, else 4",
    "Preform: s_k = s0 · (s_end / s0)^t_k ;  D_k = d0 · (s0 / s_k)^⅓ ;  H_k = V_head / (π·D_k²/4)",
    "Upset: φ = ln(h0 / h1) ;  kf1 = C · (φ + φ0)ⁿ ;  F = kf1 · π·D²/4 · [1 + µ/3 · D/h] / 1000",
    "a = C · [(φ+φ0)ⁿ⁺¹ − φ0ⁿ⁺¹] / (n+1) ;  W = V · a · [1 + µ/6 · (d0/h0 + d1/h1)] · 10⁻⁶",
    "ξ = (1 − d²/D²) · 100   (free surface expansion of the head)",
    "Extrusion: φ = ln(d1²/d2²) ;  p = a · [1 + 2µ / sin 2α + ⅔ · α / φ] ;  F = π·d1²/4 · p / 1000   (α = 15°)",
    "Trapped extrusion adds p' = (p − kf0) · (e^(4µ·H0/d1) − 1)",
    "Recess: φ = ln(d2² / (d2² − d1²)) ;  K1 = 0.7 / (φ+φ0+0.05) + 1.3 ;  F = π·d2²/4 · a · K1 / 1000",
    "Trim: kf = C · 0.8ⁿ ;  deq = 12 · tan 30° · (SW/2) / π ;  F = (π·d0²/4 − π·deq²/4) · kf / 1000",
]
NOTES = [
    ("Wire and blank.", "The wire is the body diameter of the part unless you enter one. The blank volume is the part volume, "
     "less the recess, plus the scrap of a trimmed hex. Cut-off length = blank volume / wire area."),
    ("Head and shank.", "Everything from the head end down to the last segment wider than the wire is the head and is upset. "
     "Below it the shank keeps the wire diameter or is forward extruded."),
    ("Upsetting blows.", "The upset ratio s = stock length / wire Ø sets the blows: one free blow up to 2.3, a cone preform up to "
     "4.5, more preforms beyond. Preforms spread the ratio evenly in log scale, so each blow does a similar share."),
    ("Extrusion.", "A reduction up to φ 0.35 is extruded open; up to 1.2 trapped; above that in two trapped passes."),
    ("Station layout.", "Operations go in the order square, extrude, preform, head, recess, trim. With too few stations the "
     "extrusion joins the first upsetting blow and a recess joins the head. With spare stations the ends are squared first "
     "and an extra preform lowers the strain per blow."),
    ("Perishable and non-perishable tools.", "Perishable tools touch the part and change with its size: die and punch inserts, "
     "recess pins, the cut-off quill and knife, trim dies and punches. Non-perishable tools carry them: die and punch cases, "
     "backups and spacers, trim die holders and standard kickout pins."),
    ("Templates.", "A template stores the station layout, the preform spread and the tool set of a part. A new size started "
     "from it keeps the layout when the same operations are needed and reuses each non-perishable tool when it still fits: "
     "a case when the new insert fits its bore, a kickout pin when it is 50 to 85 % of the shank end. Insert ODs are then "
     "kept at the template's size so the cases carry over."),
    ("Loads.", "Station loads use the force calculator's equations with the strain carried over from the earlier stations. "
     "Check critical stations in the force calculator or by simulation."),
]
SHORT = {"square": "Square", "extrude": "Extrude", "extrude2": "Extrude 2", "preform": "Preform", "head": "Head",
         "recess": "Recess", "trim": "Trim", "trim2": "Finish trim", "idle": "Not used",
         "nsquare": "Square", "nupset": "Upset", "nform": "Form", "nform2": "Form 2", "nfinish": "Finish", "pierce": "Pierce"}


def _num(v, lo=None, hi=None):
    return P._num(v, None, lo, hi)


def _material(values: dict) -> dict:
    """The material: the page sends C, n and Rm with the name (so a workspace's own materials work);
    a bare name is looked up in the standard list."""
    name = str(values.get("material") or "")[:80]
    C, n, Rm = _num(values.get("mat_C"), 10, 1e5), _num(values.get("mat_n"), 0, 1), _num(values.get("mat_Rm"), 10, 1e5)
    if C and n is not None:
        return {"name": name or "Custom", "C": C, "n": n, "Rm": Rm}
    if name in MATS:
        return dict(MATS[name])
    return dict(MATS["23B2"], note=f"“{name}” isn't in the standard list: 23B2 used" if name else "")


def calculate(values: dict) -> dict:
    out = {"kpis": [], "values": [], "checks": [], "steps": [], "equations": EQUATIONS, "warnings": [],
           "figures": [], "tables": [], "auto": {"hints": {}}}
    md = _material(values)
    out["auto"]["hints"]["material"] = f"C {md['C']:,.0f} N/mm², n {md['n']:g}" + (f", Rm {md['Rm']:,.0f} N/mm²" if md.get("Rm") else "")
    if md.get("note"):
        out["auto"]["hints"]["material"] += ". " + md["note"]
    try:
        part = P.parse_profile(values.get("profile"))
    except ValueError as e:
        out["warnings"].append(str(e))
        out["figures"] = [_empty("Progression"), _empty("Tooling"), _empty("Final part")]
        return out
    if not part:
        out["warnings"].append("Describe the final part: upload a drawing or type the segments from the head down")
        out["figures"] = [_empty("Progression"), _empty("Tooling"), _empty("Final part")]
        return out
    tpl = P.read_template(values.get("tpl"))
    limits = {k: _num(values.get(k), 0.01, 100) for k in P.LIMITS}
    limits = {k: v for k, v in limits.items() if v is not None}
    stations = int(_num(values.get("stations"), 1, 12) or 4)
    m = P.Mat(md["C"], md["n"], md.get("Rm"), _num(values.get("phi0"), 0, 1) or 0.05)
    mu = _num(values.get("mu"), 0, 0.5)
    mu = 0.1 if mu is None else mu
    recess = values.get("recess") if values.get("recess") in ("none", "hex", "round") else "none"
    rd, rdepth = _num(values.get("rd"), 0.1, 200), _num(values.get("rdepth"), 0.1, 200)
    bore = _num(values.get("bore"), 0.5, 200)
    if bore:
        r = P.generate_nut(part, mat=m, bore=bore, d0=_num(values.get("d0"), 0.5, 200), stations=stations, mu=mu,
                           limits=limits, template=tpl)
        if str(values.get("trim_at") or "").strip():
            r["notes"].append("A pierced part has its flats formed in the die, so the trimming station isn't used.")
    else:
        r = P.generate(part, mat=m, d0=_num(values.get("d0"), 0.5, 200), stations=stations, mu=mu,
                   square=values.get("square") if values.get("square") in ("auto", "yes", "no") else "auto",
                   combine="no" if values.get("combine") == "no" else "yes",
                   hexmethod="form" if values.get("hexmethod") == "form" else "trim",
                   recess=recess, rd=rd, rdepth=rdepth, limits=limits, template=tpl,
                   trim_at=P.parse_stations(values.get("trim_at"), stations))
    L = r["L"]
    out["auto"]["d0"] = r["d0_auto"]
    out["auto"]["hints"]["stations"] = (f"This part needs at least {r['n_min']} station{'s' if r['n_min'] != 1 else ''}"
                                        + (f" ({r['n_min_strict']} with one operation per station)" if r['n_min_strict'] != r['n_min'] else "")
                                        + (f". The template uses {len(r['layout'])}." if r["tpl_used"] else "."))
    used = [s for s in r["stations"] if s["op"] != "idle"]
    total_F = sum(s["F"] for s in r["stations"])
    total_W = sum(s["W"] for s in r["stations"])
    tools = r["tools"]
    np_tools = [t for t in tools if not t["perishable"]]
    reused = [t for t in tools if t["status"] == "reuse"]
    np_reused = [t for t in np_tools if t["status"] == "reuse"]

    # ---- checks
    def chk(state, title, desc, value, limit):
        out["checks"].append({"state": state, "title": title, "desc": desc, "value": value, "limit": limit})

    asked = int(_num(values.get("stations"), 1, 12) or 4)
    n_layout = len(r["layout"])
    chk("ok" if n_layout <= asked or r["tpl_used"] else "bad", "Stations",
        "Stations the plan needs against the stations you asked for.", f"{n_layout} needed",
        f"≤ {asked}" + (" (template)" if r["tpl_used"] else ""))
    if r["tpl_used"] and n_layout != asked:
        chk("warn", "Template stations", f"The template “{tpl['name']}” uses {n_layout} stations; its layout is kept.",
            f"{n_layout}", f"{asked} asked")
    out["checks"] += r["checks"]
    if r["head"]:
        chk("ok" if r["s0"] <= L["s_guided"] + 2.0 else "bad", "Upset ratio",
            "Stock length gathered into the head / wire Ø. Above about 6.5 use a larger wire and extrude the shank.",
            f"s = {P.g(r['s0'], 2)}", f"≤ {P.g(L['s_guided'] + 2.0, 2)}")
    n_pre = sum(o.split("+").count("preform") for o in r["layout"])
    for st in used:
        ops = st["op"].split("+")
        if ("preform" in ops or "head" in ops) and st["s"] is not None:
            last = "preform" not in ops
            if last:
                lim = L["s_free"]
            elif st["n"] == _first_upset(r) and n_pre >= 2:
                lim = L["s_guided"] + 2.0  # first of several preforms: stock gathered while supported in the die
            else:
                lim = L["s_guided"]
            chk("ok" if st["s"] <= lim + 1e-9 else "bad", f"Station {st['n']} stock ratio",
                ("Free upsetting: unsupported stock length / Ø." if last else "Cone preform: stock guided in the punch, length / Ø."),
                f"{P.g(st['s'], 2)}", f"≤ {P.g(lim, 2)}")
            if st.get("xi") is not None:
                chk("ok" if st["xi"] <= L["xi_max"] + 1e-9 else "warn", f"Station {st['n']} head edge",
                    "Free surface expansion ξ of the upset diameter (edge cracking).", f"{st['xi']:.0f} %", f"≤ {L['xi_max']:.0f} %")
    if r["n_ext"]:
        lim = L["phi_trap"] * (2 if r["ext_mode"] == "two" else 1)
        chk("ok" if r["phi_ext"] <= lim + 1e-9 else "bad", "Shank extrusion",
            f"Forward extrusion of the shank, {'open' if r['ext_mode'] == 'open' else 'trapped'}"
            + (" in two passes" if r["ext_mode"] == "two" else "") + ".", f"φ = {r['phi_ext']:.3f}", f"≤ {P.g(lim, 2)}")
    if r["rec"]:
        Hh = sum(s["l"] for s in r["head"])
        bottom = Hh - r["rec"]["depth"]
        chk("ok" if bottom >= 0.3 * r["rec"]["d"] else "bad", "Material under the recess",
            "Head height left under the recess, at least 0.3 × the recess size.", f"{P.g(bottom, 2)} mm",
            f"≥ {P.g(0.3 * r['rec']['d'], 2)} mm")
        if "head+recess" in r["layout"] and r["rec"]["depth"] > 0.6 * r["rec"]["d"]:
            chk("warn", "Recess with the head", "A deep recess formed in the heading blow; a separate station is safer.",
                f"depth {P.g(r['rec']['depth'], 2)} mm", f"≤ {P.g(0.6 * r['rec']['d'], 2)} mm")
    elif values.get("recess") in ("hex", "round"):
        chk("warn", "Recess", "Enter the recess size and depth to include it.", "not set", "size and depth")
    cap = _num(values.get("capacity"), 1, 1e6)
    if cap:
        chk("ok" if total_F <= cap else "bad", "Header capacity", "Sum of all station loads against the machine.",
            f"{total_F:,.0f} kN", f"≤ {cap:,.0f} kN")
    if r["has_hex"] and not r["trim"]:
        chk("warn", "Formed hex", "Corner filling of a hex formed in a closed die raises the load (factor 1.25 used).",
            "formed", "trimmed is lighter")
    # ---- can it be done at all? Say no plainly, with the reasons and what would make it work.
    reasons = list(r["impossible"])
    covered = {"Stations", "Upset ratio", "Shank extrusion"} if reasons else set()
    upset_out = any(x.startswith("The head needs an upset ratio") for x in reasons)
    reasons += [f"{c['title']}: {c['value']}, limit {c['limit']}" for c in out["checks"]
                if c["state"] == "bad" and c["title"] not in covered and not (upset_out and c["title"].endswith("stock ratio"))]
    fixes = []
    if any(("stations" in x and "available" in x) or "leaves only" in x for x in r["impossible"]) or \
            any(c["title"] == "Stations" and c["state"] == "bad" for c in out["checks"]):
        n_form = len([o for o in r["layout"] if o.split("+")[0] not in ("trim", "trim2", "idle", "square")])
        if r["trim"]:
            fixes.append(f"Trim at station {n_form + 1} or later, or use a header with more stations")
        else:
            fixes.append(f"Use at least {r['n_min']} stations")
        if values.get("combine") == "no":
            fixes.append("Allow operations to be combined")
    if any("trimming is set at station" in x.lower() for x in r["impossible"]):
        fixes.append("Name a trimming station within the header's stations")
    if any(x.startswith("The head needs an upset ratio") for x in r["impossible"]) or \
            any(c["title"].endswith("stock ratio") and c["state"] == "bad" for c in out["checks"]):
        fixes.append(f"Use a larger wire than Ø{P.g(r['d0'], 2)} mm so less stock is gathered into the head, "
                     "and extrude the shank down, or add a station for one more preform blow")
    if any("trapped extrusions" in x for x in r["impossible"]):
        fixes.append("Use a smaller wire so the shank needs less reduction")
    if any(c["title"] == "Header capacity" and c["state"] == "bad" for c in out["checks"]):
        fixes.append("Use a header with more press force")
    if any(c["title"] == "Material under the recess" and c["state"] == "bad" for c in out["checks"]):
        fixes.append("Make the recess shallower or the head taller")
    if reasons:
        out["verdict"] = {"ok": False, "title": "No: this progression isn't possible as asked",
                          "reasons": reasons, "fixes": fixes}
        out["warnings"] = ["Not possible: " + reasons[0]]
    else:
        out["verdict"] = {"ok": True, "title": f"Yes: this part can be made in {len(used)} station"
                                               f"{'s' if len(used) != 1 else ''}"}

    # ---- results
    out["kpis"] = [
        {"label": "Possible?", "text": "No", "sub": "See the reasons below", "main": True} if reasons else
        {"label": "Peak station load", "value": r["peak"], "unit": "kN", "sub": "Highest single station", "main": True},
        {"label": "Stations", "text": f"{len(used)} of {n_layout}", "sub": " · ".join(SHORT[s["op"].split('+')[0]] for s in used)[:80]},
        {"label": "Cut-off length", "value": r["L0"], "unit": "mm", "sub": f"Wire Ø{P.g(r['d0'], 2)} mm"},
        {"label": "Tools reused", "text": (f"{len(np_reused)} of {len(np_tools)}" if tpl else "—"),
         "sub": (f"Non-perishable, from “{tpl['name']}”" + (f" (+{len(reused) - len(np_reused)} perishable same size)" if len(reused) > len(np_reused) else ""))
         if tpl else "Pick a template to reuse tools"},
    ]
    out["values"] = [
        {"label": "Part volume", "value": r["V_part"], "unit": "mm³"},
        {"label": "Blank volume", "value": r["V_blank"], "unit": "mm³", "note": "less recess, plus trim scrap" if (r["rec"] or r["scrap"]) else "", "key": True},
        {"label": "Wire Ø d0", "value": r["d0"], "unit": "mm", "note": "your value" if _num(values.get("d0"), 0.5, 200) else "body diameter", "key": True},
        {"label": "Cut-off length L0", "value": r["L0"], "unit": "mm", "key": True},
        {"label": "Head volume", "value": r["V_head"], "unit": "mm³"},
        {"label": "Stock length for the head h0", "value": r["h_stock"], "unit": "mm"},
        {"label": "Upset ratio s = h0 / d0", "value": r["s0"], "unit": "", "decimals": 2},
        {"label": "Upsetting blows", "value": r["n_up"], "unit": "", "decimals": 0},
        {"label": "Shank extrusion φ", "value": r["phi_ext"], "unit": "", "decimals": 3},
        {"label": "Total head strain φ", "value": r["phi_head"], "unit": "", "decimals": 3},
        {"label": "Sum of station loads", "value": total_F, "unit": "kN"},
        {"label": "Total energy", "value": total_W, "unit": "kJ"},
    ]
    if r.get("nut"):
        out["values"] = [
            {"label": "Part volume (less the hole)", "value": r["V_part"], "unit": "mm³"},
            {"label": "Pierce slug", "value": r["slug"], "unit": "mm³", "note": f"Ø{P.g(bore, 2)} × {P.g(r['t_web'], 2)} mm web"},
            {"label": "Blank volume", "value": r["V_blank"], "unit": "mm³", "note": "part plus slug", "key": True},
            {"label": "Wire Ø d0", "value": r["d0"], "unit": "mm", "note": "your value" if _num(values.get("d0"), 0.5, 200)
             else "blank about 1.1 × as long as thick", "key": True},
            {"label": "Cut-off length L0", "value": r["L0"], "unit": "mm", "key": True},
            {"label": "Blank length / Ø", "value": r["s0"], "unit": "", "decimals": 2},
            {"label": "Total strain φ", "value": r["phi_head"], "unit": "", "decimals": 3},
            {"label": "Sum of station loads", "value": total_F, "unit": "kN"},
            {"label": "Total energy", "value": total_W, "unit": "kJ"},
        ]
    elif r["scrap"]:
        out["values"].insert(2, {"label": "Trim scrap", "value": r["scrap"], "unit": "mm³"})
    mq = {"m": md.get("name") or "Custom", "mC": md["C"], "mn": md["n"]}
    if md.get("Rm"):
        mq["mRm"] = md["Rm"]

    def link(c, label):
        q = dict(mq, p=c["p"], s=c["s"], **{k: round(v, 4) for k, v in c["cells"].items() if v is not None})
        return {"href": "/calculator?" + urlencode(q), "text": label}

    cut = {"p": 1, "s": 1, "cells": {"C49": r["d0"]}}
    if md.get("Rm"):
        cut["cells"]["C47"] = md["Rm"]
    rows = [["Cut-off", f"Shear Ø{P.g(r['d0'], 2)} × {P.g(r['L0'], 2)} mm", r["d0"], r["L0"], None, None,
             r["d0"] ** 2 * 3.141592653589793 / 4 * 0.8 * m.Rm / 1000, None, [link(cut, "Cut-off")]]]
    idle = [st["n"] for st in r["stations"] if st["op"] == "idle"]
    for st in r["stations"]:
        if st["op"] == "idle":
            continue
        rows.append([f"Station {st['n']}", st["name"], st["D"], st["H"], st["phi"], st["s"],
                     st["F"] if st["op"] != "idle" else None, st["W"] if st["op"] != "idle" else None,
                     [link(c, c["label"]) for c in st.get("calc", [])] or "—"])
    if idle:
        rows.append([f"Station {idle[0]}" if len(idle) == 1 else f"Stations {idle[0]}–{idle[-1]}",
                     "Not needed: the part is finished earlier (leave empty or use for a later size)",
                     None, None, None, None, None, None, "—"])
    out["tables"].append({"title": "Progression", "sub": "Station by station",
                          "columns": [{"label": "Station", "text": True}, {"label": "Operation", "text": True},
                                      {"label": "Formed Ø", "unit": "mm", "decimals": 2}, {"label": "Height", "unit": "mm", "decimals": 2},
                                      {"label": "φ", "decimals": 3}, {"label": "Stock ratio", "decimals": 2},
                                      {"label": "Load F", "unit": "kN", "decimals": 0}, {"label": "Energy W", "unit": "kJ", "decimals": 3},
                                      {"label": "Force calculator", "text": True, "links": True}],
                          "rows": rows,
                          "foot": [n for n in r["notes"]] + ["Stock ratio = stock length / Ø entering an upsetting blow.",
                                                             "The links open the force calculator with that station's values filled in."]})
    trows = []
    for t in tools:
        trows.append(["Cut-off" if t["station"] == 0 else f"Station {t['station']}", t["name"], t["size"],
                      "Perishable" if t["perishable"] else "Non-perishable",
                      {"reuse": "Reuse", "new": "New", "": "—"}[t["status"]]])
    out["tables"].append({"title": "Tool list", "sub": "Per station" + (f", against “{tpl['name']}”" if tpl else ""),
                          "columns": [{"label": "Station", "text": True}, {"label": "Tool", "text": True},
                                      {"label": "Size", "text": True}, {"label": "Type", "text": True},
                                      {"label": "From template", "text": True}],
                          "rows": trows,
                          "foot": ["Insert and punch ODs are rounded up to 5 mm. With a template they are kept at the template's "
                                   "size whenever that still fits, so the cases and backups carry over."] if tpl else
                          ["Insert and punch ODs are rounded up to 5 mm. Save this progression as a template to reuse its "
                           "non-perishable tools on the next size."]})
    for st in r["stations"]:
        out["steps"].append({"group": f"Station {st['n']}: {st['name']}"})
        for lab, val, unit in st["details"]:
            if val is None:
                out["steps"].append({"label": lab, "value": None, "unit": ""})
            else:
                out["steps"].append({"label": lab, "value": val, "unit": unit, "key": unit == "kN"})
    out["figures"] = [progression_svg(r), tooling_svg(r), part_svg(part, r)]
    out["template"] = P.template_from(r, part_type=values.get("part_type") if values.get("part_type") in PART_TYPES else "")
    out["layout"] = r["layout"]
    return out


def _first_upset(r):
    return next((s["n"] for s in r["stations"] if any(p in ("preform", "head") for p in s["op"].split("+"))), 0)


# ------------------------------------------------------------------ drawings
def _outline(shape, d0):
    """Half widths (top to bottom) of a station's part: [(r, y), ...] and the overall height."""
    pts, y = [], 0.0
    for h in shape["head"]:
        if h[0] == "cyl":
            pts += [(h[1] / 2, y), (h[1] / 2, y + h[2])]
            y += h[2]
        elif h[0] == "cone":
            D, H = h[1], h[2]
            a, b = 1.12 * D, 0.86 * D
            hh = 12 * (3.141592653589793 * D * D / 4 * H) / (3.141592653589793 * (a * a + a * b + b * b))
            pts += [(a / 2, y), (b / 2, y + hh)]
            y += hh
        else:
            s = h[1]
            w = P.seg_dmax(s) if s.get("hex") else s["d"]
            pts += [(w / 2, y), ((s.get("d2", s["d"]) if not s.get("hex") else w) / 2, y + s["l"])]
            y += s["l"]
    for s in shape["shank"]:
        pts += [(s["d"] / 2, y), (s.get("d2", s["d"]) / 2, y + s["l"])]
        y += s["l"]
    return pts, y


def _rows(r):
    rows = [{"label": "Cut-off", "ops": f"Wire Ø{P.g(r['d0'], 2)} × {P.g(r['L0'], 2)} mm", "F": None, "p": None, "n": 0,
             "shape": {"head": [], "shank": [{"d": r["d0"], "l": r["L0"]}], "recess": None}}]
    for st in r["stations"]:
        pts, _h = _outline(st["shape"], r["d0"])
        D = max((x * 2 for x, _y in pts), default=r["d0"])
        ops = st["op"].split("+")
        p = None
        if st["op"] != "idle" and not any(o.startswith("trim") for o in ops) and D > 0:
            p = st["F"] * 1000 / (3.141592653589793 * D * D / 4)
        rows.append({"label": f"Station {st['n']}", "ops": " + ".join(SHORT[o] for o in ops), "n": st["n"],
                     "F": st["F"] if st["op"] != "idle" else None, "p": p, "shape": st["shape"], "idle": st["op"] == "idle",
                     "trim": any(o.startswith("trim") for o in ops)})
    return rows


def _holes(sk, shape, x0, cy, h, scale):
    """Recesses pressed in from each face, or the pierced hole right through."""
    if shape.get("through"):
        rw = shape["through"] * scale / 2
        sk.rect(x0, cy - rw, h * scale, 2 * rw, "bore")
        return
    hole = shape.get("hole")
    if hole:
        rw = hole["d"] * scale / 2
        if hole.get("top"):
            sk.rect(x0, cy - rw, hole["top"] * scale, 2 * rw, "bore")
        if hole.get("bot"):
            sk.rect(x0 + (h - hole["bot"]) * scale, cy - rw, hole["bot"] * scale, 2 * rw, "bore")


def progression_svg(r) -> str:
    """Stations stacked top to bottom, each part lying with its head to the left, load and pressure beside it.
    Stations the part doesn't need are left out of the drawing (the table says so)."""
    rows = [x for x in _rows(r) if not x.get("idle")]
    outs = [_outline(x["shape"], r["d0"]) for x in rows]
    Lmax = max(o[1] for o in outs) or 1
    Dmax = max((max(p[0] for p in o[0]) * 2 if o[0] else 1) for o in outs) or 1
    lab_w, W = 150, 470
    scale = min((W - lab_w - 20) / Lmax, 70 / Dmax)
    row_h = max(Dmax * scale + 26, 68)
    H = int(row_h * len(rows) + 16)
    sk = Sk(W, H)
    x0 = lab_w + 10
    for i, (row, (pts, h)) in enumerate(zip(rows, outs)):
        cy = 8 + row_h * i + row_h / 2
        if i:
            sk.line(8, 8 + row_h * i, W - 8, 8 + row_h * i, "dx")
        sk.text(14, cy - 12, row["label"], anchor="start", cls="dt")
        sk.text(14, cy + 5, row["ops"][:24], anchor="start", cls="mt")
        if row.get("idle"):
            continue
        load = []
        if row["F"] is not None:
            load.append(f"F {row['F']:,.0f} kN")
        if row["p"] is not None:
            load.append(f"p {row['p']:,.0f} N/mm²")
        for k, t in enumerate(load):
            sk.text(14, cy + 19 + 13 * k, t, anchor="start", cls="mt")
        top = [(x0 + y * scale, cy - x * scale) for x, y in pts]
        bot = [(x0 + y * scale, cy + x * scale) for x, y in reversed(pts)]
        sk.poly(top + bot, "wp2" if i == len(rows) - 1 else "wp")
        rec = row["shape"].get("recess")
        if rec:
            rw = rec["deq"] * scale / 2
            sk.rect(x0, cy - rw, rec["depth"] * scale, 2 * rw, "bore")
        _holes(sk, row["shape"], x0, cy, h, scale)
        sk.hcl(cy, x0 - 8, x0 + h * scale + 8)
    return sk.svg("Progression: the part at every station, head to the left")


def tooling_svg(r) -> str:
    """Generic tooling around each station: punch (left) and die (right), sized from the tool list."""
    rows = [x for x in _rows(r)[1:] if not x.get("idle")]
    if not rows:
        return _empty("Tooling")
    tl = {}
    for t in r["tools"]:
        tl.setdefault(t["station"], {})[t["role"]] = t["dims"]
    outs = [_outline(x["shape"], r["d0"]) for x in rows]
    Lmax = max(o[1] for o in outs) or 1
    ODmax = max([d.get("od", 0) for st in tl.values() for k, d in st.items() if k in ("die_insert", "punch_insert")]
                + [max(p[0] for p in o[0]) * 2.6 for o in outs if o[0]] + [1])
    lab_w, W = 110, 470
    scale = min((W - lab_w - 30) / (Lmax * 1.45), 84 / ODmax)
    row_h = max(ODmax * scale + 26, 70)
    H = int(row_h * len(rows) + 16)
    sk = Sk(W, H)
    for i, (row, (pts, h)) in enumerate(zip(rows, outs)):
        cy = 8 + row_h * i + row_h / 2
        if i:
            sk.line(8, 8 + row_h * i, W - 8, 8 + row_h * i, "dx")
        sk.text(14, cy - 4, row["label"], anchor="start", cls="dt")
        sk.text(14, cy + 11, row["ops"][:26], anchor="start", cls="mt")
        x0 = lab_w + 0.3 * Lmax * scale + 10
        head_len = sum((hh[2] if hh[0] != "seg" else hh[1]["l"]) for hh in row["shape"]["head"]) if row["shape"]["head"] else 0.0
        if head_len <= 0:
            head_len = min(h * 0.15, 3 * r["d0"])
        tools = tl.get(row["n"], {})
        xd = x0 + head_len * scale  # the die face
        if row["trim"]:
            od = (tools.get("trim_die", {}).get("af", r["d0"]) * 2.2) * scale
            sk.rect(x0 - 2, cy - od / 2, head_len * scale + 4, od, "tl")
            pod = r["d0"] * 2.2 * scale
            sk.rect(xd + 2, cy - pod / 2, (h - head_len) * scale * 0.7, pod, "tl2")
        else:
            dod = tools.get("die_insert", {}).get("od", r["d0"] * 2.5) * scale
            pod = tools.get("punch_insert", {}).get("od", r["d0"] * 2.2) * scale
            sk.rect(xd, cy - dod / 2, (h - head_len) * scale + 0.15 * Lmax * scale, dod, "tl")
            plen = max(0.25 * Lmax * scale, 18)
            sk.rect(x0 - plen, cy - pod / 2, plen, pod, "tl2")
            kp = tools.get("kickout_pin", {}).get("d")
            if kp:
                sk.rect(x0 + h * scale, cy - kp * scale / 2, 0.15 * Lmax * scale, kp * scale, "bore")
        top = [(x0 + y * scale, cy - x * scale) for x, y in pts]
        bot = [(x0 + y * scale, cy + x * scale) for x, y in reversed(pts)]
        sk.poly(top + bot, "wp")
        _holes(sk, row["shape"], x0, cy, h, scale)
        sk.hcl(cy, x0 - 10, x0 + h * scale + 0.15 * Lmax * scale + 6)
    return sk.svg("Generic tooling: punch to the left, die to the right, sizes from the tool list")


def part_svg(part, r) -> str:
    total = sum(s["l"] for s in part)
    wmax = max(P.seg_dmax(s) for s in part)
    W, H = 420, 300
    scale = min(250 / total, 170 / wmax)
    cx, top = 140, 25
    sk = Sk(W, H)
    pts, y = [], 0.0
    for s in part:
        w = P.seg_dmax(s) if s.get("hex") else s["d"]
        pts += [(w / 2, y), ((w if s.get("hex") else s.get("d2", s["d"])) / 2, y + s["l"])]
        y += s["l"]
    right = [(cx + x * scale, top + yy * scale) for x, yy in pts]
    left = [(cx - x * scale, top + yy * scale) for x, yy in reversed(pts)]
    sk.poly(right + left, "wp2")
    if r["rec"]:
        rw = r["rec"]["deq"] * scale / 2
        sk.rect(cx - rw, top, 2 * rw, r["rec"]["depth"] * scale, "bore")
    if r.get("bore"):
        rw = r["bore"] * scale / 2
        sk.rect(cx - rw, top, 2 * rw, total * scale, "bore")
    sk.cl(cx, top - 10, top + total * scale + 10)
    y = 0.0
    for s in part:
        ym = top + (y + s["l"] / 2) * scale
        label = ("Hex AF " if s.get("hex") else "Ø") + P.g(s["d"], 2) + (f"→{P.g(s['d2'], 2)}" if s.get("d2") is not None else "") + f" × {P.g(s['l'], 2)}"
        if s["l"] * scale >= 9:
            sk.line(cx + P.seg_dmax(s) / 2 * scale + 4, ym, 250, ym, "dx")
            sk.text(254, ym + 4, label, anchor="start", cls="dt")
        y += s["l"]
    sk.text(cx, H - 6, f"Length {P.g(total, 2)} mm, volume {r['V_part']:,.0f} mm³", cls="tx")
    return sk.svg("Final part")


def _empty(title):
    sk = Sk(420, 200)
    sk.text(210, 100, "Describe the final part to see the progression", cls="tx")
    return sk.svg(title)


TOOL = {
    "slug": "progression",
    "title": "Progression from the final part",
    "summary": "Stations, preforms, loads and tool list from the finished part, with templates that reuse tools across sizes.",
    "inputs": INPUTS,
    "example": EXAMPLE,
    "groups": GROUPS,
    "steps": STEPS,
    "figures": ["Progression", "Tooling", "Final part"],
    "notes": NOTES,
    "calculate": calculate,
    "vars_title": "Questions",
    "quickstart": "Answer the four questions: upload the side view of the finished part (DXF) or type its segments, pick the "
                  "material, say how many stations you want, and optionally start from a template of the same type of part. "
                  "The progression, loads and tool list update as you go.",
}


def template_json(t: dict) -> str:
    return json.dumps(t, separators=(",", ":"))
