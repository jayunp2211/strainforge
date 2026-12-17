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
SEG_RE = re.compile(r"^(\d+(?:\.\d+)?)(h?)(?:>(\d+(?:\.\d+)?))?x(\d+(?:\.\d+)?)$")
STD_STEP = 5.0  # tool diameters rounded up to the next 5 mm


# ------------------------------------------------------------------ profile text  "13hx7 21.5x2.5 10x12 8.9x28 8.9>7x1"
def parse_profile(text) -> list[dict]:
    segs = []
    for tok in str(text or "").replace(",", ".").replace(";", " ").lower().split():
        m = SEG_RE.match(tok)
        if not m:
            raise ValueError(f"Can't read the segment “{tok[:20]}”. Use Ø×length, e.g. 10x40, 13hx7 or 10>8x2")
        d, hexa, d2, length = float(m.group(1)), bool(m.group(2)), m.group(3), float(m.group(4))
        if d <= 0 or length <= 0 or d > 500 or length > 2000:
            raise ValueError(f"The segment “{tok[:20]}” is out of range")
        seg = {"d": d, "l": length, "hex": hexa}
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
        t = g(s["d"]) + ("h" if s.get("hex") else "")
        if s.get("d2") is not None:
            t += ">" + g(s["d2"])
        out.append(t + "x" + g(s["l"]))
    return " ".join(out)


def area(d, hexa=False) -> float:
    return COS30 * d * d if hexa else math.pi * d * d / 4


def seg_volume(s) -> float:
    if s.get("hex"):
        return area(s["d"], True) * s["l"]
    a, b = s["d"], s.get("d2", s["d"])
    return math.pi * s["l"] * (a * a + a * b + b * b) / 12


def seg_dmax(s) -> float:
    """Largest diameter seen from the side (across corners for a hex)."""
    if s.get("hex"):
        return s["d"] / COS30
    return max(s["d"], s.get("d2", s["d"]))


def seg_dmin(s) -> float:
    return min(s["d"], s.get("d2", s["d"]))


def ceil_std(x, step=STD_STEP) -> float:
    return math.ceil(x / step - 1e-9) * step


def floor_half(x) -> float:
    return max(0.5, math.floor(x * 2) / 2)


# ------------------------------------------------------------------ importing a drawing
def import_drawing(name: str, text: str) -> dict:
    """Read a side-view drawing (DXF, mm or inch) or a CSV of Ø,length rows into a profile."""
    name = (name or "").lower()
    if name.endswith(".csv") or name.endswith(".txt") or ("SECTION" not in text[:20000] and "," in text[:2000]):
        return _import_csv(text)
    return _import_dxf(text)


def _import_csv(text: str) -> dict:
    segs = []
    for raw in text.splitlines():
        cells = [c.strip() for c in re.split(r"[;,\t]", raw) if c.strip()]
        nums = []
        for c in cells:
            try:
                nums.append(float(c))
            except ValueError:
                pass
        hexa = any(c.lower() in ("hex", "h") for c in cells)
        if len(nums) == 2:
            segs.append({"d": nums[0], "l": nums[1], "hex": hexa})
        elif len(nums) >= 3:
            s = {"d": nums[0], "l": nums[2], "hex": hexa}
            if not hexa and abs(nums[1] - nums[0]) > 1e-9:
                s["d2"] = nums[1]
            segs.append(s)
    if not segs:
        raise ValueError("No rows found. Each row needs Ø and length (or Ø start, Ø end, length) from the head down")
    return {"profile": format_profile(segs), "notes": [f"Read {len(segs)} rows from the table."]}


def _dxf_pairs(text):
    lines = text.splitlines()
    for i in range(0, len(lines) - 1, 2):
        yield lines[i].strip(), lines[i + 1].strip()


def _bulge_points(p1, p2, bulge, n=8):
    if abs(bulge) < 1e-9:
        return [p2]
    (x1, y1), (x2, y2) = p1, p2
    theta = 4 * math.atan(bulge)
    c = math.hypot(x2 - x1, y2 - y1)
    if c < 1e-12:
        return [p2]
    r = c / (2 * math.sin(theta / 2))
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    h = r * math.cos(theta / 2)
    ux, uy = (x2 - x1) / c, (y2 - y1) / c
    cx, cy = mx - uy * h, my + ux * h
    a1 = math.atan2(y1 - cy, x1 - cx)
    return [(cx + abs(r) * math.cos(a1 + theta * k / n), cy + abs(r) * math.sin(a1 + theta * k / n)) for k in range(1, n + 1)]


