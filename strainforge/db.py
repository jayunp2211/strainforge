"""Postgres (Neon) access: schema, accounts, sessions and workspace data.

All permission checks live here, next to the queries, so every page and API
call goes through the same rules:
  * members of a workspace can read its calculations and materials;
  * members can save calculations (paid workspaces only; all are paid during early access);
  * the creator or an admin can delete a calculation;
  * only admins manage members, invites and materials.
"""
import hashlib
import hmac
import os
import secrets
import threading
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import config

SCHEMA_VERSION = 6
SCHEMA = """
create extension if not exists pgcrypto;
create table if not exists users (
  id uuid primary key default gen_random_uuid(),
  email text not null,
  full_name text not null default '',
  password_hash text not null,
  created_at timestamptz not null default now()
);
create unique index if not exists users_email_key on users (lower(email));
create table if not exists sessions (
  token_hash text primary key,
  user_id uuid not null references users(id) on delete cascade,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null
);
create index if not exists sessions_user on sessions(user_id);
create table if not exists workspaces (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  kind text not null check (kind in ('personal','team')),
  owner_id uuid not null references users(id) on delete cascade,
  plan text not null default 'early_access' check (plan in ('early_access','trial','personal','team','inactive')),
  subscription_status text,
  hidden_materials text[] not null default '{}',
  created_at timestamptz not null default now()
);
create table if not exists memberships (
  workspace_id uuid not null references workspaces(id) on delete cascade,
  user_id uuid not null references users(id) on delete cascade,
  role text not null check (role in ('admin','engineer')),
  created_at timestamptz not null default now(),
  primary key (workspace_id, user_id)
);
create index if not exists memberships_user on memberships(user_id);
create table if not exists invites (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspaces(id) on delete cascade,
  email text,
  role text not null default 'engineer' check (role in ('admin','engineer')),
  token text not null unique,
  created_by uuid references users(id) on delete set null,
  accepted_by uuid references users(id) on delete set null,
  accepted_at timestamptz,
  expires_at timestamptz not null default now() + interval '14 days',
  created_at timestamptz not null default now()
);
create table if not exists calculations (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspaces(id) on delete cascade,
  title text not null,
  process int not null,
  shape int not null,
  material text not null,
  inputs jsonb not null default '{}',
  summary jsonb not null default '{}',
  notes text not null default '',
  created_by uuid references users(id) on delete set null,
  updated_by uuid references users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists calculations_ws on calculations(workspace_id, updated_at desc);
create table if not exists calculation_versions (
  id bigserial primary key,
  calculation_id uuid not null references calculations(id) on delete cascade,
  title text not null,
  process int not null, shape int not null, material text not null,
  inputs jsonb not null, summary jsonb not null, notes text not null default '',
  edited_by uuid references users(id) on delete set null,
  created_at timestamptz not null default now()
);
create index if not exists versions_calc on calculation_versions(calculation_id, id desc);
create table if not exists materials (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspaces(id) on delete cascade,
  name text not null,
  c numeric not null check (c > 0),
  n numeric not null check (n >= 0 and n < 1),
  rm numeric,
  created_by uuid references users(id) on delete set null,
  created_at timestamptz not null default now(),
  unique (workspace_id, name)
);
create table if not exists reset_tokens (
  token_hash text primary key,
  user_id uuid not null references users(id) on delete cascade,
  created_by uuid references users(id) on delete set null,
  expires_at timestamptz not null,
  used_at timestamptz
);
create table if not exists login_attempts (
  email text not null,
  at timestamptz not null default now()
);
create index if not exists login_attempts_email on login_attempts(lower(email), at);
create table if not exists schema_version (v int primary key);
create table if not exists library_materials (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  c numeric not null check (c > 0),
  n numeric not null check (n >= 0 and n < 1),
  rm numeric,
  updated_by uuid references users(id) on delete set null,
  updated_at timestamptz not null default now()
);
create unique index if not exists library_materials_name on library_materials (lower(name));
create table if not exists calculators (
  id uuid primary key default gen_random_uuid(),
  slug text not null,
  title text not null,
  summary text not null default '',
  spec jsonb not null,
  published boolean not null default false,
  views bigint not null default 0,
  created_by uuid references users(id) on delete set null,
  updated_by uuid references users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists calculators_slug on calculators (lower(slug));
create table if not exists page_views (
  day date not null default current_date,
  page text not null,
  n bigint not null default 0,
  primary key (day, page)
);
create index if not exists calculations_created on calculations(created_at);
create index if not exists users_created on users(created_at);
alter table users add column if not exists last_seen_at timestamptz;
-- v4: results saved from the built-in tool pages (process/shape are 0 for those rows)
alter table calculations add column if not exists tool text;
alter table calculation_versions add column if not exists tool text;
-- v5: projects group saved results (from any calculator) inside a workspace
create table if not exists projects (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspaces(id) on delete cascade,
  name text not null,
  description text not null default '',
  created_by uuid references users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists projects_ws_name on projects (workspace_id, lower(name));
alter table calculations add column if not exists project_id uuid references projects(id) on delete set null;
create index if not exists calculations_project on calculations(project_id, updated_at desc);
-- v6: progression templates (station layout + tool set of a part, reused for new sizes of the same type)
create table if not exists progression_templates (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspaces(id) on delete cascade,
  name text not null,
  part_type text not null default '',
  recipe jsonb not null,
  created_by uuid references users(id) on delete set null,
  updated_by uuid references users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create unique index if not exists progression_templates_name on progression_templates (workspace_id, lower(name));
"""

