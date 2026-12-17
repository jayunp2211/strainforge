"""Read the final part from a customer drawing: DXF (ASCII or binary, any version), STEP (AP203/AP214/AP242)
or a CSV table. Every reader ends in the same place: line pieces in the (z, r) plane around the part axis,
whose outer envelope is the part's profile from the head down."""
from __future__ import annotations

import io
import math
import re

from .progression import format_profile, g

MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 8: 0.0254, 9: 0.0254, 10: 914.4}
CENTRE_WORDS = ("CENTER", "CENTRE", "AXIS", "DASHDOT", "PHANTOM", "CHAIN", "MITTE", "ACAD_ISO04", "ACAD_ISO08",
                "ACAD_ISO10")
SKIP_WORDS = ("HIDDEN", "DASHED", "ACAD_ISO02", "DIM", "TEXT", "HATCH", "TITLE", "BORDER", "FRAME", "NOTE",
              "SYMBOL", "DEFPOINTS", "ANNO")
SKIP_TYPES = {"DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION", "TEXT", "MTEXT", "ATTRIB", "ATTDEF", "HATCH",
              "MPOLYGON", "LEADER", "MLEADER", "MULTILEADER", "TOLERANCE", "POINT", "SOLID", "TRACE", "3DFACE",
              "IMAGE", "WIPEOUT", "VIEWPORT", "OLE2FRAME", "ACAD_TABLE", "REGION", "3DSOLID", "BODY", "MESH",
              "XLINE", "RAY"}


def read_part(name: str, data: bytes) -> dict:
    """Return {"profile", "notes", "views"?} or raise ValueError with a message for the engineer."""
    low = (name or "").lower()
    head = data[:4000]
    if low.endswith(".dwg") or head[:4] in (b"AC10", b"AC1."):
        if head[:2] == b"AC" and b"SECTION" not in head:
            raise ValueError("DWG files can't be read here. In your CAD program use Save As → DXF (any version) "
                             "and upload that file")
    if low.endswith((".stp", ".step")) or head.lstrip().startswith(b"ISO-10303-21"):
        return _read_step(data.decode("latin-1"))
    if low.endswith((".csv", ".txt")):
        return _read_csv(data.decode("utf-8", "replace"))
    if low.endswith(".dxf") or b"SECTION" in head or head.startswith(b"AutoCAD Binary DXF"):
        return _read_dxf(data)
    text = data.decode("utf-8", "replace")
    if "," in text[:2000] or ";" in text[:2000] or "\t" in text[:2000]:
        return _read_csv(text)
    raise ValueError("Upload a DXF, a STEP file or a CSV table")


# ------------------------------------------------------------------ CSV
def _read_csv(text: str) -> dict:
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


