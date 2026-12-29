// Payments: the payables queue (everything approved and unpaid, across projects) and the Tally import
// (upload, preview, confirm, payments needing review, the register of payments and the import log).
import { h, mount, GET, POST, api, run, toast, icon, inr, fdate, fdatetime, modal, field, select, section, pageHead, empty, listTable, askRemarks, forgetCache, session } from '../lib.js';

// the values of one column, for a filter's choices
const uniq = (rows, key) => [...new Set(rows.map((r) => r[key]).filter((v) => v != null && v !== ''))].sort().map((c) => [c, c]);

export const tallyRoutes = [['/labour/payables', queue], ['/labour/tally', imports]];

const today = () => new Date(Date.now() + 19800000).toISOString().slice(0, 10);
const TONE = { matched: 'success', review: 'warn', not_labour: 'neutral', rolled_back: 'neutral' };

async function download(path, name) {
  const res = await fetch(path, { headers: { Authorization: 'Bearer ' + session.token } });
  if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.detail || 'The file could not be made'); }
  const url = URL.createObjectURL(await res.blob());
  const a = h('a', { href: url, download: name }); document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
const stat = (label, value, sub, href, alert) => h(href ? 'a' : 'div', { class: 'stat' + (alert ? ' alert' : ''), href: href || null },
  h('div', { class: 'label' }, label), h('div', { class: 'value' }, value), sub ? h('div', { class: 'sub' }, sub) : null);

// ---------------------------------------------------------------- payables queue
async function queue() {
  const view = h('div');
  const draw = (d) => {
    d.rows.forEach((r) => { r._age = r.age_days == null || r.age_days <= 7 ? 'Up to 7 days' : (r.age_days <= 15 ? '8 to 15 days' : (r.age_days <= 30 ? '16 to 30 days' : 'More than 30 days')); });
    const bank = (r) => (r.bank_account_no ? [h('div', null, r.bank_account_name || ''), h('div', { class: 'muted small' }, r.bank_account_no + ' · ' + (r.bank_ifsc || '') + (r.bank_name ? ' · ' + r.bank_name : ''))]
      : h('span', { class: 'muted' }, 'Bank details not set'));
    const cols = [{ key: 'reference', label: 'MIS reference', render: (r) => [h('strong', null, r.reference), h('div', { class: 'muted small' }, r.type_name + (r.part_paid ? ' · part paid' : ''))] },
      { key: 'vendor', label: 'Vendor', render: (r) => [r.vendor, h('div', { class: 'muted small' }, r.tally_ledger_name ? 'Tally: ' + r.tally_ledger_name : 'No Tally ledger name')] },
      { key: 'project_code', label: 'Project', render: (r) => [r.project_code, h('div', { class: 'muted small' }, r.wo_number)] },
      { key: 'amount', label: 'To pay', cls: 'num', render: (r) => inr(r.amount) },
      { key: 'age_days', label: 'Waiting', cls: 'num', render: (r) => (r.age_days == null ? '' : r.age_days === 0 ? 'Today' : r.age_days + (r.age_days === 1 ? ' day' : ' days')) },
      d.can.bank ? { key: 'bank_account_no', label: 'Pay to', sortable: false, render: bank } : null].filter(Boolean);
    const buttons = [
      d.can.import ? h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => download('/api/labour/payables/export', 'payables-' + today() + '.xlsx')) }, icon('download', 15), 'Export for Tally import') : null,
      d.can.import ? h('a', { class: 'btn primary', href: '#/labour/tally' }, icon('upload', 15), 'Import Tally payments') : h('a', { class: 'btn', href: '#/labour/tally' }, 'Payments and imports')];
    mount(view, pageHead('Payables', 'Everything approved and not yet paid to labour vendors, across projects.', ...buttons),
      h('div', { class: 'stats' }, stat('To pay', inr(d.total), d.rows.length + (d.rows.length === 1 ? ' item' : ' items')),
        d.by_project.map((p) => stat(p.project_code, inr(p.amount))),
        d.review_count ? stat('Payments to review', d.review_count, 'From Tally, not matched yet', '#/labour/tally', true) : null),
      d.no_ledger.length ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'No Tally ledger name: '), d.no_ledger.join(', ') +
        '. An import cannot recognise payments to these vendors until Accounts sets the ledger name on the vendor.')) : null,
      section('Approved, to be paid', d.rows.length ? [
        d.can.import ? h('p', { class: 'muted' }, 'Pay from Tally as usual. Then use "Export for Tally import": the file has the ledger name, amount, project code and MIS reference filled in. Add the payment date and voucher number and upload it back.') : null,
        listTable({ columns: cols, rows: d.rows, searchKeys: ['reference', 'vendor', 'project_code', 'wo_number'], csvName: 'labour-payables', initialSort: 'age_days', onRow: (r) => { location.hash = r.href; },
          filterKey: 'labour-payables',
          filters: [{ key: 'project_code', label: 'All projects', options: uniq(d.rows, 'project_code') }, { key: 'type_name', label: 'All types', options: uniq(d.rows, 'type_name') },
            { key: 'vendor', label: 'All vendors', options: uniq(d.rows, 'vendor') },
            { key: '_age', label: 'Waiting any time', options: ['Up to 7 days', '8 to 15 days', '16 to 30 days', 'More than 30 days'].filter((x) => d.rows.some((r) => r._age === x)).map((x) => [x, x]) }] })]
        : empty('Nothing is waiting to be paid', 'Weekly payments, advances, RA bills and SD releases appear here once they have their final approval.')));
  };
  draw(await GET('/labour/payables'));
  return view;
}