def _parse_dxf(text: str):
    """Return (edges, centre lines, scale). Edges are polylines [(x, y), ...]."""
    edges, centres = [], []
    scale = 1.0
    pairs = list(_dxf_pairs(text))
    for i, (c, v) in enumerate(pairs):
        if c == "9" and v == "$INSUNITS" and i + 1 < len(pairs):
            try:
                u = int(pairs[i + 1][1])
                scale = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}.get(u, 1.0)
            except ValueError:
                pass
            break
    in_ent = False
    ent, cur = None, None

    def flush():
        if not ent or cur is None:
            return
        layer = (cur.get("8", "") + " " + cur.get("6", "")).upper()
        is_cl = any(k in layer for k in ("CENTER", "CENTRE", "AXIS", "DASHDOT", "HIDDEN", "PHANTOM", "DIM"))
        pts = []
        if ent == "LINE":
            pts = [(cur["10"], cur["20"]), (cur["11"], cur["21"])]
        elif ent in ("LWPOLYLINE", "POLYLINE"):
            vs, bs = cur.get("_v", []), cur.get("_b", [])
            if len(vs) >= 2:
                if cur.get("70", 0) & 1:
                    vs, bs = vs + [vs[0]], bs + [0.0]
                pts = [vs[0]]
                for k in range(1, len(vs)):
                    pts += _bulge_points(vs[k - 1], vs[k], bs[k - 1] if k - 1 < len(bs) else 0.0)
        elif ent == "ARC":
            cx, cy, r = cur["10"], cur["20"], cur["40"]
            a1, a2 = math.radians(cur.get("50", 0.0)), math.radians(cur.get("51", 360.0))
            if a2 <= a1:
                a2 += 2 * math.pi
            n = max(4, int((a2 - a1) / (math.pi / 24)))
            pts = [(cx + r * math.cos(a1 + (a2 - a1) * k / n), cy + r * math.sin(a1 + (a2 - a1) * k / n)) for k in range(n + 1)]
        if len(pts) >= 2:
            pts = [(x * scale, y * scale) for x, y in pts]
            (centres if is_cl else edges).append(pts)

    poly_open = None
    for c, v in pairs:
        if c == "2" and v == "ENTITIES":
            in_ent = True
            continue
        if not in_ent:
            continue
        if c == "0":
            if v == "VERTEX" and poly_open is not None:
                ent2 = {"_vertex": True}
                cur = ent2
                poly_open.setdefault("_pending", []).append(ent2)
                continue
            if poly_open is not None and v == "SEQEND":
                vs = [(p.get("10", 0.0), p.get("20", 0.0)) for p in poly_open.get("_pending", [])]
                poly_open["_v"] = vs
                poly_open["_b"] = [p.get("42", 0.0) for p in poly_open.get("_pending", [])]
                ent, cur = "POLYLINE", poly_open
                flush()
                poly_open, ent, cur = None, None, None
                continue
            flush()
            if v == "ENDSEC":
                break
            ent, cur = v, {}
            if v == "POLYLINE":
                poly_open = cur
            continue
        if cur is None:
            continue
        if c in ("8", "6"):
            cur[c] = v
            continue
        try:
            num = float(v)
        except ValueError:
            continue
        if c == "70":
            cur["70"] = int(num)
        elif ent == "LWPOLYLINE" and c == "10":
            cur.setdefault("_v", []).append([num, 0.0])
            cur.setdefault("_b", []).append(0.0)
        elif ent == "LWPOLYLINE" and c == "20" and cur.get("_v"):
            cur["_v"][-1][1] = num
        elif ent == "LWPOLYLINE" and c == "42" and cur.get("_b"):
            cur["_b"][-1] = num
        else:
            cur[c] = num
    for e in edges:
        for k, p in enumerate(e):
            e[k] = (float(p[0]), float(p[1]))
    return edges, centres


