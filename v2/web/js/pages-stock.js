import { pdfButtons, fileActions, h, icon, GET, POST, api, badge, fdate, fdatetime, num, inr, field, select, section, empty, pageHead, kv, listTable, timelineView, fileLink, askRemarks, run, toast, rowsEditor, session, openDoc, authImage } from './lib.js';
import { S, can, mySites } from './state.js';

export const stockRoutes = [['/receipts', grnList], ['/receipts/new', pickReceivable], ['/receipts/new/:kind/:id', receiveForm], ['/receipts/:id', grnDetail],
  ['/local', lpList], ['/local/new', lpForm], ['/local/:id', lpDetail]];

// ---------------------------------------------------------------- receipts
async function grnList() {
  const rows = await GET('/receipts');
  return h('div', null, pageHead('Receipts (GRN)', 'Every delivery booked in at site, numbered in sequence.', can('receipt.record') ? h('a', { class: 'btn primary', href: '#/receipts/new' }, icon('plus', 16), 'Record a receipt') : null),
    listTable({ columns: [{ key: 'number', label: 'GRN', render: (r) => h('a', { class: 'mono', href: '#/receipts/' + r.id }, r.number) }, { key: 'received_at', label: 'Received', render: (r) => fdatetime(r.received_at) },
      { key: 'site', label: 'Site' }, { key: 'po_number', label: 'Against', render: (r) => r.po_number ? h('a', { class: 'mono', href: '#/pos/' + r.po_id }, r.po_number) : h('a', { class: 'mono', href: '#/indents/' + r.indent_id }, r.indent_number || '') },
      { key: 'received_by', label: 'Received by' }, { key: 'flagged', label: 'Condition', render: (r) => r.flagged ? h('span', { class: 'badge danger' }, 'Damaged or rejected') : h('span', { class: 'badge success' }, 'Good'), sortValue: (r) => r.flagged ? 1 : 0 }],
    rows, searchKeys: ['site', 'po_number', 'indent_number', 'received_by'], csvName: 'receipts', dateKey: 'received_at', dateLabel: 'Received in', onRow: (r) => { location.hash = '#/receipts/' + r.id; }, emptyMsg: 'No receipts yet', filters: [{ key: 'site', label: 'All sites', options: [...new Set(rows.map((r) => r.site))].map((s) => [s, s]) }] }));
}

async function pickReceivable() {
  if (!can('receipt.record')) throw new Error('Only a storekeeper can record receipts');
  const rows = await GET('/receivable');
  const pos = rows.filter((r) => r.kind === 'po'), sent = rows.filter((r) => r.kind !== 'po');
  const go = (r) => { location.hash = '#/receipts/new/' + r.kind + '/' + r.id; };
  const poTable = () => listTable({ columns: [{ key: 'number', label: 'Purchase order', render: (r) => h('span', { class: 'mono' }, r.number || '') }, { key: 'vendor', label: 'Vendor', render: (r) => r.vendor || '' },
    { key: 'site', label: 'Site' }, { key: 'delivery_date', label: 'Due', render: (r) => fdate(r.delivery_date) }, { key: 'outstanding', label: 'Outstanding', cls: 'num', render: (r) => num(r.outstanding) }], rows: pos, onRow: go });
  const sentTable = () => listTable({ columns: [{ key: 'number', label: 'Indent', render: (r) => h('span', { class: 'mono' }, r.number || '') }, { key: 'dispatch_source', label: 'Sent from', render: (r) => r.dispatch_source || '' },
    { key: 'site', label: 'Site' }, { key: 'dispatch_expected', label: 'Expected', render: (r) => fdate(r.dispatch_expected) }, { key: 'outstanding', label: 'Still to receive', cls: 'num', render: (r) => num(r.outstanding) }], rows: sent, onRow: go });
  return h('div', null, h('button', { class: 'back', onclick: () => { location.hash = '#/receipts'; } }, 'All receipts'), pageHead('Record a receipt', 'Choose what has arrived at your site.'),
    section('Expected deliveries', h('p', { class: 'muted' }, 'Purchase orders issued to vendors. Goods on the way, received against the order.'), pos.length ? poTable() : h('p', { class: 'muted' }, 'No purchase orders are due at your sites.')),
    section('Pending receipt', h('p', { class: 'muted' }, 'Material sent to your site without a purchase order, for example from own stock. Received against the indent.'), sent.length ? sentTable() : h('p', { class: 'muted' }, 'Nothing is waiting to be received.')));
}