# ------------------------------------------------------------------ the profile from (z, r) pieces
def profile_from_pieces(pieces, notes, hexes=()):
    """pieces: [((z1, r1), (z2, r2)), ...] with r ≥ 0 around the axis. hexes: [(z1, z2, af)] ranges that are hex.
    Returns the profile segments (head first, the head being the end with the larger diameter)."""
    pieces = [p for p in pieces if abs(p[0][0] - p[1][0]) > 1e-6 or True]
    zs = sorted({round(z, 4) for p in pieces for z, _ in p})
    if len(zs) < 2 or zs[-1] - zs[0] <= 1e-6:
        raise ValueError("The drawing has no length along the part axis")
    span = zs[-1] - zs[0]
    tol = max(1e-4, span * 2e-5)

    def radius_at(z):
        best = None
        for (za, ra), (zb, rb) in pieces:
            lo, hi = min(za, zb), max(za, zb)
            if hi - lo > 1e-9 and lo - 1e-9 <= z <= hi + 1e-9:
                r = ra + (rb - ra) * (z - za) / (zb - za)
                best = r if best is None else max(best, r)
        return best

    raw = []
    for za, zb in zip(zs, zs[1:]):
        if zb - za < tol:
            continue
        r1, r2 = radius_at(za + (zb - za) / 3), radius_at(zb - (zb - za) / 3)
        if r1 is None or r2 is None:
            continue
        # The outline is straight between two break points: carry the thirds out to the ends.
        ra, rb = max(0.0, 2 * r1 - r2), max(0.0, 2 * r2 - r1)
        if max(ra, rb) < 1e-6:
            continue
        raw.append([za, zb, 2 * ra, 2 * rb])
    if not raw:
        raise ValueError("Couldn't find the outline around the part axis")
    # Join pieces that carry on the same cylinder or cone (arcs come in as many short cones).
    dtol = max(0.005, 1e-4 * max(max(p[2], p[3]) for p in raw))
    merged = [raw[0]]
    for p in raw[1:]:
        q = merged[-1]
        if abs(q[1] - p[0]) > tol * 10 or abs(q[3] - p[2]) > dtol:
            merged.append(p)
            continue
        q_cyl, p_cyl = abs(q[2] - q[3]) < dtol, abs(p[2] - p[3]) < dtol
        if q_cyl and p_cyl:
            q[1] = p[1]
            continue
        if not q_cyl and not p_cyl:
            sq = (q[3] - q[2]) / (q[1] - q[0])
            sp = (p[3] - p[2]) / (p[1] - p[0])
            if abs(sq - sp) <= 0.03 * max(abs(sq), abs(sp)) + 1e-9:
                q[1], q[3] = p[1], p[3]
                continue
        merged.append(p)
    # Fillets and radii come in as strings of short cones: keep them, but join runs shorter than
    # 1% of the length into one cone so the editor stays readable.
    small = span * 0.01
    out = []
    for p in merged:
        if out and (p[1] - p[0]) < small and (out[-1][1] - out[-1][0]) < small * 3 and \
                abs(out[-1][2] - out[-1][3]) > dtol and abs(p[2] - p[3]) > dtol and \
                (out[-1][3] - out[-1][2]) * (p[3] - p[2]) > 0:
            out[-1][1], out[-1][3] = p[1], p[3]
            continue
        out.append(p)
    merged = out
    total = merged[-1][1] - merged[0][0]
    q1 = max(max(p[2], p[3]) for p in merged if p[0] < merged[0][0] + total / 4 + 1e-9)
    q4 = max(max(p[2], p[3]) for p in merged if p[1] > merged[-1][1] - total / 4 - 1e-9)
    flipped = q4 > q1 + 1e-6
    if flipped:
        merged = [[-p[1], -p[0], p[3], p[2]] for p in reversed(merged)]
        hexes = [(-h[1], -h[0]) + tuple(h[2:]) for h in hexes]
        notes.append("Turned the part so the head is on top.")
    segs = []
    for za, zb, da, db in merged:
        s = {"d": round(da, 3), "l": round(zb - za, 3), "hex": False}
        mid = (za + zb) / 2
        hx = next((h for h in hexes if h[0] - tol <= mid <= h[1] + tol), None)
        if hx and abs(da - db) < dtol:
            s = {"d": round(hx[2], 2), "l": round(zb - za, 3), "hex": True}
            if len(hx) > 3 and hx[3] != 6:
                s["sides"] = hx[3]
        elif abs(da - db) >= dtol:
            s["d2"] = round(db, 3)
        segs.append(s)
    # Join neighbouring hex pieces.
    joined = []
    for s in segs:
        if joined and s["hex"] and joined[-1]["hex"] and abs(joined[-1]["d"] - s["d"]) < 1e-3 and \
                joined[-1].get("sides", 6) == s.get("sides", 6):
            joined[-1]["l"] = round(joined[-1]["l"] + s["l"], 3)
            continue
        joined.append(s)
    return joined, total


