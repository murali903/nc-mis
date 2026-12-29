// Work orders: the list, the form (new and edit a draft) and one work order with its actions.
import { h, mount, GET, POST, PUT, DEL, run, toast, icon, inr, num, fdate, session, modal, field, select, section, pageHead, kv, empty, listTable,
  askRemarks, confirmBox, timelineView } from '../lib.js';
import { ledgerCard } from './pages-pay.js';
import { billsCard } from './pages-bills.js';
import { L } from './state.js';

// the values of one column, for a filter's choices
const uniq = (rows, key) => [...new Set(rows.map((r) => r[key]).filter((v) => v != null && v !== ''))].sort().map((c) => [c, c]);

// 'new' is listed before ':id' so it is not taken for an id
export const woRoutes = [['/labour/work-orders', list], ['/labour/work-orders/new', form], ['/labour/work-orders/:id', one], ['/labour/work-orders/:id/edit', form],
  ['/labour/work-orders/:id/revise', form]];

const TONE = { draft: 'neutral', pending_approval: 'warn', active: 'success', expired: 'danger', closed: 'neutral', cancelled: 'neutral' };
const statusBadge = (w) => h('span', { class: 'badge ' + (TONE[w.shown_status] || 'neutral') }, w.status_name);
const money = (w) => 'value' in w;                    // money fields are simply absent for a Site Engineer
const group = (label, kids, hint) => h('div', { class: 'field' }, h('span', null, label), kids, hint ? h('small', null, hint) : null);
const href = (w) => '#/labour/work-orders/' + w.id;

// ---------------------------------------------------------------- list
async function list() {
  const data = await GET('/labour/work-orders');
  const rows = data.work_orders;
  rows.forEach((w) => {                                 // two made-up columns, only to filter on
    w._billing = w.weekly_billing ? 'Billed weekly' : 'Advance and RA bill';
    w._expiry = w.shown_status === 'expired' ? 'Expired' : (w.status === 'active' && w.days_to_expiry != null && w.days_to_expiry <= 30 ? 'Expiring within 30 days' : '');
  });
  const showMoney = rows.some(money);
  const columns = [
    { key: 'number', label: 'Work order', render: (w) => h('strong', null, w.number || 'Draft, no number yet') },
    { key: 'vendor', label: 'Vendor' }, { key: 'work_head', label: 'Work head' }, { key: 'project_code', label: 'Project' },
    showMoney ? { key: 'value', label: 'Value', cls: 'num', render: (w) => money(w) ? inr(w.value) : '' } : null,
    { key: 'shown_status', label: 'Status', render: statusBadge, csv: (w) => w.status_name },
    { key: 'waiting_on_name', label: 'Waiting on', render: (w) => w.waiting_on_name || '' },
    { key: 'expiry_date', label: 'Valid until', render: (w) => w.expiry_date ? fdate(w.expiry_date) : '' },
  ].filter(Boolean);
  return h('div', null,
    pageHead('Work orders', 'Labour orders to vendors: one vendor, one work head, with the rates and terms agreed.',
      data.draft_projects.length ? h('a', { class: 'btn primary', href: '#/labour/work-orders/new' }, icon('plus', 16), 'New work order') : null),
    listTable({ columns, rows, searchKeys: ['number', 'vendor', 'work_head', 'project_code', 'project_name'], csvName: 'work-orders', filterKey: 'labour-wo',
      filters: [{ key: 'shown_status', label: 'All statuses', options: data.statuses }, { key: 'project_code', label: 'All projects', options: uniq(rows, 'project_code') },
        { key: 'vendor', label: 'All vendors', options: uniq(rows, 'vendor') }, { key: 'work_head', label: 'All work heads', options: uniq(rows, 'work_head') },
        { key: '_billing', label: 'Any billing', options: [['Billed weekly', 'Billed weekly from DLR'], ['Advance and RA bill', 'Weekly advance and RA bill']] },
        { key: '_expiry', label: 'Any validity', options: [['Expiring within 30 days', 'Expiring within 30 days'], ['Expired', 'Expired']] }], onRow: (w) => { location.hash = href(w); },
      empty: 'No work orders yet.' }));
}

