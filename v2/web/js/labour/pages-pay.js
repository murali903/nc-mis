// Weekly payment lists and advances: the lists of each project, one list with its rows and approvals,
// ad hoc advances, and what Accounts has to pay.
import { h, mount, GET, POST, PUT, DEL, run, toast, icon, inr, fdate, fdatetime, modal, field, select, section, pageHead, empty, listTable, askRemarks, confirmBox, session } from '../lib.js';
import { L } from './state.js';

// the values of one column, for a filter's choices
const uniq = (rows, key) => [...new Set(rows.map((r) => r[key]).filter((v) => v != null && v !== ''))].sort().map((c) => [c, c]);

export const payRoutes = [['/labour/payments', home], ['/labour/payments/:id', one]];

const TONE = { draft: 'neutral', pm_approved: 'warn', approved: 'success' };
const ADV_TONE = { requested: 'warn', approved: 'info', rejected: 'neutral', paid: 'success', cancelled: 'neutral' };
const statusBadge = (p) => h('span', { class: 'badge ' + (TONE[p.status] || 'neutral') }, p.status_name);
const advBadge = (a) => h('span', { class: 'badge ' + (ADV_TONE[a.status] || 'neutral') }, a.status_name);
const n = (x) => (x ? String(Math.round(x * 100) / 100) : '0');
const today = () => new Date(Date.now() + 19800000).toISOString().slice(0, 10);
const listHref = (id) => '#/labour/payments/' + id;
const woHref = (id) => '#/labour/work-orders/' + id;

