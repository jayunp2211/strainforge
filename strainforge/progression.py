"""Cold forming progression generator: from the final part to a station-by-station plan.

The final part is a solid of revolution described top (head end) to bottom as segments:
a cylinder, a cone (diameter changes over the length) or a hex (across flats). The engine

  1. works out the wire, the blank and the cut-off length from the part volume,
  2. splits the part into the head (what has to be upset) and the shank (kept or extruded),
  3. decides which operations are needed (squaring, forward extrusion, preform blows,
     final head, recess, hex trimming) from the usual cold heading limits,
  4. lays them out over the number of stations the engineer asked for,
  5. estimates load and energy per station with the same equations as the force calculator,
  6. lists the tools of every station, split into perishable and non-perishable, and
  7. when a template is given (the recipe and tool set of an earlier part of the same type),
     keeps its station layout and reuses its non-perishable tools wherever the new sizes fit.

Units: mm, mm³, N/mm², kN, kJ.
"""
from __future__ import annotations

import json
import math
import re

SQ3 = math.sqrt(3)
COS30 = SQ3 / 2

# ------------------------------------------------------------------ default limits (editable on the page)
LIMITS = {
    "s_free": 2.3,     # free (unsupported) upset length / diameter for one blow
    "s_guided": 4.5,   # stock length / diameter that a cone preform blow can gather (guided in the punch)
    "phi_open": 0.35,  # open (unsupported) forward extrusion, ln(A0/A1)
    "phi_trap": 1.2,   # trapped (closed) forward extrusion in one station
    "xi_max": 75.0,    # free surface expansion of an upset head, %, cracking limit
}
SEG_RE = re.compile(r"^(\d+(?:\.\d+)?)(h|p\d{1,2})?(?:>(\d+(?:\.\d+)?))?x(\d+(?:\.\d+)?)$")
STD_STEP = 5.0  # tool diameters rounded up to the next 5 mm


# ------------------------------------------------------------------ profile text  "13hx7 21.5x2.5 10x12 8.9x28 8.9>7x1"
def parse_profile(text) -> list[dict]:
    segs = []
    for tok in str(text or "").replace(",", ".").replace(";", " ").lower().split():
        m = SEG_RE.match(tok)
        if not m:
            raise ValueError(f"Can't read the segment “{tok[:20]}”. Use Ø×length, e.g. 10x40, 13hx7 or 10>8x2")
        d, kind, d2, length = float(m.group(1)), m.group(2) or "", m.group(3), float(m.group(4))
        hexa = bool(kind)
        sides = 6 if kind == "h" else int(kind[1:]) if kind else 0
        if d <= 0 or length <= 0 or d > 500 or length > 2000 or (hexa and not 3 <= sides <= 24):
            raise ValueError(f"The segment “{tok[:20]}” is out of range")
        seg = {"d": d, "l": length, "hex": hexa}
        if hexa and sides != 6:
            seg["sides"] = sides
        if d2 is not None and not hexa and abs(float(d2) - d) > 1e-9:
            if float(d2) < 0:
                raise ValueError("A cone end can't be negative")
            seg["d2"] = float(d2)
        segs.append(seg)
        if len(segs) > 40:
            raise ValueError("Up to 40 segments")
    return segs


def g(v, d=3) -> str:
    s = f"{v:.{d}f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def format_profile(segs) -> str:
    out = []
    for s in segs:
        n = s.get("sides", 6)
        t = g(s["d"]) + (("h" if n == 6 else f"p{n}") if s.get("hex") else "")
        if s.get("d2") is not None:
            t += ">" + g(s["d2"])
        out.append(t + "x" + g(s["l"]))
    return " ".join(out)


def area(d, hexa=False, sides=6) -> float:
    """Cross-section: round Ø d, or a regular polygon (hex by default) d across flats."""
    if not hexa:
        return math.pi * d * d / 4
    return sides * d * d / 4 * math.tan(math.pi / sides)


def corners(s) -> float:
    """Across-corners size of a polygon segment."""
    return s["d"] / math.cos(math.pi / s.get("sides", 6))


def shape_name(s) -> str:
    n = s.get("sides", 6)
    return {6: "Hex", 4: "Square", 8: "8-sided", 12: "12-point"}.get(n, f"{n}-sided")


def seg_volume(s) -> float:
    if s.get("hex"):
        return area(s["d"], True, s.get("sides", 6)) * s["l"]
    a, b = s["d"], s.get("d2", s["d"])
    return math.pi * s["l"] * (a * a + a * b + b * b) / 12


def seg_dmax(s) -> float:
    """Largest diameter seen from the side (across corners for a hex)."""
    if s.get("hex"):
        return corners(s)
    return max(s["d"], s.get("d2", s["d"]))


def seg_dmin(s) -> float:
    return min(s["d"], s.get("d2", s["d"]))


def ceil_std(x, step=STD_STEP) -> float:
    return math.ceil(x / step - 1e-9) * step


def floor_half(x) -> float:
    return max(0.5, math.floor(x * 2) / 2)


# ------------------------------------------------------------------ importing a drawing
def import_drawing(name: str, data) -> dict:
    """Read the final part from a DXF, STEP or CSV file (bytes or text). See partimport."""
    from .partimport import read_part
    return read_part(name, data.encode("utf-8") if isinstance(data, str) else data)


# ------------------------------------------------------------------ flow stress and loads (same equations as the force calculator)
class Mat:
    def __init__(self, C, n, Rm=None, phi0=0.05):
        self.C, self.n, self.Rm, self.phi0 = C, n, Rm or C * 0.65, phi0

    def kf(self, phi):
        return self.C * max(phi, 1e-6) ** self.n

    def a(self, phi, phi0):
        """Specific forming work from phi0 to phi0 + phi, Nmm/mm³."""
        n = self.n
        return self.C * ((phi + phi0) ** (n + 1) - phi0 ** (n + 1)) / (n + 1)


def upset_load(m: Mat, V, d_in, h_in, D, h, phi_prior, mu, closed=1.0):
    """Upsetting from (d_in, h_in) to mean diameter D and height h with the same volume V."""
    phi = max(math.log(max(h_in, 1e-9) / max(h, 1e-9)), 0.0)
    kf1 = m.kf(phi + phi_prior)
    F = kf1 * math.pi * D * D / 4 * (1 + mu / 3 * D / h) * closed / 1000
    aw = m.a(phi, phi_prior) * (1 + mu / 6 * (d_in / h_in + D / h))
    return {"phi": phi, "kf1": kf1, "F": F, "W": V * aw * 1e-6}


