// The DLR register: what waits for this person, every project for a date, a project's month, and one day's
// Daily Labour Report with its confirmation, revisions, PDF and picture for WhatsApp.
import { h, mount, GET, POST, run, toast, icon, fdate, fdatetime, modal, field, select, section, pageHead, empty, listTable, askRemarks, confirmBox, session } from '../lib.js';
import { L } from './state.js';

// the values of one column, for a filter's choices
const uniq = (rows, key) => [...new Set(rows.map((r) => r[key]).filter((v) => v != null && v !== ''))].sort().map((c) => [c, c]);

// index.js imports this file, so the sign-in status is re-read here directly (it feeds the "waiting" count).
const loadLabour = async () => { try { L.status = await GET('/labour/status'); } catch (e) { /* keep what we have */ } };

export const dlrRoutes = [['/labour/dlr', home], ['/labour/dlr/:site', month], ['/labour/dlr/:site/:day', dayView]];

const TONE = { not_entered: 'neutral', awaiting: 'warn', approved: 'success', revision_pending: 'warn', no_work: 'info' };
const COLOUR = { not_entered: '#eceae6', awaiting: '#fbe9c6', approved: '#d5efdc', revision_pending: '#fbe9c6', no_work: '#dbe7f6' };
export const dayBadge = (d) => h('span', { class: 'badge ' + (TONE[d.shown_status] || 'neutral') }, d.status_name + (d.shown_status === 'no_work' && d.no_work_reason_name ? ': ' + d.no_work_reason_name : ''));
const today = () => new Date(Date.now() + 19800000).toISOString().slice(0, 10);      // the date in India, from the clock: what was loaded at sign-in goes stale at midnight
const n = (x) => (x ? String(Math.round(x * 100) / 100) : '');
const cell = (c) => (!c ? '' : [n(c.prw), c.nmr ? n(c.nmr) + ' DW' : ''].filter(Boolean).join(' + '));
const dayHref = (site, day) => '#/labour/dlr/' + site + '/' + day;
const monthHref = (site, m) => '#/labour/dlr/' + site + (m ? '?month=' + m : '');
const canRegister = () => !!(L.status.can && L.status.can.board);

