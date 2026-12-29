// RA bills and security deposit: every bill, one bill with its three parts and computation, the measurement
// book, SD releases, and the bills of one work order (shown on the work order page).
import { h, mount, GET, POST, PUT, DEL, api, run, toast, icon, inr, num, fdate, fdatetime, modal, field, select, section, pageHead, kv, empty, listTable, askRemarks, confirmBox, session } from '../lib.js';
import { L } from './state.js';

// the values of one column, for a filter's choices
const uniq = (rows, key) => [...new Set(rows.map((r) => r[key]).filter((v) => v != null && v !== ''))].sort().map((c) => [c, c]);

export const billRoutes = [['/labour/bills', home], ['/labour/bills/:id', one]];

const TONE = { draft: 'neutral', submitted: 'warn', certified: 'warn', approved: 'success' };
const PAY_TONE = { unpaid: 'info', part: 'warn', paid: 'success', none: 'neutral', owed: 'danger' };
const REL_TONE = { requested: 'warn', approved: 'info', rejected: 'neutral', paid: 'success' };
const statusBadge = (b) => [h('span', { class: 'badge ' + (TONE[b.status] || 'neutral') }, b.status_name),
  b.pay_status ? h('span', { class: 'badge ' + PAY_TONE[b.pay_status], style: 'margin-left:6px' }, b.pay_status_name) : null];
const today = () => new Date(Date.now() + 19800000).toISOString().slice(0, 10);
const billHref = (id) => '#/labour/bills/' + id;
const woHref = (id) => '#/labour/work-orders/' + id;
const rupees = (v) => (v < 0 ? '-' + inr(-v) : inr(v));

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

// One SD release in full: what was asked and why, and the security deposit position of its work order.
async function releaseDialog(r, d, done) {
  let pos = null;
  try { pos = await GET('/labour/work-orders/' + r.wo_id + '/bills'); } catch (e) { /* the request alone is shown */ }
  const row = (k, v) => (v == null || v === '' ? null : h('tr', null, h('td', { class: 'muted', style: 'width:42%' }, k), h('td', null, v)));
  const box = modal({ title: r.reference + ' · ' + inr(r.amount) + ' to ' + r.vendor, wide: true, body: h('div', null,
    h('table', { class: 'table' }, h('tbody', null, row('Status', h('span', { class: 'badge ' + REL_TONE[r.status] }, r.status_name)), row('Work order', r.wo_number), row('Reason', r.reason),
      row('Asked by', (r.requested_by_name || '') + (r.requested_at ? ', ' + fdatetime(r.requested_at) : '')), row('Decided by', r.decided_by_name ? r.decided_by_name + ', ' + fdatetime(r.decided_at) : null),
      row('Decision remarks', r.decision_remarks), row('Paid', r.status === 'paid' ? inr(r.paid_amount) + ' on ' + fdate(r.pay_date) + ' · ' + r.pay_ref : null))),
    pos ? [h('h3', { style: 'margin:14px 0 6px' }, 'Security deposit on ' + r.wo_number),
      h('table', { class: 'table' }, h('tbody', null, row('Held from bills', inr(pos.sd_held)), row('Released so far', inr(pos.sd_released)), row('Still held', inr(pos.sd_outstanding)),
        row('Bills on this work order', String(pos.bills.length))))] : null),
    actions: [h('a', { class: 'btn', href: woHref(r.wo_id), onclick: () => box.close() }, 'Open the work order'),
      d.can.final && r.status === 'requested' ? h('button', { class: 'btn', onclick: async () => { const why = await askRemarks({ title: 'Reject ' + r.reference + '?', label: 'Why', confirm: 'Reject', danger: true });
        if (why) run(null, async () => { await POST('/labour/sd-releases/' + r.id + '/reject', { remarks: why }); box.close(); await done(); }, 'Rejected'); } }, 'Reject') : null,
      d.can.final && r.status === 'requested' ? h('button', { class: 'btn primary', onclick: (e) => run(e.currentTarget, async () => { await POST('/labour/sd-releases/' + r.id + '/approve', {}); box.close(); await done(); }, 'Approved') }, 'Approve') : null,
      h('button', { class: 'btn', onclick: () => box.close() }, 'Close')] });
}