def extrude_load(m: Mat, d1, d2, phi_prior, mu, stroke, trapped=False, h0=0.0, alpha_deg=15.0):
    phi = math.log(d1 * d1 / (d2 * d2))
    al = math.radians(alpha_deg)
    a = m.a(phi, phi_prior)
    p = a * (1 + 2 * mu / math.sin(2 * al) + 2 / 3 * al / max(phi + phi_prior, 1e-6))
    pw = 0.0
    if trapped and h0 > 0:
        pw = max(p - m.kf(max(phi_prior, 0.05)), 0) * (math.exp(4 * mu * min(h0, 1.5 * d1) / d1) - 1)
    F = math.pi * d1 * d1 / 4 * (p + pw) / 1000
    return {"phi": phi, "p": p + pw, "F": F, "W": F * stroke / 1000}


def backward_load(m: Mat, d_punch, d_die, H0, phi_prior, stroke):
    phi = math.log(d_die ** 2 / (d_die ** 2 - d_punch ** 2))
    a = m.a(phi, phi_prior)
    if H0 / d_die >= 1:
        K1 = 0.7 / (phi + phi_prior + 0.05) + 1.3
    else:
        K1 = 0.7 / (phi + phi_prior + 0.04 + d_die / (50 * max(H0, 1e-6))) + 1.3
    F = math.pi * d_die ** 2 / 4 * a * K1 / 1000
    return {"phi": phi, "F": F, "W": F * stroke / 1000}


def trim_load(m: Mat, d_round, af, h):
    kf = m.C * 0.8 ** m.n
    deq = 12 * math.tan(math.radians(30)) * (af / 2) / math.pi
    F = max(math.pi * d_round ** 2 / 4 - math.pi * deq ** 2 / 4, 0) * kf / 1000
    return {"F": F, "W": F * h / 1000}


# ------------------------------------------------------------------ the generator
OP_NAMES = {
    "square": "Square the ends",
    "extrude": "Forward extrude the shank",
    "extrude2": "Forward extrude the shank (second pass)",
    "preform": "Preform the head (cone)",
    "head": "Form the head",
    "recess": "Backward extrude the recess",
    "trim": "Trim the hex",
    "trim2": "Finish trim the hex (shave)",
    "idle": "Not used (transfer only)",
    # nuts and other pierced parts
    "nsquare": "Square and chamfer the blank",
    "nupset": "Upset and preform both faces",
    "nform": "Form the flats and back extrude both sides",
    "nform2": "Form further (second extrusion)",
    "nfinish": "Finish form to size",
    "pierce": "Pierce the web",
}
NUT_OPS = {"nsquare", "nupset", "nform", "nform2", "nfinish", "pierce"}


def op_label(op: str) -> str:
    return " + ".join(OP_NAMES[p] if i == 0 else OP_NAMES[p][0].lower() + OP_NAMES[p][1:] for i, p in enumerate(op.split("+")))