// ---------------------------------------------------------------- register home: waiting, all projects, missing
async function home({ query }) {
  const view = h('div');
  const day = query.get('day') || today();
  const w = await GET('/labour/dlr/waiting');
  const waiting = (w.days.length || w.revisions.length) ? section('Waiting for you',
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null,
      w.days.map((d) => h('tr', { style: 'cursor:pointer', onclick: () => { location.hash = dayHref(d.site_id, d.day); } },
        h('td', null, h('strong', null, d.code)), h('td', null, fdate(d.day)), h('td', null, d.entries + (d.entries === 1 ? ' entry' : ' entries') + ' to confirm'))),
      w.revisions.map((r) => h('tr', { style: 'cursor:pointer', onclick: () => { location.hash = dayHref(r.site_id, r.day); } },
        h('td', null, h('strong', null, r.code)), h('td', null, fdate(r.day)), h('td', null, 'Revision R' + r.revision_no + ' by ' + (r.entered_by_name || '') + ': ' + r.reason))))))) : null;
  if (!canRegister()) {
    mount(view, pageHead('DLR register', 'Daily labour reports waiting for your confirmation.'), waiting || empty('Nothing is waiting for you', 'Labour entries of your site engineers appear here for confirmation.'));
    return view;
  }
  const [p, miss] = await Promise.all([GET('/labour/dlr/projects?day=' + encodeURIComponent(day)), GET('/labour/dlr/missing')]);
  const date = h('input', { type: 'date', value: p.day, max: p.today, onchange: (e) => { if (e.target.value) location.hash = '#/labour/dlr?day=' + e.target.value; } });
  const columns = [
    { key: 'code', label: 'Project', render: (r) => [h('strong', null, r.code), h('div', { class: 'muted small' }, r.name)] },
    { key: 'status_name', label: 'Status', render: (r) => dayBadge(r) },
    { key: 'headcount', label: 'People on site' },
    { key: 'man_days', label: 'Man-days', render: (r) => n(r.man_days) || '0' },
    { key: 'engineers_done', label: 'Engineers', sortable: false, render: (r) => r.engineers_done + ' done' + (r.engineers_pending ? ', ' + r.engineers_pending + ' pending' : '') },
    { key: 'approved_by', label: 'Approved by', sortable: false, render: (r) => r.approved_by.length ? [r.approved_by.join(', '), h('div', { class: 'muted small' }, fdatetime(r.approved_at))] : '' },
    { key: 'open', label: '', sortable: false, render: (r) => h('a', { class: 'btn sm', href: monthHref(r.site_id, p.day.slice(0, 7)), onclick: (e) => e.stopPropagation() }, 'Month') },
  ];
  mount(view, pageHead('DLR register', 'The daily labour report of every project, and whether it is approved.'), waiting,
    section('All projects', h('div', { style: 'margin-bottom:12px' }, date),
      p.projects.length ? listTable({ columns, rows: p.projects, searchKeys: ['code', 'name'], onRow: (r) => { location.hash = dayHref(r.site_id, p.day); }, filterKey: 'labour-dlr',
        filters: [{ key: 'code', label: 'All projects', options: uniq(p.projects, 'code') }, { key: 'status_name', label: 'All statuses', options: uniq(p.projects, 'status_name') }] })
        : empty('No project with labour yet', 'A project appears here once it has an active work order or a labour entry.')),
    section('Missing DLR: last ' + miss.days_back + ' days', miss.missing.length
      ? listTable({ columns: [{ key: 'day', label: 'Date', render: (r) => fdate(r.day) }, { key: 'code', label: 'Project', render: (r) => h('strong', null, r.code) }, { key: 'status_name', label: 'Status', render: (r) => dayBadge(r) }],
        rows: miss.missing, searchKeys: ['code'], onRow: (r) => { location.hash = dayHref(r.site_id, r.day); }, dateKey: 'day', dateLabel: 'Dates in',
        filters: [{ key: 'code', label: 'All projects', options: uniq(miss.missing, 'code') }, { key: 'status_name', label: 'All statuses', options: uniq(miss.missing, 'status_name') }] })
      : empty('Nothing is missing', 'Every past date is approved or marked as a no-work day.')));
  return view;
}

// ---------------------------------------------------------------- one project, one month
async function month({ site, query }) {
  const view = h('div');
  const m = query.get('month') || today().slice(0, 7);
  const c = await GET('/labour/projects/' + site + '/dlr/calendar?month=' + encodeURIComponent(m));
  const step = (by) => { const d = new Date(Date.UTC(+c.month.slice(0, 4), +c.month.slice(5) - 1 + by, 1)); return d.toISOString().slice(0, 7); };
  const title = new Date(c.month + '-01T00:00:00Z').toLocaleString('en-IN', { month: 'long', year: 'numeric', timeZone: 'UTC' });
  const blanks = Array.from({ length: c.days[0].weekday }, () => h('div'));
  const box = (d) => h('a', { href: d.future ? null : dayHref(site, d.day), title: d.status_name,
    style: 'display:block;min-height:64px;padding:6px 8px;border-radius:8px;text-decoration:none;color:inherit;background:' + (d.future ? 'transparent' : COLOUR[d.shown_status]) + (d.day === c.today ? ';outline:2px solid #333' : '') + (d.future ? ';opacity:.45' : '') },
    h('div', { style: 'font-weight:600' }, String(+d.day.slice(8))),
    d.future ? null : h('div', { class: 'small' }, d.headcount ? d.headcount + ' people' : (d.shown_status === 'no_work' ? 'No work' : '')),
    d.revision_no ? h('div', { class: 'small muted' }, 'R' + d.revision_no) : null);
  const key = Object.keys(COLOUR).filter((k) => k !== 'revision_pending').map((k) => h('span', { style: 'display:inline-flex;align-items:center;gap:6px;margin-right:14px' },
    h('i', { style: 'width:12px;height:12px;border-radius:3px;display:inline-block;background:' + COLOUR[k] }), { not_entered: 'Not entered', awaiting: 'Awaiting confirmation or revision', approved: 'Approved', no_work: 'No work' }[k]));
  mount(view, pageHead('DLR register', c.project.code + ' · ' + c.project.name, h('a', { class: 'btn', href: '#/labour/dlr' }, 'All projects'),
    h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => download('/api/labour/projects/' + site + '/dlr/register?month=' + c.month, 'Labour-register-' + c.project.code + '-' + c.month + '.xlsx')) }, icon('download', 15), 'Monthly register (Excel)')),
    section(null, h('div', { style: 'display:flex;gap:10px;align-items:center;margin-bottom:12px' },
      h('a', { class: 'btn sm', href: monthHref(site, step(-1)) }, 'Earlier'), h('strong', { style: 'min-width:150px;text-align:center' }, title), h('a', { class: 'btn sm', href: monthHref(site, step(1)) }, 'Later')),
    h('div', { style: 'display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:6px' },
      ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d) => h('div', { class: 'muted small', style: 'padding:0 8px' }, d)), blanks, c.days.map(box)),
    h('div', { class: 'small', style: 'margin-top:14px' }, key)));
  return view;
}