# ------------------------------------------------------------------ DXF
def _load_dxf(data: bytes):
    import os
    import tempfile

    from ezdxf import recover
    fd, path = tempfile.mkstemp(suffix=".dxf")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if data[:18] == b"AutoCAD Binary DXF":
            import ezdxf
            doc = ezdxf.readfile(path)
        else:
            doc, _audit = recover.readfile(path)  # any version, tolerates small errors
    except Exception as e:  # noqa: BLE001 - any parser failure is a bad file for the engineer
        raise ValueError("That DXF file couldn't be opened. Save it again from your CAD program as DXF") from e
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return doc


def _linetype(e, doc):
    lt = (e.dxf.get("linetype", "BYLAYER") or "BYLAYER").upper()
    layer = (e.dxf.get("layer", "0") or "0")
    if lt in ("BYLAYER", "BYBLOCK"):
        try:
            lt = (doc.layers.get(layer).dxf.get("linetype", "CONTINUOUS") or "CONTINUOUS").upper()
        except Exception:  # noqa: BLE001
            lt = "CONTINUOUS"
    return lt, layer.upper()


def _dxf_paths(doc):
    """Flatten the model space into polylines; returns (outline paths, centre lines, notes)."""
    from ezdxf import path as ezpath
    msp = doc.modelspace()
    edges, centres = [], []
    skipped = 0

    def visit(e, depth=0):
        nonlocal skipped
        t = e.dxftype()
        if t in SKIP_TYPES:
            return
        if t == "INSERT":
            if depth > 6:
                return
            try:
                for sub in e.virtual_entities():
                    visit(sub, depth + 1)
            except Exception:  # noqa: BLE001 - a broken block shouldn't stop the rest
                skipped += 1
            return
        lt, layer = _linetype(e, doc)
        is_centre = any(k in lt for k in CENTRE_WORDS) or any(k in layer for k in CENTRE_WORDS)
        if not is_centre and (any(k in lt for k in SKIP_WORDS[:3]) or any(k in layer for k in SKIP_WORDS)):
            return
        if t not in ("LINE", "ARC", "CIRCLE", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"):
            return
        try:
            p = ezpath.make_path(e)
            pts = [(v.x, v.y) for v in p.flattening(0.01)]
        except Exception:  # noqa: BLE001
            skipped += 1
            return
        if len(pts) < 2:
            return
        if t == "CIRCLE":
            is_centre = False
        (centres if is_centre and t in ("LINE", "LWPOLYLINE", "POLYLINE") else edges).append(pts)

    for e in msp:
        visit(e)
    return edges, centres, skipped


def _components(edges):
    """Group the polylines into connected drawings (views) by touching ends or overlapping lines."""
    n = len(edges)
    boxes = []
    for e in edges:
        xs, ys = [p[0] for p in e], [p[1] for p in e]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
    allx = [b[0] for b in boxes] + [b[2] for b in boxes]
    ally = [b[1] for b in boxes] + [b[3] for b in boxes]
    size = max(max(allx) - min(allx), max(ally) - min(ally), 1e-6)
    tol = size * 2e-3
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def near_poly(pt, e):
        x, y = pt
        for (ax, ay), (bx, by) in zip(e, e[1:]):
            dx, dy = bx - ax, by - ay
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 < 1e-18 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2))
            if math.hypot(ax + t * dx - x, ay + t * dy - y) <= tol:
                return True
        return False

    # Bucket by box so big drawings stay quick.
    order = sorted(range(n), key=lambda k: boxes[k][0])
    for ii, i in enumerate(order):
        bi = boxes[i]
        for j in order[ii + 1:]:
            bj = boxes[j]
            if bj[0] > bi[2] + tol:
                break
            if bj[1] > bi[3] + tol or bj[3] < bi[1] - tol:
                continue
            if find(i) == find(j):
                continue
            ei, ej = edges[i], edges[j]
            if any(near_poly(p, ej) for p in (ei[0], ei[-1])) or any(near_poly(p, ei) for p in (ej[0], ej[-1])):
                parent[find(i)] = find(j)
    groups = {}
    for k in range(n):
        groups.setdefault(find(k), []).append(k)
    return [[edges[k] for k in ks] for ks in groups.values()]