// The attendance behind the daily-wage and overtime lines: which approved daily labour reports, which dates, how many workers.
function backupCard(b) {
  const k = b.backup;
  if (!k || !k.rows.length) return null;
  const billed = b.lines.filter((l) => !l.typed);
  const md = billed.filter((l) => l.basis === 'nmr').reduce((n, l) => n + l.quantity, 0), ot = billed.filter((l) => l.basis === 'nmr_ot').reduce((n, l) => n + l.quantity, 0);
  const differs = Math.abs(md - k.man_days) > 0.001 || Math.abs(ot - k.ot_hours) > 0.001;
  const days = [...new Set(k.rows.map((r) => r.day))];
  const card = section('Attendance behind this bill',
    h('p', { class: 'muted' }, 'The daily-wage and overtime quantities above come from these approved daily labour reports: ' + days.length + (days.length === 1 ? ' day, ' : ' days, ')
      + num(k.man_days) + ' man-days' + (k.ot_hours ? ' and ' + num(k.ot_hours) + ' overtime hours' : '') + '. Open a date to see the full report of that day.'),
    differs ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'The bill is for less than the reports show. '),
      'Reports: ' + num(k.man_days) + ' man-days' + (k.ot_hours ? ', ' + num(k.ot_hours) + ' h overtime' : '') + '. Billed: ' + num(md) + ' man-days' + (ot || k.ot_hours ? ', ' + num(ot) + ' h overtime' : '') + '. The reason is in the remark on the line.')) : null,
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Date'), h('th', null, 'Category'), h('th', { class: 'num' }, 'Full day'), h('th', { class: 'num' }, 'Half day'), h('th', { class: 'num' }, 'Man-days'),
        h('th', { class: 'num' }, 'Overtime (h)'), h('th', null, 'Used for'), h('th', null, 'Entered by'), h('th', null, 'Confirmed by'))),
      h('tbody', null, k.rows.map((r) => h('tr', null,
        h('td', null, h('a', { href: '#/labour/dlr/' + r.site_id + '/' + r.day }, fdate(r.day)), r.revision_no ? h('span', { class: 'muted small' }, ' R' + r.revision_no) : null),
        h('td', null, r.category), h('td', { class: 'num' }, r.full_day || ''), h('td', { class: 'num' }, r.half_day || ''), h('td', { class: 'num' }, h('strong', null, num(r.man_days))),
        h('td', { class: 'num' }, r.ot_hours ? num(r.ot_hours) : ''), h('td', null, r.purpose || ''), h('td', null, r.entered_by_name || ''), h('td', null, r.confirmed_by_name || ''))),
        k.by_category.map((c) => h('tr', { style: 'background:#fcfbfa' }, h('td', null, h('strong', null, 'Total')), h('td', null, h('strong', null, c.category)), h('td', null, ''), h('td', null, ''),
          h('td', { class: 'num' }, h('strong', null, num(c.man_days))), h('td', { class: 'num' }, c.ot_hours ? h('strong', null, num(c.ot_hours)) : ''), h('td', null, c.days + (c.days === 1 ? ' day' : ' days')), h('td', null, ''), h('td', null, '')))))));
  card.id = 'bill-backup';
  return card;
}