async function receiveForm({ kind, id }) {
  const po = kind === 'po';
  const doc = await GET((po ? '/pos/' : '/indents/') + id);
  if (!doc.actions.includes('receive')) throw new Error('This cannot be received right now');
  const lines = po ? doc.items.map((x) => ({ key: x.id, name: x.description, unit: x.unit, ordered: x.quantity, got: x.received, out: x.quantity - x.received }))
    : doc.items.filter((x) => x.in_transit > 0).map((x) => ({ key: x.id, name: x.description, unit: x.unit, ordered: x.dispatched, got: x.dispatch_received, out: x.in_transit }));
  const st = lines.map((l) => ({ ...l, qty: '', cond: 'good', note: '' }));
  const photos = []; const photoList = h('ul', { class: 'files' });
  const drawPhotos = () => photoList.replaceChildren(...photos.map((p) => h('li', null, icon('clip', 15), p.filename)));
  const file = h('input', { type: 'file', multiple: true, accept: 'image/*,.pdf', class: 'sr' });
  file.addEventListener('change', async () => {
    for (const f of file.files) {
      const fd = new FormData(); fd.append('file', f); fd.append('category', 'receipt_photo');
      const r = await run(null, () => api('POST', '/documents', fd)); if (r) photos.push(r);
    }
    file.value = ''; drawPhotos();
  });
  const remarks = h('textarea', { rows: 3, placeholder: 'Vehicle, condition of the material, who delivered' });
  const challan = h('input', { placeholder: 'Delivery challan or invoice number' });
  const rows = st.map((r) => {
    const q = h('input', { type: 'number', min: 0, max: r.out, step: 'any', class: 'num', 'aria-label': 'Quantity received of ' + r.name, oninput: (e) => { r.qty = e.target.value; } });
    const c = select([['good', 'Good'], ['partially_damaged', 'Partially damaged'], ['damaged', 'Damaged'], ['rejected', 'Rejected']], 'good', { 'aria-label': 'Condition', onchange: (e) => { r.cond = e.target.value; n.style.display = r.cond === 'good' ? 'none' : ''; } });
    const n = h('input', { placeholder: 'Describe the damage or reason for rejecting', style: 'display:none;margin-top:6px', oninput: (e) => { r.note = e.target.value; } });
    return h('tr', null, h('td', null, r.name), h('td', { class: 'num' }, num(r.ordered) + ' ' + r.unit), h('td', { class: 'num' }, num(r.got)), h('td', { class: 'num' }, num(r.out)), h('td', { class: 'num', style: 'width:120px' }, q),
      h('td', { style: 'width:230px' }, c, n), h('td', null, h('button', { type: 'button', class: 'btn sm ghost', onclick: () => { q.value = r.out; r.qty = r.out; } }, 'All')));
  });
  const submit = async (e) => {
    const body = { remarks: remarks.value, challan_no: challan.value, photo_ids: photos.map((p) => p.id), lines: st.map((r) => ({ [po ? 'po_item_id' : 'item_id']: r.key, quantity: Number(r.qty || 0), condition: r.cond, note: r.note })) };
    body[po ? 'po_id' : 'indent_id'] = id;
    const g = await run(e.currentTarget, () => POST('/receipts', body), 'Receipt recorded');
    if (g) location.hash = '#/receipts/' + g.id;
  };
  return h('div', null, h('button', { class: 'back', onclick: () => history.back() }, 'Back'),
    pageHead('Receive material', (po ? 'Against purchase order ' : 'Sent against indent ') + (doc.number || '') + ' · ' + doc.site),
    h('div', { class: 'callout info' }, icon('info'), h('div', null, 'Enter what actually arrived. Attach a photo of the material or write remarks: one of the two is required. Damaged or rejected material needs a description and procurement is told.')),
    section('Items', h('div', { class: 'table-wrap' }, h('table', { class: 'table items receive' }, h('thead', null, h('tr', null, ['Material', po ? 'Ordered' : 'Sent', 'Received so far', 'Outstanding', 'Received now', 'Condition', ''].map((t, k) => h('th', { class: k >= 1 && k <= 4 ? 'num' : '' }, t)))), h('tbody', null, rows)))),
    section('Evidence', h('div', { class: 'form-grid' }, field('Challan or invoice number', challan), h('div', { class: 'wide' }, field('Remarks', remarks, { hint: 'Required if you attach no photo' }))),
      photoList, h('button', { class: 'btn sm', type: 'button', onclick: () => file.click() }, icon('upload', 15), 'Attach photos'), file),
    h('div', { class: 'actions', style: 'justify-content:flex-end' }, h('button', { class: 'btn', onclick: () => history.back() }, 'Cancel'), h('button', { class: 'btn primary', onclick: submit }, icon('check', 16), 'Record receipt')));
}