def _box(es):
    xs = [p[0] for e in es for p in e]
    ys = [p[1] for e in es for p in e]
    return min(xs), min(ys), max(xs), max(ys)


def _straight_share(es):
    """Share of the drawn length that runs straight along x or y: high for a side view, low for an end view."""
    tot = par = 0.0
    for e in es:
        for (ax, ay), (bx, by) in zip(e, e[1:]):
            L = math.hypot(bx - ax, by - ay)
            tot += L
            if L > 0 and (abs(bx - ax) < 1e-6 * L + 1e-9 or abs(by - ay) < 1e-6 * L + 1e-9):
                par += L
    return par / tot if tot else 0.0


def _view_profile(es, centres, notes_out):
    """Try to read one view as a side view of a turned part. Returns (segs, total, quality) or raises."""
    x0, y0, x1, y1 = _box(es)
    w, h = x1 - x0, y1 - y0
    share = _straight_share(es)
    if share < 0.35:
        raise ValueError("an end view or a detail, not a side view")
    best = None
    for horizontal in ((True, False) if w >= h else (False, True)):
        notes = []

        def zr(p):
            return (p[0], p[1]) if horizontal else (p[1], p[0])

        E = [[zr(p) for p in e] for e in es]
        zlo, zhi = (x0, x1) if horizontal else (y0, y1)
        rlo, rhi = (y0, y1) if horizontal else (x0, x1)
        if zhi - zlo <= 0 or rhi - rlo <= 0:
            continue
        cands = []
        # A centre line along this direction inside the view.
        for cl in centres:
            a, b = zr(cl[0]), zr(cl[-1])
            if abs(a[1] - b[1]) < 1e-3 * max(1.0, abs(a[0] - b[0])) and rlo - 1e-6 <= a[1] <= rhi + 1e-6 and \
                    min(a[0], b[0]) < zhi and max(a[0], b[0]) > zlo:
                cands.append((a[1], "centre"))
                cands.append((a[1], "half"))
        mid = (rlo + rhi) / 2
        cands += [(mid, "full"), (rlo, "half"), (rhi, "half")]
        segs_all = [(a, b) for e in E for a, b in zip(e, e[1:])]

        def side_env(axis, sign, z):
            best_r = None
            for (za, ra), (zb, rb) in segs_all:
                lo, hi = min(za, zb), max(za, zb)
                if hi - lo > 1e-9 and lo <= z <= hi:
                    r = (ra + (rb - ra) * (z - za) / (zb - za) - axis) * sign
                    if r > -1e-6:
                        best_r = r if best_r is None else max(best_r, r)
            return best_r

        samples = [zlo + (zhi - zlo) * (k + 0.5) / 40 for k in range(40)]
        ztol = 1e-3 * (zhi - zlo)
        # Both end faces of a side view are drawn across the axis direction.
        ends = sum(1 for zend in (zlo, zhi) if any(abs(za - zend) < ztol and abs(zb - zend) < ztol and abs(ra - rb) > 0
                                                   for (za, ra), (zb, rb) in segs_all)) / 2
        tried = set()
        for axis, kind in cands:
            key = (round(axis, 4), kind == "half")
            if key in tried:
                continue
            tried.add(key)
            up = [side_env(axis, 1, z) for z in samples]
            dn = [side_env(axis, -1, z) for z in samples]
            scale = (rhi - rlo) or 1.0
            if kind in ("centre", "full"):
                agree = sum(1 for a, b in zip(up, dn) if a is not None and b is not None and a > 0.02 * scale
                            and abs(a - b) < 0.02 * scale)
                score = agree / len(samples)
                if score < 0.6:
                    continue
                q = score + (0.5 if kind == "centre" else 0.3) + share + ends
            else:
                c_up = sum(1 for a in up if a is not None and a > 1e-6) / len(samples)
                c_dn = sum(1 for b in dn if b is not None and b > 1e-6) / len(samples)
                cover = max(c_up, c_dn)
                lo_side = dn if c_up >= c_dn else up
                other = sum(1 for b in lo_side if b is not None and b > 0.01 * scale) / len(samples)
                if cover < 0.6 or other > 0.05:
                    continue
                # The axis edge is a long straight line and both end faces reach it.
                on_axis = sum(abs(zb - za) for (za, ra), (zb, rb) in segs_all
                              if abs(ra - axis) < 1e-3 * scale and abs(rb - axis) < 1e-3 * scale)
                q = cover * 0.5 + min(1.0, on_axis / (zhi - zlo)) * 0.3 + share + ends + \
                    (0.4 if any(abs(c[0] - axis) < 1e-6 for c in cands[:-3]) else 0.0)
            sign = 1
            if kind == "half":
                sign = 1 if sum(1 for a in up if a and a > 1e-6) >= sum(1 for b in dn if b and b > 1e-6) else -1
            pieces = [((za, max(0.0, (ra - axis) * sign)), (zb, max(0.0, (rb - axis) * sign))) for (za, ra), (zb, rb) in segs_all
                      if (ra - axis) * sign > -1e-6 or (rb - axis) * sign > -1e-6]
            try:
                segs, total = profile_from_pieces(pieces, notes)
            except ValueError:
                continue
            label = {"centre": "Used the centre line as the part axis.",
                     "full": "Read as a full outline, symmetric about its middle.",
                     "half": "Read as a half section with the axis on its straight edge."}[kind]
            if best is None or q > best[2]:
                best = (segs, total, q, [label] + notes)
    if best is None:
        raise ValueError("not a side view")
    notes_out.extend(best[3])
    return best[0], best[1], best[2]