SESSION_DAYS = 30
CALC_COLS = ("c.id, c.workspace_id, c.title, c.tool, c.process, c.shape, c.material, c.inputs, c.summary, c.notes, "
             "c.created_by, c.updated_by, c.created_at, c.updated_at, c.project_id, p.name as project_name, "
             "coalesce(nullif(cu.full_name,''), cu.email) as created_by_name, "
             "coalesce(nullif(uu.full_name,''), uu.email) as updated_by_name")
CALC_FROM = ("calculations c left join users cu on cu.id = c.created_by left join users uu on uu.id = c.updated_by "
             "left join projects p on p.id = c.project_id")


class Denied(Exception):
    """The signed-in person is not allowed to do this."""


class Conflict(Exception):
    def __init__(self, current):
        super().__init__("conflict")
        self.current = current


# ------------------------------------------------------------------ connection

_local = threading.local()
_schema_ready = False
_schema_lock = threading.Lock()


def _dsn():
    dsn = config.DATABASE_URL
    if not dsn:
        raise RuntimeError("DATABASE_URL is not set")
    return dsn


def _connect():
    return psycopg.connect(_dsn(), autocommit=True, row_factory=dict_row, prepare_threshold=None, connect_timeout=10)


def conn():
    c = getattr(_local, "conn", None)
    if c is None or c.closed or c.broken:
        c = _local.conn = _connect()
    return c


def _run(fn):
    """Run fn(connection); reconnect once if the pooled connection went stale."""
    try:
        return fn(conn())
    except psycopg.OperationalError:
        _local.conn = None
        return fn(conn())


def q(sql, params=None):
    def go(c):
        with c.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []
    return _run(go)


def q1(sql, params=None):
    rows = q(sql, params)
    return rows[0] if rows else None


@contextmanager
def tx():
    c = conn()
    try:
        with c.transaction():
            with c.cursor() as cur:
                yield cur
    except psycopg.OperationalError:
        _local.conn = None
        raise


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        row = None
        try:
            row = q1("select max(v) as v from schema_version")
        except psycopg.errors.UndefinedTable:
            pass
        if not row or (row["v"] or 0) < SCHEMA_VERSION:
            with tx() as cur:
                cur.execute("select pg_advisory_xact_lock(424242)")
                cur.execute(SCHEMA)
                cur.execute("select count(*) as n from library_materials")
                if cur.fetchone()["n"] == 0:
                    from .calc import DEFAULT_MATERIALS
                    cur.executemany("insert into library_materials(name, c, n, rm) values (%s,%s,%s,%s) on conflict do nothing",
                                    [(m["name"], m["C"], m["n"], m.get("Rm")) for m in DEFAULT_MATERIALS])
                cur.execute("insert into schema_version(v) values (%s) on conflict do nothing", (SCHEMA_VERSION,))
        _schema_ready = True


# ------------------------------------------------------------------ passwords and tokens

def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(dk) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), dk)


def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


_DUMMY = None


# ------------------------------------------------------------------ accounts

def create_user(email: str, password: str, full_name: str, team_name: str = ""):
    email = email.strip()
    with tx() as cur:
        cur.execute("select 1 from users where lower(email) = lower(%s)", (email,))
        if cur.fetchone():
            raise ValueError("An account with this email already exists. Sign in instead.")
        cur.execute("insert into users(email, full_name, password_hash) values (%s,%s,%s) returning id",
                    (email, full_name or email.split("@")[0], hash_password(password)))
        uid = cur.fetchone()["id"]
        cur.execute("insert into workspaces(name, kind, owner_id) values ('Personal','personal',%s) returning id", (uid,))
        ws = cur.fetchone()["id"]
        cur.execute("insert into memberships values (%s,%s,'admin')", (ws, uid))
        if team_name:
            cur.execute("insert into workspaces(name, kind, owner_id) values (%s,'team',%s) returning id", (team_name, uid))
            ws = cur.fetchone()["id"]
            cur.execute("insert into memberships values (%s,%s,'admin')", (ws, uid))
    return uid, ws


def authenticate(email: str, password: str):
    """Returns the user id, or raises ValueError with a message for the person."""
    global _DUMMY
    email = email.strip()
    recent = q1("select count(*) as n from login_attempts where lower(email) = lower(%s) and at > now() - interval '15 minutes'",
                (email,))["n"]
    if recent >= 10:
        raise ValueError("Too many attempts. Wait 15 minutes and try again.")
    u = q1("select id, password_hash from users where lower(email) = lower(%s)", (email,))
    if not u:
        _DUMMY = _DUMMY or hash_password("x")
        check_password(password, _DUMMY)  # same timing whether or not the account exists
    if not u or not check_password(password, u["password_hash"]):
        q("insert into login_attempts(email) values (%s)", (email,))
        raise ValueError("Wrong email or password.")
    q("delete from login_attempts where lower(email) = lower(%s) or at < now() - interval '1 day'", (email,))
    return u["id"]