async function fetchBlob(path) {
  const res = await fetch(path, { headers: { Authorization: 'Bearer ' + session.token } });
  if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || 'The file could not be made'); }
  return res.blob();
}
async function openFile(path, name) {
  const url = URL.createObjectURL(await fetchBlob(path));
  const a = h('a', name ? { href: url, download: name } : { href: url, target: '_blank', rel: 'noopener' }); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

// ---------------------------------------------------------------- all lists, advances, and what is to be paid
async function home() {
  const view = h('div');
  const draw = (d) => {
    const makers = d.projects.filter((p) => p.can_generate);
    const generate = makers.length ? h('button', { class: 'btn primary', onclick: () => generateDialog(makers) }, icon('plus', 16), 'Generate a list') : null;
    const askAdvance = d.can.request_advance ? h('button', { class: 'btn', onclick: () => advanceDialog(null, refresh) }, 'Request an advance') : null;
    d.lists.forEach((p) => { p._paid = paidLabel(p); });
    const toPay = d.advances.filter((a) => a.status === 'approved');
    const asked = d.advances.filter((a) => a.status === 'requested');
    const advCols = (actions) => [
      { key: 'reference', label: 'Reference', render: (a) => h('strong', null, a.reference) }, { key: 'kind_name', label: 'Type' },
      { key: 'vendor', label: 'Vendor', render: (a) => [a.vendor, h('div', { class: 'muted small' }, a.number)] },
      { key: 'reason', label: 'For', sortable: false, render: (a) => a.reason || '' },
      { key: 'amount', label: 'Amount', cls: 'num', render: (a) => inr(a.amount) },
      { key: 'status_name', label: 'Status', render: (a) => [advBadge(a), a.status === 'paid' ? h('div', { class: 'muted small' }, fdate(a.pay_date) + ' · ' + a.pay_ref) : null,
        a.cancelled ? h('div', { class: 'muted small' }, 'Cancelled by ' + (a.cancelled_by_name || '') + ': ' + (a.cancel_reason || '')) : null,
        !a.cancelled && a.status === 'rejected' && a.decision_remarks ? h('div', { class: 'muted small' }, a.decision_remarks) : null] },
      actions ? { key: 'act', label: '', sortable: false, render: actions } : null].filter(Boolean);
    const decide = (a) => (d.can.final && a.status === 'requested' ? h('div', { style: 'display:flex;gap:6px' },
      h('button', { class: 'btn sm primary', onclick: (e) => { e.stopPropagation(); run(e.currentTarget, async () => { await POST('/labour/advances/' + a.id + '/approve', {}); await refresh(); }, 'Approved'); } }, 'Approve'),
      h('button', { class: 'btn sm', onclick: async (e) => { e.stopPropagation(); const why = await askRemarks({ title: 'Reject advance ' + a.reference + '?', label: 'Why', confirm: 'Reject', danger: true });
        if (why) run(null, async () => { await POST('/labour/advances/' + a.id + '/reject', { remarks: why }); await refresh(); }, 'Rejected'); } }, 'Reject')) : '');
    const pay = (a) => h('div', { style: 'display:flex;gap:6px' },
      d.can.mark_paid && a.status === 'approved' ? h('button', { class: 'btn sm primary', onclick: (e) => { e.stopPropagation(); paidDialog(a, refresh); } }, 'Mark paid') : null,
      d.can.cancel && a.status === 'approved' ? h('button', { class: 'btn sm', onclick: (e) => { e.stopPropagation(); cancelPayment(a.id, a.reference, a.vendor, a.amount, refresh); } }, 'Cancel') : null);
    mount(view, pageHead('Weekly payments', 'The weekly payment list of each project, and advances to labour vendors. Every payment is an advance against the work order.', askAdvance, generate),
      asked.length ? section('Advances waiting for approval (' + asked.length + ')', listTable({ columns: advCols(decide), rows: asked, searchKeys: ['reference', 'vendor'], onRow: (a) => advanceDetail(a, d, refresh) })) : null,
      toPay.length ? section('Approved, to be paid (' + toPay.length + ')', h('p', { class: 'muted' }, 'Accounts pays these and marks each one paid with the date and bank reference. Total: ' + inr(toPay.reduce((s, a) => s + a.amount, 0)) + '.'),
        listTable({ columns: advCols(pay), rows: toPay, searchKeys: ['reference', 'vendor'], csvName: 'labour-payables', onRow: (a) => advanceDetail(a, d, refresh),
          filters: [{ key: 'vendor', label: 'All vendors', options: uniq(toPay, 'vendor') }, { key: 'kind_name', label: 'All types', options: uniq(toPay, 'kind_name') }] })) : null,
      section('Payment lists', d.lists.length ? listTable({
        columns: [{ key: 'number', label: 'List', render: (p) => h('strong', null, p.number) }, { key: 'project_code', label: 'Project' },
          { key: 'period_to', label: 'Period', render: (p) => fdate(p.period_from) + ' to ' + fdate(p.period_to) }, { key: 'rows', label: 'Vendors', cls: 'num' },
          { key: 'list_total', label: 'To pay', cls: 'num', render: (p) => inr(p.list_total) }, { key: 'status_name', label: 'Status', render: statusBadge },
          { key: '_paid', label: 'Paid', render: paidBadge }],
        rows: d.lists, searchKeys: ['number', 'project_code'], onRow: (p) => { location.hash = listHref(p.id); }, filterKey: 'labour-lists', dateKey: 'period_to', dateLabel: 'Week ending in',
        filters: [{ key: 'project_code', label: 'All projects', options: uniq(d.lists, 'project_code') }, { key: 'status_name', label: 'All statuses', options: uniq(d.lists, 'status_name') },
          { key: '_paid', label: 'Any payment', options: uniq(d.lists, '_paid') }],
      }) : empty('No payment lists yet', makers.length ? 'Generate the first list once the week\'s daily labour reports are approved.' : 'The QS or project manager generates the list each week.')),
      section('All advances', d.advances.length ? listTable({ columns: advCols(null), rows: d.advances, searchKeys: ['reference', 'vendor', 'number'], csvName: 'labour-advances', filterKey: 'labour-advances',
        filters: [{ key: 'status_name', label: 'All statuses', options: uniq(d.advances, 'status_name') }, { key: 'kind_name', label: 'All types', options: uniq(d.advances, 'kind_name') },
          { key: 'vendor', label: 'All vendors', options: uniq(d.advances, 'vendor') }, { key: 'number', label: 'All work orders', options: uniq(d.advances, 'number') }],
        onRow: (a) => advanceDetail(a, d, refresh) }) : h('p', { class: 'muted' }, 'No advances yet.')));
  };
  const refresh = async () => draw(await GET('/labour/payments'));
  await refresh();
  return view;
}

async function generateDialog(projects) {
  const pick = select(projects.map((p) => [p.id, p.code + ' · ' + p.name]), projects[0].id);
  const info = h('div');
  const until = h('input', { type: 'date', max: today() });
  const go = h('button', { class: 'btn primary' }, 'Generate');
  const load = async () => {
    const pv = await GET('/labour/payments/preview/' + pick.value);
    go.disabled = !pv.can_generate;
    until.value = pv.period_to || ''; until.min = pv.period_from || '';
    mount(info, pv.reason ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, pv.reason, pv.open_list ? [' ', h('a', { href: listHref(pv.open_list.id), onclick: () => box.close() }, 'Open ' + pv.open_list.number)] : null))
      : [h('p', null, 'Period: ', h('b', null, fdate(pv.period_from) + ' to ' + fdate(pv.period_to)), '. It starts the day after the last list ended.'),
        pv.unapproved_days.length ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'Not approved yet: '), pv.unapproved_days.map(fdate).join(', '),
          '. Labour on these days is not in this list. Once the DLR is approved it is paid: regenerate this draft, or it comes in the next list.')) : null]);
  };
  pick.onchange = () => load().catch((e) => toast(e.message, 'err'));
  const box = modal({ title: 'Generate the weekly payment list', body: h('div', null, h('div', { class: 'form-grid' }, field('Project', pick), field('Period ends on', until, { hint: 'Normally the Thursday of the payment week.' })), info),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), go] });
  go.onclick = () => run(go, async () => { const p = await POST('/labour/payments', { site_id: pick.value, period_to: until.value }); box.close(); location.hash = listHref(p.id); }, 'List generated');
  await load();
}