// ---------------------------------------------------------------- all bills and SD releases
async function home() {
  const view = h('div');
  const draw = (d) => {
    const toPay = d.bills.filter((b) => b.pay_status === 'unpaid' || b.pay_status === 'part');
    const relWait = d.sd_releases.filter((r) => r.status === 'requested'), relPay = d.sd_releases.filter((r) => r.status === 'approved');
    const billCols = [{ key: 'number', label: 'Bill', render: (b) => [h('strong', null, b.number), b.is_final ? h('span', { class: 'badge neutral', style: 'margin-left:6px' }, 'Final') : null] },
      { key: 'vendor', label: 'Vendor', render: (b) => [b.vendor, h('div', { class: 'muted small' }, b.project_code)] },
      { key: 'period_to', label: 'Period', render: (b) => fdate(b.period_from) + ' to ' + fdate(b.period_to) },
      { key: 'gross_amount', label: 'Work this bill', cls: 'num', render: (b) => rupees(b.gross_amount) }, { key: 'net_payable', label: 'Net payable', cls: 'num', render: (b) => (b.net_payable < 0 ? ['Vendor owes', h('br'), inr(-b.net_payable)] : rupees(b.net_payable)) },
      { key: 'status_name', label: 'Status', render: statusBadge }];
    const relCols = (actions) => [{ key: 'reference', label: 'Reference', render: (r) => h('strong', null, r.reference) }, { key: 'vendor', label: 'Vendor', render: (r) => [r.vendor, h('div', { class: 'muted small' }, r.wo_number)] },
      { key: 'reason', label: 'Reason', sortable: false }, { key: 'amount', label: 'Amount', cls: 'num', render: (r) => inr(r.amount) },
      { key: 'status_name', label: 'Status', render: (r) => [h('span', { class: 'badge ' + REL_TONE[r.status] }, r.status_name), r.status === 'paid' ? h('div', { class: 'muted small' }, fdate(r.pay_date) + ' · ' + r.pay_ref) : null,
        r.status === 'rejected' && r.decision_remarks ? h('div', { class: 'muted small' }, r.decision_remarks) : null] },
      actions ? { key: 'act', label: '', sortable: false, render: actions } : null].filter(Boolean);
    const decide = (r) => (d.can.final ? h('div', { style: 'display:flex;gap:6px' },
      h('button', { class: 'btn sm primary', onclick: (e) => { e.stopPropagation(); run(e.currentTarget, async () => { await POST('/labour/sd-releases/' + r.id + '/approve', {}); await refresh(); }, 'Approved'); } }, 'Approve'),
      h('button', { class: 'btn sm', onclick: async (e) => { e.stopPropagation(); const why = await askRemarks({ title: 'Reject ' + r.reference + '?', label: 'Why', confirm: 'Reject', danger: true });
        if (why) run(null, async () => { await POST('/labour/sd-releases/' + r.id + '/reject', { remarks: why }); await refresh(); }, 'Rejected'); } }, 'Reject')) : '');
    const payRel = (r) => (d.can.mark_paid ? h('button', { class: 'btn sm primary', onclick: (e) => { e.stopPropagation(); paidDialog('SD release ' + r.reference, r.amount, false, (body) => POST('/labour/sd-releases/' + r.id + '/paid', body), refresh); } }, 'Mark paid') : '');
    const newBill = d.work_orders.length ? h('button', { class: 'btn primary', onclick: () => newBillDialog(d.work_orders) }, icon('plus', 16), 'New bill') : null;
    mount(view, pageHead('RA bills', 'Running account bills of labour vendors, and the security deposit held from them.', newBill),
      relWait.length ? section('SD releases waiting for approval (' + relWait.length + ')', listTable({ columns: relCols(decide), rows: relWait, searchKeys: ['reference', 'vendor'], onRow: (r) => releaseDialog(r, d, refresh) })) : null,
      toPay.length ? section('Approved bills to be paid (' + toPay.length + ')', h('p', { class: 'muted' }, 'Still to pay: ' + inr(toPay.reduce((s, b) => s + b.net_payable - b.paid_amount, 0)) + '.'),
        listTable({ columns: billCols, rows: toPay, searchKeys: ['number', 'vendor'], onRow: (b) => { location.hash = billHref(b.id); }, csvName: 'labour-bills-to-pay' })) : null,
      relPay.length ? section('SD releases to be paid (' + relPay.length + ')', listTable({ columns: relCols(payRel), rows: relPay, searchKeys: ['reference', 'vendor'], onRow: (r) => releaseDialog(r, d, refresh) })) : null,
      section('All bills', d.bills.length ? listTable({ columns: billCols, rows: d.bills, searchKeys: ['number', 'vendor', 'project_code'], onRow: (b) => { location.hash = billHref(b.id); }, csvName: 'labour-bills', filterKey: 'labour-bills', dateKey: 'period_to', dateLabel: 'Period ending in',
        filters: [{ key: 'project_code', label: 'All projects', options: uniq(d.bills, 'project_code') }, { key: 'vendor', label: 'All vendors', options: uniq(d.bills, 'vendor') },
          { key: 'wo_number', label: 'All work orders', options: uniq(d.bills, 'wo_number') }, { key: 'status_name', label: 'All statuses', options: uniq(d.bills, 'status_name') },
          { key: 'pay_status_name', label: 'Any payment', options: uniq(d.bills, 'pay_status_name') }] })
        : empty('No bills yet', d.work_orders.length ? 'Start the first bill of a work order with New bill.' : 'The QS or project manager prepares a bill on an active work order.')),
      d.sd_releases.length ? section('All SD releases', listTable({ columns: relCols(null), rows: d.sd_releases, searchKeys: ['reference', 'vendor', 'wo_number'], onRow: (r) => releaseDialog(r, d, refresh), filterKey: 'labour-sdr',
        filters: [{ key: 'vendor', label: 'All vendors', options: uniq(d.sd_releases, 'vendor') }, { key: 'wo_number', label: 'All work orders', options: uniq(d.sd_releases, 'wo_number') },
          { key: 'status_name', label: 'All statuses', options: uniq(d.sd_releases, 'status_name') }] })) : null);
  };
  const refresh = async () => draw(await GET('/labour/bills'));
  await refresh();
  return view;
}