// ---------------------------------------------------------------- one work order
async function one({ id }) {
  const view = h('div');
  const draw = (w) => {
    const act = (name) => w.actions.includes(name);
    const post = (action, body, msg) => run(null, async () => draw(await POST('/labour/work-orders/' + w.id + '/' + action, body || {})), msg);
    const buttons = [
      act('edit') ? h('a', { class: 'btn', href: href(w) + '/edit' }, icon('edit', 15), 'Edit') : null,
      act('submit') ? h('button', { class: 'btn primary', onclick: async () => {
        const ok = w.submit_is_approval;
        if (await confirmBox({ title: ok ? 'Approve this work order?' : 'Submit this work order?', text: 'If its value is within your own limit it becomes active at once. Otherwise it goes to the nearest person above you whose limit covers it.', confirm: ok ? 'Approve' : 'Submit' })) post('submit', {}, ok ? 'Approved' : 'Submitted');
      } }, w.submit_is_approval ? 'Approve' : 'Submit') : null,
      act('approve') ? h('button', { class: 'btn primary', onclick: async () => {
        const r = await askRemarks({ title: 'Approve ' + w.number, label: 'Remarks', required: false, confirm: 'Approve', hint: 'The work order becomes active and the vendor can start.' });
        if (r !== null) post('approve', { remarks: r }, 'Approved');
      } }, 'Approve') : null,
      act('return') ? h('button', { class: 'btn', onclick: async () => {
        const r = await askRemarks({ title: 'Return ' + w.number, label: 'What should be changed', confirm: 'Return', hint: 'It goes back to draft with your comment.' });
        if (r) post('return', { remarks: r }, 'Returned');
      } }, 'Return') : null,
      act('take_over') ? h('button', { class: 'btn', onclick: async () => {
        const r = await askRemarks({ title: 'Take over ' + w.number, label: 'Why are you taking this over', confirm: 'Take over', hint: 'It will wait on you instead of ' + w.waiting_on_name + '.' });
        if (r) post('take-over', { remarks: r }, 'It is now waiting on you');
      } }, 'Take over') : null,
      act('revise') ? h('a', { class: 'btn', href: reviseHref(w) }, icon('edit', 15), 'Revise') : null,
      act('assign_engineers') ? h('button', { class: 'btn', onclick: () => engineersDialog(w, draw) }, icon('users', 15), 'Site engineers') : null,
      act('weekly_billing') ? h('button', { class: 'btn', onclick: async () => {
        const on = !w.weekly_billing;
        if (await confirmBox({ title: on ? 'Bill ' + w.vendor + ' every week?' : 'Stop weekly billing?', confirm: on ? 'Switch on' : 'Switch off',
          text: on ? 'From the next weekly payment list, this work order gets a bill for the daily-wage man-days and overtime in the approved daily labour reports, in place of a weekly advance.'
            : 'From the next weekly payment list, this work order gets a weekly advance again. Bills are then raised by hand.' })) post('weekly-billing', { on }, on ? 'Weekly billing is on' : 'Weekly billing is off');
      } }, w.weekly_billing ? 'Stop weekly billing' : 'Bill weekly from DLR') : null,
      act('attach_provisional') ? h('button', { class: 'btn', onclick: async () => {
        if (await confirmBox({ title: 'Attach provisional entries?', text: w.provisional_entries + ' labour entr' + (w.provisional_entries === 1 ? 'y was' : 'ies were') + ' recorded for this vendor before the work order was approved. Attaching makes them count like any other attendance.', confirm: 'Attach' })) {
          run(null, async () => { await POST('/labour/work-orders/' + w.id + '/attach-provisional', {}); draw(await GET('/labour/work-orders/' + w.id)); }, 'Attached');
        }
      } }, 'Attach ' + w.provisional_entries + ' provisional') : null,
      money(w) ? h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => openPdf(w)) }, icon('file', 15), 'View PDF') : null,
      act('cancel') ? h('button', { class: 'btn danger', onclick: async () => {
        const r = await askRemarks({ title: 'Cancel ' + w.number, label: 'Reason for cancelling', confirm: 'Cancel the work order', danger: true, hint: 'A cancelled work order keeps its number and cannot be brought back.' });
        if (r) post('cancel', { remarks: r }, 'Cancelled');
      } }, 'Cancel work order') : null,
      act('delete') ? h('button', { class: 'btn danger', onclick: async () => {
        if (await confirmBox({ title: 'Delete this draft?', text: 'It was never submitted, so it is removed completely.', confirm: 'Delete', danger: true })) {
          await run(null, async () => { await DEL('/labour/work-orders/' + w.id); location.hash = '#/labour/work-orders'; }, 'Draft deleted');
        }
      } }, 'Delete draft') : null,
    ];
    const notes = [
      w.status === 'pending_approval' ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'Waiting for ' + w.waiting_on_name + '. '), 'Nothing can be changed until it is approved or returned.')) : null,
      w.status === 'draft' && w.last_remarks ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Returned by ' + (w.decided_by_name || 'the approver') + ': '), w.last_remarks)) : null,
      w.shown_status === 'expired' ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Validity ended on ' + fdate(w.expiry_date) + '. '), 'Daily labour entry continues; payments and bills need the validity extended.')) : null,
      w.status === 'active' && w.days_to_expiry != null && w.days_to_expiry >= 0 && w.days_to_expiry <= 30 ? h('div', { class: 'callout info' }, icon('info'), h('div', null, 'Valid for ' + w.days_to_expiry + ' more days.')) : null,
      (w.warnings || []).map((t) => h('div', { class: 'callout warn' }, icon('alert'), h('div', null, t))),
      w.status === 'active' && !w.engineers.length && act('assign_engineers') ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'No site engineer is assigned. '), 'Nobody can enter daily labour for this work order until one is.')) : null,
    ];
    const itemCols = [{ key: 'line_no', label: '#' }, { key: 'name', label: 'Item', render: (i) => [h('strong', null, i.name), h('div', { class: 'muted small' }, i.basis_name + (i.hours_per_day ? ' · one man-day is ' + i.hours_per_day + ' hours' : ''))] },
      { key: 'unit', label: 'Unit' }, { key: 'quantity', label: 'Quantity', cls: 'num', render: (i) => num(i.quantity) }]
      .concat(money(w) ? [{ key: 'rate', label: 'Rate (Rs.)', cls: 'num', render: (i) => inr(i.rate) }, { key: 'amount', label: 'Amount (Rs.)', cls: 'num', render: (i) => inr(i.amount) }] : []);
    mount(view, h('a', { class: 'back', href: '#/labour/work-orders' }, 'All work orders'),
      pageHead(w.number || 'Draft work order', w.vendor + ' · ' + w.work_head + ' · ' + w.project_code + (w.revision_no ? ' · R' + w.revision_no : ''), ...buttons), notes, moneyTop,
      pendingRevision(w, post),
      section('Details', kv([['Status', statusBadge(w)], ['Project', w.project_code + ' · ' + w.project_name], ['Work head', w.work_head], ['Vendor', w.vendor + ' (' + w.vendor_code + ')'],
        ['Work order date', w.wo_date ? fdate(w.wo_date) : null], ['Start date', w.start_date ? fdate(w.start_date) : null],
        ['Valid until', w.expiry_date ? fdate(w.expiry_date) + (w.validity_months ? ' (' + w.validity_months + ' months)' : '') : null],
        ['Project manager in charge', w.in_charge_name], ['Expected deployment strength', w.expected_strength != null ? w.expected_strength + ' workers' : null],
        money(w) && w.weekly_advance_per_person != null ? ['Weekly advance per person', inr(w.weekly_advance_per_person)] : null,
        money(w) && w.sd_pct != null ? ['Security deposit', num(w.sd_pct) + '%'] : null,
        w.weekly_billing ? ['Billing', 'Every week, from the daily labour reports'] : null,
        money(w) ? ['Work order value', h('strong', null, inr(w.value))] : null, ['Notes', w.terms],
        w.gst ? ['Company GSTIN', w.gst.company_gstin || 'Not set'] : null, w.gst ? ['Vendor GSTIN', w.gst.vendor_gstin || 'Not set'] : null,
        ['Raised by', w.created_by_name], ['Submitted by', w.submitted_by_name], [w.approver && w.approver.pending ? 'To be approved by' : 'Approved by', w.approver ? w.approver.name + ', ' + w.approver.designation : null]])),
      section('Items', w.items.length ? listTable({ columns: itemCols, rows: w.items, searchKeys: [] }) : empty('No items yet', 'Add piece rate or manpower items before submitting.')),
      section('Site engineers', h('p', { class: 'muted' }, 'They enter the daily labour count for this work order, each for their own area.'),
        w.engineers.length ? h('div', { class: 'chips' }, w.engineers.map((e) => h('span', { class: 'chip' }, e.name))) : h('p', { class: 'muted' }, 'Nobody assigned yet.')),
      revisionHistory(w), weekBox, billsBox, payBox, ledgerBox, section('History', timelineView(w.history)));
    const fillLedger = () => ledgerCard(w, fillLedger).then((c) => mount(ledgerBox, c)).catch(() => {});
    const fillWeeks = () => weekCard(w).then((c) => mount(weekBox, c)).catch(() => {});
    const fillMoney = () => moneyCards(w).then((c) => { mount(moneyTop, c ? c.top : null); mount(payBox, c ? c.payments : null); }).catch(() => {});
    const fillBills = () => billsCard(w, () => { fillBills(); fillLedger(); fillWeeks(); fillMoney(); }).then((c) => mount(billsBox, c)).catch(() => {});
    mount(moneyTop); mount(payBox); mount(weekBox); mount(billsBox); mount(ledgerBox);
    if (w.number && (w.status === 'active' || w.status === 'closed')) { fillLedger(); fillBills(); fillWeeks(); fillMoney(); }
  };
  const ledgerBox = h('div', { id: 'wo-ledger' }), billsBox = h('div', { id: 'wo-bills' }), weekBox = h('div', { id: 'wo-weeks' }), payBox = h('div', { id: 'wo-payments' }), moneyTop = h('div');
  draw(await GET('/labour/work-orders/' + id));
  return view;
}