// ---------------------------------------------------------------- Tally import
async function imports() {
  const view = h('div'), result = h('div');
  let data = null;
  const refresh = async () => { forgetCache(); data = await GET('/labour/tally'); draw(); };

  const previewTable = (title, rows, last, tone) => (rows.length ? h('div', { style: 'margin-top:14px' }, h('h3', { style: 'margin:0 0 6px' }, h('span', { class: 'badge ' + tone }, title + ' (' + rows.length + ')')),
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['Row', 'Date', 'Voucher', 'Ledger name', 'Amount', 'Project', 'MIS reference', last].map((x) => h('th', null, x)))),
      h('tbody', null, rows.map((r) => h('tr', null, h('td', null, r.row), h('td', null, fdate(r.pay_date)), h('td', null, r.voucher_no), h('td', null, r.ledger_name), h('td', { class: 'num' }, inr(r.amount)),
        h('td', null, r.project_code), h('td', null, r.mis_reference || ''), h('td', null, r.pays || r.note || ''))))))) : null);

  const showPreview = (p, file) => {
    if (!p.ok) {
      mount(result, h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, 'The file was not accepted. '), 'Correct these rows in the file and choose it again. Nothing was imported.')),
        h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Row in the file'), h('th', null, 'What is wrong'))),
          h('tbody', null, p.errors.map((e) => h('tr', null, h('td', null, e.row), h('td', null, e.problems.join('. '))))))));
      return;
    }
    const post = h('button', { class: 'btn primary' }, icon('check', 15), 'Confirm and post');
    const nothing = !p.matched.length && !p.review.length;
    post.onclick = () => run(post, async () => {
      const fd = new FormData(); fd.append('file', file);
      const r = await api('POST', '/labour/tally/import', fd);
      mount(result, h('div', { class: 'callout ok' }, icon('check'), h('div', null, h('b', null, 'Imported. '), r.matched + ' matched and marked as paid, ' + r.review + ' waiting for review, ' + (r.ignored + r.duplicates) + ' ignored.')));
      await refresh();
    }, 'Import posted');
    mount(result, h('div', { class: 'callout ' + (nothing ? 'warn' : 'info') }, icon('info'), h('div', null, h('b', null, p.row_count + ' rows read. '),
      nothing ? 'Nothing in this file is new: every row is already imported or is not a labour vendor\'s payment.'
        : p.matched.length + ' will be marked as paid (' + inr(p.matched_amount) + '), ' + p.review.length + ' will wait for review (' + inr(p.review_amount) + '), ' + (p.ignored.length + p.duplicates.length) + ' will be ignored. Nothing is posted until you confirm.')),
      previewTable('Matched', p.matched, 'Pays', 'success'), previewTable('Needs review', p.review, 'Why', 'warn'),
      previewTable('Ignored', p.ignored.concat(p.duplicates), 'Why', 'neutral'),
      nothing ? null : h('div', { style: 'margin-top:14px;display:flex;gap:8px' }, post, h('button', { class: 'btn', onclick: () => mount(result) }, 'Cancel')));
  };

  const draw = () => {
    const d = data;
    const file = h('input', { type: 'file', accept: '.xlsx,.csv' });
    const read = h('button', { class: 'btn primary', type: 'button' }, icon('upload', 15), 'Read the file');
    read.onclick = () => run(read, async () => {
      if (!file.files[0]) throw new Error('Choose the file first');
      const fd = new FormData(); fd.append('file', file.files[0]);
      showPreview(await api('POST', '/labour/tally/preview', fd), file.files[0]);
    });
    const payCols = (withAction) => [{ key: 'pay_date', label: 'Paid on', render: (p) => fdate(p.pay_date) },
      { key: 'voucher_no', label: 'Voucher', render: (p) => [p.voucher_no || '', h('div', { class: 'muted small' }, p.source_name)] },
      { key: 'vendor', label: 'Vendor', render: (p) => [p.vendor, h('div', { class: 'muted small' }, p.project_code || ''), withAction && p.review_note ? h('div', { class: 'small', style: 'color:#8a5a00;max-width:340px;white-space:normal' }, p.review_note) : null] },
      { key: 'amount', label: 'Amount', cls: 'num', render: (p) => [inr(p.amount), withAction && p.unallocated < p.amount ? h('div', { class: 'muted small' }, inr(p.unallocated) + ' left') : null] },
      { key: 'mis_reference', label: 'Reference', render: (p) => [p.mis_reference || '', p.bank_reference ? h('div', { class: 'muted small' }, p.bank_reference) : null] },
      withAction ? null : { key: 'status_name', label: 'Status', render: (p) => [h('span', { class: 'badge ' + TONE[p.status] }, p.status_name),
        p.allocations.filter((a) => !a.reversed).map((a) => h('div', { class: 'muted small' }, a.kind_name + ' ' + a.reference + ': ' + inr(a.amount)))] },
      withAction && d.can.import ? { key: 'act', label: '', sortable: false, render: (p) => h('button', { class: 'btn sm primary', onclick: (e) => { e.stopPropagation(); resolveDialog(p, d, refresh); } }, 'Resolve') } : null].filter(Boolean);
    const logCols = [{ key: 'imported_at', label: 'When', render: (r) => fdatetime(r.imported_at) }, { key: 'filename', label: 'File' }, { key: 'imported_by_name', label: 'By' },
      { key: 'row_count', label: 'Rows', cls: 'num' }, { key: 'rows_matched', label: 'Matched', cls: 'num' }, { key: 'rows_review', label: 'Review', cls: 'num' },
      { key: 'rows_ignored', label: 'Ignored', cls: 'num', render: (r) => r.rows_ignored + r.rows_duplicate },
      { key: 'status_name', label: 'Status', render: (r) => [h('span', { class: 'badge ' + (r.status === 'posted' ? 'success' : 'neutral') }, r.status_name),
        r.status !== 'posted' ? h('div', { class: 'muted small' }, (r.rolled_back_by_name || '') + ': ' + (r.rollback_reason || '')) : null] },
      d.can.rollback ? { key: 'act', label: '', sortable: false, render: (r) => (r.status === 'posted' ? h('button', { class: 'btn sm danger', onclick: async (e) => { e.stopPropagation();
        const why = await askRemarks({ title: 'Roll back this import?', label: 'Why', hint: 'Every payment it posted is taken back and the file can be imported again.', confirm: 'Roll back', danger: true });
        if (why) run(null, async () => { await POST('/labour/tally/imports/' + r.id + '/rollback', { remarks: why }); await refresh(); }, 'Rolled back'); } }, 'Roll back') : '') } : null].filter(Boolean);
    mount(view, pageHead('Tally import', 'Payments are made and booked in Tally. Upload the list of payments here and the MIS marks what they paid.',
      h('a', { class: 'btn', href: '#/labour/payables' }, 'Payables queue'),
      h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, () => download('/api/labour/tally/template', 'tally-import-template.xlsx')) }, icon('download', 15), 'Blank template'),
      d.can.import ? h('button', { class: 'btn', onclick: () => manualDialog(d, refresh) }, icon('plus', 15), 'Key one payment') : null),
      d.can.import ? section('Import a file', h('p', { class: 'muted' }, 'Excel (.xlsx) or CSV, one row per payment, with exactly these headings: ' + d.columns.join(', ') + '. The MIS reference is strongly preferred: it makes the match exact.'),
        h('div', { style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap' }, file, read), result) : null,
      d.review.length ? section('Needs review (' + d.review.length + ')', h('p', { class: 'muted' }, 'These payments went to a labour vendor but could not be matched to one payable. Say what each one paid.'),
        listTable({ columns: payCols(true), rows: d.review, searchKeys: ['vendor', 'voucher_no', 'mis_reference'] })) : null,
      section('Payments', d.payments.length ? listTable({ columns: payCols(false), rows: d.payments, searchKeys: ['vendor', 'voucher_no', 'mis_reference', 'bank_reference'], csvName: 'labour-payments',
        onRow: (p) => paymentDialog(p, d, refresh),
        filterKey: 'labour-tally-payments', dateKey: 'pay_date', dateLabel: 'Paid in',
        filters: [{ key: 'status_name', label: 'All statuses', options: uniq(d.payments, 'status_name') }, { key: 'source_name', label: 'All sources', options: uniq(d.payments, 'source_name') },
          { key: 'project_code', label: 'All projects', options: uniq(d.payments, 'project_code') }, { key: 'vendor', label: 'All vendors', options: uniq(d.payments, 'vendor') }] })
        : empty('No payments recorded yet', 'Payments appear here from an import, from "Key one payment", and from the Record payment buttons.')),
      section('Import log', d.imports.length ? listTable({ columns: logCols, rows: d.imports, searchKeys: ['filename', 'imported_by_name'], onRow: (r) => ignoredDialog(r) })
        : h('p', { class: 'muted' }, 'No import yet.')));
  };
  await refresh();
  return view;
}