def _num(v, default=None, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        return default
    return x


def read_template(raw) -> dict | None:
    """A template is stored as JSON; anything malformed is ignored rather than trusted."""
    if not raw:
        return None
    try:
        t = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(t, dict):
        return None
    layout = t.get("layout")
    if not isinstance(layout, list) or not 1 <= len(layout) <= 12 or not all(
            isinstance(o, str) and all(p in OP_NAMES for p in o.split("+")) for o in layout):
        return None
    pre_t = [x for x in (t.get("pre_t") or []) if isinstance(x, (int, float)) and 0 < x <= 1][:8]
    tools = []
    for tl in (t.get("tools") or [])[:200]:
        if isinstance(tl, dict) and isinstance(tl.get("role"), str) and isinstance(tl.get("station"), int):
            dims = {k: float(v) for k, v in (tl.get("dims") or {}).items() if isinstance(k, str) and isinstance(v, (int, float))}
            tools.append({"station": tl["station"], "role": tl["role"][:40], "dims": dims})
    return {"id": str(t.get("id") or "")[:40], "name": str(t.get("name") or "Template")[:80], "layout": layout,
            "pre_t": pre_t, "tools": tools, "part_type": str(t.get("part_type") or "")[:40],
            "source": t.get("source") if isinstance(t.get("source"), dict) else {}}


def parse_stations(text, stations: int) -> list[int]:
    """'6', '5,6' or '5 and 6' → [5, 6]. Empty → []."""
    nums = sorted({int(x) for x in re.findall(r"\d+", str(text or ""))})
    return [n for n in nums if 1 <= n <= 12][:2]


def generate(part: list[dict], *, mat: Mat, d0=None, stations=4, mu=0.1, square="auto", combine="yes",
             hexmethod="trim", recess="none", rd=None, rdepth=None, limits=None, template=None, trim_at=None) -> dict:
    L = dict(LIMITS, **(limits or {}))
    out = {"notes": [], "checks": [], "warnings": [], "impossible": []}
    V_part = sum(seg_volume(s) for s in part)
    # ---- the wire: the longest plain cylinder unless the engineer chose one
    cyl = [s for s in part if not s.get("hex") and s.get("d2") is None]
    body = [s for s in cyl if s["l"] >= s["d"]]  # body-like: at least as long as it is thick
    d0_auto = max(s["d"] for s in body) if body else (max(cyl, key=lambda s: s["l"])["d"] if cyl else min(seg_dmin(s) for s in part))
    d0 = d0 or d0_auto
    A0 = area(d0)
    # ---- head = everything down to the last segment wider than the wire (or a hex)
    head_end = -1
    for i, s in enumerate(part):
        if s.get("hex") or seg_dmax(s) > d0 * 1.02:
            head_end = i
    head, shank = part[:head_end + 1], part[head_end + 1:]
    has_hex = any(s.get("hex") for s in head)
    trim = has_hex and hexmethod == "trim"
    # recess volume comes out of the head
    rec = None
    if recess != "none" and rd and rdepth and head:
        top = head[0]
        r_area = area(rd, recess == "hex")
        d_top_eq = math.sqrt(4 * area(top["d"], top.get("hex")) / math.pi) if not top.get("d2") else top["d"]
        rec = {"d": rd, "depth": rdepth, "area": r_area, "deq": math.sqrt(4 * r_area / math.pi),
               "V": r_area * rdepth * 0.9, "d_die": d_top_eq, "kind": recess}
    # trimmed hex: the head is upset round over the corners first and the scrap is sheared off
    scrap = 0.0
    round_head = [dict(s) for s in head]
    if trim:
        for s in round_head:
            if s.get("hex"):
                D_round = corners(s) * 1.02
                scrap += (area(D_round) - area(s["d"], True, s.get("sides", 6))) * s["l"]
                s.update(d=D_round, hex=False)
    V_head = sum(seg_volume(s) for s in head) - (rec["V"] if rec else 0.0) + scrap
    V_blank = V_part - (rec["V"] if rec else 0.0) + scrap
    L0 = V_blank / A0
    h_stock = V_head / A0 if head else 0.0
    s0 = h_stock / d0 if head else 0.0
    D_head = max((seg_dmax(s) for s in round_head), default=d0)
    A_head = max((area(s["d"], s.get("hex"), s.get("sides", 6)) if not s.get("d2") else area(max(s["d"], s["d2"])) for s in round_head), default=A0)
    H_head = V_head / A_head if head else 0.0  # equivalent cylinder height of the head
    # ---- extrusion of the shank
    ext = [s for s in shank if seg_dmin(s) < d0 * 0.98]
    ext_cyl = [s["d"] for s in ext if s.get("d2") is None]
    d_ext = min(ext_cyl) if ext_cyl else (min(seg_dmin(s) for s in ext) if ext else d0)
    phi_ext = math.log(d0 * d0 / (d_ext * d_ext)) if ext else 0.0
    ext_mode = None
    if ext:
        ext_mode = "open" if phi_ext <= L["phi_open"] + 1e-9 else "trapped" if phi_ext <= L["phi_trap"] + 1e-9 else "two"
    n_ext = 0 if not ext else 2 if ext_mode == "two" else 1
    # ---- upsetting: blows needed from the upset ratio
    if not head:
        n_up = 0
    elif s0 <= L["s_free"]:
        n_up = 1
    elif s0 <= L["s_guided"]:
        n_up = 2
    elif s0 <= L["s_guided"] + 2.0:
        n_up = 3
    else:
        n_up = 4
    rec_sep = bool(rec) and (rec["depth"] > 0.6 * rec["d"] or recess == "hex")
    # ---- the layout over the stations asked for
    need = ["extrude"] * min(n_ext, 1) + (["extrude2"] if n_ext == 2 else []) + ["preform"] * max(n_up - 1, 0) \
        + (["head"] if n_up else []) + (["recess"] if rec and rec_sep else [])
    if rec and not rec_sep and n_up:
        need[need.index("head")] = "head+recess"
    # Where the trimming happens: the stations the engineer named (one, or a trim and a finish trim), else the last.
    trim_pos = []
    if trim:
        trim_pos = [p for p in (trim_at or []) if p >= 1] or [stations]
        if trim_pos[-1] > stations:
            out["impossible"].append(f"Trimming is set at station {trim_pos[-1]}, but there are only {stations} stations")
            trim_pos = [p for p in trim_pos if p <= stations] or [stations]
    elif trim_at and has_hex:
        out["notes"].append("The hex is formed in the die, so the trimming stations you named are not used.")
    elif trim_at:
        out["notes"].append("The part has no hex to trim, so the trimming stations you named are not used.")
    slots = trim_pos[0] - 1 if trim else stations  # stations free for forming, before the (first) trim
    n_min_strict = len(need) + len(trim_pos)
    layout = list(need)
    # Combine to fit fewer stations: extrusion with the first preform, a separate recess with the head.
    if len(layout) > slots and combine == "yes":
        if "recess" in layout and "head" in layout:
            layout.remove("recess")
            layout[layout.index("head")] = "head+recess"
            out["notes"].append("The recess is formed together with the head to save a station.")
        for ex in ("extrude2", "extrude"):
            if len(layout) > slots and ex in layout:
                first_up = next((i for i, o in enumerate(layout) if o.split("+")[0] in ("preform", "head")), None)
                if first_up is not None:
                    layout.remove(ex)
                    first_up = next(i for i, o in enumerate(layout) if o.split("+")[0] in ("preform", "head"))
                    layout[first_up] = ex + "+" + layout[first_up]
                    out["notes"].append("The extrusion is combined with the first upsetting blow to save a station.")
    n_min = len(layout) + len(trim_pos)
    if len(layout) > slots:
        if trim:
            out["impossible"].append(
                f"The part needs {len(layout)} forming station{'s' if len(layout) != 1 else ''} before the hex is trimmed, "
                f"but trimming at station {trim_pos[0]} leaves only {slots}")
        else:
            out["impossible"].append(f"The part needs at least {len(layout)} stations, but only {stations} are available")
    # Spread out into more stations when there is room: square first, then an extra preform blow.
    extra = slots - len(layout)
    if extra > 0 and square in ("auto", "yes"):
        layout.insert(0, "square")
        extra -= 1
    # An extra preform blow only earns its station when the head gathers a long stock into a wide head;
    # a short stock is headed in one blow and a pointless preform only adds tooling (DFM).
    spread = D_head / d0 if d0 else 0
    if extra > 0 and head and n_up >= 1 and "head" in "".join(layout) and s0 > 0.75 * L["s_free"] and spread > 1.6:
        hi = next(i for i, o in enumerate(layout) if "head" in o.split("+"))
        layout.insert(hi, "preform")
        extra -= 1
    if square == "yes" and "square" not in layout:
        layout.insert(0, "square")
    while extra > 0:
        layout.append("idle")
        extra -= 1
    if trim:
        for k, pos in enumerate(trim_pos):
            while len(layout) < pos - 1:
                layout.append("idle")
            layout.append("trim" if k == 0 else "trim2")
        while len(layout) < stations:
            layout.append("idle")
    # ---- a template keeps its layout when the new part needs the same kinds of operations
    tpl_used = False
    if template:
        tl = list(template["layout"])

        def kinds(lay):
            ops = [p for o in lay for p in o.split("+")]
            return {"ext": sum(o.startswith("extrude") for o in ops), "pre": ops.count("preform"),
                    "rec": "recess" in ops, "trim": "trim" in ops, "head": "head" in ops}
        kt, kn = kinds(tl), dict(kinds(need), trim=trim)
        reason = None
        if kt["ext"] < kn["ext"]:
            reason = "this part needs more extrusion passes"
        elif kt["pre"] < kn["pre"]:
            reason = "this part needs more preform blows"
        elif kt["rec"] != kn["rec"] or kt["trim"] != kn["trim"] or kt["head"] != kn["head"]:
            reason = "this part has a different head (recess, hex trimming or no head)"
        elif kt["ext"] > kn["ext"] and not kn["ext"]:
            reason = "this part has no extruded shank"
        elif trim and trim_at and [i + 1 for i, o in enumerate(tl) if o.split("+")[0] in ("trim", "trim2")] != trim_pos:
            reason = "you asked for trimming at a different station"
        if reason:
            out["checks"].append({"state": "warn", "title": "Template layout",
                                  "desc": f"The station layout of “{template['name']}” can't be kept: {reason}. "
                                          "A new layout was made; tools are still reused where they fit.",
                                  "value": "new layout", "limit": "template layout"})
        else:
            if kt["ext"] > kn["ext"]:  # second pass no longer needed: keep the station, extrude in two lighter steps
                ext_mode = "two" if ext else ext_mode
            layout, tpl_used = tl, True
            stations = len(tl)
            out["impossible"] = []  # the template's own layout is used, not the one built for the stations asked
    # ---- preform targets (ratio of the stock entering the next blow)
    n_pre = sum(o.split("+").count("preform") for o in layout)
    s_end = min(2.0, s0 * 0.85) if s0 else 0.0
    if tpl_used and len(template["pre_t"]) == n_pre:
        ts = template["pre_t"]
    else:
        ts = [(k + 1) / n_pre for k in range(n_pre)]
    pre_targets = [s0 * (s_end / s0) ** t if s0 else 0 for t in ts]
    # ---- walk through the stations
    m = mat
    phi_wire = m.phi0
    st_list = []
    cur = {"head": [("cyl", d0, h_stock)] if head else [], "shank": [{"d": d0, "l": L0 - h_stock, "hex": False}] if shank or not head else []}
    if not head:
        cur["shank"] = [{"d": d0, "l": L0, "hex": False}]
    shank_done = False
    stock_d, stock_h, phi_head = d0, h_stock, phi_wire
    ext_done = 0
    pre_i = 0
    peak = 0.0
    for n, op in enumerate(layout, start=1):
        st = {"n": n, "op": op, "name": op_label(op), "F": 0.0, "W": 0.0, "phi": None, "s": None, "D": None, "H": None,
              "details": [], "tools": [], "recess": False, "calc": []}
        for part_op in op.split("+"):
            if part_op == "square":
                F = 1.2 * A0 * m.kf(phi_wire + 0.05) / 1000
                st["F"] += F
                st["W"] += F * 0.3 / 1000
                st["details"].append(("Squaring load (≈ 1.2·A0·kf)", F, "kN"))
                st["D"], st["H"] = d0, L0
            elif part_op in ("extrude", "extrude2") and ext:
                trapped = ext_mode in ("trapped", "two") or part_op == "extrude2"
                if ext_mode == "two":
                    d_from = d0 if ext_done == 0 else math.sqrt(d0 * d_ext)
                    d_to = math.sqrt(d0 * d_ext) if ext_done == 0 else d_ext
                else:
                    d_from, d_to = d0, d_ext
                stroke = sum(s["l"] for s in ext)
                r = extrude_load(m, d_from, d_to, phi_wire + (math.log(d0 ** 2 / d_from ** 2) if d_from < d0 else 0), mu,
                                 stroke, trapped, h0=stock_h if head else L0)
                pr = phi_wire + (math.log(d0 ** 2 / d_from ** 2) if d_from < d0 else 0)
                st["calc"].append({"label": "Extrusion", "p": 7, "s": 12, "cells": {"C45": pr, "C48": mu, "C49": d_from, "C50": d_to,
                                   "C51": 15, "C52": stock_h if head else L0, "C53": stroke}} if trapped else
                                  {"label": "Extrusion", "p": 6, "s": 11, "cells": {"C45": pr, "C48": mu, "C49": d_from, "C50": d_to,
                                   "C51": 15, "C52": stroke}})
                ext_done += 1
                st["F"] += r["F"]
                st["W"] += r["W"]
                st["phi"] = r["phi"]
                st["D"] = d_to
                st["details"] += [(f"Extrusion Ø{g(d_from, 2)} → Ø{g(d_to, 2)} ({'trapped' if trapped else 'open'})", None, ""),
                                  ("φ = ln(d1²/d2²)", r["phi"], ""), ("Punch pressure p", r["p"], "N/mm²"),
                                  ("Extrusion load", r["F"], "kN")]
                if ext_mode != "two" or ext_done >= 2 or part_op == "extrude2":
                    cur["shank"] = [dict(s) for s in shank]
                    shank_done = True
                else:
                    dm = math.sqrt(d0 * d_ext)
                    cur["shank"] = [dict(s, d=max(s["d"], dm), d2=(max(s["d2"], dm) if s.get("d2") is not None else None))
                                    if seg_dmin(s) < d0 * 0.98 else dict(s) for s in shank]
                    for s in cur["shank"]:
                        if s.get("d2") is None:
                            s.pop("d2", None)
                # shank length that stays at d0 shrinks? volume is conserved in the shank segments: the head stock is unchanged
            elif part_op == "preform":
                s_t = pre_targets[min(pre_i, len(pre_targets) - 1)]
                pre_i += 1
                D = d0 * (s0 / s_t) ** (1 / 3)
                H = V_head / area(D)
                r = upset_load(m, V_head, stock_d, stock_h, D, H, phi_head, mu)
                st["calc"].append({"label": "Preform", "p": 3, "s": 2, "cells": {"C45": phi_head, "C48": mu, "C49": stock_d,
                                   "C50": D, "C51": H, "C52": stock_h}})
                st["s"] = stock_h / stock_d
                st["phi"], st["D"], st["H"] = r["phi"], D, H
                st["F"] += r["F"]
                st["W"] += r["W"]
                xi = (1 - (stock_d / D) ** 2) * 100
                st["xi"] = xi
                st["details"] += [("Stock entering: length / Ø", st["s"], ""), ("Preform mean Ø D", D, "mm"),
                                  ("Preform height H", H, "mm"), ("φ = ln(h0/h1)", r["phi"], ""), ("kf1", r["kf1"], "N/mm²"),
                                  ("Upsetting load", r["F"], "kN")]
                # Cone only where the stock is long enough to need guiding; a short gather is a plain cylinder.
                cone = st["s"] > L["s_free"] and 1.12 * D < D_head
                cur["head"] = [("cone" if cone else "cyl", D, H)]
                if not cone:
                    st["name"] = "Pre-upset the head (cylinder)"
                stock_d, stock_h = D, H
                phi_head += r["phi"]
            elif part_op == "head":
                closed = 1.25 if has_hex and not trim else 1.0
                r = upset_load(m, V_head, stock_d, stock_h, D_head if not has_hex else math.sqrt(4 * A_head / math.pi),
                               H_head, phi_head, mu, closed)
                st["calc"].append({"label": "Heading", "p": 3, "s": 2, "cells": {"C45": phi_head, "C48": mu, "C49": stock_d,
                                   "C50": D_head if not has_hex else math.sqrt(4 * A_head / math.pi), "C51": H_head, "C52": stock_h}})
                st["s"] = stock_h / stock_d
                st["phi"], st["D"], st["H"] = r["phi"], D_head, sum(s["l"] for s in head)
                st["F"] += r["F"]
                st["W"] += r["W"]
                st["xi"] = (1 - (stock_d / D_head) ** 2) * 100
                st["details"] += [("Stock entering: length / Ø", st["s"], ""), ("Head Ø (largest)", D_head, "mm"),
                                  ("Head height (equivalent cylinder)", H_head, "mm"), ("φ = ln(h0/h1)", r["phi"], ""),
                                  ("kf1", r["kf1"], "N/mm²")]
                if closed > 1:
                    st["details"].append(("Closed hex die factor", closed, ""))
                st["details"].append(("Heading load", r["F"], "kN"))
                cur["head"] = [("seg", dict(s)) for s in round_head]
                phi_head += r["phi"]
                stock_d, stock_h = D_head, H_head
            elif part_op == "recess" and rec:
                Hh = sum(s["l"] for s in head)
                r = backward_load(m, rec["deq"], rec["d_die"], Hh, phi_head, rec["depth"])
                st["calc"].append({"label": "Recess", "p": 8, "s": 13, "cells": {"C45": phi_head, "C48": 1, "C49": rec["deq"], "C50": rec["d_die"],
                                   "C52": Hh, "C53": Hh - rec["depth"], "C54": rec["depth"]}})
                st["F"] += r["F"]
                st["W"] += r["W"]
                st["phi"] = r["phi"] if st["phi"] is None else st["phi"]
                st["recess"] = True
                st["details"] += [(f"Recess Ø{g(rec['d'], 2)} × {g(rec['depth'], 2)} deep", None, ""),
                                  ("φ = ln(d2²/(d2² − d1²))", r["phi"], ""), ("Recess load", r["F"], "kN")]
            elif part_op == "trim":
                hs = [s for s in head if s.get("hex")]
                for s in hs:
                    r = trim_load(m, corners(s) * 1.02, s["d"], s["l"])
                    st["calc"].append({"label": "Trimming", "p": 10, "s": 15, "cells": {"C45": phi_head, "C49": corners(s) * 1.02,
                                       "C50": s["l"], "C51": s["d"]}})
                    st["F"] += r["F"]
                    st["W"] += r["W"]
                    st["details"] += [(f"Trim hex AF {g(s['d'], 2)} from Ø{g(corners(s) * 1.02, 2)}", None, ""),
                                      ("Trimming load", r["F"], "kN")]
                cur["head"] = [("seg", dict(s)) for s in head]
                st["D"] = max((s["d"] for s in hs), default=None)
            elif part_op == "trim2":
                hs = [s for s in head if s.get("hex")]
                for s in hs:
                    r = trim_load(m, corners(s) * 1.02, s["d"], s["l"])
                    st["F"] += 0.3 * r["F"]
                    st["W"] += 0.3 * r["W"]
                    st["details"] += [(f"Finish trim (shave) hex AF {g(s['d'], 2)}", None, ""),
                                      ("Shaving load (≈ 0.3 × trimming load)", 0.3 * r["F"], "kN")]
                st["D"] = max((s["d"] for s in hs), default=None)
        st["recess"] = st["recess"] or (bool(rec) and any(x["recess"] for x in st_list))
        st["shape"] = {"head": [h for h in cur["head"]], "shank": [dict(s) for s in cur["shank"]], "recess": rec if st["recess"] else None}
        peak = max(peak, st["F"])
        st_list.append(st)
    out.update(V_part=V_part, V_blank=V_blank, V_head=V_head, scrap=scrap, d0=d0, d0_auto=d0_auto, L0=L0, h_stock=h_stock,
               s0=s0, n_up=n_up, n_ext=n_ext, ext_mode=ext_mode, phi_ext=phi_ext, d_ext=d_ext, D_head=D_head, H_head=H_head,
               head=head, shank=shank, rec=rec, trim=trim, has_hex=has_hex, layout=layout, n_min=n_min,
               n_min_strict=n_min_strict, stations=st_list, peak=peak, tpl_used=tpl_used, pre_t=ts,
               phi_head=phi_head - phi_wire, L=L)
    # ---- things no layout can fix
    if head and s0 > L["s_guided"] + 2.0 + 1e-9:
        out["impossible"].append(f"The head needs an upset ratio of {g(s0, 2)} (stock length / wire Ø); four blows gather "
                                 f"about {g(L['s_guided'] + 2.0, 2)} at most")
    if ext and phi_ext > 2 * L["phi_trap"] + 1e-9:
        out["impossible"].append(f"The shank reduction φ {phi_ext:.2f} is more than two trapped extrusions can do "
                                 f"({g(2 * L['phi_trap'], 2)})")
    # ---- tools for every station, reusing the template's non-perishable tools where they fit
    tools_for(out, template)
    return out


# ------------------------------------------------------------------ nuts and other pierced parts
NUT_LAYOUTS = {
    3: ["nupset", "nform+nfinish", "pierce"],
    4: ["nupset", "nform", "nfinish", "pierce"],
    5: ["nsquare", "nupset", "nform", "nfinish", "pierce"],
    6: ["nsquare", "nupset", "nform", "nform2", "nfinish", "pierce"],
}


def generate_nut(part: list[dict], *, mat: Mat, bore: float, d0=None, stations=5, mu=0.1, limits=None,
                 template=None) -> dict:
    """A nut-type part: upset a short blank, form the flats while back-extruding a recess from each face,
    then pierce the web left between them. Same output shape as generate()."""
    L = dict(LIMITS, **(limits or {}))
    out = {"notes": [], "checks": [], "warnings": [], "impossible": [], "nut": True, "bore": bore}
    m = mat
    H_part = sum(s["l"] for s in part)
    V_outer = sum(seg_volume(s) for s in part)
    a_bore = area(bore)
    V_part = V_outer - a_bore * H_part
    poly = max((s for s in part if s.get("hex")), key=lambda s: s["l"], default=None)
    body = poly or max(part, key=lambda s: s["l"])
    D_corner = max(seg_dmax(s) for s in part)
    A_body = area(body["d"], bool(poly), body.get("sides", 6)) if poly else area(seg_dmax(body))
    if V_part <= 0 or bore >= 0.9 * (body["d"] if poly else seg_dmin(body)):
        out["impossible"].append("The hole is as large as the part: check the hole Ø and the outside sizes")
        V_part = max(V_part, V_outer * 0.2)
    # The web left for piercing and the slug that comes out of it.
    t_web = max(0.3 * bore, 1.2)
    V_slug = a_bore * t_web
    V_blank = V_part + V_slug
    # Wire: a blank about 1.1 × as long as it is thick, unless the engineer runs a wire already.
    d0_auto = math.ceil((4 * V_blank / (math.pi * 1.1)) ** (1 / 3) * 20) / 20
    d0 = d0 or d0_auto
    A0 = area(d0)
    h0 = V_blank / A0
    s0 = h0 / d0
    # Recesses pressed in from each face: the punch nose is the hole size, the back pin a little larger.
    d_ind = 1.25 * bore
    # ---- layout
    n_min = 3
    if stations < n_min:
        out["impossible"].append(f"A pierced part needs at least {n_min} stations (upset, form, pierce); only {stations} given")
    use = min(max(stations, n_min), 6)
    layout = list(NUT_LAYOUTS[use])
    if template and all(p in NUT_OPS for o in template["layout"] for p in o.split("+")):
        layout, stations = list(template["layout"]), len(template["layout"])
        out["tpl_used"] = True
    spare = stations - len(layout)
    if spare > 0:
        out["notes"].append(f"This part needs {len(layout)} stations; the other {spare} are left empty.")
        layout += ["idle"] * spare
    # ---- shapes and loads station by station
    # Upset just under the flats so the form station fills the corners in a closed die (no flash, no fins).
    D_pre = min(D_corner, 0.94 * body["d"]) if poly else 0.97 * D_corner
    a_ind = area(d_ind)
    H_pre = V_blank / (area(D_pre) - 2 * 0.12 * a_ind)  # shallow centring recess 0.12·H on each face
    phi = m.phi0
    st_list, peak = [], 0.0
    final = [dict(x) for x in part]
    for n, op in enumerate(layout, start=1):
        st = {"n": n, "op": op, "name": op_label(op), "F": 0.0, "W": 0.0, "phi": None, "s": None, "D": None, "H": None,
              "details": [], "tools": [], "recess": False, "calc": [], "hole": None}
        shape = {"head": [], "shank": [], "recess": None}
        for part_op in op.split("+"):
            if part_op == "nsquare":
                D = d0 * 1.02
                H = V_blank / area(D)
                F = 1.3 * area(D) * m.kf(phi + 0.05) / 1000
                st.update(F=st["F"] + F, W=st["W"] + F * 0.3 / 1000, D=D, H=H, s=h0 / d0)
                st["details"] += [("Squaring and chamfer load (≈ 1.3·A·kf)", F, "kN")]
                shape["shank"] = [{"d": D, "l": H}]
                phi += 0.05
                cur_d, cur_h = D, H
            elif part_op == "nupset":
                d_in, h_in = (d0, h0) if n == 1 or "nsquare" not in layout else (d0 * 1.02, V_blank / area(d0 * 1.02))
                r = upset_load(m, V_blank, d_in, h_in, D_pre, H_pre, phi, mu)
                xi = (1 - (d_in / D_pre) ** 2) * 100
                st.update(F=st["F"] + r["F"], W=st["W"] + r["W"], phi=r["phi"], D=D_pre, H=H_pre, s=h_in / d_in, xi=xi)
                st["details"] += [("Stock entering: length / Ø", h_in / d_in, ""), ("Upset Ø (to the corners)", D_pre, "mm"),
                                  ("Height with the centring recesses", H_pre, "mm"), ("φ = ln(h0/h1)", r["phi"], ""),
                                  ("kf1", r["kf1"], "N/mm²"), ("Upsetting load", r["F"], "kN")]
                st["calc"].append({"label": "Upsetting", "p": 3, "s": 2, "cells": {"C45": phi, "C48": mu, "C49": d_in,
                                   "C50": D_pre, "C51": H_pre, "C52": h_in}})
                dep = 0.12 * H_pre
                st["hole"] = {"d": d_ind, "top": dep, "bot": dep}
                shape["shank"] = [{"d": D_pre, "l": H_pre}]
                phi += r["phi"]
                out["xi"] = xi
            elif part_op in ("nform", "nform2", "nfinish"):
                web = {"nform": 1.8, "nform2": 1.35, "nfinish": 1.0}[part_op] * t_web
                if "nfinish" in op and part_op != "nfinish":
                    continue  # combined station: the finish step carries it
                excess = a_bore * (web - t_web)
                H = H_part + excess / A_body
                depth = H - web
                top = depth * 0.55
                d_pn = bore if part_op == "nfinish" else bore * 1.03
                phi_b = math.log(A_body / max(A_body - area(d_pn), 1e-6))
                kf1 = m.kf(phi + phi_b)
                factor = 1.4 if part_op == "nfinish" else 1.3
                Deq = math.sqrt(4 * A_body / math.pi)
                F = kf1 * A_body * (1 + mu / 3 * Deq / H) * factor / 1000
                W = F * max(H_pre - H, 0.15 * H) * 0.6 / 1000
                st.update(F=st["F"] + F, W=st["W"] + W, phi=phi_b, D=D_corner, H=H)
                st["details"] += [(f"{'Finish' if part_op == 'nfinish' else 'Form'}: flats AF {g(body['d'], 2)}"
                                   if poly else "Form the outside", None, ""),
                                  ("Web left for piercing", web, "mm"), ("Recess depth, both faces", depth, "mm"),
                                  ("φ of the recesses = ln(A / (A − a))", phi_b, ""), ("kf1", kf1, "N/mm²"),
                                  ("Closed die factor", factor, ""), ("Forming load", F, "kN")]
                st["calc"].append({"label": "Back extrusion", "p": 8, "s": 13, "cells": {"C45": phi, "C48": 1, "C49": d_pn,
                                   "C50": Deq, "C52": H, "C53": web, "C54": top}})
                st["hole"] = {"d": d_pn, "top": top, "bot": depth - top}
                k = H / H_part
                shape["shank"] = [dict(x, l=x["l"] * k) for x in final]
                phi += phi_b if part_op != "nform2" else 0.15
            elif part_op == "pierce":
                kf1 = m.kf(phi)
                F = 0.8 * kf1 * math.pi * bore * t_web / 1000
                st.update(F=st["F"] + F, W=st["W"] + F * t_web * 0.5 / 1000, D=bore, H=t_web)
                st["details"] += [(f"Pierce Ø{g(bore, 2)} through the {g(t_web, 2)} mm web", None, ""),
                                  ("Shear strength ≈ 0.8·kf", 0.8 * kf1, "N/mm²"), ("Piercing load", F, "kN")]
                st["calc"].append({"label": "Piercing", "p": 9, "s": 14, "cells": {"C45": phi, "C49": bore, "C50": t_web}})
                shape["shank"] = [dict(x) for x in final]
                shape["through"] = bore
        if op == "idle":
            shape = dict(st_list[-1]["shape"]) if st_list else {"head": [], "shank": [{"d": d0, "l": h0}], "recess": None}
        shape["hole"] = st["hole"]
        st["shape"] = shape
        peak = max(peak, st["F"])
        st_list.append(st)
    # ---- what can't be done
    if s0 > L["s_free"] + 1e-9:
        out["impossible"].append(f"The blank is {g(s0, 2)} × its Ø long and would buckle in the first upset (limit "
                                 f"{g(L['s_free'], 2)}): use a larger wire")
    if d0 >= D_pre * 0.98:
        out["impossible"].append(f"The wire Ø{g(d0, 2)} is as large as the part ({g(D_pre, 2)} over the corners): "
                                 "use a smaller wire")
    if out.get("xi", 0) > L["xi_max"] + 1e-9:
        out["checks"].append({"state": "warn", "title": "Upset edge", "desc": "Free surface expansion of the upset (edge cracking).",
                              "value": f"{out['xi']:.0f} %", "limit": f"≤ {L['xi_max']:.0f} %"})
    out["checks"].append({"state": "ok" if s0 <= L["s_free"] + 1e-9 else "bad", "title": "Blank length / Ø",
                          "desc": "The blank is upset free in the first blow: too long buckles.",
                          "value": f"{g(s0, 2)}", "limit": f"≤ {g(L['s_free'], 2)}"})
    out.update(V_part=V_part, V_blank=V_blank, V_head=V_blank, scrap=V_slug, d0=d0, d0_auto=d0_auto, L0=h0, h_stock=h0,
               s0=s0, n_up=1, n_ext=0, ext_mode=None, phi_ext=0.0, d_ext=d0, D_head=D_corner, H_head=H_part,
               head=[], shank=part, rec=None, trim=False, has_hex=bool(poly), layout=layout, n_min=n_min,
               n_min_strict=n_min, stations=st_list, peak=peak, tpl_used=out.get("tpl_used", False), pre_t=[],
               phi_head=phi - m.phi0, L=L, t_web=t_web, slug=V_slug)
    tools_for(out, template)
    return out


# ------------------------------------------------------------------ tooling
PERISHABLE = {"cutoff_quill": True, "cutoff_knife": True, "die_insert": True, "punch_insert": True, "recess_pin": True,
              "trim_die": True, "trim_punch": True, "back_pin": True, "pierce_punch": True, "pierce_die": True,
              "die_case": False, "die_backup": False, "kickout_pin": False,
              "punch_case": False, "punch_backup": False, "trim_holder": False}
ROLE_NAMES = {"cutoff_quill": "Cut-off quill", "cutoff_knife": "Cut-off knife", "die_insert": "Die insert",
              "die_case": "Die case", "die_backup": "Die backup and spacer", "kickout_pin": "Kickout pin",
              "punch_insert": "Punch insert", "punch_case": "Punch case (holder)", "punch_backup": "Punch backup and spacer",
              "recess_pin": "Recess pin", "trim_die": "Trim die", "trim_punch": "Trim punch (stripper)",
              "trim_holder": "Trim die holder", "back_pin": "Kickout pin (forms the back recess)",
              "pierce_punch": "Pierce punch", "pierce_die": "Pierce die (slug ejector bush)"}


def tools_for(res: dict, template: dict | None):
    """Size the tools of each station; with a template, reuse what fits.

    Perishable tools touch the part and change with its size (inserts, punches, pins, knife, quill, trim die).
    Non-perishable tools carry them (cases, holders, backups, spacers) and standard kickout pins.
    """
    d0, rec = res["d0"], res["rec"]
    tpl = {(t["station"], t["role"]): t["dims"] for t in (template or {}).get("tools", [])}
    tools = []

    def add(station, role, size, dims, reuse_if=None):
        old = tpl.get((station, role))
        status = "new" if template else ""
        if old is not None and reuse_if is not None:
            ok, keep = reuse_if(old)
            if ok:
                dims, status = dict(keep), "reuse"
                size = size_text(role, dims)
        tools.append({"station": station, "role": role, "name": ROLE_NAMES[role], "size": size, "dims": dims,
                      "perishable": PERISHABLE[role], "status": status})
        return dims

    same = lambda key, tol=0.02: (lambda old, cur: (abs(old.get(key, -1) - cur[key]) <= tol, old))  # noqa: E731

    # Cut-off (station 0)
    q = {"bore": round(d0 + 0.1, 2)}
    add(0, "cutoff_quill", size_text("cutoff_quill", q), q, lambda o: same("bore")(o, q))
    k = {"bore": round(d0 + 0.1, 2)}
    add(0, "cutoff_knife", size_text("cutoff_knife", k), k, lambda o: same("bore")(o, k))
    for st in res["stations"]:
        n, ops = st["n"], st["op"].split("+")
        if ops == ["idle"]:
            continue
        shape = st["shape"]
        if ops[0] in NUT_OPS:
            _nut_tools(res, st, add, tools, tpl, template)
            continue
        shank_end = shape["shank"][-1] if shape["shank"] else {"d": d0}
        d_end = seg_dmin(shank_end) if shape["shank"] else d0
        D_form = d0  # the punch works on the head end: its face covers the widest part formed there
        for h in shape["head"]:
            if h[0] == "seg":
                D_form = max(D_form, seg_dmax(h[1]))
            else:
                D_form = max(D_form, h[1] * (1.12 if h[0] == "cone" else 1.0))
        if "trim" in ops or "trim2" in ops:
            hs = [s for s in res["head"] if s.get("hex")]
            af = max(s["d"] for s in hs)
            e = af / COS30
            td = {"af": af}
            add(n, "trim_die", f"Hex AF {g(af, 2)} mm", td, lambda o: same("af")(o, td))
            tp = {"bore": round(d0 + 0.2, 2)}
            add(n, "trim_punch", f"Bore Ø{g(tp['bore'], 2)} mm", tp, lambda o: same("bore")(o, tp))
            need = ceil_std(2.5 * e)
            add(n, "trim_holder", f"For trim die Ø{g(need)} mm", {"od": need},
                lambda o: (o.get("od", 0) >= need, {"od": o.get("od", need)}))
            continue
        bore = d0 if not any(p.startswith("extrude") for p in ops) else d0
        high = any(p.startswith("extrude") for p in ops) or "recess" in ops
        od_min = ceil_std(max((3.0 if high else 2.5) * bore, bore + 16, 1.1 * D_form if "head" in ops else 0))
        ins = {"bore": round(bore, 2), "od": od_min}
        kept = add(n, "die_case", f"For insert Ø{g(od_min)} mm", {"od": od_min},
                   lambda o: (o.get("od", 0) >= od_min, {"od": o.get("od", od_min)}))
        ins["od"] = kept["od"]
        tools.insert(len(tools) - 1, {"station": n, "role": "die_insert", "name": ROLE_NAMES["die_insert"],
                                      "size": f"Bore Ø{g(bore, 2)}, OD Ø{g(ins['od'])} mm", "dims": ins,
                                      "perishable": True, "status": _same_status(tpl.get((n, "die_insert")), ins, template)})
        case_reused = tools[-1]["status"] == "reuse"
        add(n, "die_backup", "Backup plate and spacer set", {"od": ins["od"]},
            lambda o: (case_reused, o))
        kp = floor_half(0.7 * d_end)
        add(n, "kickout_pin", f"Ø{g(kp)} mm", {"d": kp},
            lambda o: (0.5 * d_end <= o.get("d", 0) <= 0.85 * d_end, {"d": o.get("d", kp)}))
        p_od = ceil_std(max(1.3 * D_form + 4, 2.0 * d0))
        pi = {"face": round(D_form, 2), "od": p_od}
        pc = add(n, "punch_case", f"For punch Ø{g(p_od)} mm", {"od": p_od},
                 lambda o: (o.get("od", 0) >= p_od, {"od": o.get("od", p_od)}))
        pi["od"] = pc["od"]
        tools.insert(len(tools) - 1, {"station": n, "role": "punch_insert", "name": ROLE_NAMES["punch_insert"],
                                      "size": f"Face Ø{g(D_form, 2)}, OD Ø{g(pi['od'])} mm", "dims": pi,
                                      "perishable": True, "status": _same_status(tpl.get((n, "punch_insert")), pi, template)})
        pcase_reused = tools[-1]["status"] == "reuse"
        add(n, "punch_backup", "Backup plate and spacer set", {"od": pi["od"]}, lambda o: (pcase_reused, o))
        if "recess" in ops and rec:
            rp = {"d": round(rec["d"], 2), "depth": round(rec["depth"], 2)}
            add(n, "recess_pin", f"{'Hex AF' if rec['kind'] == 'hex' else 'Ø'} {g(rec['d'], 2)} × {g(rec['depth'], 2)} mm", rp,
                lambda o: (abs(o.get("d", -1) - rp["d"]) <= 0.02 and abs(o.get("depth", -1) - rp["depth"]) <= 0.05, o))
    res["tools"] = tools


def _nut_tools(res, st, add, tools, tpl, template):
    n, ops = st["n"], st["op"].split("+")
    segs = st["shape"]["shank"]
    poly = [x for x in segs if x.get("hex")]
    D = max(seg_dmax(x) for x in segs)
    bore_txt = (f"{shape_name(poly[0])} AF {g(poly[0]['d'], 2)}" if poly and ops[0] not in ("nsquare", "nupset")
                else f"Bore Ø{g(D, 2)}")
    od_min = ceil_std(max(2.2 * D, D + 20))
    kept = add(n, "die_case", f"For insert Ø{g(od_min)} mm", {"od": od_min},
               lambda o: (o.get("od", 0) >= od_min, {"od": o.get("od", od_min)}))
    ins = {"bore": round(D, 2), "od": kept["od"]}
    tools.insert(len(tools) - 1, {"station": n, "role": "die_insert", "name": ROLE_NAMES["die_insert"],
                                  "size": f"{bore_txt}, OD Ø{g(ins['od'])} mm", "dims": ins,
                                  "perishable": True, "status": _same_status(tpl.get((n, "die_insert")), ins, template)})
    case_reused = tools[-1]["status"] == "reuse"
    add(n, "die_backup", "Backup plate and spacer set", {"od": ins["od"]}, lambda o: (case_reused, o))
    hole = st.get("hole")
    if ops[0] == "pierce":
        pp = {"d": round(res["bore"], 2)}
        add(n, "pierce_punch", f"Ø{g(pp['d'], 2)} mm", pp, lambda o: (abs(o.get("d", -1) - pp["d"]) <= 0.02, o))
        pd = {"d": round(res["bore"] + 0.1, 2)}
        add(n, "pierce_die", f"Bore Ø{g(pd['d'], 2)} mm", pd, lambda o: (abs(o.get("d", -1) - pd["d"]) <= 0.02, o))
    elif hole:
        bp = {"d": round(hole["d"], 2), "depth": round(hole["bot"], 2)}
        add(n, "back_pin", f"Nose Ø{g(bp['d'], 2)} × {g(bp['depth'], 2)} mm", bp,
            lambda o: (abs(o.get("d", -1) - bp["d"]) <= 0.02 and abs(o.get("depth", -1) - bp["depth"]) <= 0.05, o))
    else:
        kp = floor_half(0.6 * D)
        add(n, "kickout_pin", f"Ø{g(kp)} mm", {"d": kp},
            lambda o: (0.45 * D <= o.get("d", 0) <= 0.8 * D, {"d": o.get("d", kp)}))
    face = hole["d"] if hole else D
    p_od = ceil_std(max(1.3 * D + 4, 2.0 * face))
    pc = add(n, "punch_case", f"For punch Ø{g(p_od)} mm", {"od": p_od},
             lambda o: (o.get("od", 0) >= p_od, {"od": o.get("od", p_od)}))
    pi = {"face": round(face, 2), "od": pc["od"]}
    label = (f"Nose Ø{g(hole['d'], 2)} × {g(hole['top'], 2)} mm" if hole else f"Face Ø{g(D, 2)}") + f", OD Ø{g(pi['od'])} mm"
    if ops[0] != "pierce":
        tools.insert(len(tools) - 1, {"station": n, "role": "punch_insert", "name": ROLE_NAMES["punch_insert"], "size": label,
                                      "dims": pi, "perishable": True,
                                      "status": _same_status(tpl.get((n, "punch_insert")), pi, template)})
    pcase_reused = tools[-1]["status"] == "reuse" or ops[0] == "pierce"
    add(n, "punch_backup", "Backup plate and spacer set", {"od": pi["od"]}, lambda o: (pcase_reused, o))


def _same_status(old, cur, template):
    """A perishable tool is only reused if the template's one is exactly the same size."""
    if not template:
        return ""
    if old and all(abs(old.get(k, -1e9) - v) <= 0.02 for k, v in cur.items()):
        return "reuse"
    return "new"


def size_text(role, dims) -> str:
    if role in ("cutoff_quill", "cutoff_knife", "trim_punch"):
        return f"Bore Ø{g(dims.get('bore', 0), 2)} mm"
    if role == "trim_die":
        return f"Hex AF {g(dims.get('af', 0), 2)} mm"
    if role == "trim_holder":
        return f"For trim die Ø{g(dims.get('od', 0))} mm"
    if role == "die_case":
        return f"For insert Ø{g(dims.get('od', 0))} mm"
    if role == "punch_case":
        return f"For punch Ø{g(dims.get('od', 0))} mm"
    if role == "kickout_pin":
        return f"Ø{g(dims.get('d', 0))} mm"
    if role in ("die_backup", "punch_backup"):
        return "Backup plate and spacer set"
    return ", ".join(f"{k} {g(v, 2)}" for k, v in dims.items())


def template_from(res: dict, name: str = "", part_type: str = "") -> dict:
    """The recipe saved as a template: station layout, preform spread and the tool set with sizes."""
    return {"v": 1, "name": name, "part_type": part_type, "layout": res["layout"], "pre_t": [round(t, 4) for t in res["pre_t"]],
            "tools": [{"station": t["station"], "role": t["role"], "dims": t["dims"]} for t in res["tools"]],
            "source": {"d0": round(res["d0"], 3), "L0": round(res["L0"], 2), "stations": len(res["layout"]),
                       "head_d": round(res["D_head"], 2)}}