// The money of a work order at a glance (shown at the top of the page) and every payment made on it, oldest first.
async function moneyCards(w) {
  if (!(L.status.can && L.status.can.pay)) return null;
  let d;
  try { d = await GET('/labour/work-orders/' + w.id + '/money'); } catch (e) { return null; }
  const m = d.summary;
  const jump = (id) => () => { const t = document.getElementById(id); if (t) t.scrollIntoView({ behavior: 'smooth' }); };
  const stat = (label, value, sub, to, alert) => h('div', { class: 'stat' + (alert ? ' alert' : ''), style: 'cursor:pointer', onclick: jump(to) },
    h('div', { class: 'label' }, label), h('div', { class: 'value', style: 'font-size:20px' }, value), sub ? h('div', { class: 'sub' }, sub) : null);
  const pct = (x) => (m.wo_value ? Math.round(x * 1000 / m.wo_value) / 10 + '% of the value' : null);
  const top = h('div', { class: 'stats' },
    stat('Work order value', inr(m.wo_value), null, 'wo-bills'), stat('Billed', inr(m.billed_total), pct(m.billed_total), 'wo-bills'),
    stat('Paid', inr(m.paid_total), d.payments.length + (d.payments.length === 1 ? ' payment' : ' payments') + (m.wo_value ? ' · ' + pct(m.paid_total) : ''), 'wo-payments'),
    stat('Advance outstanding', inr(m.advance_outstanding), 'Paid, not yet recovered in bills', 'wo-ledger'),
    stat('Approved, still to pay', inr(m.to_pay), null, 'wo-weeks', m.to_pay > 0),
    stat('Security deposit held', inr(m.sd_outstanding), null, 'wo-bills'));
  const payments = section('Payments made (' + d.payments.length + ')', d.payments.length ? [
    h('p', { class: 'muted' }, 'Every payment to the vendor on this work order, oldest first. ' + m.by_type.map((t) => t.type_name + ' ' + inr(t.amount)).join(' · ') + '.'),
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Paid on'), h('th', null, 'Type'), h('th', null, 'For'), h('th', null, 'Bank or Tally reference'), h('th', { class: 'num' }, 'Amount'), h('th', { class: 'num' }, 'Total paid'))),
      h('tbody', null, d.payments.map((p) => h('tr', null, h('td', null, p.pay_date ? fdate(p.pay_date) : ''), h('td', null, p.type_name),
        h('td', null, p.href ? h('a', { href: p.href }, p.reference) : h('strong', null, p.reference)),
        h('td', null, [p.bank_reference, p.voucher_no ? 'voucher ' + p.voucher_no : null].filter(Boolean).join(' · '), h('div', { class: 'muted small' }, p.source_name)),
        h('td', { class: 'num' }, inr(p.amount)), h('td', { class: 'num' }, h('strong', null, inr(p.paid_total))))))))]
    : h('p', { class: 'muted' }, 'No payment has been made on this work order yet.'));
  return { top, payments };
}

