# Strainforge

Cold forming load and energy calculator for tool design, with accounts and shared team history.

It covers ten processes: cut off, closed upset, open upset, setting to perform, pre-upsetting form, reduction, trap extrusion, backward extrusion, piercing and trimming. For each step it gives the press load F (kN), forming energy W (kJ), deformation grade φ and the tooling checks (buckling ratio, head cracking, area change, minimum bottom depth), plus every intermediate value, the equations and a ±30 % load sensitivity chart. Flow stress follows the Ludwik curve kf = C·φⁿ.

## Features

- **Tools** (`/`): the start page for everyone except the site owner (whose start page is the dashboard). It lists every calculator; each opens inside the Calculator section (`/calculator` for forming load & energy, `/calculator/<slug>` for the others, old `/tools/<slug>` addresses redirect) under a title bar with the tool's name and tabs to switch tools.
- **Calculator** (free, no account): all processes and product shapes, 34 standard materials.
- **Projects**: when saving, pick a project or create one; a project holds results from any calculator. History shows projects beside the saved results (all, not in a project, or one project), with rename, delete (after a warning, deletes the project and the results saved in it) and bulk “Move to project”. A project view also downloads the whole project (`POST /api/reports/project`, up to 60 calculations): one PDF with a contents page linking to each calculation, or one workbook with a Project sheet and a sheet per calculation. Projects belong to the workspace, so a team shares them.
- **Accounts**: personal or company sign-up. Saved calculations with search, notes and version history.
- **Teams**: everyone in a team workspace sees and edits the team's calculations. Saving checks for newer edits by colleagues (load theirs, overwrite, or save a copy), and open calculations refresh when a teammate saves.
- **Admin role**: invite links, roles, removing members, password reset links, renaming the workspace.
- **Materials**: admins add custom materials (C, n, Rm) and hide standard ones for their workspace.
- **Site owner**: accounts whose email is listed in the `SITE_ADMIN_EMAILS` environment variable (comma-separated) can add, edit and remove materials in the standard library that every account sees. The library lives in the database and is seeded from `strainforge/materials.json`.
- **Owner dashboard**: the site owner lands on `/`, a dashboard with projected monthly revenue at list price (billing is off), accounts, active users, teams and seats, saves, visits per day, process and material mix, recent activity and a CSV export of accounts. The calculator is at `/calculator` for everyone.
- **Extra calculators**: the site owner builds calculators from named inputs and formulas (`/admin/tools/new`). Formulas use Excel habits (`^`, `PI()`, `IF(c,a,b)`, `kf(phi)` with a material) and are evaluated by a whitelisted parser in `strainforge/formula.py`, never by `eval`. Live ones are listed at `/tools`.
- **Built-in tools** (`strainforge/builtin/`, page `templates/builtin_tool.html` + `static/builtin.js`): hand-coded tool-design calculators at `/tools/<slug>`, drawn to the entered sizes and checked against the source workbooks in `tests/test_builtin.py`. Die assembly with slotted sleeve (`/tools/slotted-sleeve-die`) and disc springs (`/tools/disc-spring`, EN 16983 loads and stresses, stacks, fatigue life, EN 16984 tolerances, catalogue sizes in `builtin/disc_spring_sizes.json`).
- **Progression generator** (`/calculator/progression`, engine in `strainforge/progression.py`, page add-on `static/progression.js`): the engineer uploads the side view of the finished part (ASCII DXF, full outline or half section, mm or inch; or a CSV of Ø, length rows) or types its segments, then answers short step-by-step questions (material and wire, stations wanted, template). It works out wire and cut-off, the head and shank, the operations (square, forward extrusion open/trapped/two passes, cone preforms by upset ratio, head, recess, hex trim), lays them over the stations (combining or adding a squaring station and extra preform to fit), estimates load and energy per station with the force calculator's equations and lists the tools per station as perishable or non-perishable. Signed-in workspaces save the result as a **template** (table `progression_templates`, schema v6): layout, preform spread and tool sizes. A new size started from a template keeps its layout when the same operations are needed and reuses each non-perishable tool that still fits (cases, holders, backups, kickout pins).
- **Units**: a Metric / Imperial switch in the top bar (remembered per browser; defaults to imperial for US English browsers). Calculations and saved calculations always use mm, N/mm², kN and kJ; `strainforge/static/units.js` converts what people see and type (in, in³, ksi, US tons, ft·lbf).
- **Free vs paid**: every calculator and tool is free without an account. A free sign-up saves results from the main calculator and the tool pages to history (tool results are `calculations` rows with `tool` set). PDF and Excel reports need an active plan (`can_report`). `strainforge/report.py` builds one report model from the inputs (in the viewer's units) and writes it as a PDF (fpdf2, DejaVu Sans in `strainforge/fonts/`) or a workbook (openpyxl, with the drawings as PNG pictures rendered by resvg_py): `POST /api/report` for the page you're on (Print opens the same PDF), `POST /api/reports/batch` for up to 25 saved results from the history page (PDFs in a zip, or one workbook with an overview sheet). History and materials also delete several rows at once.
- **Pricing**: Personal $19.99/month or $219/year; Team $49.99/month or $549/year for 3 engineers incl. the admin, + $14.99/month or $164/year per extra engineer (yearly = one month free). Billing is not switched on yet; every workspace runs as early access.

## Stack

- Python 3.12, FastAPI, Jinja2 templates, vanilla JS (`strainforge/static/calc.js`).
- `strainforge/xlengine.py` evaluates the workbook's own formulas (`model.json`); `calc.py` maps inputs and outputs.
- `strainforge/drawings.py` generates the SVG tooling and product drawings.
- Postgres (Neon, through Vercel Storage). The schema is created automatically on first use (`strainforge/db.py`).
- Deployed on Vercel with the Python runtime (`api/index.py`, `vercel.json`).

## Run locally

```
pip install -r requirements.txt uvicorn
export DATABASE_URL=postgresql://user:pass@localhost/strainforge
export COOKIE_SECURE=0
uvicorn api.index:app --reload
```

Tests: `python tests/test_calc.py`
