/* Progression generator page: the part editor (upload a drawing or type segments), the template picker
   and the "Save as template" box. Registers input kinds that builtin.js renders, so load it first. */
(function () {
'use strict';
const U = window.SFUnits;
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const SEG = /^(\d+(?:\.\d+)?)(h|p\d{1,2})?(?:>(\d+(?:\.\d+)?))?x(\d+(?:\.\d+)?)$/;
// Flats: 'hex' rows carry their number of sides (6 = hex, 8 = octagon nut, 4 = square, 12).
const POLYS = [[4, 'Square'], [6, 'Hex'], [8, '8-sided'], [12, '12-sided']];
const corner = r => r.shape === 'hex' ? r.d / Math.cos(Math.PI / (r.sides || 6)) : r.d;
const MAX_FILE = 3.2e6;
let notes = [], err = '';

// ---------------------------------------------------------------- profile text <-> rows (always mm)
function parse(text) {
  const rows = [];
  for (const tok of String(text || '').replace(/,/g, '.').replace(/;/g, ' ').toLowerCase().split(/\s+/).filter(Boolean)) {
    const m = SEG.exec(tok);
    if (!m) continue;
    rows.push({ shape: m[2] ? 'hex' : (m[3] !== undefined ? 'cone' : 'round'), sides: m[2] && m[2] !== 'h' ? +m[2].slice(1) : 6, d: +m[1], d2: m[3] !== undefined ? +m[3] : null, l: +m[4] });
  }
  return rows;
}
const num = v => +(+v).toFixed(4);
function format(rows) {
  return rows.filter(r => r.d > 0 && r.l > 0).map(r => num(r.d) + (r.shape === 'hex' ? ((r.sides || 6) === 6 ? 'h' : 'p' + r.sides) : '')
    + (r.shape === 'cone' && r.d2 !== null && r.d2 >= 0 ? '>' + num(r.d2) : '') + 'x' + num(r.l)).join(' ');
}
const imperial = () => U.unit('mm') !== 'mm';
// Short numbers: 0.01 mm or 0.001 in, without trailing zeros.
const show = v => {
  if (v === null || v === undefined || v === '' || isNaN(v)) return '';
  const x = U.out(v, 'mm');
  return String(+x.toFixed(imperial() ? 3 : 2));
};
const read = s => { const n = parseFloat(String(s).replace(',', '.')); return isNaN(n) ? null : U.in(n, 'mm'); };

// A side view of the part, head on the left, each segment numbered like the list under it.
function preview(rows) {
  if (!rows.length) return '';
  const L = rows.reduce((a, r) => a + r.l, 0) || 1;
  const D = Math.max(...rows.map(r => Math.max(corner(r), r.d2 || 0))) || 1;
  const W = 520, pad = 14, sx = (W - 2 * pad) / L, H0 = Math.min(150, Math.max(70, D * sx + 34));
  const sy = Math.min(sx, (H0 - 34) / D), cy = H0 / 2;
  let x = pad, shapes = '', marks = '';
  rows.forEach((r, n) => {
    const w = r.l * sx, d1 = corner(r) * sy, d2 = (r.shape === 'cone' && r.d2 !== null ? r.d2 : corner(r)) * sy;
    shapes += `<path d="M${x.toFixed(1)} ${(cy - d1 / 2).toFixed(1)} L${(x + w).toFixed(1)} ${(cy - d2 / 2).toFixed(1)} L${(x + w).toFixed(1)} ${(cy + d2 / 2).toFixed(1)} L${x.toFixed(1)} ${(cy + d1 / 2).toFixed(1)} Z" class="${r.shape === 'hex' ? 'hx' : ''}"/>`;
    if (r.shape === 'hex') shapes += `<line x1="${x.toFixed(1)}" x2="${(x + w).toFixed(1)}" y1="${(cy - d1 / 4).toFixed(1)}" y2="${(cy - d1 / 4).toFixed(1)}" class="thin"/><line x1="${x.toFixed(1)}" x2="${(x + w).toFixed(1)}" y1="${(cy + d1 / 4).toFixed(1)}" y2="${(cy + d1 / 4).toFixed(1)}" class="thin"/>`;
    if (w > 9) marks += `<text x="${(x + w / 2).toFixed(1)}" y="${(cy - Math.max(d1, d2) / 2 - 5).toFixed(1)}">${n + 1}</text>`;
    x += w;
  });
  return `<svg class="partpv" viewBox="0 0 ${W} ${H0.toFixed(0)}" role="img" aria-label="Side view of the part as entered, head on the left">
    <line x1="4" x2="${W - 4}" y1="${cy}" y2="${cy}" class="axis"/>${shapes}${marks}
    <text x="${pad}" y="${H0 - 4}" class="end">Head</text><text x="${W - pad}" y="${H0 - 4}" class="end" text-anchor="end">Shank end · ${esc(show(L))} ${esc(U.unit('mm'))} long</text></svg>`;
}

// ---------------------------------------------------------------- the part editor
const profileKind = {
  render(i, val, id) {
    const rows = parse(val);
    const mm = esc(U.unit('mm'));
    const shapeSel = (r, n) => `<select data-f="shape" aria-label="Segment ${n + 1} shape">${[['round', 'Round'], ['cone', 'Cone']].concat(POLYS.map(([k, t]) => ['hex' + k, t])).map(([v, t]) => `<option value="${v}"${(r.shape === 'hex' ? 'hex' + (r.sides || 6) : r.shape) === v ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
    const inp = (f, v, label) => `<input data-f="${f}" inputmode="decimal" value="${esc(show(v))}" aria-label="${label}">`;
    const body = rows.map((r, n) => `<li class="segrow" data-n="${n}">
        <span class="segn" aria-hidden="true">${n + 1}</span>
        ${shapeSel(r, n)}
        <label class="segv"><span>${r.shape === 'hex' ? 'AF' : 'Ø'}</span>${inp('d', r.d, `Segment ${n + 1} ${r.shape === 'hex' ? 'across flats' : r.shape === 'cone' ? 'start diameter' : 'diameter'}`)}${r.shape === 'cone' ? `<span>→</span>${inp('d2', r.d2, `Segment ${n + 1} end diameter`)}` : ''}<em>${mm}</em></label>
        <label class="segv"><span>L</span>${inp('l', r.l, `Segment ${n + 1} length`)}<em>${mm}</em></label>
        <button class="btn ghost sm" type="button" data-del="${n}" title="Remove segment ${n + 1}" aria-label="Remove segment ${n + 1}">✕</button></li>`).join('');
    const views = (window.__sfViews || []).length > 1 ? `<div class="segviews small"><span class="muted">Other views in the drawing:</span> ${window.__sfViews.map((v, k) => `<button class="btn sm${v.profile === val ? ' on' : ''}" type="button" data-view="${k}">${esc(v.label)}</button>`).join(' ')}</div>` : '';
    return `<div class="partbox" id="${id}">
      <div class="row-actions" style="margin:0 0 8px">
        <label class="btn primary sm" for="${id}_file">Upload drawing or model</label>
        <input type="file" id="${id}_file" accept=".dxf,.stp,.step,.csv,.txt,.dwg" hidden>
        <button class="btn sm" type="button" data-act="add">Add segment</button>
        <button class="btn sm" type="button" data-act="flip" title="Turn the part so the other end is the head">Flip ends</button>
      </div>
      <p class="hint small muted" style="margin:0 0 8px"><b>DXF</b> of the side view (any version, the whole sheet is fine), a <b>STEP</b> model, or a <b>CSV</b> with Ø and length per row. DWG: save it as DXF first.</p>
      ${err ? `<div class="pill bad" role="alert" style="margin-bottom:8px"><span class="dot"></span>${esc(err)}</div>` : ''}
      ${notes.length ? `<ul class="small muted" style="margin:0 0 8px;padding-left:18px">${notes.map(t => `<li>${esc(t)}</li>`).join('')}</ul>` : ''}
      ${views}
      ${preview(rows)}
      ${rows.length ? `<ol class="seglist" aria-label="Segments from the head down">${body}</ol>` : `<p class="muted small">No segments yet. Upload a drawing or add the first segment (the head).</p>`}
      <details class="drawer" style="margin-top:8px"><summary>Type the segments as text</summary>
        <input class="tf" data-f="text" value="${esc(val || '')}" spellcheck="false" style="font-family:var(--f-mono);margin-top:6px" aria-label="Segments as text">
        <p class="hint small muted" style="margin:6px 0 0">In mm from the head down: <code>13hx7</code> hex AF 13 × 7 long, <code>21x2.5</code> Ø21 × 2.5, <code>10&gt;8x2</code> cone Ø10 to Ø8 × 2, <code>27.8p8x9.7</code> 8-sided AF 27.8 × 9.7.</p>
      </details></div>`;
  },
  bind(field, spec, api) {
    const box = field.querySelector('.partbox');
    const rowsNow = () => parse(api.values[spec.key]);
    const commit = (rows, rebuild) => api.set({ [spec.key]: format(rows) }, rebuild);
    box.querySelectorAll('.segrow[data-n]').forEach(tr => {
      const n = +tr.dataset.n;
      tr.querySelectorAll('[data-f]').forEach(el => el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', () => {
        const rows = rowsNow();
        const r = rows[n] || { shape: 'round', d: 0, d2: null, l: 0 };
        const f = el.dataset.f;
        if (f === 'shape') { const v = el.value; r.shape = v.startsWith('hex') ? 'hex' : v; r.sides = v.startsWith('hex') ? +v.slice(3) : 6; if (r.shape === 'cone' && r.d2 === null) r.d2 = r.d; }
        else { const v = read(el.value); if (v === null || v <= 0) return; r[f] = v; }
        rows[n] = r;
        commit(rows, f === 'shape');
        if (f !== 'shape') { const pv = box.querySelector('.partpv'); if (pv) pv.outerHTML = preview(rows); }
      }));
    });
    box.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', () => { const rows = rowsNow(); rows.splice(+b.dataset.del, 1); commit(rows, true); }));
    box.querySelectorAll('[data-view]').forEach(b => b.addEventListener('click', () => { api.set({ [spec.key]: window.__sfViews[+b.dataset.view].profile }, true); }));
    box.querySelector('[data-act="add"]').addEventListener('click', () => {
      const rows = rowsNow(); const last = rows[rows.length - 1];
      rows.push({ shape: 'round', d: last ? (last.shape === 'cone' ? last.d2 : last.d) : 10, d2: null, l: 10 }); commit(rows, true);
    });
    box.querySelector('[data-act="flip"]').addEventListener('click', () => {
      const rows = rowsNow().reverse().map(r => (r.shape === 'cone' ? Object.assign({}, r, { d: r.d2, d2: r.d }) : r)); commit(rows, true);
    });
    const txt = box.querySelector('[data-f="text"]');
    txt.addEventListener('change', () => { api.set({ [spec.key]: txt.value.trim() }, true); });
    box.querySelector('input[type=file]').addEventListener('change', async e => {
      const file = e.target.files[0];
      if (!file) return;
      notes = []; err = ''; window.__sfViews = [];
      if (file.size > MAX_FILE) { err = 'That file is too large (up to about 3 MB). Keep only the part in it.'; api.rebuild(); return; }
      if (/\.dwg$/i.test(file.name)) { err = 'DWG files can\'t be read here. In your CAD program use Save As → DXF and upload that file.'; api.rebuild(); return; }
      try {
        const buf = new Uint8Array(await file.arrayBuffer());
        let bin = '';
        for (let k = 0; k < buf.length; k += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(k, k + 0x8000));
        const r = await fetch('/api/progression/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: file.name, data: btoa(bin) }) });
        const out = await r.json().catch(() => ({ error: r.status === 413 ? 'That file is too large (up to about 3 MB).' : 'Could not read the file' }));
        if (!r.ok) throw new Error(out.error || 'Could not read the file');
        notes = [`${file.name}:`].concat(out.notes || []);
        window.__sfViews = out.views || [];
        api.set({ [spec.key]: out.profile, bore: out.bore || '' }, true);
      } catch (x) { err = x.message || 'Could not read the file'; api.rebuild(); }
      e.target.value = '';
    });
  },
};

// ---------------------------------------------------------------- template picker
function tplOf(raw) { try { return raw ? JSON.parse(raw) : null; } catch (e) { return null; } }
const templateKind = {
  render(i, val, id, api) {
    const B = api.boot, cur = tplOf(val);
    const list = B.templates || [];
    if (!B.signedIn && !cur) {
      return `<p class="small" style="margin:0">Templates are saved in your workspace. <a href="/signup?next=/calculator/progression">Create a free account</a> or <a href="/login?next=/calculator/progression">sign in</a> to save this progression as a template and start the next size from it.</p>`;
    }
    const groups = {};
    list.forEach(t => { (groups[t.part_type || 'Other'] = groups[t.part_type || 'Other'] || []).push(t); });
    let opts = `<option value="">No template: make a new layout</option>`;
    if (cur && !list.some(t => t.id === cur.id)) opts += `<option value="__saved" selected>${esc(cur.name)} (saved with this result)</option>`;
    for (const [g, ts] of Object.entries(groups)) {
      opts += `<optgroup label="${esc(g)}">${ts.map(t => `<option value="${esc(t.id)}"${cur && cur.id === t.id ? ' selected' : ''}>${esc(t.name)} · ${t.recipe.layout.length} stations</option>`).join('')}</optgroup>`;
    }
    const sel = cur && list.find(t => t.id === cur.id);
    return `<div class="ctl"><select id="${id}" data-tpl="1" style="font-family:var(--f-body)">${opts}</select>${sel ? `<button class="btn ghost sm danger" type="button" data-deltpl="${esc(sel.id)}" title="Delete this template">Delete</button>` : ''}</div>
      ${list.length ? '' : '<p class="small muted" style="margin:6px 0 0">No templates in this workspace yet. Save one from the results with <b>Save as template</b>.</p>'}
      ${sel ? `<p class="small muted" style="margin:6px 0 0">From ${esc(sel.recipe.source && sel.recipe.source.d0 ? 'a Ø' + sel.recipe.source.d0 + ' mm wire part' : 'an earlier part')}, saved by ${esc(sel.created_by_name || 'someone')}. Layout: ${esc(sel.recipe.layout.join(' · '))}.</p>` : ''}`;
  },
  bind(field, spec, api) {
    const sel = field.querySelector('select[data-tpl]');
    if (sel) sel.addEventListener('change', () => {
      if (sel.value === '__saved') return;
      const t = (api.boot.templates || []).find(x => x.id === sel.value);
      const changes = { [spec.key]: t ? JSON.stringify(Object.assign({}, t.recipe, { id: t.id, name: t.name, part_type: t.part_type })) : '' };
      if (t) changes.stations = t.recipe.layout.length;
      api.set(changes, true);
    });
    const del = field.querySelector('[data-deltpl]');
    if (del) del.addEventListener('click', async () => {
      if (!confirm('Delete this template? Saved results keep their copy of it.')) return;
      const r = await fetch('/api/progression/templates/' + encodeURIComponent(del.dataset.deltpl), { method: 'DELETE' });
      const out = await r.json().catch(() => ({}));
      if (!r.ok) { alert(out.error || 'Could not delete the template'); return; }
      api.boot.templates = out.templates;
      api.set({ [spec.key]: '' }, true);
    });
  },
};

// ---------------------------------------------------------------- material: the workspace's own materials first
const materialKind = {
  render(i, val, id, api) {
    const list = api.boot.materials || [];
    const own = list.filter(m => m.custom), std = list.filter(m => !m.custom);
    const opt = m => `<option value="${esc(m.name)}"${m.name === val ? ' selected' : ''}>${esc(m.name)}</option>`;
    let opts = own.length ? `<optgroup label="Your workspace">${own.map(opt).join('')}</optgroup><optgroup label="Standard library">${std.map(opt).join('')}</optgroup>` : std.map(opt).join('');
    if (val && !list.some(m => m.name === val)) opts = `<option value="${esc(val)}" selected>${esc(val)} (saved with this result)</option>` + opts;
    return `<div class="ctl"><select id="${id}" data-mat="1" style="font-family:var(--f-body)">${opts}</select></div>`;
  },
  bind(field, spec, api) {
    const sel = field.querySelector('select[data-mat]');
    const pick = name => {
      const m = (api.boot.materials || []).find(x => x.name === name);
      return m ? { material: m.name, mat_C: m.C, mat_n: m.n, mat_Rm: m.Rm == null ? null : m.Rm } : { material: name };
    };
    sel.addEventListener('change', () => api.set(pick(sel.value), false));
    // A result opened without the material's values (older link): fill them from the list once.
    const v = api.values;
    if (v.material && (v.mat_C == null || v.mat_n == null) && (api.boot.materials || []).some(x => x.name === v.material)) setTimeout(() => api.set(pick(v.material), false), 0);
  },
};

// ---------------------------------------------------------------- trimming station(s): "6" or "5,6"
const stationKind = {
  render(i, val, id) {
    return `<div class="ctl"><input id="${id}" data-st="1" value="${esc(val || '')}" placeholder="last station" inputmode="numeric" maxlength="20" style="font-family:var(--f-mono)"></div>`;
  },
  bind(field, spec, api) {
    const el = field.querySelector('input[data-st]');
    el.addEventListener('input', () => api.set({ [spec.key]: el.value.replace(/[^0-9,; and]/gi, '').slice(0, 20) }, false));
  },
};

window.SFKinds = Object.assign(window.SFKinds || {}, { profile: profileKind, template: templateKind, material: materialKind, stationlist: stationKind });

// ---------------------------------------------------------------- save as template (after each result)
window.addEventListener('sf-result', e => {
  const res = e.detail, api = window.SFTool, box = document.getElementById('tplPanel');
  if (!box || !api) return;
  const B = api.boot;
  if (!res.template || (res.verdict && !res.verdict.ok) || res.warnings.length && !res.layout) { box.hidden = true; return; }
  box.hidden = false;
  const old = document.getElementById('tplName');
  const typed = old ? old.value : '';
  const cur = tplOf(api.values.tpl);
  const np = (res.tables[1] || { rows: [] }).rows.filter(r => r[3] === 'Non-perishable').length;
  const head = `<div class="phead"><h2>Save as template</h2><span class="eyebrow">${esc(res.layout.length)} stations · ${np} non-perishable tools</span></div>`;
  if (!B.signedIn) {
    box.innerHTML = head + `<p class="sub small" style="margin:0 0 10px">A template keeps this station layout and tool set. The next size of the same type of part starts from it and reuses the non-perishable tools that still fit.</p>
      <div class="row-actions" style="margin-top:0"><a class="btn primary" href="/signup?next=/calculator/progression">Create free account</a><a class="btn" href="/login?next=/calculator/progression">Sign in</a></div>`;
    return;
  }
  if (!B.canTemplate) { box.innerHTML = head + '<p class="sub small" style="margin:0">Templates need an active plan in this workspace.</p>'; return; }
  const suggestion = cur ? cur.name : `${api.values.part_type || 'Part'}, ${res.layout.length} stations`;
  box.innerHTML = head + `<p class="sub small" style="margin:0 0 10px">Keeps this station layout, the preform spread and the tool set, so the next size of the same type reuses the non-perishable tools that still fit. Saving under an existing name replaces that template.</p>
    <div class="row"><input class="tf" id="tplName" maxlength="80" value="${esc(typed || suggestion)}" aria-label="Template name"><button class="btn primary" type="button" id="btnTpl">Save template</button></div>
    <div class="small muted" id="tplMsg" style="margin-top:6px" aria-live="polite"></div>`;
  document.getElementById('btnTpl').addEventListener('click', async () => {
    const name = document.getElementById('tplName').value.trim();
    if (!name) { document.getElementById('tplName').focus(); return; }
    const recipe = Object.assign({}, api.res.template, { part_type: api.values.part_type || '' });
    const btn = document.getElementById('btnTpl');
    btn.disabled = true;
    try {
      const r = await fetch('/api/progression/templates', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, recipe }) });
      const out = await r.json();
      if (!r.ok) throw new Error(out.error || 'Could not save the template');
      B.templates = out.templates;
      api.rebuild();
      document.getElementById('tplMsg').textContent = `Saved “${name}”. Pick it under Template when you start the next size.`;
    } catch (x) { document.getElementById('tplMsg').textContent = x.message; }
    finally { btn.disabled = false; }
  });
});
})();