function ignoredDialog(r) {
  const box = modal({ title: (r.filename || 'Import') + ' · ' + fdatetime(r.imported_at), wide: true,
    body: r.ignored_rows.length ? h('div', null, h('p', { class: 'muted' }, 'Rows of this file that were not taken in:'),
      h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['Row', 'Voucher', 'Ledger name', 'Amount', 'Why'].map((x) => h('th', null, x)))),
        h('tbody', null, r.ignored_rows.map((x) => h('tr', null, h('td', null, x.row), h('td', null, x.voucher_no), h('td', null, x.ledger_name), h('td', { class: 'num' }, inr(x.amount)), h('td', null, x.note)))))))
      : h('p', { class: 'muted' }, 'Every row of this file was taken in.'),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Close')] });
}

// One recorded payment: what it paid, with a way to take a wrong allocation back or bring a "not labour" payment back.
function paymentDialog(p, d, done) {
  const rows = p.allocations.map((a) => h('tr', null, h('td', null, a.kind_name + ' ' + a.reference), h('td', { class: 'num' }, inr(a.amount)),
    h('td', null, a.reversed ? h('span', { class: 'muted' }, 'Reversed' + (a.reverse_reason ? ': ' + a.reverse_reason : '')) : (d.can.import && p.status === 'matched' ? h('button', { class: 'btn sm', onclick: async () => {
      const why = await askRemarks({ title: 'Reverse this allocation?', label: 'Why', hint: 'The payable goes back to unpaid and this payment waits in "Needs review" to be allocated again.', confirm: 'Reverse', danger: true });
      if (why) run(null, async () => { await POST('/labour/tally/allocations/' + a.id + '/reverse', { remarks: why }); box.close(); await done(); }, 'Reversed'); } }, 'Reverse') : ''))));
  const box = modal({ title: 'Payment of ' + inr(p.amount) + ' to ' + p.vendor, wide: true, body: h('div', null,
    h('p', { class: 'muted' }, fdate(p.pay_date) + (p.voucher_no ? ' · voucher ' + p.voucher_no : '') + (p.bank_reference ? ' · ' + p.bank_reference : '') + ' · ' + p.source_name + (p.narration ? ' · ' + p.narration : '')),
    p.allocations.length ? h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Paid'), h('th', { class: 'num' }, 'Amount'), h('th', null, ''))), h('tbody', null, rows))
      : h('p', null, p.status === 'not_labour' ? 'Marked as not related to labour bills' + (p.review_note ? ': ' + p.review_note : '.') : 'Not allocated.')),
    actions: [p.status === 'not_labour' && d.can.import ? h('button', { class: 'btn', onclick: (e) => run(e.currentTarget, async () => { await POST('/labour/tally/payments/' + p.id + '/reopen', {}); box.close(); await done(); }, 'Back in review') }, 'Bring back for review') : null,
      h('button', { class: 'btn', onclick: () => box.close() }, 'Close')] });
}