async function fetchBlob(path) {
  const res = await fetch(path, { headers: { Authorization: 'Bearer ' + session.token } });
  if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || 'The file could not be made'); }
  return res.blob();
}
async function download(path, name) {
  const url = URL.createObjectURL(await fetchBlob(path));
  const a = h('a', { href: url, download: name }); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
async function openPdf(path) {
  const url = URL.createObjectURL(await fetchBlob(path));
  const a = h('a', { href: url, target: '_blank', rel: 'noopener' }); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

// ---------------------------------------------------------------- one day: the DLR
async function dayView({ site, day }) {
  const view = h('div');
  const base = '/labour/projects/' + site + '/days/' + day;
  const act = (btn, path, body, msg) => run(btn, async () => { await POST(path, body); await refresh(); await loadLabour(); }, msg);
  const draw = (d) => {
    const cats = d.categories;
    const date = h('input', { type: 'date', value: d.day, max: d.today, onchange: (e) => { if (e.target.value) location.hash = dayHref(site, e.target.value); } });
    const confirm = d.can.confirm ? h('button', { class: 'btn primary', disabled: !!d.can.confirm_blocked, onclick: async (e) => { const btn = e.currentTarget; const c = await askRemarks({ title: 'Confirm the daily labour report', label: 'Comment', required: false, confirm: 'Confirm' }); if (c !== null) act(btn, base + '/confirm', { remarks: c }, 'Confirmed'); } },
      icon('check', 15), 'Confirm ' + (d.can.confirm === 1 ? 'the entry' : d.can.confirm + ' entries')) : null;
    const stepIn = d.can.take_over ? h('button', { class: 'btn', disabled: !!d.can.take_over_blocked, title: d.can.take_over_blocked ? 'Some vendors are not filled yet' : '', onclick: async (e) => {
      const btn = e.currentTarget;
      if (await confirmBox({ title: 'Confirm in place of ' + d.can.take_over_for.join(' and ') + '?', text: d.can.take_over + (d.can.take_over === 1 ? ' entry is' : ' entries are') + ' waiting for ' + d.can.take_over_for.join(' and ') + '. Your name will be recorded as the confirmer and they will be told.', confirm: 'Confirm in their place' }))
        act(btn, base + '/confirm', { take_over: true }, 'Confirmed');
    } }, 'Confirm in place of ' + d.can.take_over_for.join(', ')) : null;
    const takeBack = d.can.unconfirm ? h('button', { class: 'btn', onclick: (e) => act(e.currentTarget, base + '/unconfirm', {}, 'Confirmation taken back') }, 'Take back my confirmation') : null;
    const docs = d.can.documents ? [h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => openPdf('/api' + base + '/dlr/pdf')) }, icon('file', 15), 'PDF'),
      h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => shareImage(d)) }, icon('download', 15), 'Share as image')] : [];
    const table = (rows, withTotal) => h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Vendor and work head'), cats.map((c) => h('th', { class: 'num' }, c.name)), h('th', { class: 'num' }, 'Man-days'), h('th', { class: 'num' }, 'Expected'), h('th', { class: 'num' }, 'On site'), h('th', { class: 'num' }, 'Shortfall'))),
      h('tbody', null, rows.map((g) => [h('tr', null,
        h('td', null, h('strong', null, g.vendor), h('div', { class: 'muted small' }, g.work_head + (g.number ? ' · ' + g.number : ''))),
        cats.map((c) => h('td', { class: 'num' }, cell(g.cells[c.id]))), h('td', { class: 'num' }, h('strong', null, n(g.man_days) || '0')),
        h('td', { class: 'num' }, g.expected_strength == null ? '' : String(g.expected_strength)), h('td', { class: 'num' }, String(g.headcount)),
        h('td', { class: 'num' }, g.shortfall ? h('span', { class: 'badge danger' }, String(g.shortfall)) : '')),
      g.entries.map((e) => h('tr', null, h('td', { colspan: cats.length + 5, style: 'padding-left:28px;background:rgba(0,0,0,.02)' },
        h('div', { style: 'display:flex;gap:10px;justify-content:space-between;align-items:center;flex-wrap:wrap' },
          h('div', { class: 'small' }, h('b', null, e.engineer_name || ''), e.on_behalf_of_name ? ' (entered by ' + e.entered_by_name + ')' : '', ': ',
            e.no_labour ? 'No labour today' : e.lines.map((l) => l.name + ' ' + cell({ prw: l.prw_full + l.prw_half / 2, nmr: l.nmr_full + l.nmr_half / 2 }) + (l.nmr_ot_hours ? ' + ' + n(l.nmr_ot_hours) + ' h overtime' : '')).join(', '),
            e.activity_note ? ' · ' + e.activity_note : '', e.nmr_purpose ? ' · Daily wage for: ' + e.nmr_purpose : ''),
          h('div', { style: 'display:flex;gap:8px;align-items:center' },
            e.confirmed ? h('span', { class: 'badge success' }, 'Confirmed by ' + e.confirmed_by_name) : h('span', { class: 'badge warn' }, 'Waiting for ' + (e.confirmer_name || 'confirmation')),
            e.returned_note ? h('span', { class: 'badge danger' }, 'Returned: ' + e.returned_note) : null,
            e.can_edit ? h('a', { class: 'btn sm', href: '#/labour/entry/' + site + '/' + day + '?engineer=' + encodeURIComponent(e.engineer_id) }, 'Edit') : null,
            e.can_return ? h('button', { class: 'btn sm', onclick: async () => { const why = await askRemarks({ title: 'Return to ' + e.engineer_name + '?', label: 'What should be corrected', confirm: 'Return' }); if (why) act(null, '/labour/entries/' + e.id + '/return', { remarks: why }, 'Returned'); } }, 'Return') : null,
            e.can_revise ? h('button', { class: 'btn sm', onclick: () => revisionDialog({ entry: e, title: g.vendor, categories: d.all_categories, nmr: g.nmr_categories, ot: g.ot_categories, done: () => refresh() }) }, 'Revise') : null)))))]),
      withTotal ? h('tr', null, h('td', null, h('strong', null, 'Project total')), cats.map((c) => h('td', { class: 'num' }, h('strong', null, cell(d.totals.cells[c.id])))),
        h('td', { class: 'num' }, h('strong', null, n(d.totals.man_days) || '0')), h('td'), h('td', { class: 'num' }, h('strong', null, String(d.totals.headcount))), h('td')) : null)));
    const any = d.rows.length || d.provisional_rows.length;
    const side = (s) => (s.no_labour ? 'No labour' : (s.lines || []).map((l) => l.name + ' ' + cell({ prw: l.prw_full + l.prw_half / 2, nmr: l.nmr_full + l.nmr_half / 2 }) + (l.nmr_ot_hours ? ' + ' + n(l.nmr_ot_hours) + ' h' : '')).join(', ')) + (s.activity_note ? ' · ' + s.activity_note : '');
    const revisions = d.revisions.length ? section('Revision history', h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Revision'), h('th', null, 'Vendor'), h('th', null, 'Before'), h('th', null, 'After'), h('th', null, 'Reason'), h('th', null, 'Entered'), h('th', null, 'Decision'))),
      h('tbody', null, d.revisions.map((r) => h('tr', null, h('td', null, h('strong', null, 'R' + r.revision_no)), h('td', null, r.vendor, h('div', { class: 'muted small' }, r.engineer_name || '')),
        h('td', null, side(r.before)), h('td', null, side(r.after)), h('td', null, r.reason), h('td', null, r.entered_by_name || '', h('div', { class: 'muted small' }, fdatetime(r.entered_at))),
        h('td', null, r.status === 'pending'
          ? (r.can_decide ? h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
            h('button', { class: 'btn sm primary', onclick: async (e) => { const btn = e.currentTarget; const c = await askRemarks({ title: 'Approve this revision', label: 'Comment', required: false, confirm: 'Approve' }); if (c !== null) act(btn, '/labour/revisions/' + r.id + '/approve', { remarks: c }, 'Revision approved'); } }, 'Approve'),
            h('button', { class: 'btn sm', onclick: async () => { const why = await askRemarks({ title: 'Return this revision?', label: 'Why', confirm: 'Return' }); if (why) act(null, '/labour/revisions/' + r.id + '/return', { remarks: why }, 'Revision returned'); } }, 'Return'))
            : h('span', { class: 'badge warn' }, 'Waiting for ' + (r.decider_name || 'approval')))
          : [h('span', { class: 'badge ' + (r.status === 'approved' ? 'success' : 'neutral') }, r.status === 'approved' ? 'Approved' : 'Returned'),
            h('div', { class: 'muted small' }, (r.decided_by_name || '') + ', ' + fdatetime(r.decided_at)), r.decision_remarks ? h('div', { class: 'small' }, r.decision_remarks) : null]))))))) : null;
    mount(view, pageHead('Daily labour report', d.project.code + ' · ' + d.project.name, canRegister() ? h('a', { class: 'btn', href: monthHref(site, d.day.slice(0, 7)) }, 'Month') : null, docs, takeBack, stepIn, confirm),
      h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:14px' },
        h('div', { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' }, date, dayBadge(d),
          d.approved_at ? h('span', { class: 'muted small' }, 'Approved ' + fdatetime(d.approved_at)) : null),
        h('div', { class: 'muted small', style: 'margin-top:8px' }, 'Entered by: ' + (d.entered_by.join(', ') || 'nobody yet') + ' · Confirmed by: ' + (d.confirmed_by.join(', ') || 'nobody yet')),
        d.shown_status === 'no_work' && d.no_work_note ? h('div', { style: 'margin-top:6px' }, d.no_work_note) : null),
      d.can.confirm && d.can.confirm_blocked ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'Cannot be confirmed yet. '), d.can.confirm_blocked,
        d.can.fill ? [' ', h('a', { href: '#/labour/board/' + site + '/' + d.day }, 'Open the status board')] : null)) : null,
      !d.can.confirm && d.missing.length ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'Not filled yet: '), d.missing.map((x) => x.vendor + ' (' + x.engineer_name + ')').join('; '))) : null,
      any ? section('Labour on site', table(d.rows, !d.provisional_rows.length), h('p', { class: 'muted small', style: 'margin-top:8px' }, 'DW = workers on daily wages. A half day counts as half a man-day.'))
        : (d.shown_status === 'no_work' ? null : empty('Nothing entered for this date', d.can.fill ? 'Site engineers enter the count; the status board shows who is pending.' : 'The site engineers have not entered a count.')),
      d.provisional_rows.length ? section('Provisional (no work order yet)', table(d.provisional_rows, true)) : null,
      revisions,
      d.comments.length ? section('Comments', d.comments.map((c) => h('p', { class: 'small' }, h('b', null, (c.actor || '') + ', ' + fdatetime(c.at) + ' · ' + c.action + ': '), c.remarks))) : null);
  };
  const refresh = async () => { const [d, c] = await Promise.all([GET(base + '/dlr'), GET('/labour/labour-categories').catch(() => ({ categories: [] }))]); d.all_categories = (c.categories || []).filter((x) => x.active !== false && x.active !== 0); draw(d); };
  await refresh();
  return view;
}

