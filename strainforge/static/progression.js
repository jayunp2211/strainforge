/* Progression generator page: the part editor (upload a drawing or type segments), the template picker
   and the "Save as template" box. Registers input kinds that builtin.js renders, so load it first. */
(function () {
'use strict';
const U = window.SFUnits;
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const SEG = /^(\d+(?:\.\d+)?)(h?)(?:>(\d+(?:\.\d+)?))?x(\d+(?:\.\d+)?)$/;
const MAX_FILE = 3.5e6;
let notes = [], err = '';

// ---------------------------------------------------------------- profile text <-> rows (always mm)
function parse(text) {
  const rows = [];
  for (const tok of String(text || '').replace(/,/g, '.').replace(/;/g, ' ').toLowerCase().split(/\s+/).filter(Boolean)) {
    const m = SEG.exec(tok);
    if (!m) continue;
    rows.push({ shape: m[2] ? 'hex' : (m[3] !== undefined ? 'cone' : 'round'), d: +m[1], d2: m[3] !== undefined ? +m[3] : null, l: +m[4] });
  }
  return rows;
}
const num = v => +(+v).toFixed(4);
function format(rows) {
  return rows.filter(r => r.d > 0 && r.l > 0).map(r => num(r.d) + (r.shape === 'hex' ? 'h' : '')
    + (r.shape === 'cone' && r.d2 !== null && r.d2 >= 0 ? '>' + num(r.d2) : '') + 'x' + num(r.l)).join(' ');
}
const show = v => (v === null || v === undefined || v === '' || isNaN(v) ? '' : String(+U.out(v, 'mm').toPrecision(6)));
const read = s => { const n = parseFloat(String(s).replace(',', '.')); return isNaN(n) ? null : U.in(n, 'mm'); };

// ---------------------------------------------------------------- the part editor
const profileKind = {
  render(i, val, id) {
    const rows = parse(val);
    const mm = esc(U.unit('mm'));
    const body = rows.map((r, n) => `<tr data-n="${n}">
        <td><select data-f="shape" aria-label="Segment ${n + 1} shape"><option value="round"${r.shape === 'round' ? ' selected' : ''}>Round</option><option value="cone"${r.shape === 'cone' ? ' selected' : ''}>Cone</option><option value="hex"${r.shape === 'hex' ? ' selected' : ''}>Hex</option></select></td>
        <td><input data-f="d" inputmode="decimal" value="${esc(show(r.d))}" aria-label="Segment ${n + 1} ${r.shape === 'hex' ? 'across flats' : 'diameter'}"></td>
        <td><input data-f="d2" inputmode="decimal" value="${esc(r.shape === 'cone' ? show(r.d2) : '')}" ${r.shape === 'cone' ? '' : 'disabled placeholder="—"'} aria-label="Segment ${n + 1} end diameter"></td>
        <td><input data-f="l" inputmode="decimal" value="${esc(show(r.l))}" aria-label="Segment ${n + 1} length"></td>
        <td><button class="btn ghost sm" type="button" data-del="${n}" title="Remove segment" aria-label="Remove segment ${n + 1}">✕</button></td></tr>`).join('');
    return `<div class="partbox" id="${id}">
      <div class="row-actions" style="margin:0 0 8px">
        <label class="btn primary sm" for="${id}_file">Upload drawing</label>
        <input type="file" id="${id}_file" accept=".dxf,.csv,.txt" hidden>
        <button class="btn sm" type="button" data-act="add">Add segment</button>
        <button class="btn sm" type="button" data-act="flip" title="Turn the part so the other end is the head">Flip ends</button>
      </div>
      <p class="hint small muted" style="margin:0 0 8px">Side view as an ASCII <b>DXF</b> (full outline or half section, mm or inch), or a <b>CSV</b> with Ø, length per row from the head down. A hex or a recess can't be seen in a side view: set the hex rows below and the recess further down.</p>
      ${err ? `<div class="pill bad" role="alert" style="margin-bottom:8px"><span class="dot"></span>${esc(err)}</div>` : ''}
      ${notes.length ? `<ul class="small muted" style="margin:0 0 8px;padding-left:18px">${notes.map(t => `<li>${esc(t)}</li>`).join('')}</ul>` : ''}
      <div class="tblwrap"><table class="segtbl"><thead><tr><th>Shape</th><th>Ø or AF <span class="small muted">${mm}</span></th><th>Ø end <span class="small muted">${mm}</span></th><th>Length <span class="small muted">${mm}</span></th><th><span class="sr-only">Remove</span></th></tr></thead>
      <tbody>${body || `<tr><td colspan="5" class="muted small">No segments yet. Upload a drawing or add the first segment (the head).</td></tr>`}</tbody></table></div>
      <details class="drawer" style="margin-top:8px"><summary>Type the segments as text</summary>
        <input class="tf" data-f="text" value="${esc(val || '')}" spellcheck="false" style="font-family:var(--f-mono);margin-top:6px" aria-label="Segments as text">
        <p class="hint small muted" style="margin:6px 0 0">In mm from the head down: <code>13hx7</code> hex AF 13 × 7 long, <code>21x2.5</code> Ø21 × 2.5, <code>10&gt;8x2</code> cone Ø10 to Ø8 × 2.</p>
      </details></div>`;
  },
  bind(field, spec, api) {
    const box = field.querySelector('.partbox');
    const rowsNow = () => parse(api.values[spec.key]);
    const commit = (rows, rebuild) => api.set({ [spec.key]: format(rows) }, rebuild);
    box.querySelectorAll('tbody tr[data-n]').forEach(tr => {
      const n = +tr.dataset.n;
      tr.querySelectorAll('[data-f]').forEach(el => el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', () => {
        const rows = rowsNow();
        const r = rows[n] || { shape: 'round', d: 0, d2: null, l: 0 };
        const f = el.dataset.f;
        if (f === 'shape') { r.shape = el.value; if (r.shape === 'cone' && r.d2 === null) r.d2 = r.d; }
        else { const v = read(el.value); if (v === null) return; r[f] = v; }
        rows[n] = r;
        commit(rows, f === 'shape');
      }));
    });
    box.querySelectorAll('[data-del]').forEach(b => b.addEventListener('click', () => { const rows = rowsNow(); rows.splice(+b.dataset.del, 1); commit(rows, true); }));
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
      notes = []; err = '';
      if (file.size > MAX_FILE) { err = 'That file is too large. Keep only the side view of the part (up to about 3 MB).'; api.rebuild(); return; }
      const text = await file.text();
      if (/^AutoCAD Binary DXF/.test(text.slice(0, 22))) { err = 'This is a binary DXF. Save it as an ASCII DXF and upload again.'; api.rebuild(); return; }
      try {
        const r = await fetch('/api/progression/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: file.name, text }) });
        const out = await r.json();
        if (!r.ok) throw new Error(out.error || 'Could not read the drawing');
        notes = [`${file.name}:`].concat(out.notes || []);
        api.set({ [spec.key]: out.profile }, true);
      } catch (x) { err = x.message || 'Could not read the drawing'; api.rebuild(); }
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

window.SFKinds = Object.assign(window.SFKinds || {}, { profile: profileKind, template: templateKind });

// ---------------------------------------------------------------- save as template (after each result)
window.addEventListener('sf-result', e => {
  const res = e.detail, api = window.SFTool, box = document.getElementById('tplPanel');
  if (!box || !api) return;
  const B = api.boot;
  if (!res.template || res.warnings.length && !res.layout) { box.hidden = true; return; }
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