async function newBillDialog(orders, fixed) {
  const pick = select(orders.map((w) => [w.id, w.number + ' · ' + w.vendor + (w.project_code ? ' · ' + w.project_code : '')]), orders[0].id, { disabled: !!fixed });
  const until = h('input', { type: 'date', max: today(), value: today() }), final = h('input', { type: 'checkbox' });
  const info = h('div'), go = h('button', { class: 'btn primary' }, 'Start the bill');
  const load = async () => {
    const s = await GET('/labour/work-orders/' + pick.value + '/bills');
    go.disabled = !s.can_create; until.min = s.period_from || '';
    mount(info, s.cannot_create_reason ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, s.cannot_create_reason))
      : h('p', null, 'This will be ', h('b', null, s.next_number), ', for the period from ', h('b', null, fdate(s.period_from)), '. Its lines are filled from the work order and the approved daily labour reports.'));
  };
  pick.onchange = () => load().catch((e) => toast(e.message, 'err'));
  const box = modal({ title: 'New RA bill', body: h('div', null, h('div', { class: 'form-grid' }, field('Work order', pick, { required: true }), field('Period ends on', until, { required: true })),
    h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, final, 'This is the final bill of the work order'))), info),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), go] });
  go.onclick = () => run(go, async () => { const b = await POST('/labour/bills', { wo_id: pick.value, period_to: until.value, is_final: final.checked }); box.close(); location.hash = billHref(b.id); }, 'Bill started');
  await load();
}