// Week by week: labour from the approved daily labour reports, what was billed and advanced, what is paid and what is still to pay.
async function weekCard(w) {
  if (!(L.status.can && L.status.can.pay)) return null;
  let d;
  try { d = await GET('/labour/work-orders/' + w.id + '/weekly'); } catch (e) { return null; }
  if (!d.weeks.length) return null;
  const t = d.totals;
  const docs = (x) => [x.bills.map((b) => h('div', null, h('a', { href: '#/labour/bills/' + b.id }, b.number), b.status === 'approved' ? null : h('span', { class: 'muted small' }, ' ' + b.status_name))),
    x.advances.map((a) => h('div', { class: 'muted small' }, a.reference))];
  return section('Week by week',
    h('p', { class: 'muted' }, (d.weekly_billing ? 'Billed every week from the daily labour reports. ' : '') + 'Billed ' + inr(t.gross_amount) + ' · advanced ' + inr(t.amount) + ' · paid ' + inr(t.paid_amount) + ' · still to pay ' + inr(t.payables_total)),
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Week'), h('th', { class: 'num' }, 'Man-days'), h('th', { class: 'num' }, 'Daily wage'), h('th', { class: 'num' }, 'Overtime (h)'),
        h('th', null, 'Bill or advance'), h('th', { class: 'num' }, 'Bill value'), h('th', { class: 'num' }, 'Net payable'), h('th', { class: 'num' }, 'Advance'), h('th', { class: 'num' }, 'Paid'), h('th', { class: 'num' }, 'To pay'))),
      h('tbody', null, d.weeks.map((x) => h('tr', null,
        h('td', null, fdate(x.week_from) + ' to ' + fdate(x.week_to), x.days_open ? h('div', { class: 'small', style: 'color:#8a5a00' }, x.days_open + (x.days_open === 1 ? ' day' : ' days') + ' not approved yet') : null),
        h('td', { class: 'num' }, num(x.man_days)), h('td', { class: 'num' }, num(x.nmr_man_days)), h('td', { class: 'num' }, num(x.ot_hours)), h('td', null, docs(x)),
        h('td', { class: 'num' }, x.gross_amount ? inr(x.gross_amount) : ''), h('td', { class: 'num' }, x.net_payable ? inr(x.net_payable) : ''), h('td', { class: 'num' }, x.amount ? inr(x.amount) : ''),
        h('td', { class: 'num' }, x.paid_amount ? inr(x.paid_amount) : ''), h('td', { class: 'num' }, x.payables_total ? h('strong', null, inr(x.payables_total)) : '')))))),
    h('p', { class: 'muted small', style: 'margin-top:8px' }, 'Man-days are from approved daily labour reports. A bill is shown in the week its period ends; an advance in the week of its payment list.'));
}