export async function advanceDialog(wo, done) {
  let orders = wo ? [wo] : null;
  if (!orders) orders = ((await GET('/labour/work-orders')).work_orders || []).filter((w) => w.status === 'active');
  if (!orders.length) { toast('There is no active work order to advance against', 'err'); return; }
  const pick = select(orders.map((w) => [w.id, w.number + ' · ' + w.vendor + (w.project_code ? ' · ' + w.project_code : '')]), orders[0].id, { disabled: !!wo });
  const amount = h('input', { type: 'number', min: 0, step: 'any' }), reason = h('input', { maxlength: 300, placeholder: 'Mobilisation, festival, urgent request' }), needed = h('input', { type: 'date', min: today() });
  const save = h('button', { class: 'btn primary' }, 'Send for approval');
  const box = modal({ title: 'Request an ad hoc advance', body: h('div', null, h('p', { class: 'muted' }, 'A payment outside the weekly list. The Managing Partner approves it, Accounts pays it, and it is recovered from the vendor\'s bills.'),
    h('div', { class: 'form-grid' }, field('Work order', pick, { required: true }), field('Amount (Rs.)', amount, { required: true }), field('Date needed', needed)), field('Reason', reason, { required: true })),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => { await POST('/labour/advances', { wo_id: pick.value, amount: amount.value, reason: reason.value, needed_by: needed.value }); box.close(); await done(); }, 'Sent for approval');
}

// How far an approved list is paid, as words (also the value the "Any payment" filter works on) and as a badge.
function paidLabel(p) {
  if (p.status !== 'approved' || !p.pay_rows) return '';
  if (p.pay_state === 'full') return 'Paid in full';
  if (p.pay_state === 'unpaid') return 'Not paid yet';
  return 'Part paid';
}
function paidBadge(p) {
  const label = paidLabel(p);
  if (!label) return '';
  const done = p.pay_rows_paid + ' of ' + p.pay_rows + ' paid' + (p.pay_rows_cancelled ? ', ' + p.pay_rows_cancelled + ' cancelled' : '');
  return [h('span', { class: 'badge ' + (p.pay_state === 'full' ? 'success' : p.pay_state === 'part' ? 'warn' : 'info') }, label),
    h('div', { class: 'muted small' }, done + (p.unpaid_total ? ' · ' + inr(p.unpaid_total) + ' to pay' : ''))];
}

// Accounts or the Managing Partner cancels an approved payment that will not be made. The reason is kept and shown.
async function cancelPayment(id, reference, vendor, amount, done) {
  const why = await askRemarks({ title: 'Cancel payment ' + reference + '?', label: 'Why it will not be paid', confirm: 'Cancel the payment', danger: true,
    hint: inr(amount) + ' to ' + vendor + '. It leaves the payables queue and cannot be brought back. The Managing Partner and the project team are told, with your reason.' });
  if (why) run(null, async () => { await POST('/labour/advances/' + id + '/cancel', { remarks: why }); await done(); }, 'Payment cancelled');
}

// One advance in full: where it came from, and where its work order stands, with the decision buttons for whoever may decide.
async function advanceDetail(a, d, done) {
  let led = null;
  try { led = await GET('/labour/work-orders/' + a.wo_id + '/advances'); } catch (e) { /* the list alone is shown */ }
  const row = (k, v) => (v == null || v === '' ? null : h('tr', null, h('td', { class: 'muted', style: 'width:42%' }, k), h('td', null, v)));
  const box = modal({ title: a.reference + ' · ' + inr(a.amount) + ' to ' + a.vendor, wide: true, body: h('div', null,
    h('h3', { style: 'margin:0 0 6px' }, 'This advance'),
    h('table', { class: 'table' }, h('tbody', null,
      row('Type', a.unapproved ? 'Unapproved payment found in Tally' : (a.kind === 1 ? 'Weekly payment list row' : 'Ad hoc advance')), row('Status', advBadge(a)), row('For', a.reason),
      row('Needed by', a.needed_by ? fdate(a.needed_by) : null), row('Asked by', (a.requested_by_name || '') + (a.requested_at ? ', ' + fdatetime(a.requested_at) : '')),
      row(a.status === 'rejected' && !a.cancelled ? 'Rejected by' : 'Approved by', a.decided_by_name ? a.decided_by_name + ', ' + fdatetime(a.decided_at) : null), row('Decision remarks', a.cancelled ? null : a.decision_remarks),
      row('Paid', a.status === 'paid' ? inr(a.paid_amount) + ' on ' + fdate(a.pay_date) + (a.pay_ref ? ' · ' + a.pay_ref : '') : null),
      row('Cancelled', a.cancelled ? (a.cancelled_by_name || '') + ', ' + fdatetime(a.cancelled_at) + ': ' + (a.cancel_reason || '') : null),
      row('Recovered in bills', a.recovered_amount ? inr(a.recovered_amount) : null))),
    led ? [h('h3', { style: 'margin:14px 0 6px' }, 'Work order ' + led.number + ' · ' + led.vendor),
      h('table', { class: 'table' }, h('tbody', null, row('Work order value', inr(led.wo_value)), row('Paid so far', inr(led.paid_to_date) + (led.paid_pct != null ? ' (' + led.paid_pct + '% of the value)' : '')),
        row('Advance outstanding (paid, not yet recovered)', inr(led.advance_outstanding)), row('Approved, not yet paid', inr(Math.max(0, led.committed - led.paid_to_date))),
        row('Room left under the work order value', inr(Math.max(0, led.wo_value - led.committed))))),
      h('p', { class: 'muted small' }, led.advances.length + (led.advances.length === 1 ? ' advance' : ' advances') + ' on this work order so far.')] : null),
    actions: [
      h('a', { class: 'btn', href: woHref(a.wo_id), onclick: () => box.close() }, 'Open the work order'),
      a.list_id ? h('a', { class: 'btn', href: listHref(a.list_id), onclick: () => box.close() }, 'Open the payment list') : null,
      d.can.cancel && a.status === 'approved' ? h('button', { class: 'btn', onclick: () => { box.close(); cancelPayment(a.id, a.reference, a.vendor, a.amount, done); } }, 'Cancel the payment') : null,
      d.can.mark_paid && a.status === 'approved' ? h('button', { class: 'btn primary', onclick: () => { box.close(); paidDialog(a, done); } }, 'Mark paid') : null,
      d.can.final && a.status === 'requested' ? h('button', { class: 'btn', onclick: async () => { const why = await askRemarks({ title: 'Reject advance ' + a.reference + '?', label: 'Why', confirm: 'Reject', danger: true });
        if (why) run(null, async () => { await POST('/labour/advances/' + a.id + '/reject', { remarks: why }); box.close(); await done(); }, 'Rejected'); } }, 'Reject') : null,
      d.can.final && a.status === 'requested' ? h('button', { class: 'btn primary', onclick: (e) => run(e.currentTarget, async () => { await POST('/labour/advances/' + a.id + '/approve', {}); box.close(); await done(); }, 'Approved') }, 'Approve') : null,
      h('button', { class: 'btn', onclick: () => box.close() }, 'Close')] });
}

function paidDialog(a, done) {
  const date = h('input', { type: 'date', value: today(), max: today() }), ref = h('input', { maxlength: 120, placeholder: 'UTR or Tally voucher number' });
  const amount = h('input', { type: 'number', min: 0, step: 'any', value: a.amount });
  const save = h('button', { class: 'btn primary' }, 'Mark paid');
  const box = modal({ title: 'Paid: ' + a.reference + ' · ' + a.vendor, body: h('div', null, h('p', { class: 'muted' }, 'Approved amount ' + inr(a.amount) + '. Record what the bank shows.'),
    h('div', { class: 'form-grid' }, field('Payment date', date, { required: true }), field('Amount paid (Rs.)', amount, { required: true })), field('Bank or Tally reference', ref, { required: true })),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => { await POST('/labour/advances/' + a.id + '/paid', { pay_date: date.value, pay_ref: ref.value, paid_amount: amount.value }); box.close(); await done(); }, 'Marked paid');
}

// ---------------------------------------------------------------- one list
async function one({ id }) {
  const view = h('div');
  const act = (btn, path, body, msg) => run(btn, async () => { await POST(path, body); await refresh(); }, msg);
  const draw = (p) => {
    const edit = p.can.edit;
    const rowEdit = (r) => {
      const amount = h('input', { type: 'number', min: 0, step: 'any', value: r.actual_amount }), remarks = h('input', { maxlength: 300, value: r.remarks || '' });
      const hold = h('input', { type: 'checkbox', checked: r.hold }), why = h('input', { maxlength: 300, value: r.hold_reason || '' });
      const save = h('button', { class: 'btn primary' }, 'Save');
      const box = modal({ title: r.vendor + ' · ' + r.number, body: h('div', null,
        h('p', { class: 'muted' }, n(r.man_days) + ' man-days = ' + n(r.persons) + ' persons x ' + inr(r.rate_per_person) + '. Recommended ' + inr(r.recommended_amount) + '.'),
        h('div', { class: 'form-grid' }, field('Amount to pay (Rs.)', amount, { required: true }), field('Remarks', remarks, { hint: 'Needed when the amount differs from the recommended amount.' })),
        h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, hold, 'Hold: pay nothing this week'))), field('Reason for the hold', why)),
        actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
      save.onclick = () => run(save, async () => { draw(await PUT('/labour/payment-rows/' + r.id, { actual_amount: amount.value, remarks: remarks.value, hold: hold.checked, hold_reason: why.value })); box.close(); }, 'Saved');
    };
    const columns = [
      { key: 'vendor', label: 'Vendor', render: (r) => [h('strong', null, r.vendor), h('div', { class: 'muted small' }, r.work_head + ' · ' + r.number)] },
      { key: 'man_days', label: 'Man-days', cls: 'num', render: (r) => [n(r.man_days), h('div', { class: 'muted small' }, n(r.persons) + ' persons x ' + inr(r.rate_per_person))] },
      { key: 'recommended_amount', label: 'Recommended', cls: 'num', render: (r) => inr(r.recommended_amount) },
      { key: 'payable', label: 'To pay', cls: 'num', render: (r) => [r.hold ? h('span', { class: 'badge warn' }, 'Hold') : h('strong', null, inr(r.payable)),
        r.hold_reason || r.remarks ? h('div', { class: 'muted small' }, r.hold_reason || r.remarks) : null] },
      { key: 'advance_outstanding', label: 'Exposure', sortable: false, render: (r) => h('div', { class: 'small' },
        h('div', null, 'Advance outstanding ' + inr(r.advance_outstanding)),
        h('div', null, 'Paid ', h('span', { class: r.paid_warning ? 'badge danger' : '' }, (r.paid_pct == null ? '0' : r.paid_pct) + '%'), ' of ' + inr(r.wo_value)),
        r.weeks_since_bill == null ? null : h('div', null, h('span', { class: r.bill_warning ? 'badge danger' : '' }, r.weeks_since_bill + (r.weeks_since_bill === 1 ? ' week' : ' weeks')), ' without a bill')) },
      p.status === 'approved' ? { key: 'pay_status_name', label: 'Payment', render: (r) => (r.pay_status ? [h('span', { class: 'badge ' + (ADV_TONE[r.pay_status] || 'neutral') }, r.pay_status_name),
        r.pay_status === 'paid' ? h('div', { class: 'muted small' }, fdate(r.pay_date) + ' · ' + r.pay_ref) : h('div', { class: 'muted small' }, r.payment_ref),
        r.cancelled ? h('div', { class: 'small', style: 'color:#8a5a00' }, 'Cancelled by ' + (r.cancelled_by_name || '') + ': ' + (r.cancel_reason || '')) : null] : (r.pay_status_name || '')) } : null,
      p.can.cancel ? { key: 'cancel', label: '', sortable: false, render: (r) => (r.can_cancel ? h('button', { class: 'btn sm', onclick: (e) => { e.stopPropagation(); cancelPayment(r.advance_id, r.payment_ref, r.vendor, r.payable - (r.paid_amount || 0), refresh); } }, 'Cancel payment') : '') } : null,
      edit ? { key: 'edit', label: '', sortable: false, render: (r) => h('button', { class: 'btn sm', onclick: (e) => { e.stopPropagation(); rowEdit(r); } }, 'Change') } : null].filter(Boolean);
    // a weekly bill on the list: its amount is the bill's net payable and is changed in the bill; here the row can only be held
    const holdEdit = (r) => {
      const hold = h('input', { type: 'checkbox', checked: r.hold }), why = h('input', { maxlength: 300, value: r.hold_reason || '' });
      const save = h('button', { class: 'btn primary' }, 'Save');
      const box = modal({ title: r.vendor + ' · ' + r.bill_number, body: h('div', null,
        h('p', { class: 'muted' }, 'Net payable ' + inr(r.net_payable) + '. To change the figures, open the bill. A bill on hold is not approved with this list and comes back in next week\'s list.'),
        h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, hold, 'Hold: do not approve this bill this week'))), field('Reason for the hold', why)),
        actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
      save.onclick = () => run(save, async () => { draw(await PUT('/labour/payment-rows/' + r.id, { hold: hold.checked, hold_reason: why.value })); box.close(); }, 'Saved');
    };
    const less = (r) => r.sd_amount + r.tds_amount + r.recovery_amount + r.debit_amount;
    const billColumns = [
      { key: 'vendor', label: 'Vendor', render: (r) => [h('strong', null, r.vendor), h('div', { class: 'muted small' }, r.work_head + ' · ' + r.number)] },
      { key: 'bill_number', label: 'Bill', render: (r) => [h('a', { href: '#/labour/bills/' + r.bill_id, onclick: (e) => e.stopPropagation() }, r.bill_number),
        h('div', { class: 'muted small' }, r.period_from ? fdate(r.period_from) + ' to ' + fdate(r.period_to) : ''), r.problem ? h('div', { class: 'small', style: 'color:#b3402f' }, r.problem) : null] },
      { key: 'man_days', label: 'Daily wage', cls: 'num', render: (r) => [n(r.man_days) + ' man-days', r.ot_hours ? h('div', { class: 'muted small' }, n(r.ot_hours) + ' h overtime') : null] },
      { key: 'gross_amount', label: 'Bill value', cls: 'num', render: (r) => inr(r.gross_amount) },
      { key: 'less', label: 'Less', cls: 'num', sortable: false, render: (r) => (less(r) ? [inr(less(r)), h('div', { class: 'muted small' },
        [r.sd_amount ? 'SD ' + inr(r.sd_amount) : null, r.tds_amount ? 'TDS ' + inr(r.tds_amount) : null, r.recovery_amount ? 'advance ' + inr(r.recovery_amount) : null, r.debit_amount ? 'debits ' + inr(r.debit_amount) : null].filter(Boolean).join(' · '))] : '') },
      { key: 'payable', label: 'To pay', cls: 'num', render: (r) => [r.hold ? h('span', { class: 'badge warn' }, 'Hold') : h('strong', null, inr(r.payable)), r.hold_reason ? h('div', { class: 'muted small' }, r.hold_reason) : null] },
      p.status === 'approved' ? { key: 'pay_status_name', label: 'Payment', render: (r) => (r.pay_status ? [h('span', { class: 'badge ' + ({ unpaid: 'info', part: 'warn', paid: 'success' }[r.pay_status] || 'neutral') }, r.pay_status_name),
        r.pay_status === 'paid' || r.pay_status === 'part' ? h('div', { class: 'muted small' }, inr(r.paid_amount) + (r.pay_date ? ' · ' + fdate(r.pay_date) : '')) : null] : (r.pay_status_name || '')) } : null,
      edit ? { key: 'edit', label: '', sortable: false, render: (r) => h('button', { class: 'btn sm', onclick: (e) => { e.stopPropagation(); holdEdit(r); } }, r.hold ? 'Release' : 'Hold') } : null].filter(Boolean);
    const advRows = p.rows.filter((r) => r.kind !== 'bill'), billRows = p.rows.filter((r) => r.kind === 'bill');
    const buttons = [
      p.can.documents ? h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => openFile('/api/labour/payments/' + p.id + '/pdf')) }, icon('file', 15), 'PDF') : null,
      p.can.documents ? h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => openFile('/api/labour/payments/' + p.id + '/excel', 'Payment-list-' + p.number.replace(/\//g, '-') + '.xlsx')) }, icon('download', 15), 'Excel') : null,
      p.can.discard ? h('button', { class: 'btn', onclick: async () => { if (await confirmBox({ title: 'Discard ' + p.number + '?', text: 'The draft is removed. A new list can then be generated for the period.', confirm: 'Discard', danger: true }))
        run(null, async () => { await DEL('/labour/payments/' + p.id); location.hash = '#/labour/payments'; }, 'Discarded'); } }, 'Discard') : null,
      p.can.regenerate ? h('button', { class: 'btn', onclick: async (e) => { const b = e.currentTarget; if (await confirmBox({ title: 'Regenerate from attendance?', text: 'Every amount, remark and hold typed into this draft is replaced.', confirm: 'Regenerate' })) act(b, '/labour/payments/' + p.id + '/regenerate', {}, 'Regenerated'); } }, 'Regenerate') : null,
      p.can.return ? h('button', { class: 'btn', onclick: async () => { const why = await askRemarks({ title: 'Return ' + p.number + ' to the project manager?', label: 'What to change', confirm: 'Return' }); if (why) act(null, '/labour/payments/' + p.id + '/return', { remarks: why }, 'Returned'); } }, 'Return') : null,
      p.can.pm_approve ? h('button', { class: 'btn primary', onclick: async (e) => { const b = e.currentTarget; const c = await askRemarks({ title: 'Approve ' + p.number, label: 'Comment', required: false, confirm: 'Approve' }); if (c !== null) act(b, '/labour/payments/' + p.id + '/pm-approve', { remarks: c }, 'Approved. It now goes for final approval.'); } }, icon('check', 15), 'Approve as project manager') : null,
      p.can.final_approve ? h('button', { class: 'btn primary', onclick: async (e) => { const b = e.currentTarget; const c = await askRemarks({ title: 'Final approval of ' + p.number + '?', label: 'Comment', required: false, confirm: 'Approve', hint: inr(p.list_total) + ' to ' + p.rows.filter((r) => r.payable > 0).length + ' vendors. After this the list cannot be edited and goes to Accounts.' }); if (c !== null) act(b, '/labour/payments/' + p.id + '/approve', { remarks: c }, 'Approved'); } }, icon('check', 15), 'Final approval') : null];
    mount(view, h('a', { class: 'back', href: '#/labour/payments' }, 'All payment lists'),
      pageHead(p.number, p.project_code + ' · ' + p.project_name + ' · ' + fdate(p.period_from) + ' to ' + fdate(p.period_to), buttons),
      h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:14px' },
        h('div', { style: 'display:flex;gap:14px;align-items:center;flex-wrap:wrap' }, statusBadge(p), h('strong', null, 'To pay: ' + inr(p.list_total)), paidBadge(p),
          billRows.length ? h('span', null, 'Advances ' + inr(p.advance_total) + ' · Weekly bills ' + inr(p.bill_total)) : null, h('span', { class: 'muted small' }, p.working_days + ' working days a week')),
        h('div', { class: 'muted small', style: 'margin-top:8px' }, 'Prepared by ' + (p.created_by_name || '') + (p.pm_approved_by_name ? ' · PM: ' + p.pm_approved_by_name + ', ' + fdatetime(p.pm_approved_at) : '')
          + (p.approved_by_name ? ' · Final: ' + p.approved_by_name + ', ' + fdatetime(p.approved_at) : ''))),
      p.last_remarks && p.status === 'draft' ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'Returned: '), p.last_remarks)) : null,
      p.unapproved_days.length ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'Not approved yet: '), p.unapproved_days.map(fdate).join(', '),
        '. Labour on these days is not in the list. Approve the DLR and regenerate, or it is paid in the next list.')) : null,
      !p.rows.length ? section('Vendors', empty('No vendor has approved attendance in this period', 'Approve the daily labour reports of the period, then regenerate.')) : null,
      advRows.length ? section('Advances' + (billRows.length ? ' (' + inr(p.advance_total) + ')' : ''), listTable({ columns, rows: advRows, searchKeys: ['vendor', 'number'] }),
        h('p', { class: 'muted small', style: 'margin-top:8px' }, 'Recommended = man-days / working days a week x weekly advance per person, rounded to Rs. 100. "Weeks, no bill" is counted from the start of the work order until RA bills are in use.')) : null,
      billRows.length ? section('Weekly bills of daily-wage vendors (' + inr(p.bill_total) + ')', listTable({ columns: billColumns, rows: billRows, searchKeys: ['vendor', 'number', 'bill_number'], onRow: (r) => { location.hash = '#/labour/bills/' + r.bill_id; } }),
        h('p', { class: 'muted small', style: 'margin-top:8px' }, 'Each bill is made from the daily-wage man-days and overtime in the approved daily labour reports, at the work order\'s rates. Approving this list approves these bills; they are then paid as bills, by their bill number.')) : null,
      section('History', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, p.history.map((x) => h('tr', null, h('td', null, x.action), h('td', null, x.actor), h('td', null, fdatetime(x.at)), h('td', null, x.remarks || ''))))))));
  };
  const refresh = async () => draw(await GET('/labour/payments/' + id));
  await refresh();
  return view;
}

