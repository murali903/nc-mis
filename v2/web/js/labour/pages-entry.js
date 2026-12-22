// Daily labour entry (made for a phone) and the status board the PM and QS track it on.
import { h, mount, GET, POST, PUT, DEL, run, toast, icon, fdate, fdatetime, modal, field, select, section, pageHead, empty, listTable, confirmBox } from '../lib.js';
import { L } from './state.js';
import { revisionDialog } from './pages-dlr.js';

export const entryRoutes = [['/labour/entry', entryHome], ['/labour/entry/:site/:day', entry], ['/labour/board', boardHome], ['/labour/board/:site/:day', board]];

const TONE = { not_entered: 'neutral', awaiting: 'warn', approved: 'success', revision_pending: 'warn', no_work: 'info' };
const dayBadge = (d) => h('span', { class: 'badge ' + (TONE[d.shown_status] || 'neutral') }, d.status_name + (d.shown_status === 'no_work' && d.no_work_reason_name ? ': ' + d.no_work_reason_name : ''));
const today = () => new Date(Date.now() + 19800000).toISOString().slice(0, 10);      // the date in India, from the clock: what was loaded at sign-in goes stale at midnight
const count = (v) => h('input', { type: 'number', inputmode: 'numeric', min: 0, step: 1, value: v || '', placeholder: '0', style: 'width:100%;min-width:0;text-align:center' });
const group = (label, kids, hint) => h('div', { class: 'field' }, h('span', null, label), kids, hint ? h('small', null, hint) : null);

// Sends someone with one project straight to it; others pick the project first.
function pickProject(hrefFor, title, sub, rolesOk) {
  const mine = (L.status.projects || []).filter((p) => rolesOk(p.role));
  return async () => {
    let projects = mine.map((p) => ({ id: p.site_id, code: p.code, name: p.name }));
    if (!projects.length && L.status.can && L.status.can.see_projects) projects = (await GET('/labour/projects')).filter((p) => p.status !== 'closed');
    if (projects.length === 1) { location.replace(hrefFor(projects[0].id)); return h('div'); }
    return h('div', null, pageHead(title, sub), projects.length
      ? section('Choose a project', listTable({ columns: [{ key: 'code', label: 'Code', render: (p) => h('strong', null, p.code) }, { key: 'name', label: 'Project' }], rows: projects, searchKeys: ['code', 'name'],
        onRow: (p) => { location.hash = hrefFor(p.id); } }))
      : empty('No project to show', 'You are not on the labour team of any project. The administrator assigns the team.'));
  };
}
function entryHome() {
  if (!(L.status.can && L.status.can.enter)) return h('div', null, pageHead('Daily labour entry', 'The headcount of each vendor, each day.'), empty('Not for your role', 'Daily labour is entered by site engineers, and by the project manager or QS on their behalf. The DLR register shows what was entered.'));
  return pickProject((id) => '#/labour/entry/' + id + '/' + today(), 'Daily labour entry', 'The headcount of each vendor, each day.', (r) => true)(); }
function boardHome() { return pickProject((id) => '#/labour/board/' + id + '/' + today(), 'DLR status board', 'Who has filled the daily labour count, and what is pending.', (r) => r !== 'site_engineer')(); }