// The PDF is fetched with the sign-in header and opened from memory, so no token ever goes into an address.
async function openPdf(w) {
  const res = await fetch('/api/labour/work-orders/' + w.id + '/pdf', { headers: { Authorization: 'Bearer ' + session.token } });
  if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || 'The PDF could not be made'); }
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, target: '_blank', rel: 'noopener' }); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

async function engineersDialog(w, done) {
  const o = await GET('/labour/work-orders/options/' + w.site_id).catch(() => null);
  const all = o ? o.engineers : w.engineers.map((e) => ({ id: e.member_id, name: e.name }));
  const chosen = new Set(w.engineers.map((e) => e.member_id));
  const boxes = all.map((e) => h('div', null, h('label', { class: 'inline-check' },
    h('input', { type: 'checkbox', checked: chosen.has(e.id), onchange: (ev) => { ev.target.checked ? chosen.add(e.id) : chosen.delete(e.id); } }), ' ' + e.name)));
  const save = h('button', { class: 'btn primary' }, 'Save');
  const m = modal({ title: 'Site engineers for ' + (w.number || 'this work order'),
    body: all.length ? group('Who enters daily labour for this vendor', boxes, 'Tick more than one when the vendor works in areas looked after by different engineers.')
      : h('p', { class: 'muted' }, 'This project has no site engineers on its labour team yet. The administrator adds them on the project page.'),
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), all.length ? save : null] });
  save.onclick = () => run(save, async () => { const out = await PUT('/labour/work-orders/' + w.id + '/engineers', { member_ids: [...chosen] }); m.close(); done(out); }, 'Saved');
}