def _read_dxf(data: bytes) -> dict:
    doc = _load_dxf(data)
    edges, centres, skipped = _dxf_paths(doc)
    if not edges:
        raise ValueError("No outline found in the DXF (only text, dimensions or hidden lines). Make sure the side view "
                         "of the part is in model space")
    hdr = doc.header
    units = int(hdr.get("$INSUNITS", 0) or 0)
    scale = MM.get(units, 1.0)
    unit_note = None
    if units == 0:
        if int(hdr.get("$MEASUREMENT", 1) or 0) == 0:
            scale, unit_note = 25.4, "The drawing has no units set and uses imperial settings: read it as inches."
        else:
            unit_note = "The drawing has no units set: read it as mm."
    elif units == 1:
        unit_note = "The drawing is in inches: converted to mm."
    if scale > 1.0 and units != 1:
        span = max(max(p[0] for e in edges for p in e) - min(p[0] for e in edges for p in e),
                   max(p[1] for e in edges for p in e) - min(p[1] for e in edges for p in e))
        if span * scale > 2000 >= span:
            scale, unit_note = 1.0, "The drawing's units say metres or cm, but the sizes only make sense in mm: read as mm."
    groups = _components(edges)
    # Leave out drawing frames and title blocks: a view whose box holds other views.
    boxes = [_box(gp) for gp in groups]

    def inside(a, b):
        return a[0] >= b[0] - 1e-6 and a[1] >= b[1] - 1e-6 and a[2] <= b[2] + 1e-6 and a[3] <= b[3] + 1e-6

    def on_border(gp, b):
        tol = 0.01 * max(b[2] - b[0], b[3] - b[1])
        tot = edge = 0.0
        for e in gp:
            for (ax, ay), (bx, by) in zip(e, e[1:]):
                L = math.hypot(bx - ax, by - ay)
                tot += L
                if (abs(ax - bx) < tol and min(abs(ax - b[0]), abs(ax - b[2])) < tol) or \
                        (abs(ay - by) < tol and min(abs(ay - b[1]), abs(ay - b[3])) < tol):
                    edge += L
        return edge / tot if tot else 0.0

    views = []
    for k, gp in enumerate(groups):
        holds = sum(1 for j, b in enumerate(boxes) if j != k and inside(b, boxes[k]))
        if holds and on_border(gp, boxes[k]) > 0.6:
            continue  # a sheet frame or title block
        x0, y0, x1, y1 = boxes[k]
        if max(x1 - x0, y1 - y0) <= 0:
            continue
        notes = []
        try:
            segs, total, q = _view_profile(gp, centres, notes)
        except ValueError:
            continue
        # Straight axis-parallel length counts for a side view; an end view is mostly circles.
        size = math.hypot(x1 - x0, y1 - y0)
        views.append({"segs": segs, "total": total, "q": q + min(len(segs), 12) * 0.05, "size": size, "notes": notes})
    if not views:
        raise ValueError("Couldn't find a side view of a turned part in the drawing. Upload the side view "
                         "(full outline or half section)")
    big = max(v["size"] for v in views)
    views = [v for v in views if v["size"] >= 0.15 * big and len(v["segs"]) >= 1]
    views.sort(key=lambda v: (-(v["q"] + v["size"] / big), ))
    out = []
    for v in views[:4]:
        segs = [dict(s, d=round(s["d"] * scale, 3), l=round(s["l"] * scale, 3),
                     **({"d2": round(s["d2"] * scale, 3)} if "d2" in s else {})) for s in v["segs"]]
        out.append({"profile": format_profile(segs), "length": round(v["total"] * scale, 2), "segments": len(segs),
                    "notes": v["notes"]})
    best = out[0]
    notes = list(best["notes"])
    if unit_note:
        notes.insert(0, unit_note)
    if len(out) > 1:
        notes.append(f"The drawing has {len(out)} views that look like a part: picked the clearest one. "
                     "Pick another below if it's wrong.")
    if skipped:
        notes.append(f"Skipped {skipped} items that couldn't be read.")
    notes.append(f"Found {best['segments']} segments, length {g(best['length'], 2)} mm. A hex can't be told from a "
                 "round in a side view: set the hex rows, and enter the recess in the later questions.")
    res = {"profile": best["profile"], "notes": notes}
    if len(out) > 1:
        res["views"] = [{"profile": v["profile"], "label": f"{v['segments']} segments, {g(v['length'], 2)} mm long"}
                        for v in out]
    return res