// ---------------------------------------------------------------- entry screen
async function entry({ site, day, query }) {
  const engineer = query.get('engineer') || '';
  const view = h('div');
  const path = '/labour/projects/' + site + '/days/' + day + '/my' + (engineer ? '?engineer_id=' + encodeURIComponent(engineer) : '');
  const go = (d) => { location.hash = '#/labour/entry/' + site + '/' + d + (engineer ? '?engineer=' + encodeURIComponent(engineer) : ''); };
  const draw = (m) => {
    const locked = m.status === 'approved' || m.status === 'no_work';
    const date = h('input', { type: 'date', value: m.day, max: m.today, onchange: (e) => { if (e.target.value) go(e.target.value); } });
    const filled = m.work_orders.filter((w) => w.entry).length;
    const head = h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:14px' },
      h('div', { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap' }, h('strong', null, m.project.code + ' · ' + m.project.name), dayBadge(m)),
      h('div', { style: 'display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:10px' }, date,
        h('span', { class: 'muted' }, m.work_orders.length ? filled + ' of ' + m.work_orders.length + ' vendors filled' : ''),
        m.day === m.today ? h('span', { class: 'muted small' }, 'Morning count due by ' + m.entry_due) : null),
      m.on_behalf ? h('div', { class: 'callout info', style: 'margin:12px 0 0' }, icon('info'), h('div', null, h('b', null, 'Filling on behalf of ' + m.engineer.name + '. '), 'Both names are kept on each entry.')) : null);
    const notes = [
      m.status === 'no_work' ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'No-work day: ' + (m.no_work_reason_name || '') + '. '), m.no_work_note || '', ' Nothing is entered for this date.')) : null,
      m.status === 'approved' ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'This day is approved and locked. '), m.locked_by_payment ? 'It is inside an approved weekly payment list, so it can no longer be revised. A correction is made as an adjustment in next week\'s list.' : m.shown_status === 'revision_pending' ? 'A revision is waiting for approval.' : (m.revision_no >= 2 ? 'It has been revised twice and is closed for good.' : 'A change now needs a revision: use Revise on the vendor.'))) : null];
    const ownScreenOfManager = m.can_fill_on_behalf && !m.on_behalf;      // a PM or QS enters only on behalf of an engineer
    const canRevise = m.status === 'approved' && m.shown_status !== 'revision_pending' && m.revision_no < 2 && !m.locked_by_payment;
    m.can_revise = canRevise;
    const cards = m.work_orders.map((w) => orderCard(m, w, locked, () => refresh()));
    const prov = m.provisional.map((p) => h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:12px' },
      h('div', { style: 'display:flex;justify-content:space-between;gap:10px;align-items:flex-start' },
        h('div', null, h('strong', null, p.vendor), h('div', { class: 'muted small' }, 'Provisional (no work order) · ' + p.work_head)),
        !locked && !p.confirmed ? h('button', { class: 'icon-btn', title: 'Remove', onclick: async () => {
          if (await confirmBox({ title: 'Remove this provisional entry?', text: p.vendor + ', ' + p.man_days + ' man-days.', confirm: 'Remove', danger: true })) run(null, async () => { await DEL('/labour/entries/' + p.id); await refresh(); }, 'Removed');
        } }, icon('trash', 16)) : null),
      h('div', { class: 'chips', style: 'margin-top:8px' }, p.lines.map((l) => h('span', { class: 'chip' }, l.name + ' ' + (l.prw_full + (l.prw_half ? ' + ' + l.prw_half + ' half' : '')))))));
    mount(view, pageHead('Daily labour entry', m.on_behalf ? 'On behalf of ' + m.engineer.name : 'Your vendors for the day'), head, notes,
      cards.length ? cards : (locked ? null : (m.can_fill_on_behalf && !m.on_behalf ? empty('No vendors assigned to you', 'To enter for a site engineer, open the DLR status board and use Fill on behalf.') : empty('No vendors assigned to you', 'The project manager assigns site engineers to each work order. Until then there is nothing to fill here.'))),
      prov.length ? h('h3', { style: 'margin:18px 0 10px' }, 'Provisional (no work order)') : null, prov,
      (m.revisions || []).length ? section('Revisions of your entries', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, m.revisions.map((r) => h('tr', null,
        h('td', null, h('strong', null, 'R' + r.revision_no), h('div', { class: 'muted small' }, r.vendor)), h('td', null, r.reason, h('div', { class: 'muted small' }, 'Entered by ' + (r.entered_by_name || '') + ', ' + fdatetime(r.entered_at))),
        h('td', null, r.status === 'pending' ? h('span', { class: 'badge warn' }, 'Waiting for ' + (r.decider_name || 'approval'))
          : [h('span', { class: 'badge ' + (r.status === 'approved' ? 'success' : 'danger') }, r.status === 'approved' ? 'Approved' : 'Returned'),
            h('div', { class: 'muted small' }, (r.decided_by_name || '') + ', ' + fdatetime(r.decided_at)), r.decision_remarks ? h('div', { class: 'small' }, r.decision_remarks) : null]))))))) : null,
      locked || ownScreenOfManager ? null : h('button', { class: 'btn', style: 'margin-top:6px', onclick: () => provisionalDialog(m, () => refresh()) }, icon('plus', 15), 'Add provisional vendor'),
      locked || ownScreenOfManager ? null : h('p', { class: 'muted small', style: 'margin-top:8px' }, 'For a vendor working on site whose work order is not approved yet. The vendor must already be in the list.'));
  };
  const refresh = async () => draw(await GET(path));
  await refresh();
  return view;

  function orderCard(m, w, locked, done) {
    const e = w.entry;
    const frozen = locked || !!(e && e.confirmed);
    const rows = [];                                // one per labour category on the card
    const body = h('tbody');
    const nmrOk = (id) => w.nmr_categories.includes(id), otOk = (id) => w.ot_categories.includes(id);
    const anyNmr = w.nmr_categories.length > 0;
    const addRow = (catId, line) => {
      if (rows.some((r) => r.cat === catId)) return;
      const c = m.categories.find((x) => x.id === catId) || { id: catId, name: (line && line.name) || 'Category' };
      const r = { cat: catId, full: count(line && line.prw_full), half: count(line && line.prw_half),
        nfull: nmrOk(catId) ? count(line && line.nmr_full) : null, nhalf: nmrOk(catId) ? count(line && line.nmr_half) : null,
        ot: otOk(catId) ? h('input', { type: 'number', inputmode: 'decimal', min: 0, step: 'any', value: line && line.nmr_ot_hours ? line.nmr_ot_hours : '', placeholder: '0', style: 'width:100%;min-width:0;text-align:center' }) : null };
      [r.full, r.half, r.nfull, r.nhalf, r.ot].forEach((i) => { if (i) i.disabled = frozen; });
      const shift = (w.nmr_hours || {})[catId];
      r.tr = h('tr', null, h('td', null, h('strong', null, c.name), shift ? h('div', { class: 'muted small' }, 'Daily wage: ' + shift + ' h day') : null), h('td', null, r.full), h('td', null, r.half),
        anyNmr ? h('td', null, r.nfull || '') : null, anyNmr ? h('td', null, r.nhalf || '') : null, w.ot_categories.length ? h('td', null, r.ot || '') : null);
      rows.push(r); body.append(r.tr);
    };
    const fill = (lines) => { rows.length = 0; mount(body); lines.forEach((l) => addRow(l.labour_category_id, l)); w.nmr_categories.forEach((id) => addRow(id, null)); };
    fill(e ? e.lines : []);
    const more = select([['', 'Add a labour category']].concat(m.categories.map((c) => [c.id, c.name])), '', { disabled: frozen });
    more.onchange = () => { if (more.value) addRow(more.value, null); more.value = ''; };
    const note = h('input', { value: e ? e.activity_note || '' : '', maxlength: 300, placeholder: 'For example: Tower A, 3rd floor slab', disabled: frozen });
    const purpose = h('input', { value: e ? e.nmr_purpose || '' : '', maxlength: 300, placeholder: 'For example: shifting material, housekeeping', disabled: frozen });
    const save = h('button', { class: 'btn primary' }, e ? 'Save changes' : 'Save');
    const send = (bodyOut, msg) => run(save, async () => {
      await PUT('/labour/entries', Object.assign({ site_id: m.project.id, day: m.day, wo_id: w.wo_id || w.id, engineer_id: m.on_behalf ? m.engineer.id : undefined }, bodyOut)); await done();
    }, msg);
    save.onclick = () => send({ activity_note: note.value, nmr_purpose: purpose.value,
      lines: rows.map((r) => ({ labour_category_id: r.cat, prw_full: r.full.value, prw_half: r.half.value, nmr_full: r.nfull ? r.nfull.value : 0, nmr_half: r.nhalf ? r.nhalf.value : 0, nmr_ot_hours: r.ot ? r.ot.value : 0 })) }, 'Saved');
    const state = !e ? h('span', { class: 'badge neutral' }, 'Not filled')
      : e.confirmed ? h('span', { class: 'badge success' }, 'Confirmed by ' + (e.confirmed_by_name || e.confirmer_name))
        : h('span', { class: 'badge info' }, e.no_labour ? 'No labour today' : e.man_days + ' man-days saved');
    return h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:12px' },
      h('div', { style: 'display:flex;justify-content:space-between;gap:10px;align-items:flex-start;flex-wrap:wrap' },
        h('div', null, h('strong', { style: 'font-size:16px' }, w.vendor), h('div', { class: 'muted small' }, w.number + ' · ' + w.work_head + (w.expected_strength != null ? ' · expected ' + w.expected_strength : ''))), state),
      e && e.on_behalf_of_name ? h('div', { class: 'muted small', style: 'margin-top:4px' }, 'Entered by ' + e.entered_by_name + ' on behalf of ' + e.on_behalf_of_name) : null,
      h('div', { class: 'table-wrap', style: 'margin-top:10px' }, h('table', { class: 'table entry-grid' }, h('thead', null, h('tr', null, h('th', null, 'Category'), h('th', null, 'Full day'), h('th', null, 'Half day'),
        anyNmr ? h('th', null, 'Daily wage full') : null, anyNmr ? h('th', null, 'Daily wage half') : null, w.ot_categories.length ? h('th', null, 'Overtime hours') : null)), body)),
      frozen ? null : h('div', { style: 'margin-top:8px' }, more),
      h('div', { class: 'form-grid', style: 'margin-top:10px' },
        field('Work location / activity', note, { required: w.needs_activity_note, hint: w.needs_activity_note ? 'Needed: more than one engineer enters for this vendor.' : null }),
        anyNmr ? field('What the daily-wage workers were used for', purpose, { hint: 'Needed when any daily-wage worker or overtime is entered.' }) : null),
      e && m.can_revise ? h('button', { class: 'btn', style: 'margin-top:4px', onclick: () => revisionDialog({ entry: e, title: w.vendor, categories: m.categories, nmr: w.nmr_categories, ot: w.ot_categories, done }) }, 'Revise') : null,
      frozen ? null : h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap;margin-top:4px' }, save,
        w.previous ? h('button', { class: 'btn', type: 'button', onclick: () => { fill(w.previous.lines); toast('Filled from ' + fdate(w.previous.day) + '. Check and save.'); } }, 'Copy ' + fdate(w.previous.day)) : null,
        h('button', { class: 'btn', type: 'button', onclick: () => send({ no_labour: true }, 'Marked: no labour today') }, 'No labour today')));
  }
}