// ---------------------------------------------------------------- form: new, or edit a draft
async function form({ id }) {
  const cur = id ? await GET('/labour/work-orders/' + id) : null;
  const revising = !!cur && /\/revise$/.test(location.hash.split('?')[0]);
  const draft = revising ? cur.pending_revision : null;
  if (revising && !(cur.actions.includes('revise') || (draft && draft.actions.includes('edit')))) throw new Error(draft ? 'This revision is waiting for approval and cannot be changed' : 'This work order cannot be revised now');
  if (cur && !revising && !cur.actions.includes('edit')) throw new Error('This work order can no longer be edited');
  const src = draft || cur;                               // where the terms and items shown in the form come from
  const projects = cur ? null : (await GET('/labour/work-orders')).draft_projects;
  if (!cur && !projects.length) throw new Error('You are not a project manager or QS on any project, so you cannot raise a work order');
  const view = h('div');
  const project = cur ? null : select(projects.map((p) => [p.id, p.code + ' · ' + p.name]), projects[0].id);
  const body = h('div');
  const load = async () => {
    const siteId = cur ? cur.site_id : project.value;
    const o = await GET('/labour/work-orders/options/' + siteId);
    if (o.project_status !== 'active') { mount(body, empty('This project is ' + o.project_status_name.toLowerCase(), 'No work order can be raised or changed on it until the administrator makes it Active again.')); return; }
    const heads = o.work_heads.filter((x) => x.status === 'active' || (cur && cur.work_head_id === x.id));
    if (!heads.length) { mount(body, empty('This project has no work heads yet', 'Add a work head on the project page first.', h('a', { class: 'btn', href: '#/labour/projects/' + siteId }, 'Open the project'))); return; }
    if (!o.vendors.length) { mount(body, empty('There are no labour vendors yet', 'Add the vendor first.', h('a', { class: 'btn', href: '#/labour/vendors' }, 'Labour vendors'))); return; }
    const locked = !!(cur && cur.number) || revising;     // vendor and work head are fixed once it has a number
    const head = select(heads.map((x) => [x.id, x.name]), cur ? cur.work_head_id : heads[0].id, { disabled: locked });
    const vendor = select(o.vendors.map((v) => [v.id, v.name + ' (' + v.code + ')' + (v.status === 'incomplete' ? ', details incomplete' : '')]), cur ? cur.vendor_id : o.vendors[0].id, { disabled: locked });
    const today = new Date(Date.now() + 19800000).toISOString().slice(0, 10);
    const woDate = h('input', { type: 'date', value: cur ? cur.wo_date || '' : today, disabled: revising }), start = h('input', { type: 'date', value: cur ? cur.start_date || '' : today, disabled: revising });
    const months = h('input', { type: 'number', min: 1, max: 120, step: 1, value: src && src.validity_months != null ? src.validity_months : '' });
    const incharge = select([['', 'Choose']].concat(o.pms.map((p) => [p.id, p.name])), cur ? cur.in_charge_id || '' : (o.pms[0] || { id: '' }).id, { disabled: revising });
    const strength = h('input', { type: 'number', min: 0, step: 1, value: src && src.expected_strength != null ? src.expected_strength : '' });
    const advance = h('input', { type: 'number', min: 0, step: 'any', value: src && src.weekly_advance_per_person != null ? src.weekly_advance_per_person : '' });
    const sd = h('input', { type: 'number', min: 0, max: 100, step: 'any', value: src && src.sd_pct != null ? src.sd_pct : o.default_sd_pct });
    const terms = h('textarea', { rows: 4, maxlength: 5000 }, src ? src.terms || '' : '');
    const weekly = h('input', { type: 'checkbox', checked: !!(cur && cur.weekly_billing), disabled: revising });
    weekly.addEventListener('change', () => { if (weekly.checked && advance.value === '') advance.value = 0; });
    const reason = h('textarea', { rows: 2, maxlength: 500, placeholder: 'Why the work order is being revised' }, draft ? draft.reason || '' : '');
    const earlier = h('input', { type: 'checkbox', checked: !!(draft && draft.apply_to_earlier) });
    const total = h('strong');
    const rows = { prw: [], nmr: [], nmr_ot: [] };
    const tables = { prw: h('tbody'), nmr: h('tbody'), nmr_ot: h('tbody') };
    const recalc = () => { total.textContent = inr(Object.values(rows).flat().reduce((s, r) => s + (Number(r.qty.value) || 0) * (Number(r.rate.value) || 0), 0)); };
    const addRow = (basis, item) => {
      const options = basis === 'prw' ? (o.work_heads.find((x) => x.id === head.value) || { sub_heads: [] }).sub_heads.map((s) => [s.id, s.name + ' (' + s.unit + ')']) : o.categories.map((c) => [c.id, c.name]);
      if (!options.length) { toast(basis === 'prw' ? 'This work head has no sub-heads yet. Add them on the work head page.' : 'There are no labour categories', 'err'); return; }
      const r = { ref: select(options, item ? (basis === 'prw' ? item.sub_head_id : item.labour_category_id) : options[0][0]),
        qty: h('input', { type: 'number', min: 0, step: 'any', value: item ? item.quantity : '', oninput: recalc }),
        rate: h('input', { type: 'number', min: 0, step: 'any', value: item ? item.rate : '', oninput: recalc }),
        hours: basis === 'nmr' ? select([['', 'Choose'], ['8', '8 hours'], ['12', '12 hours']], item && item.hours_per_day ? String(item.hours_per_day) : '') : null };
      r.tr = h('tr', null, h('td', null, r.ref), basis === 'nmr' ? h('td', null, r.hours) : null, h('td', null, r.qty), h('td', null, r.rate),
        h('td', null, h('button', { class: 'icon-btn', type: 'button', title: 'Remove', onclick: () => { rows[basis].splice(rows[basis].indexOf(r), 1); r.tr.remove(); recalc(); } }, icon('trash', 15))));
      rows[basis].push(r); tables[basis].append(r.tr);
    };
    const block = (basis, title, what, qtyLabel, rateLabel, hint) => section(title, h('p', { class: 'muted' }, hint),
      h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, what), basis === 'nmr' ? h('th', null, 'One man-day is') : null, h('th', null, qtyLabel), h('th', null, rateLabel), h('th'))), tables[basis]),
      h('button', { class: 'btn sm', type: 'button', style: 'margin-top:10px', onclick: () => addRow(basis) }, icon('plus', 15), 'Add a line'));
    (src ? src.items : []).forEach((i) => addRow(i.basis, i));
    head.onchange = () => { rows.prw.slice().forEach((r) => r.tr.remove()); rows.prw.length = 0; recalc(); };
    recalc();
    const save = h('button', { class: 'btn primary' }, revising ? 'Save revision' : 'Save draft');
    save.onclick = () => run(save, async () => {
      const items = [].concat(rows.prw.map((r) => ({ basis: 'prw', sub_head_id: r.ref.value, quantity: r.qty.value, rate: r.rate.value })),
        rows.nmr.map((r) => ({ basis: 'nmr', labour_category_id: r.ref.value, quantity: r.qty.value, rate: r.rate.value, hours_per_day: r.hours.value })),
        rows.nmr_ot.map((r) => ({ basis: 'nmr_ot', labour_category_id: r.ref.value, quantity: r.qty.value, rate: r.rate.value })));
      const out = { work_head_id: head.value, vendor_id: vendor.value, wo_date: woDate.value, start_date: start.value, validity_months: months.value, in_charge_id: incharge.value,
        expected_strength: strength.value, weekly_advance_per_person: advance.value, sd_pct: sd.value, terms: terms.value, weekly_billing: weekly.checked, items };
      if (revising) {
        await PUT('/labour/work-orders/' + cur.id + '/revision', { validity_months: months.value, expected_strength: strength.value, weekly_advance_per_person: advance.value, sd_pct: sd.value,
          terms: terms.value, items, reason: reason.value, apply_to_earlier: earlier.checked });
        location.hash = href(cur); return;
      }
      const saved = cur ? await PUT('/labour/work-orders/' + cur.id, out) : await POST('/labour/work-orders', Object.assign({ site_id: siteId }, out));
      location.hash = href(saved);
    }, revising ? 'Revision saved. The project manager submits it for approval.' : 'Draft saved');
    mount(body,
      revising ? section('Revision', h('p', { class: 'muted' }, 'The current version stays in force until this revision is approved. Rates, quantities, new items, validity, strength, weekly advance, security deposit and terms can change; the vendor and work head cannot.'),
        field('Reason for the revision', reason, { required: true }),
        h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, earlier, 'Apply a new rate to quantity already billed')),
          h('small', null, 'The next RA bill then carries a rate-difference line: quantity billed earlier x (new rate - old rate).'))) : null,
      section('Work order', h('div', { class: 'form-grid' },
        field('Work head', head, { required: true, hint: locked ? 'Fixed once the work order has its number.' : 'A work order sits under one work head.' }),
        field('Vendor', vendor, { required: true }), field('Work order date', woDate, { required: true }), field('Start date', start, { required: true }),
        field('Validity (months)', months, { required: true, hint: 'The expiry date is worked out from the start date.' }), field('Project manager in charge', incharge, { required: true }))),
      block('prw', 'Piece rate items', 'Sub-head', 'Quantity', 'Rate (Rs. per unit)', 'Work paid on measured quantity. A sub-head can appear once.'),
      block('nmr', 'Manpower items (per man-day)', 'Labour category', 'Estimated man-days', 'Rate (Rs. per man-day)', 'Workers the vendor gives on daily wages. One line per labour category. Say whether the rate is for a man-day of 8 hours or 12 hours.'),
      block('nmr_ot', 'Manpower overtime items (per hour)', 'Labour category', 'Estimated hours', 'Rate (Rs. per hour)', 'Only for categories that also have a manpower line above.'),
      section('Commercial terms', h('div', { class: 'form-grid' },
        field('Expected deployment strength', strength, { required: true, hint: 'Workers the vendor commits to keep on site.' }),
        field('Weekly advance per person (Rs.)', advance, { required: true, hint: 'Used to size the weekly payment.' }),
        field('Security deposit (%)', sd, { required: true, hint: 'Held back from every bill.' })),
        h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, weekly, 'Bill this vendor every week from the daily labour reports')),
          h('small', null, revising ? 'Switched on or off from the work order page, not in a revision.'
            : 'For daily-wage vendors. Each week\'s payment list then carries a bill for the daily-wage man-days and overtime in the approved reports, in place of a weekly advance. Needs a manpower item.')),
        field('Notes', terms, { hint: 'Terms, scope and other notes. Printed on the work order.' })),
      h('div', { class: 'page-actions', style: 'justify-content:space-between;align-items:center;margin:16px 0' },
        h('div', null, 'Work order value: ', total), h('div', null, h('a', { class: 'btn', href: cur ? href(cur) : '#/labour/work-orders' }, 'Cancel'), ' ', save)));
  };
  if (project) project.onchange = () => run(null, load);
  mount(view, h('a', { class: 'back', href: cur ? href(cur) : '#/labour/work-orders' }, cur ? (cur.number || 'Draft work order') : 'All work orders'),
    pageHead(revising ? 'Revise ' + cur.number : (cur ? 'Edit ' + (cur.number || 'draft work order') : 'New work order'),
      revising ? 'Revision R' + (draft ? draft.revision_no : cur.revision_no + 1) + ' of this work order.' : 'Saved as a draft. The project manager submits it when it is complete.'),
    project ? section('Project', field('Project', project, { required: true })) : null, body);
  await load();
  return view;
}