def _import_dxf(text: str) -> dict:
    edges, centres = _parse_dxf(text)
    if not edges:
        raise ValueError("No lines, arcs or polylines found in the drawing. Save it as an ASCII DXF of the side view")
    xs = [x for e in edges for x, _ in e]
    ys = [y for e in edges for _, y in e]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    notes = []
    # The axis: a centre line if there is one, otherwise along the longer side of the outline.
    horizontal = (x1 - x0) >= (y1 - y0)
    axis = None
    for cl in centres:
        (ax, ay), (bx, by) = cl[0], cl[-1]
        if abs(ay - by) < 1e-6 * max(1, abs(ax - bx)) and abs(ax - bx) > 0:
            horizontal, axis = True, ay
            break
        if abs(ax - bx) < 1e-6 * max(1, abs(ay - by)) and abs(ay - by) > 0:
            horizontal, axis = False, ax
            break

    def to_zr(p):
        return (p[0], p[1]) if horizontal else (p[1], p[0])

    E = [[to_zr(p) for p in e] for e in edges]
    zs_all = [z for e in E for z, _ in e]
    rs_all = [r for e in E for _, r in e]
    zlo, zhi, rlo, rhi = min(zs_all), max(zs_all), min(rs_all), max(rs_all)
    if axis is None:
        # Full outline: symmetric about the middle. Half section: the axis is the edge with the long straight line.
        mid = (rlo + rhi) / 2
        pts = {(round(z, 2), round(r, 2)) for e in E for z, r in e}
        mirrored = sum(1 for z, r in pts if (round(z, 2), round(2 * mid - r, 2)) in pts)
        if mirrored >= 0.7 * len(pts):
            axis = mid
            notes.append("Read as a full outline, symmetric about its middle.")
        else:
            def on_edge(level):
                tot = 0.0
                for e in E:
                    for (za, ra), (zb, rb) in zip(e, e[1:]):
                        if abs(ra - level) < 1e-3 and abs(rb - level) < 1e-3:
                            tot += abs(zb - za)
                return tot
            def touches(level):  # both end faces run from the axis to the outside
                return all(any(abs(z - zend) < 1e-3 and abs(r - level) < 1e-3 for e in E for z, r in e) for zend in (zlo, zhi))
            score = {lv: on_edge(lv) + (1e9 if touches(lv) else 0) for lv in (rlo, rhi)}
            axis = rlo if score[rlo] >= score[rhi] else rhi
            notes.append("Read as a half section with the axis on its straight edge.")
    else:
        notes.append("Used the centre line in the drawing as the axis.")
    # Radius along the axis: the outermost edge at each position.
    segs_all = [((za, abs(ra - axis)), (zb, abs(rb - axis))) for e in E for (za, ra), (zb, rb) in zip(e, e[1:])]
    breaks = sorted({round(z, 4) for e in E for z, _ in e})
    if len(breaks) < 2 or zhi - zlo <= 0:
        raise ValueError("The drawing has no length along its axis")

    def radius_at(z):
        best = None
        for (za, ra), (zb, rb) in segs_all:
            lo, hi = min(za, zb), max(za, zb)
            if lo - 1e-6 <= z <= hi + 1e-6 and hi - lo > 1e-9:
                r = ra + (rb - ra) * (z - za) / (zb - za)
                best = r if best is None else max(best, r)
        return best

    pieces = []
    for za, zb in zip(breaks, breaks[1:]):
        if zb - za < 1e-3:
            continue
        ra, rb = radius_at(za + 1e-4 * (zb - za)), radius_at(zb - 1e-4 * (zb - za))
        if ra is None or rb is None or max(ra, rb) < 1e-6:
            continue
        pieces.append([za, zb, 2 * ra, 2 * rb])
    if not pieces:
        raise ValueError("Couldn't find the outline around the axis")
    # Merge pieces that continue the same cylinder or cone.
    merged = [pieces[0]]
    for p in pieces[1:]:
        q = merged[-1]
        same_cyl = abs(q[2] - q[3]) < 0.01 and abs(p[2] - p[3]) < 0.01 and abs(q[3] - p[2]) < 0.01
        if q[1] - p[0] > -1e-3 and not same_cyl and abs(q[3] - p[2]) < 0.01 and abs(q[2] - q[3]) > 0.01 and abs(p[2] - p[3]) > 0.01:
            slope_q = (q[3] - q[2]) / (q[1] - q[0])
            slope_p = (p[3] - p[2]) / (p[1] - p[0])
            if abs(slope_q - slope_p) < 0.02 * max(abs(slope_q), 0.05):
                q[1], q[3] = p[1], p[3]
                continue
        if same_cyl:
            q[1] = p[1]
            continue
        merged.append(p)
    # Head end on top: the end whose quarter has the larger diameter.
    total = merged[-1][1] - merged[0][0]
    q1 = max(max(p[2], p[3]) for p in merged if p[0] < merged[0][0] + total / 4 + 1e-9)
    q4 = max(max(p[2], p[3]) for p in merged if p[1] > merged[-1][1] - total / 4 - 1e-9)
    if q4 > q1:
        merged = [[-p[1], -p[0], p[3], p[2]] for p in reversed(merged)]
        notes.append("Turned the part so the head is on top.")
    segs = []
    for za, zb, da, db in merged:
        s = {"d": round(da, 3), "l": round(zb - za, 3), "hex": False}
        if abs(da - db) >= 0.01:
            s["d2"] = round(db, 3)
        segs.append(s)
    notes.append(f"Found {len(segs)} segments, length {g(total, 2)} mm. A hex or a recess can't be seen in a side view: "
                 "mark hex segments and enter the recess in the next questions.")
    return {"profile": format_profile(segs), "notes": notes}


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
    "idle": "Not used (transfer only)",
}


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