async function grnDetail({ id }) {
  const g = await GET('/receipts/' + id);
  const images = g.documents.filter((d) => /^image\//.test(d.mime || ''));
  return h('div', null, h('div', { class: 'print-head' }, h('img', { src: 'img/navya-logo.png', alt: '' }), h('div', null, h('b', null, S.me.company.name), h('div', null, 'Goods Receipt Note ' + g.number))), h('button', { class: 'back', onclick: () => { location.hash = '#/receipts'; } }, 'All receipts'),
    pageHead(g.number, g.site + ' · ' + fdatetime(g.received_at), pdfButtons('grn', g.id), h('button', { class: 'btn', onclick: () => window.print() }, icon('printer', 16), 'Print'),
      (g.actions || []).includes('reverse') ? h('button', { class: 'btn danger', onclick: async (e) => {
        const v = await askRemarks({ title: 'Reverse ' + g.number, label: 'Why is this receipt being reversed', hint: 'The quantities come off the purchase order and the indent. The receipt stays on record, marked reversed.', confirm: 'Reverse receipt', danger: true });
        if (v == null) return;
        const r = await run(e.currentTarget, () => POST('/receipts/' + id + '/reverse', { remarks: v }), 'Receipt reversed');
        if (r) window.dispatchEvent(new HashChangeEvent('hashchange'));
      } }, icon('undo', 16), 'Reverse') : null),
    g.reversed_at ? h('div', { class: 'callout bad' }, icon('xc'), h('div', null, h('b', null, 'Reversed by ' + g.reversed_by + ' on ' + fdatetime(g.reversed_at) + ': '), g.reverse_reason || '')) : null,
    h('div', { class: 'grid main-side' }, h('div', null, section('Material received', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['Material', 'Unit', 'Quantity', 'Condition', 'Note'].map((t, k) => h('th', { class: k === 2 ? 'num' : '' }, t)))),
      h('tbody', null, g.items.map((x) => h('tr', null, h('td', null, x.description), h('td', null, x.unit), h('td', { class: 'num' }, num(x.quantity)), h('td', null, h('span', { class: 'badge ' + (x.condition === 'good' ? 'success' : 'danger') }, x.condition)), h('td', null, x.note || ''))))))),
      images.length ? section('Photos', h('div', { style: 'display:flex;gap:10px;flex-wrap:wrap' }, images.map((d) => h('a', { href: '#', onclick: (e) => { e.preventDefault(); openDoc('/api/documents/' + d.id + '/file'); } }, authImage('/api/documents/' + d.id + '/file', { alt: d.filename, style: 'height:120px;border-radius:4px;border:1px solid var(--border)' }))))) : null),
      h('div', null, section('Details', kv([['Against', g.po_id ? h('a', { href: '#/pos/' + g.po_id, class: 'mono' }, g.po_number) : h('a', { href: '#/indents/' + g.indent_id, class: 'mono' }, g.indent_number)], ['Indent', g.po_id && g.indent_id ? h('a', { href: '#/indents/' + g.indent_id, class: 'mono' }, g.indent_number) : null], ['Site', g.site], ['Received by', g.received_by], ['Challan', g.challan_no], ['Remarks', g.remarks]])),
        g.documents.length ? section('Files', h('ul', { class: 'files' }, g.documents.map((d) => h('li', null, fileLink(d), fileActions(d))))) : null)));
}

// ---------------------------------------------------------------- local purchases
const LP_STATUS = { pending_approval: ['Pending approval', 'warn'], approved: ['Approved', 'success'], rejected: ['Rejected', 'danger'] };
const lpBadge = (s) => h('span', { class: 'badge ' + LP_STATUS[s][1] }, LP_STATUS[s][0]);