def new_session(uid) -> str:
    token = secrets.token_urlsafe(32)
    q("insert into sessions(token_hash, user_id, expires_at) values (%s,%s, now() + make_interval(days => %s))",
      (_h(token), uid, SESSION_DAYS))
    return token


def session_user(token: str | None):
    if not token or len(token) > 100:
        return None
    # One round trip: look up the session and note when the person was last seen (at most every 10 minutes).
    return q1("with s as (select user_id from sessions where token_hash = %s and expires_at > now()), "
              "touch as (update users set last_seen_at = now() where id = (select user_id from s) "
              "and (last_seen_at is null or last_seen_at < now() - interval '10 minutes') returning id) "
              "select u.id, u.email, u.full_name from users u join s on u.id = s.user_id", (_h(token),))


def end_session(token: str | None):
    if token:
        q("delete from sessions where token_hash = %s", (_h(token),))


def set_name(uid, name):
    q("update users set full_name = %s where id = %s", (name, uid))


def change_password(uid, current: str, new: str):
    u = q1("select password_hash from users where id = %s", (uid,))
    if not u or not check_password(current, u["password_hash"]):
        raise ValueError("Your current password is not right.")
    set_password(uid, new)


def set_password(uid, new: str, keep_session: str | None = None):
    with tx() as cur:
        cur.execute("update users set password_hash = %s where id = %s", (hash_password(new), uid))
        cur.execute("delete from sessions where user_id = %s and token_hash <> %s", (uid, _h(keep_session or "")))


def create_reset_link(admin_id, ws_id, member_id) -> str:
    _need_admin(admin_id, ws_id)
    if not q1("select 1 from memberships where workspace_id = %s and user_id = %s", (ws_id, member_id)):
        raise Denied("That person is not in this workspace.")
    token = secrets.token_urlsafe(24)
    q("insert into reset_tokens(token_hash, user_id, created_by, expires_at) values (%s,%s,%s, now() + interval '24 hours')",
      (_h(token), member_id, admin_id))
    return token


def reset_target(token: str):
    return q1("select r.user_id, u.email from reset_tokens r join users u on u.id = r.user_id "
              "where r.token_hash = %s and r.used_at is null and r.expires_at > now()", (_h(token),))


def use_reset(token: str, new_password: str):
    t = reset_target(token)
    if not t:
        raise ValueError("This reset link has expired or was already used. Ask your admin for a new one.")
    with tx() as cur:
        cur.execute("update reset_tokens set used_at = now() where token_hash = %s", (_h(token),))
        cur.execute("update users set password_hash = %s where id = %s", (hash_password(new_password), t["user_id"]))
        cur.execute("delete from sessions where user_id = %s", (t["user_id"],))
    return t["user_id"]


# ------------------------------------------------------------------ workspaces

def workspaces_for(uid):
    return q("select w.id, w.name, w.kind, w.plan, w.owner_id, w.hidden_materials, m.role from memberships m "
             "join workspaces w on w.id = m.workspace_id where m.user_id = %s "
             "order by (w.kind <> 'personal'), lower(w.name)", (uid,))


def _role(uid, ws_id):
    r = q1("select m.role, w.plan, w.kind, w.owner_id from memberships m join workspaces w on w.id = m.workspace_id "
           "where m.workspace_id = %s and m.user_id = %s", (ws_id, uid))
    return r


def _need_member(uid, ws_id):
    r = _role(uid, ws_id)
    if not r:
        raise Denied("You are not a member of this workspace.")
    return r


def _need_admin(uid, ws_id):
    r = _need_member(uid, ws_id)
    if r["role"] != "admin":
        raise Denied("Only an admin can do this.")
    return r


def _need_paid(r):
    if r["plan"] not in ("early_access", "personal", "team", "trial"):
        raise Denied("This workspace needs an active plan.")


def create_team(uid, name):
    with tx() as cur:
        cur.execute("insert into workspaces(name, kind, owner_id) values (%s,'team',%s) returning id", (name, uid))
        ws = cur.fetchone()["id"]
        cur.execute("insert into memberships values (%s,%s,'admin')", (ws, uid))
    return ws


def rename_workspace(uid, ws_id, name):
    _need_admin(uid, ws_id)
    q("update workspaces set name = %s where id = %s", (name, ws_id))


def delete_workspace(uid, ws_id, confirm_name):
    """Delete a team workspace with its calculations, materials, invites and memberships (owner only)."""
    r = _need_member(uid, ws_id)
    if str(r["owner_id"]) != str(uid):
        raise Denied("Only the person who created this workspace can delete it.")
    if r["kind"] != "team":
        raise Denied("Your personal workspace can't be deleted.")
    name = q1("select name from workspaces where id = %s", (ws_id,))["name"]
    if confirm_name.strip() != name.strip():
        raise ValueError("Type the workspace name exactly to confirm.")
    q("delete from workspaces where id = %s", (ws_id,))
    return name