def generate(part: list[dict], *, mat: Mat, d0=None, stations=4, mu=0.1, square="auto", combine="yes",
             hexmethod="trim", recess="none", rd=None, rdepth=None, limits=None, template=None) -> dict:
    L = dict(LIMITS, **(limits or {}))
    out = {"notes": [], "checks": [], "warnings": []}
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
                D_round = s["d"] / COS30 * 1.02
                scrap += (area(D_round) - area(s["d"], True)) * s["l"]
                s.update(d=D_round, hex=False)
    V_head = sum(seg_volume(s) for s in head) - (rec["V"] if rec else 0.0) + scrap
    V_blank = V_part - (rec["V"] if rec else 0.0) + scrap
    L0 = V_blank / A0
    h_stock = V_head / A0 if head else 0.0
    s0 = h_stock / d0 if head else 0.0
    D_head = max((seg_dmax(s) for s in round_head), default=d0)
    A_head = max((area(s["d"], s.get("hex")) if not s.get("d2") else area(max(s["d"], s["d2"])) for s in round_head), default=A0)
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
        + (["head"] if n_up else []) + (["recess"] if rec and rec_sep else []) + (["trim"] if trim else [])
    if rec and not rec_sep and n_up:
        need[need.index("head")] = "head+recess"
    n_min_strict = len(need)
    layout = list(need)
    # Combine to fit fewer stations: extrusion with the first preform, a separate recess with the head.
    if len(layout) > stations and combine == "yes":
        if "recess" in layout and "head" in layout:
            layout.remove("recess")
            layout[layout.index("head")] = "head+recess"
            out["notes"].append("The recess is formed together with the head to save a station.")
        for ex in ("extrude2", "extrude"):
            if len(layout) > stations and ex in layout:
                first_up = next((i for i, o in enumerate(layout) if o.split("+")[0] in ("preform", "head")), None)
                if first_up is not None:
                    layout.remove(ex)
                    first_up = next(i for i, o in enumerate(layout) if o.split("+")[0] in ("preform", "head"))
                    layout[first_up] = ex + "+" + layout[first_up]
                    out["notes"].append("The extrusion is combined with the first upsetting blow to save a station.")
    n_min = len(layout)
    # Spread out into more stations when there is room: square first, then an extra preform blow.
    extra = stations - len(layout)
    if extra > 0 and square in ("auto", "yes"):
        layout.insert(0, "square")
        extra -= 1
    if extra > 0 and head and n_up >= 1 and "head" in "".join(layout):
        hi = next(i for i, o in enumerate(layout) if "head" in o.split("+"))
        layout.insert(hi, "preform")
        extra -= 1
    if square == "yes" and "square" not in layout:
        layout.insert(0, "square")
    while extra > 0:
        layout.append("idle")
        extra -= 1
    # ---- a template keeps its layout when the new part needs the same kinds of operations
    tpl_used = False
    if template:
        tl = list(template["layout"])

        def kinds(lay):
            ops = [p for o in lay for p in o.split("+")]
            return {"ext": sum(o.startswith("extrude") for o in ops), "pre": ops.count("preform"),
                    "rec": "recess" in ops, "trim": "trim" in ops, "head": "head" in ops}
        kt, kn = kinds(tl), kinds(need)
        reason = None
        if kt["ext"] < kn["ext"]:
            reason = "this part needs more extrusion passes"
        elif kt["pre"] < kn["pre"]:
            reason = "this part needs more preform blows"
        elif kt["rec"] != kn["rec"] or kt["trim"] != kn["trim"] or kt["head"] != kn["head"]:
            reason = "this part has a different head (recess, hex trimming or no head)"
        elif kt["ext"] > kn["ext"] and not kn["ext"]:
            reason = "this part has no extruded shank"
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
              "details": [], "tools": [], "recess": False}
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
                st["s"] = stock_h / stock_d
                st["phi"], st["D"], st["H"] = r["phi"], D, H
                st["F"] += r["F"]
                st["W"] += r["W"]
                xi = (1 - (stock_d / D) ** 2) * 100
                st["xi"] = xi
                st["details"] += [("Stock entering: length / Ø", st["s"], ""), ("Preform mean Ø D", D, "mm"),
                                  ("Preform height H", H, "mm"), ("φ = ln(h0/h1)", r["phi"], ""), ("kf1", r["kf1"], "N/mm²"),
                                  ("Upsetting load", r["F"], "kN")]
                cur["head"] = [("cone", D, H)]
                stock_d, stock_h = D, H
                phi_head += r["phi"]
            elif part_op == "head":
                closed = 1.25 if has_hex and not trim else 1.0
                r = upset_load(m, V_head, stock_d, stock_h, D_head if not has_hex else math.sqrt(4 * A_head / math.pi),
                               H_head, phi_head, mu, closed)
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
                st["F"] += r["F"]
                st["W"] += r["W"]
                st["phi"] = r["phi"] if st["phi"] is None else st["phi"]
                st["recess"] = True
                st["details"] += [(f"Recess Ø{g(rec['d'], 2)} × {g(rec['depth'], 2)} deep", None, ""),
                                  ("φ = ln(d2²/(d2² − d1²))", r["phi"], ""), ("Recess load", r["F"], "kN")]
            elif part_op == "trim":
                hs = [s for s in head if s.get("hex")]
                for s in hs:
                    r = trim_load(m, s["d"] / COS30 * 1.02, s["d"], s["l"])
                    st["F"] += r["F"]
                    st["W"] += r["W"]
                    st["details"] += [(f"Trim hex AF {g(s['d'], 2)} from Ø{g(s['d'] / COS30 * 1.02, 2)}", None, ""),
                                      ("Trimming load", r["F"], "kN")]
                cur["head"] = [("seg", dict(s)) for s in head]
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
    # ---- tools for every station, reusing the template's non-perishable tools where they fit
    tools_for(out, template)
    return out