// ---------------------------------------------------------------- the advance ledger of a work order (shown on the work order page)
export async function ledgerCard(wo, done) {
  if (!(L.status.can && L.status.can.pay)) return null;
  let d;
  try { d = await GET('/labour/work-orders/' + wo.id + '/advances'); } catch (e) { return null; }
  return section('Advance ledger',
    h('p', { class: 'muted' }, 'Paid ' + inr(d.paid_to_date) + ' of ' + inr(d.wo_value) + (d.paid_pct != null ? ' (' + d.paid_pct + '%)' : '') + ' · Recovered ' + inr(d.recovered_amount) + ' · Outstanding ' + inr(d.advance_outstanding)
      + (d.committed > d.paid_to_date ? ' · Approved, not yet paid ' + inr(d.committed - d.paid_to_date) : '')),
    d.advances.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Reference'), h('th', null, 'Type'), h('th', null, 'For'), h('th', { class: 'num' }, 'Approved'), h('th', { class: 'num' }, 'Paid'), h('th', { class: 'num' }, 'Recovered'), h('th', null, 'Status'))),
      h('tbody', null, d.advances.map((a) => h('tr', null, h('td', null, a.list_id ? h('a', { href: listHref(a.list_id) }, a.reference) : h('strong', null, a.reference)), h('td', null, a.kind_name), h('td', null, a.reason || ''),
        h('td', { class: 'num' }, a.status === 'requested' || a.status === 'rejected' ? h('span', { class: 'muted' }, inr(a.amount)) : inr(a.amount)), h('td', { class: 'num' }, a.paid_amount == null ? '' : inr(a.paid_amount)),
        h('td', { class: 'num' }, inr(a.recovered_amount)), h('td', null, advBadge(a), a.status === 'paid' ? h('div', { class: 'muted small' }, fdate(a.pay_date) + ' · ' + a.pay_ref) : null))))))
      : h('p', { class: 'muted' }, 'No advances on this work order yet.'),
    d.can_request ? h('button', { class: 'btn sm', style: 'margin-top:10px', onclick: () => advanceDialog({ id: wo.id, number: wo.number, vendor: wo.vendor }, done) }, 'Request an advance') : null);
}