# ------------------------------------------------------------------ STEP
_ENT = re.compile(r"#(\d+)\s*=\s*([A-Z0-9_]+)\s*\((.*)\)\s*$", re.S)


def _step_entities(text: str) -> dict:
    data = text.split("DATA;", 1)[-1]
    data = re.sub(r"/\*.*?\*/", "", data, flags=re.S)
    ents = {}
    for stmt in re.split(r";\s*(?=#\d+\s*=|ENDSEC)", data):
        stmt = stmt.strip()
        m = _ENT.match(stmt)
        if m:
            ents[int(m.group(1))] = (m.group(2), m.group(3))
        elif stmt.startswith("#") and "=" in stmt:
            # Complex entity, e.g. #5=(LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.))
            k, _, body = stmt.partition("=")
            try:
                ents[int(k.strip()[1:])] = ("COMPLEX", body.strip())
            except ValueError:
                pass
    return ents


def _args(s: str) -> list:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _nums(s: str):
    return [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)]


def _read_step(text: str) -> dict:
    ents = _step_entities(text)
    if not ents:
        raise ValueError("That STEP file has no geometry")
    scale, unit_note = 1.0, None
    for typ, body in ents.values():
        if typ == "COMPLEX" and "LENGTH_UNIT" in body:
            if ".MILLI." in body and ".METRE." in body:
                scale = 1.0
            elif ".CENTI." in body:
                scale = 10.0
            elif ".METRE." in body:
                scale = 1000.0
            if "CONVERSION_BASED_UNIT" in body and ("INCH" in body.upper()):
                scale, unit_note = 25.4, "The STEP file is in inches: converted to mm."
            break
    cache = {}

    def ref(a):
        a = a.strip()
        return int(a[1:]) if a.startswith("#") else None

    def point(i):
        if i in cache:
            return cache[i]
        typ, body = ents.get(i, ("", ""))
        v = None
        if typ in ("CARTESIAN_POINT", "DIRECTION"):
            args = _args(body)
            v = tuple(_nums(args[-1]))[:3] if args else None
            if v is not None and len(v) == 2:
                v = (v[0], v[1], 0.0)
        elif typ == "VERTEX_POINT":
            v = point(ref(_args(body)[-1]))
        cache[i] = v
        return v

    def placement(i):
        typ, body = ents.get(i, ("", ""))
        if typ != "AXIS2_PLACEMENT_3D":
            return None
        a = _args(body)
        loc = point(ref(a[1]))
        ax = point(ref(a[2])) if len(a) > 2 and a[2] != "$" else (0.0, 0.0, 1.0)
        ref_dir = point(ref(a[3])) if len(a) > 3 and a[3] != "$" else None
        return loc, _unit(ax), ref_dir

    circles, lines = [], []
    surf_axes = []
    for i, (typ, body) in ents.items():
        if typ in ("CYLINDRICAL_SURFACE", "CONICAL_SURFACE", "CIRCLE", "TOROIDAL_SURFACE"):
            a = _args(body)
            pl = placement(ref(a[1])) if len(a) > 1 else None
            if pl and pl[0] and pl[1]:
                surf_axes.append((typ, pl[0], pl[1], _nums(a[2])[0] if len(a) > 2 and _nums(a[2]) else 0.0))
        if typ == "EDGE_CURVE":
            a = _args(body)
            if len(a) < 4:
                continue
            v1, v2, geo = point(ref(a[1])), point(ref(a[2])), ents.get(ref(a[3]), ("", ""))
            if v1 is None or v2 is None:
                continue
            if geo[0] == "LINE":
                lines.append((v1, v2))
            elif geo[0] == "CIRCLE":
                ga = _args(geo[1])
                pl = placement(ref(ga[1]))
                if pl:
                    circles.append((pl[0], pl[1], _nums(ga[2])[0], v1, v2))
            else:
                lines.append((v1, v2))  # B-spline and others: use their end points
    if not surf_axes and not circles:
        raise ValueError("The STEP file has no round faces: is it a turned part?")
    # The part axis: the direction most round faces share, weighted by radius.
    votes = []
    for _t, loc, ax, r in surf_axes + [("CIRCLE", c[0], c[1], c[2]) for c in circles]:
        for v in votes:
            if abs(abs(_dot(v[0], ax)) - 1) < 1e-4:
                v[1] += 1 + r
                v[2].append(loc)
                break
        else:
            votes.append([ax, 1 + r, [loc]])
    axis_dir, _w, locs = max(votes, key=lambda v: v[1])
    # A point on the axis: the location most of those faces share once moved along the axis.
    def perp(p):
        t = _dot(p, axis_dir)
        return tuple(p[k] - t * axis_dir[k] for k in range(3))
    buckets = {}
    for p in locs:
        q = perp(p)
        key = tuple(round(c, 2) for c in q)
        buckets[key] = buckets.get(key, 0) + 1
    origin = max(buckets.items(), key=lambda kv: kv[1])[0]

    def zr(p):
        z = _dot(p, axis_dir)
        q = perp(p)
        return z, math.dist(q, origin)

    def on_axis(p):
        return math.dist(perp(p), origin) < 1e-3 * max(1.0, abs(_dot(p, axis_dir)))

    bu = _unit(_cross(axis_dir, (1.0, 0.0, 0.0) if abs(axis_dir[0]) < 0.9 else (0.0, 1.0, 0.0)))
    bv = _cross(axis_dir, bu)
    pieces = []
    for c_loc, c_ax, r, v1, v2 in circles:
        if abs(abs(_dot(c_ax, axis_dir)) - 1) < 1e-4 and on_axis(c_loc):
            z = _dot(c_loc, axis_dir)
            pieces.append(((z, r), (z, r)))
    angles = {}
    for a, b in lines:
        (za, ra), (zb, rb) = zr(a), zr(b)
        pieces.append(((za, ra), (zb, rb)))
        if abs(za - zb) > 1e-6 and abs(ra - rb) < 1e-6 and ra > 1e-6:
            # An axial straight edge off the axis: a corner of a hex (or a seam of a cylinder).
            q = perp(tuple(a[k] - origin[k] for k in range(3)))
            ang = math.degrees(math.atan2(_dot(q, bv), _dot(q, bu)))
            key = (round(min(za, zb), 3), round(max(za, zb), 3), round(ra, 3))
            angles.setdefault(key, set()).add(round(ang % 360.0, 0))
    hexes = []
    for key, angs in angles.items():
        n = len(angs)
        if n in (4, 6, 8, 12):
            # Corners of a regular polygon: n axial edges evenly spread around the axis.
            a = sorted(angs)
            gaps = [((a[(k + 1) % n] - a[k]) % 360.0) for k in range(n)]
            if all(abs(gp - 360.0 / n) < 1.5 for gp in gaps):
                hexes.append((key[0], key[1], 2 * key[2] * math.cos(math.pi / n), n))
    pieces = [((za * 1.0, ra), (zb, rb)) for (za, ra), (zb, rb) in pieces]
    # A hole through the part (a nut): a round face on the axis, smaller than the outside, running most of the length.
    zall = [z for p in pieces for z, _ in p]
    span = (max(zall) - min(zall)) if zall else 0.0
    bore = None
    by_r = {}
    for c_loc, c_ax, r, v1, v2 in circles:
        if abs(abs(_dot(c_ax, axis_dir)) - 1) < 1e-4 and on_axis(c_loc):
            by_r.setdefault(round(r, 3), []).append(_dot(c_loc, axis_dir))
    def env(z):
        return max((max(ra, rb) for (za, ra), (zb, rb) in pieces if min(za, zb) - 1e-6 <= z <= max(za, zb) + 1e-6
                    and abs(za - zb) > 1e-9), default=0.0)

    for (za, ra), (zb, rb) in pieces:
        if abs(ra - rb) < 1e-6 and abs(za - zb) > 0.5 * span and ra > 0.2:
            zs = [min(za, zb) + abs(zb - za) * (k + 0.5) / 10 for k in range(10)]
            # Inside the part: something larger surrounds it all along its length.
            if all(env(z) > 1.15 * ra for z in zs) and (bore is None or ra < bore / 2):
                bore = 2 * ra
    notes = []
    if unit_note:
        notes.append(unit_note)
    segs, total = profile_from_pieces(pieces, notes, hexes)
    if scale != 1.0:
        segs = [dict(s, d=round(s["d"] * scale, 3), l=round(s["l"] * scale, 3),
                     **({"d2": round(s["d2"] * scale, 3)} if "d2" in s else {})) for s in segs]
        total *= scale
    poly = [s for s in segs if s["hex"]]
    notes.append(f"Read the 3D model around its axis: {len(segs)} segments, length {g(total, 2)} mm"
                 + (f", {poly[0].get('sides', 6)}-sided flats AF {g(poly[0]['d'], 2)} mm" if poly else "")
                 + (f", hole Ø{g(bore * scale, 2)} mm through it" if bore else "") + ".")
    if not bore:
        notes.append("A recess isn't read from the model: enter it in the later questions.")
    out = {"profile": format_profile(segs), "notes": notes}
    if bore:
        out["bore"] = round(bore * scale, 3)
    return out


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(v):
    if not v:
        return (0.0, 0.0, 1.0)
    n = math.sqrt(_dot(v, v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)
