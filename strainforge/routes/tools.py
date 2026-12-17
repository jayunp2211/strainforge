"""Calculators the site owner built, open to everyone like the main calculator."""
import json

from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse

from .. import builtin, config, db
from ..drawings import SVG_CSS, SVG_DEFS
from ..formula import run
from fastapi.responses import RedirectResponse

from .common import (WS, can_report, flash_redirect, is_uuid, jresp, library, load_session, need_login, page,
                     project_choice, read_json, set_cookie, tool_nav, workspace_materials)

router = APIRouter()


def published_tools():
    return db.tools(published_only=True) if config.DATABASE_URL else []


@router.get("/tools", response_class=HTMLResponse)
def tools_index(request: Request):
    """The start page for everyone but the site owner (it is also served at /)."""
    s = load_session(request)
    project = request.query_params.get("project", "")
    pq = f"?project={project}" if is_uuid(project) else ""
    return page(request, "tools.html", s, tools=published_tools(), builtins=list(builtin.TOOLS.values()),
                canonical_path="/", pq=pq)


@router.get("/tools/{slug}")
def old_tool_address(request: Request, slug: str):
    """Tools open inside the Calculator section now; keep the old addresses working."""
    query = request.url.query
    return RedirectResponse(f"/calculator/{slug[:60]}" + (f"?{query}" if query else ""), 301)


@router.get("/calculator/{slug}", response_class=HTMLResponse)
def tool_page(request: Request, slug: str, calc: str | None = None):
    from .calculator import projects_boot
    s = load_session(request)
    bt = builtin.get(slug)
    if bt:
        saved, switch_to = None, None
        if calc:
            if not s.signed_in:
                return need_login(request)
            saved = db.get_calc(s.user_id, calc) if is_uuid(calc) else None
            if not saved or saved.get("tool") != slug:
                return flash_redirect("/history", err="That saved result doesn't exist or isn't shared with you.")
            wsid = str(saved["workspace_id"])
            if not s.ws or s.ws["id"] != wsid:
                s.ws = next((w for w in s.workspaces if w["id"] == wsid), s.ws)
                switch_to = wsid
        else:
            db.count_view("tool:" + slug)
        extra = {}
        if bt.get("steps") and slug == "progression":
            extra = {"canTemplate": can_report(s), "signedIn": s.signed_in,
                     "templates": _templates(s) if (s.signed_in and s.ws) else [],
                     "materials": [{"name": m["name"], "C": m["C"], "n": m["n"], "Rm": m.get("Rm"), "custom": bool(m.get("custom"))}
                                   for m in (workspace_materials(s)[0] if s.signed_in else library())]}
        boot = {"tool": builtin.public_spec(bt), "saved": saved, "canSave": bool(s.signed_in and s.ws), **extra,
                "canReport": can_report(s),
                "workspace": {"name": s.ws["name"], "kind": s.ws["kind"]} if s.ws else None,
                "user": s.name if s.signed_in else "", "projects": projects_boot(s, request, saved)}
        resp = page(request, "builtin_tool.html", s, t=bt, saved=saved, can_report=can_report(s), canonical_path=f"/calculator/{slug}",
                    tool_nav=tool_nav(), tool_slug=slug,
                    svg_css=SVG_CSS, svg_defs=SVG_DEFS,
                    boot=json.dumps(jsonable_encoder(boot), ensure_ascii=False).replace("</", "<\\/"))
        if switch_to:
            set_cookie(resp, WS, switch_to)
        return resp
    t = db.tool(slug[:60]) if config.DATABASE_URL else None
    if not t or (not t["published"] and not s.is_site_admin):
        return flash_redirect("/tools", err="That calculator isn't available.")
    if t["published"]:
        db.tool_viewed(t["id"])
        db.count_view("tool:" + t["slug"])
    mats = workspace_materials(s)[0] if s.signed_in else library()
    boot = {"slug": t["slug"], "spec": t["spec"], "materials": mats if t["spec"].get("material") else []}
    return page(request, "tool.html", s, t=t, canonical_path=f"/calculator/{t['slug']}", tool_nav=tool_nav(), tool_slug=t["slug"],
                boot=json.dumps(jsonable_encoder(boot), ensure_ascii=False).replace("</", "<\\/"))


@router.post("/api/tools/{slug}")
async def tool_run(request: Request, slug: str):
    bt = builtin.get(slug)
    if bt:
        body = await read_json(request)
        values = body.get("values") if isinstance(body, dict) else None
        if not isinstance(values, dict):
            return jresp({"error": "Send the inputs as values"}, 400)
        return jresp(bt["calculate"](values))
    s = load_session(request)
    t = db.tool(slug[:60]) if config.DATABASE_URL else None
    if not t or (not t["published"] and not s.is_site_admin):
        return jresp({"error": "Not found"}, 404)
    body = await read_json(request)
    mats = workspace_materials(s)[0] if s.signed_in else library()
    mat = next((m for m in mats if m["name"] == body.get("material")), None) or (mats[0] if mats else None)
    return jresp({"outputs": run(t["spec"], body.get("values") or {}, mat), "material": mat})


# ------------------------------------------------------------------ saved tool results

def _tool_summary(res: dict) -> dict:
    states = [c["state"] for c in res.get("checks", [])]
    kpis = [{"label": k["label"], "value": k.get("value"), "unit": k.get("unit", ""), "text": k.get("text")}
            for k in res.get("kpis", [])[:2]]
    return {"kpis": kpis,
            "status": "bad" if ("bad" in states or res.get("warnings")) else "warn" if "warn" in states else "ok"}