async function lpList() {
  const rows = await GET('/local');
  return h('div', null, pageHead('Local purchases', 'Small items bought at site without an indent, recorded afterwards with the bill and approved by the project manager.',
      can('receipt.record') || can('po.close') ? h('a', { class: 'btn primary', href: '#/local/new' }, icon('plus', 16), 'Record a purchase') : null),
    listTable({ columns: [{ key: 'number', label: 'Number', render: (r) => h('a', { class: 'mono', href: '#/local/' + r.id }, r.number) }, { key: 'bill_date', label: 'Bill date', render: (r) => fdate(r.bill_date) }, { key: 'vendor_name', label: 'Shop' }, { key: 'site', label: 'Site' },
      { key: 'total', label: 'Bill', cls: 'num', render: (r) => inr(r.total) }, { key: 'status', label: 'Status', render: (r) => lpBadge(r.status) }, { key: 'waiting_on_name', label: 'Waiting on', render: (r) => r.waiting_on_name || '' }, { key: 'recorded_by', label: 'Recorded by' }],
    rows, searchKeys: ['vendor_name', 'site', 'recorded_by', 'bill_no'], csvName: 'local-purchases', dateKey: (r) => r.bill_date || r.created_at, dateLabel: 'Bill date in', onRow: (r) => { location.hash = '#/local/' + r.id; }, emptyMsg: 'No local purchases yet',
    filters: [{ key: 'status', label: 'All statuses', options: Object.entries(LP_STATUS).map(([k, v]) => [k, v[0]]) }] }));
}

async function lpForm() {
  const sites = can('po.close') ? S.lookups.sites.filter((s) => s.active) : mySites();
  if (!sites.length) return empty('You are not assigned to a site', 'Ask the administrator to assign you.');
  const limit = Number(S.lookups.settings.local_purchase_limit || 10000);
  const site = select(sites.map((s) => [s.id, s.name + ' (' + s.code + ')']), sites[0].id);
  const vendor = h('input', { placeholder: 'Name of the shop' }), bill = h('input', { placeholder: 'Bill number' });
  const date = h('input', { type: 'date', max: new Date().toISOString().slice(0, 10), value: new Date().toISOString().slice(0, 10) });
  const reason = h('textarea', { rows: 2, placeholder: 'Why it was bought at site without an indent' });
  const rows = [{ description: '', quantity: '', unit: '', amount: '' }];
  const total = () => rows.reduce((a, r) => a + (Number(r.amount) || 0), 0);
  const ed = rowsEditor({ rows, blank: () => ({ description: '', quantity: '', unit: '', amount: '' }), columns: [{ key: 'description', label: 'Item on the bill', width: '40%', catalogue: true }, { key: 'quantity', label: 'Quantity', type: 'number', cls: 'num', width: '100px' },
    { key: 'unit', label: 'Unit', list: 'units', width: '90px' }, { key: 'amount', label: 'Amount (Rs.)', type: 'number', cls: 'num', width: '130px' }],
    footer: () => h('tr', null, h('td', { colspan: 4, class: 'right' }, 'Bill total (limit ' + inr(limit) + ')'), h('td', { class: 'num', style: total() > limit ? 'color:var(--bad)' : '' }, inr(total())), h('td')) });
  const docs = []; const dl = h('ul', { class: 'files' });
  const file = h('input', { type: 'file', accept: 'image/*,.pdf', class: 'sr' });
  file.addEventListener('change', async () => { const f = file.files[0]; if (!f) return; const fd = new FormData(); fd.append('file', f); fd.append('category', 'bill'); const r = await run(null, () => api('POST', '/documents', fd)); if (r) { docs.push(r); dl.append(h('li', null, icon('clip', 15), r.filename)); } file.value = ''; });
  const save = async (e) => {
    const g = await run(e.currentTarget, () => POST('/local', { site_id: site.value, vendor_name: vendor.value, bill_no: bill.value, bill_date: date.value, reason: reason.value, items: rows, document_ids: docs.map((d) => d.id) }), 'Recorded and sent for approval');
    if (g) location.hash = '#/local/' + g.id;
  };
  return h('div', null, h('button', { class: 'back', onclick: () => history.back() }, 'Back'), pageHead('Record a local purchase', 'For bills up to ' + inr(limit) + '. Anything larger needs an indent.'),
    section('Bill', h('div', { class: 'form-grid' }, field('Site', site, { required: true }), field('Shop or vendor', vendor, { required: true }), field('Bill number', bill, { required: true }), field('Bill date', date, { required: true }), h('div', { class: 'wide' }, field('Reason', reason)))),
    section('Items', ed.node), section('The bill', h('p', { class: 'muted' }, 'Attach a photo or PDF of the bill. It is required.'), dl, h('button', { class: 'btn sm', type: 'button', onclick: () => file.click() }, icon('upload', 15), 'Attach the bill'), file),
    h('div', { class: 'actions', style: 'justify-content:flex-end' }, h('button', { class: 'btn', onclick: () => history.back() }, 'Cancel'), h('button', { class: 'btn primary', onclick: save }, icon('send', 16), 'Record and send for approval')));
}