// ---------------------------------------------------------------- a revision of one entry (also used from the entry screen)
export function revisionDialog({ entry, title, categories, nmr, ot, done }) {
  categories = categories || []; nmr = nmr || []; ot = ot || [];
  const count = (v) => h('input', { type: 'number', inputmode: 'numeric', min: 0, step: 1, value: v || '', placeholder: '0', style: 'width:100%;min-width:52px;text-align:center' });
  const rows = [];
  const body = h('tbody');
  const anyNmr = nmr.length > 0, anyOt = ot.length > 0;
  const add = (id, line) => {
    if (!id || rows.some((r) => r.cat === id)) return;
    const c = categories.find((x) => x.id === id) || { name: (line && line.name) || 'Category' };
    const r = { cat: id, full: count(line && line.prw_full), half: count(line && line.prw_half), nfull: nmr.includes(id) ? count(line && line.nmr_full) : null, nhalf: nmr.includes(id) ? count(line && line.nmr_half) : null,
      ot: ot.includes(id) ? h('input', { type: 'number', inputmode: 'decimal', min: 0, step: 'any', value: line && line.nmr_ot_hours ? line.nmr_ot_hours : '', placeholder: '0', style: 'width:100%;min-width:52px;text-align:center' }) : null };
    rows.push(r);
    body.append(h('tr', null, h('td', null, h('strong', null, c.name)), h('td', null, r.full), h('td', null, r.half), anyNmr ? h('td', null, r.nfull || '') : null, anyNmr ? h('td', null, r.nhalf || '') : null, anyOt ? h('td', null, r.ot || '') : null));
  };
  entry.lines.forEach((l) => add(l.labour_category_id, l));
  const more = select([['', 'Add a labour category']].concat(categories.map((c) => [c.id, c.name])), '');
  more.onchange = () => { add(more.value, null); more.value = ''; };
  const note = h('input', { value: entry.activity_note || '', maxlength: 300 });
  const purpose = h('input', { value: entry.nmr_purpose || '', maxlength: 300 });
  const reason = h('textarea', { rows: 2, maxlength: 300, placeholder: 'Why the figures are changed' });
  const none = h('input', { type: 'checkbox', checked: !!entry.no_labour });
  const save = h('button', { class: 'btn primary' }, 'Send for approval');
  const box = modal({ title: 'Revise: ' + title, wide: true,
    body: h('div', null, h('p', { class: 'muted' }, 'The day is approved and locked. The new figures take effect only when the site engineer\'s manager approves this revision. A day can be revised twice.'),
      h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Category'), h('th', null, 'Full day'), h('th', null, 'Half day'),
        anyNmr ? h('th', null, 'Daily wage full') : null, anyNmr ? h('th', null, 'Daily wage half') : null, anyOt ? h('th', null, 'Overtime hours') : null)), body)),
      h('div', { style: 'margin:8px 0 12px' }, more),
      h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, none, 'No labour on this day after all'))),
      h('div', { class: 'form-grid' }, field('Work location / activity', note), anyNmr ? field('What the daily-wage workers were used for', purpose) : null),
      field('Reason for the revision', reason, { required: true })),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    if (!reason.value.trim()) throw new Error('Write the reason for the revision');
    const out = await POST('/labour/revisions', { entry_id: entry.id, reason: reason.value, no_labour: none.checked, activity_note: note.value, nmr_purpose: purpose.value,
      lines: rows.map((r) => ({ labour_category_id: r.cat, prw_full: r.full.value, prw_half: r.half.value, nmr_full: r.nfull ? r.nfull.value : 0, nmr_half: r.nhalf ? r.nhalf.value : 0, nmr_ot_hours: r.ot ? r.ot.value : 0 })) });
    box.close(); toast('Sent to ' + (out.decider_name || 'the manager') + ' for approval'); await done();
  });
}