async function provisionalDialog(m, done) {
  const vendors = await GET('/labour/vendors/pick');
  if (!vendors.length || !m.work_heads.length) { toast(!vendors.length ? 'There are no labour vendors in the list yet. The project manager or QS adds them.' : 'This project has no active work head yet.', 'err'); return; }
  const vendor = select(vendors.map((v) => [v.id, v.name + ' (' + v.code + ')']), vendors[0].id);
  const head = select(m.work_heads.map((x) => [x.id, x.name]), m.work_heads[0].id);
  const note = h('input', { maxlength: 300, placeholder: 'Where they are working' });
  const rows = [];
  const body = h('tbody');
  const add = (id) => { if (!id || rows.some((r) => r.cat === id)) return; const c = m.categories.find((x) => x.id === id); const r = { cat: id, full: count(), half: count() }; rows.push(r);
    body.append(h('tr', null, h('td', null, h('strong', null, c.name)), h('td', null, r.full), h('td', null, r.half))); };
  const more = select([['', 'Add a labour category']].concat(m.categories.map((c) => [c.id, c.name])), '');
  more.onchange = () => { add(more.value); more.value = ''; };
  const save = h('button', { class: 'btn primary' }, 'Save');
  const box = modal({ title: 'Provisional vendor: no work order yet', wide: true,
    body: h('div', null, h('p', { class: 'muted' }, 'The headcount is kept and attached to the work order when it is approved. Nothing can be paid or billed against it until then. If the vendor is not in the list, ask the project manager or QS to add it.'),
      h('div', { class: 'form-grid' }, field('Vendor', vendor, { required: true }), field('Work head', head, { required: true })),
      h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Category'), h('th', null, 'Full day'), h('th', null, 'Half day'))), body), h('div', { style: 'margin:8px 0 12px' }, more),
      field('Work location / activity', note)),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    await POST('/labour/entries/provisional', { site_id: m.project.id, day: m.day, vendor_id: vendor.value, work_head_id: head.value, engineer_id: m.on_behalf ? m.engineer.id : undefined,
      activity_note: note.value, lines: rows.map((r) => ({ labour_category_id: r.cat, prw_full: r.full.value, prw_half: r.half.value })) });
    box.close(); await done();
  }, 'Saved');
}