def members(uid, ws_id):
    _need_member(uid, ws_id)
    return q("select m.user_id, m.role, m.created_at, u.full_name as name, u.email, (w.owner_id = m.user_id) as owner "
             "from memberships m join users u on u.id = m.user_id join workspaces w on w.id = m.workspace_id "
             "where m.workspace_id = %s order by m.created_at", (ws_id,))


def set_role(uid, ws_id, member_id, role):
    r = _need_admin(uid, ws_id)
    if role not in ("admin", "engineer"):
        raise ValueError("Unknown role")
    if str(member_id) == str(r["owner_id"]) and role != "admin":
        raise Denied("The workspace owner always stays an admin.")
    q("update memberships set role = %s where workspace_id = %s and user_id = %s", (role, ws_id, member_id))


def remove_member(uid, ws_id, member_id):
    r = _need_member(uid, ws_id)
    if str(member_id) != str(uid) and r["role"] != "admin":
        raise Denied("Only an admin can remove people.")
    if str(member_id) == str(r["owner_id"]):
        raise Denied("The workspace owner can't be removed." if str(member_id) != str(uid) else
                     "You own this workspace, so you can't leave it.")
    q("delete from memberships where workspace_id = %s and user_id = %s", (ws_id, member_id))


def create_invite(uid, ws_id, role, email):
    r = _need_admin(uid, ws_id)
    _need_paid(r)
    if r["kind"] != "team":
        raise Denied("Invites are for team workspaces. Create a team first.")
    token = secrets.token_hex(20)
    q("insert into invites(workspace_id, email, role, token, created_by) values (%s,%s,%s,%s,%s)",
      (ws_id, email or None, "admin" if role == "admin" else "engineer", token, uid))
    return token


def invites(uid, ws_id):
    r = _need_member(uid, ws_id)
    if r["role"] != "admin":
        return []
    return q("select id, email, role, token, expires_at, created_at from invites where workspace_id = %s "
             "and accepted_at is null and expires_at > now() order by created_at desc", (ws_id,))


def revoke_invite(uid, ws_id, invite_id):
    _need_admin(uid, ws_id)
    q("delete from invites where id = %s and workspace_id = %s", (invite_id, ws_id))


def invite_info(token):
    return q1("select w.name as workspace_name, i.role, i.workspace_id from invites i join workspaces w on w.id = i.workspace_id "
              "where i.token = %s and i.accepted_at is null and i.expires_at > now()", (token,))


def accept_invite(uid, token):
    with tx() as cur:
        cur.execute("select * from invites where token = %s and accepted_at is null and expires_at > now() for update", (token,))
        inv = cur.fetchone()
        if not inv:
            raise ValueError("This invite link is not valid any more. Ask your admin for a new one.")
        cur.execute("insert into memberships(workspace_id, user_id, role) values (%s,%s,%s) on conflict do nothing",
                    (inv["workspace_id"], uid, inv["role"]))
        cur.execute("update invites set accepted_by = %s, accepted_at = now() where id = %s", (uid, inv["id"]))
    return inv["workspace_id"]


# ------------------------------------------------------------------ calculations

def list_calcs(uid, ws_id, term="", process=0, mine=False, tool="", project=""):
    """project: "" for all, "none" for results outside any project, or a project id."""
    _need_member(uid, ws_id)
    sql = (f"select {CALC_COLS} from {CALC_FROM} where c.workspace_id = %s")
    args = [ws_id]
    if term:
        sql += " and (c.title ilike %s or c.material ilike %s or c.notes ilike %s)"
        like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        args += [like, like, like]
    if tool:
        sql += " and c.tool = %s"
        args.append(tool)
    elif process:
        sql += " and c.process = %s and c.tool is null"
        args.append(process)
    if mine:
        sql += " and c.created_by = %s"
        args.append(uid)
    if project == "none":
        sql += " and c.project_id is null"
    elif project:
        sql += " and c.project_id = %s"
        args.append(project)
    return q(sql + " order by c.updated_at desc limit 300", args)


def get_calc(uid, cid):
    row = q1(f"select {CALC_COLS} from {CALC_FROM} where c.id = %s", (cid,))
    if not row or not _role(uid, row["workspace_id"]):
        return None
    return row


def _version(cur, cid, row, uid):
    cur.execute("insert into calculation_versions(calculation_id, title, tool, process, shape, material, inputs, summary, notes, edited_by) "
                "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (cid, row["title"], row.get("tool"), row["process"], row["shape"], row["material"], Jsonb(row["inputs"]),
                 Jsonb(row["summary"]), row["notes"], uid))


def create_calc(uid, ws_id, row):
    _need_paid(_need_member(uid, ws_id))
    with tx() as cur:
        pid = _project_for(cur, uid, ws_id, row.get("project"))
        cur.execute("insert into calculations(workspace_id, title, tool, process, shape, material, inputs, summary, notes, "
                    "created_by, updated_by, project_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                    (ws_id, row["title"], row.get("tool"), row["process"], row["shape"], row["material"], Jsonb(row["inputs"]),
                     Jsonb(row["summary"]), row["notes"], uid, uid, pid))
        cid = cur.fetchone()["id"]
        _touch_project(cur, pid)
        _version(cur, cid, row, uid)
    return get_calc(uid, cid)