async function lpDetail({ id }) {
  const l = await GET('/local/' + id);
  const act = (a, cfg, msg) => async (e) => { const v = await askRemarks(cfg); if (v == null) return; const r = await run(e.currentTarget, () => POST('/local/' + id + '/' + a, { remarks: v }), msg); if (r) window.dispatchEvent(new HashChangeEvent('hashchange')); };
  const b = [];
  if (l.actions.includes('approve')) b.push(h('button', { class: 'btn ok', onclick: act('approve', { title: 'Approve ' + l.number, label: 'Remarks', hint: 'The MD is told.', confirm: 'Approve' }, 'Approved') }, icon('check', 16), 'Approve'));
  if (l.actions.includes('take_over')) b.push(h('button', { class: 'btn', onclick: act('take-over', { title: 'Take over ' + l.number, label: 'Why are you taking this over', hint: 'It is waiting on ' + l.waiting_on_name + '. The takeover is recorded and they are told.', confirm: 'Take over' }, 'You now hold this purchase') }, icon('usercheck', 16), 'Take over'));
  if (l.actions.includes('reject')) b.push(h('button', { class: 'btn danger', onclick: act('reject', { title: 'Reject ' + l.number, label: 'Reason', confirm: 'Reject', danger: true }, 'Rejected') }, icon('xc', 16), 'Reject'));
  return h('div', null, h('button', { class: 'back', onclick: () => { location.hash = '#/local'; } }, 'All local purchases'), pageHead(l.number, l.vendor_name + ' · ' + l.site, lpBadge(l.status), h('strong', { style: 'font-size:18px' }, inr(l.total)), pdfButtons('local', l.id)),
    l.status === 'pending_approval' ? h('div', { class: 'callout info' }, icon('clock'), h('div', null, h('b', null, 'Waiting for ' + l.waiting_on_name + '.'))) : null,
    l.decision_remarks ? h('div', { class: 'callout ' + (l.status === 'approved' ? 'ok' : 'bad') }, icon(l.status === 'approved' ? 'checkc' : 'xc'), h('div', null, h('b', null, (l.status === 'approved' ? 'Approved' : 'Rejected') + ' by ' + l.decided_by + ': '), l.decision_remarks)) : null,
    b.length ? h('div', { class: 'actions', style: 'margin-bottom:16px' }, b) : null,
    h('div', { class: 'grid main-side' }, h('div', null, section('Items', h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['Item', 'Quantity', 'Unit', 'Amount'].map((t, k) => h('th', { class: k === 1 || k === 3 ? 'num' : '' }, t)))),
      h('tbody', null, l.items.map((x) => h('tr', null, h('td', null, x.description), h('td', { class: 'num' }, num(x.quantity)), h('td', null, x.unit), h('td', { class: 'num' }, inr(x.amount))))), h('tfoot', null, h('tr', null, h('td', { colspan: 3, class: 'right' }, 'Total'), h('td', { class: 'num' }, inr(l.total))))))),
      section('Bill', h('ul', { class: 'files' }, l.documents.map((d) => h('li', null, fileLink(d), fileActions(d))))),
      section('History', timelineView(l.timeline))),
      h('div', null, section('Details', kv([['Bill number', l.bill_no], ['Bill date', fdate(l.bill_date)], ['Site', l.site], ['Recorded by', l.recorded_by], ['Reason', l.reason]])))));
}