// ---------------------------------------------------------------- status board
async function board({ site, day }) {
  const view = h('div');
  const base = '/labour/projects/' + site + '/days/' + day;
  const draw = (b) => {
    const date = h('input', { type: 'date', value: b.day, max: b.today, onchange: (e) => { if (e.target.value) location.hash = '#/labour/board/' + site + '/' + e.target.value; } });
    const act = (path, body, msg) => run(null, async () => { const out = await POST(base + path, body); if (out && out.engineers) draw(out); else draw(await GET(base + '/board')); }, msg);
    const noWork = b.can_act && b.status !== 'approved' ? (b.status === 'no_work'
      ? h('button', { class: 'btn', onclick: () => act('/no-work', { reason: '' }, 'No-work mark removed') }, 'Remove the no-work mark')
      : h('button', { class: 'btn', onclick: () => noWorkDialog(b, (body) => act('/no-work', body, 'Marked as a no-work day')) }, 'No work day')) : null;
    const columns = [
      { key: 'name', label: 'Site engineer', render: (r) => [h('strong', null, r.name), r.absent ? h('span', { class: 'badge warn', style: 'margin-left:8px' }, 'Absent') : null] },
      { key: 'filled', label: 'Done', render: (r) => !r.assigned ? h('span', { class: 'muted' }, 'No vendors') : (r.done ? h('span', { class: 'badge success' }, 'All ' + r.assigned) : h('span', { class: 'badge warn' }, r.filled + ' / ' + r.assigned)) },
      { key: 'pending', label: 'Pending vendors', sortable: false, render: (r) => r.pending.length ? r.pending.map((p) => p.vendor).join(', ') : '' },
      { key: 'last_saved', label: 'Last saved', render: (r) => r.last_saved ? fdatetime(r.last_saved) : '' },
      { key: 'confirmer_name', label: 'Confirms the day', render: (r) => r.confirmer_name || h('span', { class: 'badge danger' }, 'Nobody above') },
      b.can_act ? { key: 'actions', label: '', sortable: false, render: (r) => r.pending.length ? h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
        h('button', { class: 'btn sm', onclick: (e) => { e.stopPropagation(); act('/remind', { member_id: r.member_id }, 'Reminder sent to ' + r.name); } }, 'Remind'),
        h('button', { class: 'btn sm', onclick: (e) => { e.stopPropagation(); act('/mark-absent', { member_id: r.member_id, absent: !r.absent }, r.absent ? 'Marked present' : 'Marked absent'); } }, r.absent ? 'Mark present' : 'Mark absent'),
        h('a', { class: 'btn sm', href: '#/labour/entry/' + site + '/' + b.day + '?engineer=' + encodeURIComponent(r.member_id), onclick: (e) => e.stopPropagation() }, 'Fill on behalf')) : '' } : null,
    ].filter(Boolean);
    mount(view, pageHead('DLR status board', b.project.code + ' · ' + b.project.name, noWork, h('a', { class: 'btn primary', href: '#/labour/dlr/' + site + '/' + b.day }, 'Open the DLR')),
      h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:14px;display:flex;gap:12px;align-items:center;flex-wrap:wrap' }, date, dayBadge(b),
        b.status === 'no_work' && b.no_work_note ? h('span', { class: 'muted' }, b.no_work_note) : null),
      b.unassigned.length ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'Unassigned: '), b.unassigned.map((u) => u.vendor + ' (' + u.number + ')').join(', '),
        '. Nobody enters labour for these until the project manager assigns a site engineer on the work order.')) : null,
      b.provisional ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, b.provisional + ' provisional entr' + (b.provisional === 1 ? 'y' : 'ies') + ' '), 'for vendors with no approved work order yet.')) : null,
      section('Site engineers', b.engineers.length ? listTable({ columns, rows: b.engineers, searchKeys: ['name'] }) : empty('No site engineers on this project', 'The administrator adds them to the labour team.')));
  };
  draw(await GET(base + '/board'));
  return view;
}

function noWorkDialog(b, done) {
  const reason = select([['rain', 'Rain'], ['holiday', 'Holiday'], ['client_hold', 'Client hold'], ['other', 'Other']], 'rain');
  const note = h('input', { maxlength: 300, placeholder: 'Needed when the reason is Other' });
  const save = h('button', { class: 'btn primary' }, 'Mark as no work');
  const m = modal({ title: 'No work on ' + fdate(b.day) + '?', body: group('', [h('p', { class: 'muted' }, 'The whole project is marked as not working on this date, so a missing count is not taken for absence. It can be removed if work starts after all.'),
    h('div', { class: 'form-grid' }, field('Reason', reason, { required: true }), field('Note', note))]),
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
  save.onclick = () => { m.close(); done({ reason: reason.value, note: note.value }); };
}