def update_calc(uid, cid, row, expected=None):
    cur_row = get_calc(uid, cid)
    if not cur_row:
        raise Denied("This calculation no longer exists or you can't open it.")
    _need_paid(_need_member(uid, cur_row["workspace_id"]))
    with tx() as cur:
        if (cur_row.get("tool") or None) != (row.get("tool") or None):
            raise Denied("That saved result belongs to a different calculator.")
        sql = ("update calculations set title=%s, process=%s, shape=%s, material=%s, inputs=%s, summary=%s, notes=%s, "
               "updated_by=%s, updated_at=now() where id=%s")
        args = [row["title"], row["process"], row["shape"], row["material"], Jsonb(row["inputs"]), Jsonb(row["summary"]),
                row["notes"], uid, cid]
        pid = cur_row.get("project_id")
        if "project" in row:  # older pages don't send a project; leave it as it is then
            pid = _project_for(cur, uid, cur_row["workspace_id"], row["project"])
            sql = sql.replace("updated_by=%s,", "updated_by=%s, project_id=%s,")
            args.insert(-1, pid)
        if expected:
            sql += " and date_trunc('milliseconds', updated_at) = date_trunc('milliseconds', %s::timestamptz)"
            args.append(expected)
        cur.execute(sql + " returning id", args)
        if not cur.fetchone():
            raise Conflict(None)
        _version(cur, cid, row, uid)
        _touch_project(cur, pid)
    return get_calc(uid, cid)


def delete_calc(uid, cid):
    row = get_calc(uid, cid)
    if not row:
        raise Denied("Not found.")
    r = _role(uid, row["workspace_id"])
    if r["role"] != "admin" and str(row["created_by"]) != str(uid):
        raise Denied("Only an admin or the person who created it can delete this.")
    q("delete from calculations where id = %s", (cid,))