const reviseHref = (w) => '#/labour/work-orders/' + w.id + '/revise';

// The revision being prepared or waiting for approval: old and new side by side, and what can be done with it.
function pendingRevision(w, post) {
  const p = w.pending_revision;
  if (!p) return null;
  const can = (a) => p.actions.includes(a);
  const show = (c, v) => (v == null || v === '' ? 'Not set' : (c.field === 'weekly_advance_per_person' ? inr(v) : (c.field === 'expiry_date' ? fdate(v) : (c.field === 'sd_pct' ? num(v) + '%' : String(v)))));
  const item = (x) => (x ? num(x.quantity) + ' ' + x.unit + ' x ' + inr(x.rate) + (x.hours_per_day ? ' (' + x.hours_per_day + ' h day)' : '') + ' = ' + inr(x.amount) : 'Not on the work order');
  const rows = p.changes.map((c) => h('tr', null, h('td', null, c.label), h('td', null, show(c, c.old)), h('td', null, h('strong', null, show(c, c.new)))))
    .concat(p.item_changes.map((i) => h('tr', null, h('td', null, i.name, h('div', { class: 'muted small' }, i.basis_name + ' · ' + i.change)), h('td', null, item(i.old)), h('td', null, h('strong', null, item(i.new))))));
  return section('Revision R' + p.revision_no + ': ' + p.status_name + (p.waiting_on_name ? ' (' + p.waiting_on_name + ')' : ''),
    p.last_remarks && p.status === 'draft' ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Returned: '), p.last_remarks)) : null,
    h('p', null, h('b', null, 'Reason: '), p.reason || h('span', { class: 'muted' }, 'not written yet'), p.apply_to_earlier ? h('span', { class: 'badge info', style: 'margin-left:8px' }, 'New rate applies to quantity already billed') : null),
    rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'What changes'), h('th', null, 'Now'), h('th', null, 'After the revision'))), h('tbody', null, rows)))
      : h('p', { class: 'muted' }, 'Nothing is changed yet.'),
    h('p', { style: 'margin-top:10px' }, 'Work order value: ' + inr(p.old_value) + ' now, ', h('strong', null, inr(p.new_value)), ' after (' + (p.value_change >= 0 ? '+' : '') + inr(p.value_change).replace('Rs. -', '-Rs. ') + ').'),
    h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap;margin-top:10px' },
      can('edit') ? h('a', { class: 'btn', href: reviseHref(w) }, icon('edit', 15), 'Change the revision') : null,
      can('submit') ? h('button', { class: 'btn primary', onclick: async () => { if (await confirmBox({ title: 'Submit revision R' + p.revision_no + '?', text: 'If the new value is within your own limit it takes effect at once. Otherwise it goes up for approval, and the current version stays in force until then.', confirm: 'Submit' })) post('revision-submit', {}, 'Submitted'); } }, 'Submit the revision') : null,
      can('approve') ? h('button', { class: 'btn primary', onclick: async () => { const r = await askRemarks({ title: 'Approve revision R' + p.revision_no, label: 'Remarks', required: false, confirm: 'Approve', hint: 'The new terms apply from now. Approved bills are not recalculated.' }); if (r !== null) post('revision-approve', { remarks: r }, 'Revision approved'); } }, 'Approve the revision') : null,
      can('return') ? h('button', { class: 'btn', onclick: async () => { const r = await askRemarks({ title: 'Return revision R' + p.revision_no, label: 'What should be changed', confirm: 'Return' }); if (r) post('revision-return', { remarks: r }, 'Returned'); } }, 'Return') : null,
      can('discard') ? h('button', { class: 'btn danger', onclick: async () => { if (await confirmBox({ title: 'Discard revision R' + p.revision_no + '?', text: 'The draft revision is removed. The work order stays as it is.', confirm: 'Discard', danger: true })) post('revision-discard', {}, 'Discarded'); } }, 'Discard') : null));
}

function revisionHistory(w) {
  const revs = w.revisions || [];
  if (revs.length < 2) return null;
  return section('Revision history', h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
    h('thead', null, h('tr', null, h('th', null, 'Revision'), h('th', null, 'Approved'), h('th', null, 'Reason'), money(w) ? h('th', { class: 'num' }, 'Value') : null, h('th', null, 'Approved by'))),
    h('tbody', null, revs.map((r) => h('tr', null, h('td', null, h('strong', null, 'R' + r.revision_no), r.current ? h('span', { class: 'badge success', style: 'margin-left:8px' }, 'In force') : null),
      h('td', null, r.approved_at ? fdate(r.approved_at) : ''), h('td', null, r.reason || ''), money(w) ? h('td', { class: 'num' }, r.value == null ? '' : inr(r.value)) : null, h('td', null, r.approved_by_name || '')))))));
}