function paidDialog(title, amountDue, editable, send, done) {
  const date = h('input', { type: 'date', value: today(), max: today() }), ref = h('input', { maxlength: 120, placeholder: 'UTR or Tally voucher number' });
  const amount = h('input', { type: 'number', min: 0, step: 'any', value: amountDue, disabled: !editable });
  const save = h('button', { class: 'btn primary' }, 'Mark paid');
  const box = modal({ title: 'Paid: ' + title, body: h('div', null, h('p', { class: 'muted' }, 'To be paid ' + inr(amountDue) + '. Record what the bank shows.' + (editable ? ' A smaller amount leaves the bill part paid.' : '')),
    h('div', { class: 'form-grid' }, field('Payment date', date, { required: true }), field('Amount paid (Rs.)', amount, { required: true })), field('Bank or Tally reference', ref, { required: true })),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => { await send({ pay_date: date.value, pay_ref: ref.value, paid_amount: amount.value }); box.close(); await done(); }, 'Marked paid');
}

// ---------------------------------------------------------------- one bill
async function one({ id }) {
  const view = h('div');
  const act = (btn, action, body, msg) => run(btn, async () => { draw(await POST('/labour/bills/' + id + '/' + action, body || {})); }, msg);
  const draw = (b) => {
    const edit = b.can.edit;
    const c = b.computation, pos = b.position;
    const inputs = [];                                     // what is sent on Save
    const qty = (line) => { const i = h('input', { type: 'number', step: 'any', value: line.quantity || '', placeholder: '0', style: 'width:110px;text-align:right', disabled: !edit }); return i; };
    const partA = b.lines.map((l) => {
      const q = qty(l), note = h('input', { value: l.note || '', maxlength: 300, placeholder: l.typed ? 'Remark' : 'Why less than the reports', style: 'min-width:140px', disabled: !edit });
      inputs.push({ id: l.id, q, note });
      return h('tr', null, h('td', null, h('strong', null, l.description), l.typed ? null : h('div', { class: 'muted small' }, 'From approved daily labour reports: ' + num(l.quantity_available) + ' ' + l.unit + ' not yet billed'),
        !l.typed && l.quantity_available > 0 && b.backup && b.backup.rows.length ? h('div', { class: 'small' }, h('a', { href: '#', onclick: (e) => { e.preventDefault(); const t = document.getElementById('bill-backup'); if (t) t.scrollIntoView({ behavior: 'smooth' }); } }, 'See the attendance behind this')) : null,
        edit ? h('div', { style: 'margin-top:4px' }, note) : (l.note ? h('div', { class: 'muted small' }, l.note) : null)),
      h('td', null, l.unit), h('td', { class: 'num' }, l.wo_quantity == null ? '' : num(l.wo_quantity)), h('td', { class: 'num' }, inr(l.rate)), h('td', { class: 'num' }, num(l.previous_quantity)),
      h('td', { class: 'num' }, edit ? q : h('strong', null, num(l.quantity))), h('td', { class: 'num' }, num(l.cumulative_quantity)), h('td', { class: 'num' }, l.balance_quantity == null ? '' : num(l.balance_quantity)),
      h('td', { class: 'num' }, h('strong', null, rupees(l.amount)), h('div', { class: 'muted small' }, 'cum. ' + rupees(l.cumulative_amount))));
    });
    // Part B and debits: small editable lists
    const extras = [], debits = [];
    const exBody = h('tbody'), dbBody = h('tbody');
    const addExtra = (x) => { const r = { d: h('input', { value: x ? x.description : '', maxlength: 300 }), u: h('input', { value: x ? x.unit || '' : '', maxlength: 30, style: 'width:70px' }),
      q: h('input', { type: 'number', step: 'any', min: 0, value: x ? x.quantity : '', style: 'width:90px' }), r: h('input', { type: 'number', step: 'any', min: 0, value: x ? x.rate : '', style: 'width:100px' }),
      n: h('input', { value: x ? x.note || '' : '', maxlength: 300, placeholder: 'Why this is outside the work order' }) };
      r.tr = h('tr', null, h('td', null, r.d), h('td', null, r.u), h('td', null, r.q), h('td', null, r.r), h('td', null, r.n), h('td', null, h('button', { class: 'icon-btn', type: 'button', onclick: () => { extras.splice(extras.indexOf(r), 1); r.tr.remove(); } }, icon('trash', 15))));
      extras.push(r); exBody.append(r.tr); };
    const addDebit = (x) => { const r = { c: select(b.debit_categories, x ? x.category : b.debit_categories[0][0]), a: h('input', { type: 'number', step: 'any', min: 0, value: x ? x.amount : '', style: 'width:110px' }),
      n: h('input', { value: x ? x.note || '' : '', maxlength: 300, placeholder: 'Remark' }) };
      r.tr = h('tr', null, h('td', null, r.c), h('td', null, r.a), h('td', null, r.n), h('td', null, h('button', { class: 'icon-btn', type: 'button', onclick: () => { debits.splice(debits.indexOf(r), 1); r.tr.remove(); } }, icon('trash', 15))));
      debits.push(r); dbBody.append(r.tr); };
    if (edit) { b.extras.forEach(addExtra); b.debits.forEach(addDebit); }
    const invNo = h('input', { value: b.vendor_invoice_no || '', maxlength: 60, disabled: !edit }), invDate = h('input', { type: 'date', value: b.vendor_invoice_date || '', disabled: !edit });
    const docDate = h('input', { type: 'date', value: b.doc_date, max: b.today, disabled: !edit }), periodTo = h('input', { type: 'date', value: b.period_to, min: b.period_from, max: b.today, disabled: !edit });
    const final = h('input', { type: 'checkbox', checked: b.is_final, disabled: !edit }), remarks = h('textarea', { rows: 2, maxlength: 1000, disabled: !edit }, b.remarks || '');
    const recovery = h('input', { type: 'number', step: 'any', min: 0, value: b.recovery_asked == null ? '' : b.recovery_asked, placeholder: 'All that can be recovered', style: 'width:200px', disabled: !edit });
    const save = h('button', { class: 'btn primary' }, 'Save');
    const lockRecovery = () => { recovery.disabled = !edit || final.checked; if (final.checked) { recovery.value = ''; recovery.placeholder = 'Final bill: everything outstanding'; } else recovery.placeholder = 'All that can be recovered'; };
    final.addEventListener('change', lockRecovery); lockRecovery();
    const body = () => ({ doc_date: docDate.value, period_to: periodTo.value, vendor_invoice_no: invNo.value, vendor_invoice_date: invDate.value, is_final: final.checked, remarks: remarks.value,
      recovery_asked: recovery.value, lines: inputs.map((x) => ({ id: x.id, quantity: x.q.value, note: x.note.value })),
      extras: extras.map((x) => ({ description: x.d.value, unit: x.u.value, quantity: x.q.value, rate: x.r.value, note: x.n.value })),
      debits: debits.map((x) => ({ category: x.c.value, amount: x.a.value, note: x.n.value })) });
    save.onclick = () => run(save, async () => { draw(await PUT('/labour/bills/' + id, body())); }, 'Saved');
    const file = h('input', { type: 'file', accept: '.xlsx,.xls,.csv,.pdf' }), sheetTitle = h('input', { maxlength: 80, placeholder: 'Sheet name, for example Abstract or Tower A', style: 'max-width:260px' });
    const upload = h('button', { class: 'btn', type: 'button' }, icon('upload', 15), 'Attach');
    upload.onclick = () => run(upload, async () => {
      if (!file.files[0]) throw new Error('Choose a file first');
      if (edit) await PUT('/labour/bills/' + id, body());          // the screen is redrawn after the upload: keep what is typed
      const fd = new FormData(); fd.append('file', file.files[0]);
      draw(await api('POST', '/labour/bills/' + id + '/sheets/upload?title=' + encodeURIComponent(sheetTitle.value), fd));
    }, 'Sheet attached');
    const line = (code, label, value, strong) => h('tr', null, h('td', { style: 'width:28px' }, code), h('td', null, label), h('td', { class: 'num' }, strong ? h('strong', null, value) : value));
    const buttons = [
      h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => openFile('/api/labour/bills/' + id + '/pdf')) }, icon('file', 15), 'PDF'),
      b.can.delete ? h('button', { class: 'btn danger', onclick: async () => { if (await confirmBox({ title: 'Delete this draft bill?', text: 'It was never submitted, so it is removed with its sheets.', confirm: 'Delete', danger: true }))
        run(null, async () => { await DEL('/labour/bills/' + id); location.hash = woHref(b.wo_id); }, 'Deleted'); } }, 'Delete draft') : null,
      b.can.return ? h('button', { class: 'btn', onclick: async () => { const why = await askRemarks({ title: 'Return ' + b.number + '?', label: 'What to change', confirm: 'Return' }); if (why) act(null, 'return', { remarks: why }, 'Returned'); } }, 'Return') : null,
      edit ? save : null,
      b.can.submit ? h('button', { class: 'btn primary', onclick: (e) => { const btn = e.currentTarget; run(btn, async () => { await PUT('/labour/bills/' + id, body()); draw(await POST('/labour/bills/' + id + '/submit', {})); }, 'Submitted to the project manager'); } }, 'Save and submit') : null,
      b.can.certify ? h('button', { class: 'btn primary', onclick: (e) => act(e.currentTarget, 'certify', {}, 'Certified. It now goes for final approval.') }, icon('check', 15), 'Certify') : null,
      b.can.approve ? h('button', { class: 'btn primary', onclick: async (e) => { const btn = e.currentTarget; if (await confirmBox({ title: 'Approve ' + b.number + '?', text: 'Net payable ' + rupees(c.net_payable) + '. After this the bill cannot be edited: advances are recovered and the security deposit is retained.', confirm: 'Approve' })) act(btn, 'approve', {}, 'Approved'); } }, icon('check', 15), 'Approve') : null,
      b.can.mark_paid ? h('button', { class: 'btn primary', onclick: () => paidDialog(b.number, b.net_payable - b.paid_amount, true, (x) => POST('/labour/bills/' + id + '/paid', x), refresh) }, 'Record payment') : null];
    mount(view, h('a', { class: 'back', href: woHref(b.wo_id) }, b.wo_number),
      pageHead(b.number + (b.is_final ? ' (final)' : ''), b.vendor + ' · ' + b.project_code + ' · ' + fdate(b.period_from) + ' to ' + fdate(b.period_to), buttons),
      h('div', { class: 'card', style: 'padding:14px 16px;margin-bottom:14px' },
        h('div', { style: 'display:flex;gap:14px;align-items:center;flex-wrap:wrap' }, statusBadge(b), h('strong', null, (c.net_payable < 0 ? 'Recoverable from the vendor: ' : 'Net payable: ') + inr(Math.abs(c.net_payable))),
          b.paid_amount ? h('span', { class: 'muted' }, 'Paid ' + inr(b.paid_amount) + (b.pay_ref ? ' · ' + fdate(b.pay_date) + ' · ' + b.pay_ref : '')) : null),
        h('div', { class: 'muted small', style: 'margin-top:8px' }, 'Prepared by ' + (b.created_by_name || '') + (b.certified_by_name ? ' · Certified: ' + b.certified_by_name + ', ' + fdatetime(b.certified_at) : '')
          + (b.approved_by_name ? ' · Approved: ' + b.approved_by_name + ', ' + fdatetime(b.approved_at) : ''))),
      b.weekly_list ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'Part of weekly payment list ', h('a', { href: '#/labour/payments/' + b.weekly_list.id }, b.weekly_list.number), '. '),
        'It is submitted, certified and approved with the list.' + (b.dlr_only ? ' It is made from the daily labour reports, so no measurement sheet is needed.' : ' A measured quantity or an extra item is on it, so it needs a measurement sheet.'))) : null,
      b.last_remarks && b.status === 'draft' ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'Returned: '), b.last_remarks)) : null,
      c.problem ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, c.problem)) : null,
      section('Bill', h('div', { class: 'form-grid' }, field('Bill date', docDate, { required: true }), field('Period to', periodTo, { required: true, hint: 'From ' + fdate(b.period_from) + '.' }),
        field('Vendor invoice number', invNo, { required: b.gst_registered }), field('Vendor invoice date', invDate, { required: b.gst_registered })),
        h('div', { class: 'field' }, h('span', null, h('span', { style: 'display:inline-flex;gap:8px;align-items:center' }, final, 'Final bill of this work order')),
          h('small', null, 'Approving a final bill closes the work order. All advance outstanding is then recovered, even if the vendor ends up owing money.')),
        field('Remarks', remarks)),
      section('Part A: work order items', h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
        h('thead', null, h('tr', null, h('th', null, 'Item'), h('th', null, 'Unit'), h('th', { class: 'num' }, 'Work order qty'), h('th', { class: 'num' }, 'Rate'), h('th', { class: 'num' }, 'Till previous'),
          h('th', { class: 'num' }, 'This bill'), h('th', { class: 'num' }, 'Cumulative'), h('th', { class: 'num' }, 'Balance'), h('th', { class: 'num' }, 'Amount'))), h('tbody', null, partA))),
        h('p', { class: 'muted small', style: 'margin-top:8px' }, 'Piece rate: type the quantity measured for this bill (a negative figure corrects an earlier over-measurement). Daily wage and overtime come from the approved daily labour reports and can only be reduced, with a remark.')),
      backupCard(b),
      edit || b.extras.length ? section('Part B: extra items', edit
        ? [h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Description'), h('th', null, 'Unit'), h('th', null, 'Quantity'), h('th', null, 'Rate (Rs.)'), h('th', null, 'Reason'), h('th'))), exBody),
          h('button', { class: 'btn sm', type: 'button', style: 'margin-top:10px', onclick: () => addExtra(null) }, icon('plus', 15), 'Add an extra item')]
        : h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, b.extras.map((x) => h('tr', { style: 'background:rgba(240,180,0,.08)' }, h('td', null, h('strong', null, x.description), h('div', { class: 'muted small' }, x.note || '')),
          h('td', null, num(x.quantity) + ' ' + (x.unit || '')), h('td', { class: 'num' }, inr(x.rate)), h('td', { class: 'num' }, h('strong', null, inr(x.amount))))))))) : null,
      b.rate_differences.length ? section('Part C: rate difference', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, b.rate_differences.map((x) => h('tr', null,
        h('td', null, h('strong', null, x.description), h('div', { class: 'muted small' }, x.note || '')), h('td', null, num(x.quantity) + ' ' + (x.unit || '')), h('td', { class: 'num' }, rupees(x.rate)), h('td', { class: 'num' }, h('strong', null, rupees(x.amount)))))))),
        h('p', { class: 'muted small' }, 'Worked out from a work order revision. Not editable.')) : null,
      edit || b.debits.length ? section('Debit recoveries', edit
        ? [h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Category'), h('th', null, 'Amount (Rs.)'), h('th', null, 'Remark'), h('th'))), dbBody),
          h('button', { class: 'btn sm', type: 'button', style: 'margin-top:10px', onclick: () => addDebit(null) }, icon('plus', 15), 'Add a debit')]
        : h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, b.debits.map((x) => h('tr', null, h('td', null, x.category_name), h('td', null, x.note), h('td', { class: 'num' }, inr(x.amount)))))))) : null,
      section('Bill computation', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null,
        line('A', 'Gross value of work this bill', rupees(c.gross_amount)), line('B', 'GST ' + num(c.gst_rate) + '%', inr(c.gst_amount)), line('C', 'Bill total (A + B)', rupees(c.bill_total), true),
        line('D', 'Security deposit retained, ' + num(c.sd_pct) + '%', rupees(c.sd_amount)), line('E', 'TDS, ' + num(c.tds_rate) + '%', rupees(c.tds_amount)),
        line('F', ['Advance recovered', edit ? h('div', { style: 'margin-top:6px' }, recovery, h('div', { class: 'muted small' }, 'Leave empty to recover all that can be: ' + inr(c.recovery_max) + ' of ' + inr(pos.advance_outstanding) + ' outstanding.')) : null], inr(c.recovery_amount)),
        line('G', 'Debit recoveries', inr(c.debit_amount)), line('', c.net_payable < 0 ? 'Recoverable from the vendor' : 'Net payable (C - D - E - F - G)', inr(Math.abs(c.net_payable)), true)))),
        b.recoveries.length ? h('p', { class: 'muted small', style: 'margin-top:8px' }, 'Recovered from: ' + b.recoveries.map((r) => r.reference + ' ' + inr(r.amount)).join(', ')) : null),
      section('Position of the work order', kv([['Work done till previous bill', rupees(pos.work_previous)], ['Work done this bill', rupees(pos.work_this)], ['Work done, cumulative', h('strong', null, rupees(pos.work_cumulative))],
        ['Advance outstanding after this bill', inr(pos.advance_after)], ['SD held to date', inr(pos.sd_held)], ['SD released', inr(pos.sd_released)], ['SD outstanding', inr(pos.sd_outstanding)]])),
      section('Measurement book', b.sheets.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, b.sheets.map((s) => h('tr', null,
        h('td', null, h('strong', null, s.title), ' V' + s.version, s.current ? h('span', { class: 'badge success', style: 'margin-left:8px' }, 'Current') : null), h('td', null, s.filename),
        h('td', null, (s.uploaded_by_name || '') + ', ' + fdatetime(s.uploaded_at)),
        h('td', null, h('button', { class: 'btn sm', onclick: (e) => run(e.currentTarget, () => openFile('/api/labour/bill-sheets/' + s.id + '/file', s.filename)) }, icon('download', 14), 'Download')))))))
        : h('p', { class: 'muted' }, (b.dlr_only ? 'No sheet attached. This bill is made from the daily labour reports, so none is needed; the attendance behind it is listed above.' : 'No sheet attached yet. A bill cannot be submitted without at least one.')),
        edit ? h('div', { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px' }, sheetTitle, file, upload) : null,
        edit ? h('p', { class: 'muted small', style: 'margin-top:6px' }, 'Excel, CSV or PDF, up to 4 MB. A sheet is never replaced: attaching under the same name makes the next version.') : null),
      section('History', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('tbody', null, b.history.map((x) => h('tr', null, h('td', null, x.action), h('td', null, x.actor), h('td', null, fdatetime(x.at)), h('td', null, x.remarks || ''))))))));
  };
  const refresh = async () => draw(await GET('/labour/bills/' + id));
  await refresh();
  return view;
}