def get_calcs(uid, ws_id, ids):
    """Several saved results from one workspace, in the order asked for (ones you can't see are left out)."""
    _need_member(uid, ws_id)
    rows = q(f"select {CALC_COLS} from {CALC_FROM} where c.workspace_id = %s and c.id = any(%s::uuid[])", (ws_id, list(ids)))
    by_id = {str(r["id"]): r for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def delete_calcs(uid, ids):
    """Delete each result you're allowed to delete; returns (deleted ids, how many were refused)."""
    done, refused = [], 0
    for cid in ids:
        try:
            delete_calc(uid, cid)
            done.append(cid)
        except Denied:
            refused += 1
    return done, refused


def versions(uid, cid):
    if not get_calc(uid, cid):
        raise Denied("Not found.")
    return q("select v.id, v.title, v.tool, v.process, v.shape, v.material, v.inputs, v.summary, v.notes, v.created_at, "
             "coalesce(nullif(u.full_name,''), u.email) as edited_by_name from calculation_versions v "
             "left join users u on u.id = v.edited_by where v.calculation_id = %s order by v.id desc limit 50", (cid,))


# ------------------------------------------------------------------ projects
# A project groups saved results from any calculator inside one workspace. Every member can
# create projects and file results in them; renaming and deleting is for the creator or an admin.
# Deleting a project deletes the results saved in it as well.

PROJECT_COLS = ("p.id, p.workspace_id, p.name, p.description, p.created_by, p.created_at, "
                "greatest(p.updated_at, coalesce(max(c.updated_at), p.updated_at)) as updated_at, count(c.id) as n, "
                "coalesce(nullif(u.full_name,''), u.email) as created_by_name")
PROJECT_FROM = ("projects p left join calculations c on c.project_id = p.id left join users u on u.id = p.created_by")


def _clean_name(name) -> str:
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise ValueError("Give the project a name.")
    return name


def projects(uid, ws_id):
    _need_member(uid, ws_id)
    return q(f"select {PROJECT_COLS} from {PROJECT_FROM} where p.workspace_id = %s "
             "group by p.id, u.full_name, u.email order by 7 desc, lower(p.name)", (ws_id,))


def get_project(uid, pid):
    row = q1(f"select {PROJECT_COLS} from {PROJECT_FROM} where p.id = %s group by p.id, u.full_name, u.email", (pid,))
    if not row or not _role(uid, row["workspace_id"]):
        return None
    return row


def _create_project(cur, uid, ws_id, name, description=""):
    """Create a project, or return the one that already has this name (names are unique per workspace)."""
    name = _clean_name(name)
    cur.execute("insert into projects(workspace_id, name, description, created_by) values (%s,%s,%s,%s) "
                "on conflict (workspace_id, lower(name)) do nothing returning id",
                (ws_id, name, str(description or "")[:500], uid))
    got = cur.fetchone()
    if got:
        return got["id"]
    cur.execute("select id from projects where workspace_id = %s and lower(name) = lower(%s)", (ws_id, name))
    return cur.fetchone()["id"]


def create_project(uid, ws_id, name, description=""):
    _need_paid(_need_member(uid, ws_id))
    with tx() as cur:
        pid = _create_project(cur, uid, ws_id, name, description)
    return get_project(uid, pid)


def _project_for(cur, uid, ws_id, want):
    """Resolve what a save asked for: None, {"id": ...} or {"new": name} -> a project id in ws_id (or None)."""
    if not want:
        return None
    if want.get("new"):
        return _create_project(cur, uid, ws_id, want["new"])
    cur.execute("select id from projects where id = %s and workspace_id = %s", (want.get("id"), ws_id))
    got = cur.fetchone()
    if not got:
        raise Denied("That project no longer exists in this workspace.")
    return got["id"]


def _touch_project(cur, pid):
    if pid:
        cur.execute("update projects set updated_at = now() where id = %s", (pid,))


def _need_project_owner(uid, pid):
    row = get_project(uid, pid)
    if not row:
        raise Denied("That project no longer exists or isn't shared with you.")
    r = _need_member(uid, row["workspace_id"])
    if r["role"] != "admin" and str(row["created_by"]) != str(uid):
        raise Denied("Only an admin or the person who created the project can change it.")
    return row


def update_project(uid, pid, name, description=""):
    row = _need_project_owner(uid, pid)
    name = _clean_name(name)
    try:
        q("update projects set name = %s, description = %s, updated_at = now() where id = %s",
          (name, str(description or "")[:500], pid))
    except psycopg.errors.UniqueViolation:
        raise ValueError(f"There is already a project called {name}.")
    return get_project(uid, row["id"])


def delete_project(uid, pid):
    """Delete a project together with every calculation saved in it (and their version history)."""
    row = _need_project_owner(uid, pid)
    r = _need_member(uid, row["workspace_id"])
    with tx() as cur:
        if r["role"] != "admin":
            cur.execute("select count(*) as n from calculations where project_id = %s and created_by is distinct from %s",
                        (pid, uid))
            others = cur.fetchone()["n"]
            if others:
                raise Denied(f"{others} calculation{'s' if others != 1 else ''} in this project "
                             f"{'were' if others != 1 else 'was'} saved by teammates, so only an admin can delete the project.")
        cur.execute("delete from calculations where project_id = %s returning id", (pid,))
        n = len(cur.fetchall())
        cur.execute("delete from projects where id = %s", (pid,))
    return n


def move_calcs(uid, ws_id, ids, want):
    """File saved results under a project (or none). Any member can, as any member can edit them."""
    _need_paid(_need_member(uid, ws_id))
    with tx() as cur:
        pid = _project_for(cur, uid, ws_id, want)
        cur.execute("update calculations set project_id = %s where workspace_id = %s and id = any(%s::uuid[]) returning id",
                    (pid, ws_id, list(ids)))
        moved = [str(r["id"]) for r in cur.fetchall()]
        _touch_project(cur, pid)
    return moved, (str(pid) if pid else None)


# ------------------------------------------------------------------ materials

# ------------------------------------------------------------------ progression templates
TEMPLATE_COLS = ("t.id, t.workspace_id, t.name, t.part_type, t.recipe, t.created_by, t.created_at, t.updated_at, "
                 "coalesce(nullif(u.full_name,''), u.email) as created_by_name")


def templates(uid, ws_id):
    _need_member(uid, ws_id)
    return q(f"select {TEMPLATE_COLS} from progression_templates t left join users u on u.id = t.created_by "
             "where t.workspace_id = %s order by lower(t.part_type), lower(t.name)", (ws_id,))


def save_template(uid, ws_id, name, part_type, recipe):
    """Create a template, or replace the one with the same name in this workspace."""
    _need_paid(_need_member(uid, ws_id))
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise ValueError("Give the template a name.")
    row = q1("insert into progression_templates(workspace_id, name, part_type, recipe, created_by, updated_by) "
             "values (%s,%s,%s,%s,%s,%s) on conflict (workspace_id, lower(name)) do update set "
             "part_type = excluded.part_type, recipe = excluded.recipe, updated_by = excluded.updated_by, updated_at = now() "
             "returning id", (ws_id, name, str(part_type or "")[:40], Jsonb(recipe), uid, uid))
    return q1(f"select {TEMPLATE_COLS} from progression_templates t left join users u on u.id = t.created_by "
              "where t.id = %s", (row["id"],))


def delete_template(uid, ws_id, tid):
    """The person who made a template, or a workspace admin, can delete it."""
    role = _need_member(uid, ws_id)
    row = q1("select created_by from progression_templates where id = %s and workspace_id = %s", (tid, ws_id))
    if not row:
        return 0
    if role["role"] != "admin" and str(row["created_by"]) != str(uid):
        raise Denied("Only the person who saved this template or an admin can delete it.")
    q("delete from progression_templates where id = %s", (tid,))
    return 1


def custom_materials(uid, ws_id):
    _need_member(uid, ws_id)
    return q("select id, name, c, n, rm, created_at from materials where workspace_id = %s order by lower(name)", (ws_id,))


def add_material(uid, ws_id, name, c, n, rm):
    _need_paid(_need_admin(uid, ws_id))
    try:
        q("insert into materials(workspace_id, name, c, n, rm, created_by) values (%s,%s,%s,%s,%s,%s)",
          (ws_id, name, c, n, rm, uid))
    except psycopg.errors.UniqueViolation:
        raise ValueError("A material with that name already exists.")


def delete_material(uid, ws_id, mid):
    _need_admin(uid, ws_id)
    q("delete from materials where id = %s and workspace_id = %s", (mid, ws_id))


def delete_materials(uid, ws_id, ids):
    _need_admin(uid, ws_id)
    rows = q("delete from materials where workspace_id = %s and id = any(%s::uuid[]) returning id", (ws_id, list(ids)))
    return len(rows)


def set_hidden(uid, ws_id, hidden):
    _need_paid(_need_admin(uid, ws_id))
    q("update workspaces set hidden_materials = %s where id = %s", (sorted(hidden), ws_id))


# ------------------------------------------------------------------ standard material library (site-wide)

_lib_cache = {"at": 0.0, "rows": None}
LIB_TTL = 30


def library(fresh=False):
    """The standard library everyone sees, as [{id, name, C, n, Rm}]."""
    import time
    if not fresh and _lib_cache["rows"] is not None and time.time() - _lib_cache["at"] < LIB_TTL:
        return _lib_cache["rows"]
    ensure_schema()
    rows = [{"id": str(r["id"]), "name": r["name"], "C": float(r["c"]), "n": float(r["n"]),
             "Rm": float(r["rm"]) if r["rm"] is not None else None}
            for r in q("select id, name, c, n, rm from library_materials order by lower(name)")]
    _lib_cache.update(at=time.time(), rows=rows)
    return rows


def _lib_changed():
    _lib_cache.update(at=0.0, rows=None)


def lib_add(uid, name, c, n, rm):
    try:
        q("insert into library_materials(name, c, n, rm, updated_by) values (%s,%s,%s,%s,%s)", (name, c, n, rm, uid))
    except psycopg.errors.UniqueViolation:
        raise ValueError(f"{name} is already in the standard library.")
    _lib_changed()


def lib_update(uid, mid, name, c, n, rm):
    try:
        rows = q("update library_materials set name=%s, c=%s, n=%s, rm=%s, updated_by=%s, updated_at=now() "
                 "where id=%s returning id", (name, c, n, rm, uid, mid))
    except psycopg.errors.UniqueViolation:
        raise ValueError(f"Another material is already called {name}.")
    _lib_changed()
    if not rows:
        raise ValueError("That material no longer exists.")


def lib_delete(mid):
    q("delete from library_materials where id = %s", (mid,))
    _lib_changed()


def lib_delete_many(ids):
    rows = q("delete from library_materials where id = any(%s::uuid[]) returning id", (list(ids),))
    _lib_changed()
    return len(rows)


# ------------------------------------------------------------------ owner-built calculators

TOOL_COLS = "id, slug, title, summary, spec, published, views, created_at, updated_at"


_tools_cache = {"at": 0.0, "rows": None}


def tools(published_only=True):
    import time
    if published_only and _tools_cache["rows"] is not None and time.time() - _tools_cache["at"] < LIB_TTL:
        return _tools_cache["rows"]
    ensure_schema()
    where = "where published" if published_only else ""
    rows = q(f"select {TOOL_COLS} from calculators {where} order by lower(title)")
    if published_only:
        _tools_cache.update(at=time.time(), rows=rows)
    return rows


def _tools_changed():
    _tools_cache.update(at=0.0, rows=None)


def tool(slug_or_id: str):
    ensure_schema()
    col = "id::text" if len(slug_or_id) == 36 and slug_or_id.count("-") == 4 else "lower(slug)"
    return q1(f"select {TOOL_COLS} from calculators where {col} = lower(%s)", (slug_or_id,))


def save_tool(uid, tid, slug, title, summary, spec, published):
    ensure_schema()
    try:
        if tid:
            row = q1("update calculators set slug=%s, title=%s, summary=%s, spec=%s, published=%s, updated_by=%s, "
                     "updated_at=now() where id=%s returning id", (slug, title, summary, Jsonb(spec), published, uid, tid))
            if not row:
                raise ValueError("That calculator no longer exists.")
        else:
            row = q1("insert into calculators(slug, title, summary, spec, published, created_by, updated_by) "
                     "values (%s,%s,%s,%s,%s,%s,%s) returning id", (slug, title, summary, Jsonb(spec), published, uid, uid))
    except psycopg.errors.UniqueViolation:
        raise ValueError(f"Another calculator already uses the address /calculator/{slug}.")
    _tools_changed()
    return str(row["id"])


def set_tool_published(tid, published: bool):
    q("update calculators set published=%s, updated_at=now() where id=%s", (published, tid))
    _tools_changed()


def delete_tool(tid):
    q("delete from calculators where id=%s", (tid,))
    _tools_changed()


def tool_viewed(tid):
    q("update calculators set views = views + 1 where id=%s", (tid,))


def count_view(page: str):
    """Daily visit counter for the owner dashboard. Never lets a failure reach the visitor."""
    if not config.DATABASE_URL:
        return
    try:
        ensure_schema()
        q("insert into page_views(day, page, n) values (current_date, %s, 1) "
          "on conflict (day, page) do update set n = page_views.n + 1", (page[:60],))
    except psycopg.Error:
        pass


# ------------------------------------------------------------------ owner dashboard

def owner_stats(personal_cents: int, team_price=None, free_emails=()) -> dict:
    """Everything the site owner sees on the dashboard.

    Site owners (free_emails) never pay, so they and teams they own are left out of the revenue figures.
    """
    free = sorted({e.lower() for e in free_emails})
    ensure_schema()
    k = q1("""
      select
        (select count(*) from users) as users,
        (select count(*) from users where created_at > now() - interval '7 days') as users_7,
        (select count(*) from users where created_at > now() - interval '30 days') as users_30,
        (select count(*) from users where created_at between now() - interval '60 days' and now() - interval '30 days') as users_prev_30,
        (select count(*) from users where last_seen_at > now() - interval '7 days') as active_7,
        (select count(*) from users where last_seen_at > now() - interval '30 days') as active_30,
        (select count(*) from workspaces where kind = 'team') as teams,
        (select count(*) from calculations) as calcs,
        (select count(*) from calculations where created_at > now() - interval '30 days') as calcs_30,
        (select count(*) from calculation_versions where created_at > now() - interval '30 days') as edits_30,
        (select count(*) from materials) as custom_materials,
        (select count(*) from library_materials) as library_materials,
        (select count(*) from calculators) as tools,
        (select count(*) from calculators where published) as tools_live,
        (select coalesce(sum(n), 0) from page_views where day > current_date - 30) as views_30,
        (select count(*) from invites where accepted_at is null and expires_at > now()) as open_invites
    """)
    teams = q("""
      select w.id, w.name, w.plan, w.created_at, u.email as owner_email,
             coalesce(nullif(u.full_name, ''), u.email) as owner_name,
             (select count(*) from memberships m where m.workspace_id = w.id) as seats,
             (select count(*) from calculations c where c.workspace_id = w.id) as calcs,
             (select max(c.updated_at) from calculations c where c.workspace_id = w.id) as last_active
      from workspaces w join users u on u.id = w.owner_id
      where w.kind = 'team' order by seats desc, w.created_at desc limit 50""")
    # People who aren't in any team would buy the Personal plan.
    solo = q1("""select count(*) as n from users u where lower(u.email) <> all(%s) and not exists (
                   select 1 from memberships m join workspaces w on w.id = m.workspace_id
                   where m.user_id = u.id and w.kind = 'team')""", (free,))["n"]
    for t in teams:
        t["free"] = t["owner_email"].lower() in free
        t["mrr"] = 0 if t["free"] else team_price(t["seats"]) / 100
    paying = [t for t in teams if not t["free"]]
    team_cents = sum(t["mrr"] for t in paying) * 100
    seats = sum(t["seats"] for t in paying)
    mrr = (team_cents + solo * personal_cents) / 100
    weeks = q("""
      with w as (select generate_series(date_trunc('week', now()) - interval '11 weeks', date_trunc('week', now()), interval '1 week') as wk)
      select w.wk::date as week,
             (select count(*) from users u where date_trunc('week', u.created_at) = w.wk) as signups,
             (select count(*) from calculations c where date_trunc('week', c.created_at) = w.wk) as calcs
      from w order by w.wk""")
    days = q("""
      with d as (select generate_series(current_date - 29, current_date, interval '1 day')::date as day)
      select d.day, coalesce(sum(p.n), 0) as views from d left join page_views p on p.day = d.day
      group by d.day order by d.day""")
    by_process = q("select process, tool, count(*) as n from calculations group by process, tool order by n desc")
    by_material = q("select material, count(*) as n from calculations where material <> '' group by material order by n desc limit 8")
    people = q("""
      select u.id, u.email, coalesce(nullif(u.full_name, ''), split_part(u.email, '@', 1)) as name, u.created_at,
             u.last_seen_at as last_seen,
             (select count(*) from calculations c where c.created_by = u.id) as calcs,
             (select string_agg(w.name, ', ' order by w.name) from memberships m join workspaces w on w.id = m.workspace_id
               where m.user_id = u.id and w.kind = 'team') as teams
      from users u order by u.created_at desc limit 25""")
    activity = q("""
      select c.id, c.title, c.tool, c.process, c.updated_at, w.name as workspace, w.kind,
             coalesce(nullif(u.full_name, ''), u.email) as who
      from calculations c join workspaces w on w.id = c.workspace_id left join users u on u.id = c.updated_by
      order by c.updated_at desc limit 10""")
    top_pages = q("select page, sum(n) as n from page_views where day > current_date - 30 group by page order by n desc limit 6")
    return {"k": k, "mrr": mrr, "arr": mrr * 12, "solo": solo, "seats": seats, "team_mrr": team_cents / 100,
            "solo_mrr": solo * personal_cents / 100, "teams": teams, "paying_teams": len(paying), "weeks": weeks, "days": days,
            "by_process": by_process, "by_material": by_material, "people": people, "activity": activity,
            "top_pages": top_pages}