# ------------------------------------------------------------------ tooling
PERISHABLE = {"cutoff_quill": True, "cutoff_knife": True, "die_insert": True, "punch_insert": True, "recess_pin": True,
              "trim_die": True, "trim_punch": True, "die_case": False, "die_backup": False, "kickout_pin": False,
              "punch_case": False, "punch_backup": False, "trim_holder": False}
ROLE_NAMES = {"cutoff_quill": "Cut-off quill", "cutoff_knife": "Cut-off knife", "die_insert": "Die insert",
              "die_case": "Die case", "die_backup": "Die backup and spacer", "kickout_pin": "Kickout pin",
              "punch_insert": "Punch insert", "punch_case": "Punch case (holder)", "punch_backup": "Punch backup and spacer",
              "recess_pin": "Recess pin", "trim_die": "Trim die", "trim_punch": "Trim punch (stripper)",
              "trim_holder": "Trim die holder"}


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
        shank_end = shape["shank"][-1] if shape["shank"] else {"d": d0}
        d_end = seg_dmin(shank_end) if shape["shank"] else d0
        D_form = d0  # the punch works on the head end: its face covers the widest part formed there
        for h in shape["head"]:
            if h[0] == "seg":
                D_form = max(D_form, seg_dmax(h[1]) if not h[1].get("hex") else h[1]["d"] / COS30)
            else:
                D_form = max(D_form, h[1] * (1.12 if h[0] == "cone" else 1.0))
        if "trim" in ops:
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