// Needs review: allocate to open payables of the vendor (split allowed), record the rest as an unapproved payment on a work order, or mark as not labour.
function resolveDialog(p, d, done) {
  const opt = d.options[p.vendor_id] || { payables: [], work_orders: [] };
  const left = h('strong'), inputs = [];
  const rows = opt.payables.map((x) => {
    const amt = h('input', { type: 'number', min: 0, step: 'any', style: 'width:130px', placeholder: '0', value: opt.payables.length === 1 ? Math.min(x.amount, p.unallocated) : '' });
    inputs.push({ x, amt });
    return h('tr', null, h('td', null, h('strong', null, x.reference), h('div', { class: 'muted small' }, x.type_name + ' · ' + x.project_code + ' · ' + x.wo_number)), h('td', { class: 'num' }, inr(x.amount)), h('td', { class: 'num' }, amt));
  });
  const wo = select([['', 'Choose a work order']].concat(opt.work_orders.map((w) => [w.id, w.number + (w.status === 'closed' ? ' (closed)' : '')])), '');
  const loose = h('input', { type: 'number', min: 0, step: 'any', style: 'width:130px', placeholder: '0' });
  const sum = () => inputs.reduce((s, i) => s + (parseFloat(i.amt.value) || 0), 0) + (parseFloat(loose.value) || 0);
  const tick = () => { const rest = Math.round((p.unallocated - sum()) * 100) / 100; left.textContent = rest === 0 ? 'Fully allocated' : (rest > 0 ? inr(rest) + ' still to allocate' : inr(-rest) + ' too much'); left.style.color = rest === 0 ? '' : '#b3402f'; };
  inputs.forEach((i) => i.amt.addEventListener('input', tick)); loose.addEventListener('input', tick); tick();
  const save = h('button', { class: 'btn primary' }, 'Save');
  const notLabour = h('button', { class: 'btn', onclick: async () => {
    const why = await askRemarks({ title: 'Not a labour payment?', label: 'What it was for', required: false, confirm: 'Mark as not labour' });
    if (why !== null && why !== false) run(null, async () => { await POST('/labour/tally/payments/' + p.id + '/not-labour', { remarks: why || '' }); box.close(); await done(); }, 'Marked'); } }, 'Not related to labour bills');
  const box = modal({ title: 'Resolve: ' + inr(p.unallocated) + ' to ' + p.vendor, wide: true, body: h('div', null,
    h('p', { class: 'muted' }, fdate(p.pay_date) + ' · voucher ' + (p.voucher_no || '') + (p.mis_reference ? ' · reference ' + p.mis_reference : '') + (p.review_note ? ' · ' + p.review_note : '')),
    h('h3', { style: 'margin:10px 0 6px' }, 'Open payables of this vendor'),
    rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, h('th', null, 'Payable'), h('th', { class: 'num' }, 'Still to pay'), h('th', { class: 'num' }, 'This payment paid'))), h('tbody', null, rows)))
      : h('p', { class: 'muted' }, 'This vendor has nothing approved and unpaid.'),
    h('h3', { style: 'margin:14px 0 6px' }, 'Paid without an approval'),
    h('p', { class: 'muted small' }, 'What no approved payable covers is recorded as an advance on a work order and reported to the Managing Partner. The next RA bill recovers it.'),
    h('div', { style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap' }, wo, loose),
    h('p', { style: 'margin-top:12px' }, left)),
    actions: [notLabour, h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    const body = { allocations: inputs.filter((i) => parseFloat(i.amt.value) > 0).map((i) => ({ kind: i.x.kind, id: i.x.id, amount: i.amt.value })),
      unapproved: parseFloat(loose.value) > 0 ? [{ wo_id: wo.value, amount: loose.value }] : [] };
    await POST('/labour/tally/payments/' + p.id + '/resolve', body); box.close(); await done();
  }, 'Payment resolved');
}