// ---------------------------------------------------------------- the bills and SD of one work order (on the work order page)
export async function billsCard(wo, done) {
  if (!(L.status.can && L.status.can.pay)) return null;
  let d;
  try { d = await GET('/labour/work-orders/' + wo.id + '/bills'); } catch (e) { return null; }
  const release = () => {
    const amount = h('input', { type: 'number', step: 'any', min: 0, value: d.sd_outstanding }), reason = h('input', { maxlength: 300, placeholder: 'For example: defect period over' });
    const go = h('button', { class: 'btn primary' }, 'Send for approval');
    const box = modal({ title: 'Release security deposit: ' + wo.number, body: h('div', null, h('p', { class: 'muted' }, 'Held ' + inr(d.sd_held) + ', released ' + inr(d.sd_released) + ', still held ' + inr(d.sd_outstanding) + '. The Managing Partner approves and Accounts pays.'),
      h('div', { class: 'form-grid' }, field('Amount (Rs.)', amount, { required: true }), field('Reason', reason, { required: true }))),
      actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), go] });
    go.onclick = () => run(go, async () => { await POST('/labour/sd-releases', { wo_id: wo.id, amount: amount.value, reason: reason.value }); box.close(); await done(); }, 'Sent for approval');
  };
  return section('RA bills and security deposit',
    h('p', { class: 'muted' }, 'Security deposit held ' + inr(d.sd_held) + ' · released ' + inr(d.sd_released) + ' · still held ' + inr(d.sd_outstanding)),
    d.bills.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' },
      h('thead', null, h('tr', null, h('th', null, 'Bill'), h('th', null, 'Period'), h('th', { class: 'num' }, 'Work this bill'), h('th', { class: 'num' }, 'Net payable'), h('th', null, 'Status'))),
      h('tbody', null, d.bills.map((b) => h('tr', { style: 'cursor:pointer', onclick: () => { location.hash = billHref(b.id); } }, h('td', null, h('strong', null, b.number), b.is_final ? ' (final)' : ''),
        h('td', null, fdate(b.period_from) + ' to ' + fdate(b.period_to)), h('td', { class: 'num' }, rupees(b.gross_amount)), h('td', { class: 'num' }, b.net_payable < 0 ? 'Vendor owes ' + inr(-b.net_payable) : rupees(b.net_payable)), h('td', null, statusBadge(b)))))))
      : h('p', { class: 'muted' }, 'No bill on this work order yet.'),
    d.sd_releases.length ? h('p', { class: 'small', style: 'margin-top:8px' }, 'SD releases: ' + d.sd_releases.map((r) => r.reference + ' ' + inr(r.amount) + ' (' + r.status_name.toLowerCase() + ')').join('; ')) : null,
    !d.can_create && d.cannot_create_reason && !d.bills.some((b) => b.status !== 'approved') ? h('p', { class: 'muted small' }, d.cannot_create_reason) : null,
    h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap;margin-top:10px' },
      d.can_create ? h('button', { class: 'btn primary sm', onclick: () => newBillDialog([{ id: wo.id, number: wo.number, vendor: wo.vendor }], true) }, icon('plus', 15), 'New bill') : null,
      d.can_request_release ? h('button', { class: 'btn sm', onclick: release }, 'Release security deposit') : null));
}