// ---------------------------------------------------------------- the DLR as a picture, for WhatsApp
function picture(d) {
  const lines = [];
  const put = (text, style) => lines.push({ text, style: style || 'body' });
  put('DAILY LABOUR REPORT', 'title');
  put(d.project.name + ' (' + d.project.code + ')', 'bold');
  put(fdate(d.day) + '  ·  ' + d.status_name + (d.no_work_reason_name && d.shown_status === 'no_work' ? ': ' + d.no_work_reason_name : ''), 'body');
  put('Entered by: ' + (d.entered_by.join(', ') || '-') + '   Confirmed by: ' + (d.confirmed_by.join(', ') || '-'), 'small');
  put('', 'gap');
  const group = (g) => {
    put(g.vendor + '  ·  ' + g.work_head, 'bold');
    put(d.categories.filter((c) => g.cells[c.id]).map((c) => c.name + ' ' + cell(g.cells[c.id])).join(',  ') || 'No labour today', 'body');
    put('Man-days ' + (n(g.man_days) || '0') + (g.expected_strength != null ? '   Expected ' + g.expected_strength + ', on site ' + g.headcount + (g.shortfall ? ', short by ' + g.shortfall : '') : ''), g.shortfall ? 'warn' : 'small');
    g.notes.forEach((x) => put(x, 'small'));
    put('', 'gap');
  };
  d.rows.forEach(group);
  if (d.provisional_rows.length) { put('PROVISIONAL (NO WORK ORDER YET)', 'label'); d.provisional_rows.forEach(group); }
  if (d.rows.length || d.provisional_rows.length) {
    put('PROJECT TOTAL', 'label');
    put(d.categories.map((c) => c.name + ' ' + cell(d.totals.cells[c.id])).join(',  '), 'body');
    put('Man-days ' + (n(d.totals.man_days) || '0') + '   People on site ' + d.totals.headcount, 'bold');
  } else put(d.shown_status === 'no_work' ? (d.no_work_note || 'No work on this date') : 'Nothing entered for this date', 'body');
  const F = { title: ['700 30px sans-serif', 44, '#111'], bold: ['700 24px sans-serif', 34, '#111'], body: ['400 22px sans-serif', 32, '#222'], small: ['400 19px sans-serif', 28, '#555'],
    warn: ['700 19px sans-serif', 28, '#b42318'], label: ['700 17px sans-serif', 30, '#777'], gap: ['400 10px sans-serif', 14, '#000'] };
  const width = 900, pad = 36;
  const probe = document.createElement('canvas').getContext('2d');
  const wrapped = [];
  lines.forEach((l) => {                                    // wrap long lines to the picture's width
    probe.font = F[l.style][0];
    let cur = '';
    l.text.split(' ').forEach((w) => { const t = cur ? cur + ' ' + w : w; if (probe.measureText(t).width > width - 2 * pad && cur) { wrapped.push({ text: cur, style: l.style }); cur = w; } else cur = t; });
    wrapped.push({ text: cur, style: l.style });
  });
  const height = wrapped.reduce((s, l) => s + F[l.style][1], 0) + 2 * pad;
  const cv = document.createElement('canvas'); cv.width = width; cv.height = height;
  const g = cv.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, width, height); g.textBaseline = 'top';
  let y = pad;
  wrapped.forEach((l) => { g.font = F[l.style][0]; g.fillStyle = F[l.style][2]; g.fillText(l.text, pad, y); y += F[l.style][1]; });
  return cv;
}
async function shareImage(d) {
  const blob = await new Promise((ok) => picture(d).toBlob(ok, 'image/png'));
  const name = 'DLR-' + d.project.code + '-' + d.day + '.png';
  const file = new File([blob], name, { type: 'image/png' });
  if (navigator.canShare && navigator.canShare({ files: [file] })) {
    try { await navigator.share({ files: [file], title: 'DLR ' + d.project.code + ' ' + fdate(d.day) }); return; } catch (e) { if (e && e.name === 'AbortError') return; }
  }
  const url = URL.createObjectURL(blob);
  const a = h('a', { href: url, download: name }); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  toast('Picture saved. Attach it in WhatsApp.');
}