function manualDialog(d, done) {
  const vendor = select([['', 'Choose the vendor']].concat(d.vendors.map((v) => [v.id, v.name + ' (' + v.code + ')'])), '');
  const project = select([['', 'Choose the project']].concat(d.projects.map((s) => [s.id, s.code + ' · ' + s.name])), '');
  const date = h('input', { type: 'date', value: today(), max: today() }), amount = h('input', { type: 'number', min: 0, step: 'any' });
  const ref = h('input', { maxlength: 80, placeholder: 'For example WP/CIF/0051-03' }), bank = h('input', { maxlength: 120, placeholder: 'UTR or cheque number' });
  const voucher = h('input', { maxlength: 60 }), note = h('input', { maxlength: 300 });
  const save = h('button', { class: 'btn primary' }, 'Record payment');
  const box = modal({ title: 'Key one payment', body: h('div', null, h('p', { class: 'muted' }, 'For a payment that is not in an import file. It is matched the same way: by MIS reference, or by vendor, project and exact amount.'),
    h('div', { class: 'form-grid' }, field('Vendor', vendor, { required: true }), field('Project', project, { required: true }), field('Payment date', date, { required: true }), field('Amount (Rs.)', amount, { required: true }),
      field('Bank reference', bank, { required: true }), field('MIS reference', ref, { hint: 'Strongly preferred' }), field('Tally voucher number', voucher), field('Narration', note))),
    actions: [h('button', { class: 'btn', onclick: () => box.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    const r = await POST('/labour/tally/manual', { vendor_id: vendor.value, site_id: project.value, pay_date: date.value, amount: amount.value, mis_reference: ref.value, bank_reference: bank.value, voucher_no: voucher.value, narration: note.value });
    box.close(); toast(r.outcome === 'matched' ? 'Recorded and marked as paid' : 'Recorded. It waits in "Needs review": ' + (r.note || '')); await done();
  });
}