def _tool_row(bt, body: dict) -> dict:
    values = body.get("values")
    if not isinstance(values, dict):
        raise ValueError("send the inputs as values")
    clean = builtin.clean_values(bt, values)
    res = bt["calculate"](clean)
    row = {"title": str(body.get("title") or "").strip()[:120] or "Untitled " + bt["title"].lower(),
           "notes": str(body.get("notes") or "")[:4000], "tool": bt["slug"], "process": 0, "shape": 0,
           "material": "", "inputs": clean, "summary": _tool_summary(res)}
    choice = project_choice(body)
    if choice is not False:
        row["project"] = choice
    return row


@router.post("/api/tools/{slug}/saved")
async def tool_save(request: Request, slug: str):
    bt = builtin.get(slug)
    if not bt:
        return jresp({"error": "Not found"}, 404)
    s = load_session(request)
    if not s.signed_in or not s.ws:
        return jresp({"error": "Create a free account to save results"}, 401)
    body = await read_json(request)
    try:
        row = _tool_row(bt, body)
    except (KeyError, ValueError, TypeError) as e:
        return jresp({"error": f"Could not save: {e}"}, 400)
    try:
        return jresp(db.create_calc(s.user_id, s.ws["id"], row))
    except ValueError as e:
        return jresp({"error": str(e)}, 400)


@router.put("/api/tools/{slug}/saved/{cid}")
async def tool_update(request: Request, slug: str, cid: str):
    bt = builtin.get(slug)
    s = load_session(request)
    if not bt or not is_uuid(cid):
        return jresp({"error": "Not found"}, 404)
    if not s.signed_in:
        return jresp({"error": "Sign in to save results"}, 401)
    body = await read_json(request)
    try:
        row = _tool_row(bt, body)
    except (KeyError, ValueError, TypeError) as e:
        return jresp({"error": f"Could not save: {e}"}, 400)
    expected = None if body.get("force") else body.get("expected")
    try:
        return jresp(db.update_calc(s.user_id, cid, row, expected))
    except db.Conflict:
        return jresp({"error": "conflict", "current": db.get_calc(s.user_id, cid)}, 409)
    except ValueError as e:
        return jresp({"error": str(e)}, 400)


# ------------------------------------------------------------------ progression: drawing import and templates
MAX_DRAWING = 4_300_000  # base64 characters, about 3.2 MB of file (requests are capped at 4.5 MB on the host)


def _templates(s) -> list[dict]:
    try:
        rows = db.templates(s.user_id, s.ws["id"])
    except db.Denied:
        return []
    return [{"id": str(r["id"]), "name": r["name"], "part_type": r["part_type"], "recipe": r["recipe"],
             "created_by": str(r["created_by"] or ""), "created_by_name": r["created_by_name"] or "",
             "updated_at": r["updated_at"]} for r in rows]


@router.post("/api/progression/import")
async def progression_import(request: Request):
    """Read the final part from a drawing: the page sends the file as base64 (DXF, STEP or CSV)."""
    import base64
    import binascii

    from .. import progression
    body = await read_json(request)
    if not isinstance(body, dict):
        return jresp({"error": "Send the drawing file"}, 400)
    data = body.get("data")
    if isinstance(data, str) and data:
        if len(data) > MAX_DRAWING:
            return jresp({"error": "The file is too large (up to about 3 MB). Keep only the part in it"}, 413)
        try:
            raw = base64.b64decode(data, validate=False)
        except (binascii.Error, ValueError):
            return jresp({"error": "The file didn't arrive in one piece. Try again"}, 400)
    elif isinstance(body.get("text"), str) and body["text"].strip():
        if len(body["text"]) > MAX_DRAWING:
            return jresp({"error": "The file is too large (up to about 3 MB). Keep only the part in it"}, 413)
        raw = body["text"].encode("utf-8")
    else:
        return jresp({"error": "Send the drawing file"}, 400)
    try:
        return jresp(progression.import_drawing(str(body.get("name") or "")[:200], raw))
    except ValueError as e:
        return jresp({"error": str(e)}, 400)
    except Exception:  # noqa: BLE001 - a file we can't read is the engineer's problem to hear about, not a 500
        return jresp({"error": "Couldn't read that file. Upload the side view as DXF, a STEP model or a CSV table"}, 400)


@router.get("/api/progression/templates")
def progression_templates(request: Request):
    s = load_session(request)
    if not s.signed_in or not s.ws:
        return jresp({"templates": []})
    return jresp({"templates": _templates(s)})


@router.post("/api/progression/templates")
async def progression_template_save(request: Request):
    from .. import progression
    s = load_session(request)
    if not s.signed_in or not s.ws:
        return jresp({"error": "Create a free account to save templates"}, 401)
    if not can_report(s):
        return jresp({"error": "Templates need an active plan"}, 403)
    body = await read_json(request)
    if not isinstance(body, dict):
        return jresp({"error": "Nothing to save"}, 400)
    recipe = progression.read_template(body.get("recipe"))
    if not recipe:
        return jresp({"error": "That progression can't be saved as a template"}, 400)
    recipe.pop("id", None)
    recipe["name"] = " ".join(str(body.get("name") or "").split())[:80]
    if len(json.dumps(recipe)) > 20000:
        return jresp({"error": "That template is too large"}, 400)
    try:
        db.save_template(s.user_id, s.ws["id"], recipe["name"], recipe.get("part_type", ""), recipe)
    except ValueError as e:
        return jresp({"error": str(e)}, 400)
    return jresp({"templates": _templates(s)})


@router.delete("/api/progression/templates/{tid}")
def progression_template_delete(request: Request, tid: str):
    s = load_session(request)
    if not s.signed_in or not s.ws or not is_uuid(tid):
        return jresp({"error": "Not found"}, 404)
    db.delete_template(s.user_id, s.ws["id"], tid)
    return jresp({"templates": _templates(s)})
