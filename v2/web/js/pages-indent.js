import { filePicker, pdfButtons, fileActions, printHead, h, icon, GET, POST, PUT, DEL, badge, fdate, fdatetime, num, inr, field, select, section, empty, pageHead, kv, listTable, timelineView, attachments, droppedTabs, askRemarks, confirmBox, modal, run, toast, rowsEditor, commentsBox, statusLabel, STATUS_OPTIONS, api, fileLink } from './lib.js';
import { S, can, mySites, loadLookups } from './state.js';
import { indentCols } from './pages-home.js';
import { readPhoto } from './pages-stock.js';

export const indentRoutes = [['/indents', list], ['/indents/new', form], ['/indents/:id', detail], ['/indents/:id/edit', form], ['/without-po', withoutPo]];

async function list({ query }) {
  const rows = await GET('/indents');
  const sites = [...new Map(rows.map((r) => [r.site, [r.site, r.site]])).values()];
  return h('div', null, pageHead('Indents', 'Requests for material, from the site to receipt.',
      can('indent.create') ? h('a', { class: 'btn primary', href: '#/indents/new' }, icon('plus', 16), 'New indent') : null),
    droppedTabs({ route: '/indents', query, rows, isDropped: (r) => ['rejected', 'cancelled'].includes(r.status), label: 'Rejected and cancelled', table: (shown, dropped) => listTable({
      columns: indentCols([{ key: 'items', label: 'Items', cls: 'num' }, { key: 'amount', label: 'Amount', cls: 'num', render: (r) => r.amount ? inr(r.amount) : '' }, { key: 'created_at', label: 'Created', render: (r) => fdate(r.created_at) }, { key: 'priority', label: 'Priority', render: (r) => h('span', { class: 'pill ' + (r.priority === 'urgent' ? 'urgent' : '') }, r.priority) },
        { key: 'waiting_on_name', label: 'Waiting on', render: (r) => r.waiting_on_name || (r.status === 'in_procurement' ? r.assigned_to_name : '') || '' },
        { key: 'progress', label: 'Received', render: (r) => r.status === 'draft' ? '' : h('div', { style: 'display:flex;gap:8px;align-items:center' }, h('div', { class: 'progress' }, h('i', { style: 'width:' + r.progress + '%' })), h('span', { class: 'small muted' }, r.progress + '%')), csv: (r) => r.progress + '%' }]),
      rows: shown, searchKeys: ['site', 'first_item', 'creator', 'purpose', 'waiting_on_name', 'required_date', 'created_at'], csvName: 'indents', dateKey: (r) => r.submitted_at || r.created_at, dateLabel: 'Raised in',
      filters: [{ key: 'status', label: 'All statuses', options: STATUS_OPTIONS(dropped ? ['rejected', 'cancelled'] : ['draft', 'pending_approval', 'returned_for_revision', 'approved', 'in_procurement', 'completed']) }, { key: 'site', label: 'All sites', options: sites }],
      onRow: (r) => { location.hash = '#/indents/' + r.id; }, emptyMsg: dropped ? 'Nothing has been rejected or cancelled' : 'No indents yet', initialSort: null }) }));
}

// ---------------------------------------------------------------- supplied without a purchase order
async function withoutPo() {
  const rows = await GET('/without-po');
  const sites = [...new Map(rows.map((r) => [r.site, [r.site, r.site]])).values()];
  const open = (r) => { location.hash = '#/indents/' + r.id; };
  return h('div', null, pageHead('Without PO', 'Indents where material was bought or sent without a purchase order. Open one and choose Add bill to record its value.'),
    listTable({ columns: [{ key: 'number', label: 'Indent', render: (r) => h('a', { class: 'mono', href: '#/indents/' + r.id }, r.number) }, { key: 'site', label: 'Site' },
      { key: 'first_item', label: 'Material', render: (r) => (r.first_item || '') + (r.items > 1 ? ' +' + (r.items - 1) + ' more' : '') }, { key: 'source', label: 'From', render: (r) => r.source || '' },
      { key: 'bill_amount', label: 'Amount', cls: 'num', render: (r) => r.bill_amount != null ? inr(r.bill_amount) : h('span', { class: 'badge warn' }, r.bills ? 'Added' : 'No bill yet') },
      { key: 'status', label: 'Status', render: (r) => badge(r.stage || r.status) }],
    rows, searchKeys: ['number', 'site', 'first_item', 'source'], csvName: 'without-po', onRow: open, emptyMsg: 'Nothing has been bought or sent without a PO yet',
    filters: [{ key: 'site', label: 'All sites', options: sites }] }));
}

// ---------------------------------------------------------------- form
async function form({ id }) {
  let ind = null;
  if (id) { ind = await GET('/indents/' + id); if (!ind.actions.includes('edit')) throw new Error('This indent can no longer be edited'); }
  const sites = mySites();
  if (!sites.length) return empty('You are not assigned to a site', 'Ask the administrator to assign you to a site before raising an indent.');
  const today = new Date().toISOString().slice(0, 10);
  const siteSel = select(sites.map((s) => [s.id, s.name + ' (' + s.code + ')']), ind ? ind.site_id : sites[0].id, { disabled: !!ind && false });
  const date = h('input', { type: 'date', min: today, value: ind ? ind.required_date || '' : '' });
  const prio = select([['normal', 'Normal'], ['urgent', 'Urgent'], ['low', 'Low']], ind ? ind.priority : 'normal');
  const purpose = h('textarea', { rows: 2, placeholder: 'What the material is for, e.g. slab casting, level 3' }); purpose.value = ind ? ind.purpose || '' : '';
  const rows = ind && ind.items.length ? ind.items.map((x) => ({ id: x.id, description: x.description, unit: x.unit, quantity: x.quantity, remarks: x.remarks || '' })) : [{ description: '', unit: '', quantity: '', remarks: '' }];
  const ed = rowsEditor({ rows, blank: () => ({ description: '', unit: '', quantity: '', remarks: '' }), columns: [
    { key: 'description', label: 'Material / description', placeholder: 'e.g. OPC 53 grade cement', width: '38%', catalogue: true },
    { key: 'quantity', label: 'Quantity', type: 'number', cls: 'num', width: '110px' },
    { key: 'unit', label: 'Unit', list: 'units', width: '110px', placeholder: 'bag' },
    { key: 'remarks', label: 'Remarks (brand, size, grade)' }] });
  const returned = ind && ind.last_remarks && ['returned_for_revision', 'rejected'].includes(ind.status);
  const docs = ind ? ind.documents : [];
  const body = () => ({ site_id: siteSel.value, required_date: date.value, priority: prio.value, purpose: purpose.value, items: rows, version: ind ? ind.version : undefined });
  let currentId = id || null;
  const save = async (btn, submit) => {
    const r = await run(btn, async () => {
      const send = (extra) => currentId ? PUT('/indents/' + currentId, { ...body(), submit, ...extra }) : POST('/indents', { ...body(), submit, ...extra });
      let out;
      try { out = await send({}); }
      catch (e) {
        if (!/^DUPLICATE:/.test(e.message)) throw e;
        if (!(await confirmBox({ title: 'This looks like a repeat', text: e.message.replace(/^DUPLICATE:\s*/, ''), confirm: 'Submit anyway' }))) return null;
        out = await send({ allow_duplicate: true });
      }
      if (!out) return null;
      currentId = out.id;
      if (picker.count) { const bad = await picker.upload('indent', out.id, (out.items || []).map((x) => x.id)); if (bad) toast(bad + ' file(s) could not be attached; add them from the indent page', 'err'); }
      return out;
    }, submit ? 'Indent submitted for approval' : 'Draft saved');
    if (r) location.hash = '#/indents/' + r.id;
    else if (currentId) location.hash = '#/indents/' + currentId;
  };
  const picker = filePicker({ rows, category: 'drawing' });
  const attach = h('div', null, currentId ? attachments({ docs, entityType: 'indent', entityId: currentId, kinds: true, items: ind ? ind.items : null, canAdd: true, canRemove: true })
    : picker.node);
  return h('div', null,
    h('button', { class: 'back', onclick: () => history.back() }, 'Back'),
    pageHead(ind ? (ind.number ? 'Revise indent ' + ind.number : 'Edit draft indent') : 'New indent', 'Ask for material. Approval goes to ' + (S.me.reports_to ? S.me.reports_to + ' (or the nearest manager above who can approve)' : 'the next manager above you') + '.'),
    returned ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, ind.status === 'rejected' ? 'Rejected: ' : 'Returned for revision: '), ind.last_remarks)) : null,
    h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Request')),
      h('div', { class: 'card-body' }, h('div', { class: 'form-grid' }, field('Site', siteSel, { required: true }), field('Required by', date, { required: true, hint: 'Cannot be in the past' }), field('Priority', prio),
        h('div', { class: 'wide' }, field('Purpose', purpose))))),
    h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Items')), h('div', { class: 'card-body' }, ed.node)),
    h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Drawings and specifications')), h('div', { class: 'card-body' }, attach)),
    h('div', { class: 'actions', style: 'justify-content:flex-end' },
      h('button', { class: 'btn', onclick: (e) => save(e.currentTarget, false) }, 'Save draft'),
      h('button', { class: 'btn primary', onclick: (e) => save(e.currentTarget, true) }, icon('send', 16), 'Submit for approval')));
}

// ---------------------------------------------------------------- approving line by line
// The approver can cut a quantity or leave a line out; each change needs a short reason. Untouched lines are approved as asked.
function approveDialog(i, btn, refresh) {
  const rows = i.items.map((x) => {
    const qty = h('input', { type: 'number', min: '0', step: 'any', value: x.quantity, style: 'width:96px', 'aria-label': 'Approved quantity for ' + x.description });
    const off = h('input', { type: 'checkbox', 'aria-label': 'Not approved: ' + x.description });
    const note = h('input', { type: 'text', maxlength: '200', placeholder: 'Reason for the change', 'aria-label': 'Reason for ' + x.description });
    const changed = () => off.checked || Number(qty.value) !== Number(x.quantity);
    const sync = () => { qty.disabled = off.checked; note.style.visibility = changed() ? 'visible' : 'hidden'; };
    qty.addEventListener('input', sync); off.addEventListener('change', sync); sync();
    return { x, qty, off, note, changed, tr: h('tr', null, h('td', null, x.description, h('div', { class: 'cell-sub' }, num(x.quantity) + ' ' + x.unit + ' asked')), h('td', { class: 'num', style: 'white-space:nowrap' }, qty, ' ', x.unit), h('td', { style: 'white-space:nowrap' }, h('label', { style: 'display:inline-flex;align-items:center;gap:6px;cursor:pointer' }, off, 'Not approved')), h('td', null, note)) };
  });
  const ta = h('textarea', { rows: 3, placeholder: 'Write your remarks' });
  const err = h('div', { class: 'field-err' });
  let done = false;
  const m = modal({ title: 'Approve indent ' + i.number, wide: true, onClose: () => { done = true; },
    body: [h('p', { class: 'muted' }, 'Approve as asked, or change a quantity or leave a line out below. A line you change needs a reason; the raiser is told.'),
      h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['Material', 'Approve', 'Leave out', 'Reason'].map((t) => h('th', null, t)))), h('tbody', null, rows.map((r) => r.tr)))),
      h('label', { class: 'field' }, h('span', null, 'Remarks *'), ta), err],
    actions: [h('button', { class: 'btn', onclick: () => m.close(null) }, 'Cancel'),
      h('button', { class: 'btn ok', onclick: async (ev) => {
        err.textContent = '';
        if (!ta.value.trim()) { err.textContent = 'Remarks are required to approve.'; ta.focus(); return; }
        const lines = rows.filter((r) => r.changed()).map((r) => ({ id: r.x.id, quantity: Number(r.qty.value), not_approved: r.off.checked, note: r.note.value.trim() }));
        const missing = rows.find((r) => r.changed() && !r.note.value.trim());
        if (missing) { err.textContent = 'Give a reason for ' + missing.x.description + '.'; missing.note.focus(); return; }
        const res = await run(ev.currentTarget, () => POST('/indents/' + i.id + '/approve', { remarks: ta.value.trim(), lines }), lines.length ? 'Approved in part' : 'Indent approved');
        if (res) { m.close(null); refresh(); }
      } }, 'Approve')] });
}

// ---------------------------------------------------------------- bills bought without a PO
// The bill is attached first; its amount and number are read from it and the person checks them.
function billFields(shop) {
  const vendor = h('input', { placeholder: 'Name of the shop', value: shop || '' }), no = h('input', { placeholder: 'Bill number' });
  const date = h('input', { type: 'date', max: new Date().toISOString().slice(0, 10) });
  const amount = h('input', { type: 'number', min: '0', step: '0.01', placeholder: 'Total on the bill' });
  const file = h('input', { type: 'file', accept: 'image/*,.pdf', class: 'sr' });
  const name = h('span', { class: 'muted' }, 'No file attached');
  let doc = null;
  file.addEventListener('change', async () => {
    const f = file.files[0]; if (!f) return;
    const fd = new FormData(); fd.append('file', f); fd.append('category', 'bill');
    const d = await run(null, () => api('POST', '/documents', fd)); if (!d) return;
    doc = d; name.textContent = d.filename;
    const isImage = /^image\//.test(d.mime || '');
    if (!isImage && !/pdf$/.test(d.mime || '')) return;
    let text;
    if (isImage) {
      toast('Reading the bill. This takes a few seconds.');
      try { text = await readPhoto(f); } catch (e) { toast('The photo could not be read. Type the amount in.'); return; }
    }
    const r = await run(null, () => POST('/local/read-bill', { document_id: d.id, text }));
    if (!r) return;
    if (r.error) { toast(r.error); return; }
    const b = r.bill;
    if (!vendor.value && b.vendor_name) vendor.value = b.vendor_name;
    if (!no.value && b.bill_no) no.value = b.bill_no;
    if (b.bill_date) date.value = b.bill_date;
    if (b.total && !amount.value) amount.value = String(b.total);
    toast(b.total ? 'Amount read from the bill. Please check it.' : 'No total was found on the bill. Type the amount in.');
  });
  const node = h('div', null,
    h('div', { class: 'actions', style: 'margin-bottom:10px' }, h('button', { class: 'btn sm', type: 'button', onclick: () => file.click() }, icon('upload', 15), 'Attach the bill'), name, file),
    h('div', { class: 'form-grid' }, field('Bill amount (Rs.)', amount), field('Shop or vendor', vendor), field('Bill number', no), field('Bill date', date)));
  return { node, filled: () => !!(doc || amount.value), value: () => ({ document_id: doc && doc.id, amount: amount.value, vendor_name: vendor.value, bill_no: no.value, bill_date: date.value }) };
}

function billDialog(i, done) {
  const bill = billFields(i.dispatch_source);
  const lps = i.local_choices || [];
  const lp = select([['', 'No, attach a bill below'], ...lps.map((x) => [x.id, x.number + ', ' + x.vendor_name + ', ' + fdate(x.bill_date) + (x.total == null ? '' : ', ' + inr(x.total))])], '');
  lp.addEventListener('change', () => { bill.node.style.display = lp.value ? 'none' : ''; });
  const m = modal({ wide: true, title: 'Add a bill to ' + i.number, body: [h('p', { class: 'muted' }, 'For material bought or sent without a purchase order. The amount shows on this indent.'), lps.length ? field('Already recorded as a local purchase?', lp) : null, bill.node],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
      const r = await run(e.currentTarget, () => POST('/indents/' + i.id + '/add-bill', lp.value ? { lp_id: lp.value } : bill.value()), 'Bill added'); if (r) { m.close(); done(); } } }, 'Add bill')] });
}

function billsTable(i, done) {
  const total = i.bills.reduce((a, b) => a + (b.amount || 0), 0);
  return h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['Shop', 'Amount', 'Bill', ''].map((t, k) => h('th', { class: k === 1 ? 'num' : '' }, t)))),
    h('tbody', null, i.bills.map((b) => h('tr', null, h('td', null, b.vendor_name, h('div', { class: 'cell-sub' }, 'Added by ' + b.recorded_by)),
      h('td', { class: 'num' }, b.amount == null ? '' : inr(b.amount)),
      h('td', null, (b.bill_no ? b.bill_no + ', ' : '') + fdate(b.bill_date), b.file ? h('div', { class: 'cell-sub' }, fileLink(b.file)) : null, b.lp_id ? h('div', { class: 'cell-sub' }, h('a', { href: '#/local/' + b.lp_id }, 'Local purchase ' + b.lp_number)) : null),
      h('td', null, b.can_remove ? h('button', { class: 'btn sm', onclick: async (e) => { const btn = e.currentTarget; if (!(await confirmBox({ title: 'Remove this bill', text: 'Its amount is taken off the indent.', confirm: 'Remove', danger: true }))) return; const r = await run(btn, () => POST('/indents/' + i.id + '/remove-bill', { bill_id: b.id }), 'Bill removed'); if (r) done(); } }, 'Remove') : null)))),
    i.bill_value != null ? h('tfoot', null, h('tr', null, h('td', null, 'Total without a PO'), h('td', { class: 'num' }, inr(total)), h('td'), h('td'))) : null));
}

// ---------------------------------------------------------------- detail
const FLOW = [['draft', 'Draft'], ['pending_approval', 'Approval'], ['approved', 'Approved'], ['in_procurement', 'Procurement'], ['completed', 'Received']];
function steps(status) {
  const idx = { draft: 0, returned_for_revision: 0, rejected: 1, cancelled: 2, pending_approval: 1, approved: 2, in_procurement: 3, completed: 4 }[status];
  return h('div', { class: 'steps' }, FLOW.map(([k, label], i) => h('div', { class: 'step ' + ((status === 'rejected' && i === 1) || (status === 'cancelled' && i === 2) ? 'bad' : i < idx ? 'done' : i === idx ? (status === 'completed' ? 'done' : 'now') : '') }, status === 'rejected' && i === 1 ? 'Rejected' : status === 'cancelled' && i === 2 ? 'Cancelled' : status === 'returned_for_revision' && i === 0 ? 'Returned' : label)));
}

async function detail({ id }) {
  const i = await GET('/indents/' + id);
  const has = (a) => i.actions.includes(a);
  const act = (path, msg, body) => async (e) => { const r = await run(e.currentTarget, () => POST('/indents/' + id + '/' + path, body || {}), msg); if (r) refresh(); };
  const withRemarks = (path, cfg, msg) => async (e) => {
    const v = await askRemarks(cfg); if (v == null) return;
    const r = await run(e.currentTarget, () => POST('/indents/' + id + '/' + path, { remarks: v }), msg); if (r) refresh();
  };
  const refresh = () => { window.dispatchEvent(new HashChangeEvent('hashchange')); };

  const buttons = [];
  if (has('edit')) buttons.push(h('a', { class: 'btn', href: '#/indents/' + id + '/edit' }, icon('edit', 16), i.status === 'draft' ? 'Edit' : 'Revise'));
  if (has('submit')) buttons.push(h('button', { class: 'btn primary', onclick: async (e) => { if (await confirmBox({ title: 'Submit for approval', text: 'This indent goes to your approver for a decision.', confirm: 'Submit' })) {
    const btn = e.currentTarget;
    const r = await run(btn, async () => {
      try { return await POST('/indents/' + id + '/submit', {}); }
      catch (err) {
        if (!/^DUPLICATE:/.test(err.message)) throw err;
        if (!(await confirmBox({ title: 'This looks like a repeat', text: err.message.replace(/^DUPLICATE:\s*/, ''), confirm: 'Submit anyway' }))) return null;
        return POST('/indents/' + id + '/submit', { allow_duplicate: true });
      }
    }, 'Submitted for approval');
    if (r) refresh();
  } } }, icon('send', 16), i.status === 'draft' ? 'Submit for approval' : 'Resubmit'));
  if (has('delete')) buttons.push(h('button', { class: 'btn danger', onclick: async (e) => { if (await confirmBox({ title: 'Delete draft', text: 'This draft will be deleted.', confirm: 'Delete', danger: true })) { await run(e.currentTarget, () => DEL('/indents/' + id), 'Draft deleted'); location.hash = '#/indents'; } } }, icon('trash', 16), 'Delete'));
  if (has('approve')) buttons.push(h('button', { class: 'btn ok', onclick: (e) => approveDialog(i, e.currentTarget, refresh) }, icon('check', 16), 'Approve'));
  if (has('cancel')) buttons.push(h('button', { class: 'btn danger', onclick: withRemarks('cancel', { title: 'Cancel indent ' + i.number, label: 'Why it is being cancelled', hint: 'Nothing has been ordered or sent against it. ' + i.creator + ' and procurement are told.', confirm: 'Cancel indent', danger: true }, 'Indent cancelled') }, icon('xc', 16), 'Cancel indent'));
  if (has('return')) buttons.push(h('button', { class: 'btn', onclick: withRemarks('return', { title: 'Return for revision', label: 'What should be corrected', confirm: 'Return to ' + i.creator }, 'Returned for revision') }, icon('undo', 16), 'Return'));
  if (has('reject')) buttons.push(h('button', { class: 'btn danger', onclick: withRemarks('reject', { title: 'Reject indent', label: 'Reason for rejecting', confirm: 'Reject', danger: true }, 'Indent rejected') }, icon('xc', 16), 'Reject'));
  if (has('escalate')) buttons.push(h('button', { class: 'btn', onclick: withRemarks('escalate', { title: 'Escalate indent', label: 'Why are you escalating', hint: 'It goes to the next person above you who can decide it, and you are told the outcome.', confirm: 'Escalate' }, 'Escalated') }, icon('up', 16), i.status === 'pending_approval' && !can('po.approve') ? 'Refer to MD' : 'Escalate'));
  if (has('take_over')) buttons.push(h('button', { class: 'btn', onclick: withRemarks('take-over', { title: 'Take over this decision', label: 'Why are you taking this over', hint: 'It is waiting on ' + i.waiting_on_name + '. The takeover is recorded.', confirm: 'Take over' }, 'You now hold this indent') }, icon('usercheck', 16), 'Take over'));
  if (has('assign')) buttons.push(h('button', { class: 'btn', onclick: () => assignDialog(i, refresh) }, icon('user', 16), can('po.close') ? 'Assign or buy locally' : 'Take this indent'));
  if (has('create_po')) buttons.push(h('a', { class: 'btn primary', href: '#/pos/new?indent=' + id }, icon('cart', 16), 'Create purchase order'));
  if (has('dispatch')) buttons.push(h('button', { class: 'btn', onclick: () => dispatchDialog(i, refresh) }, icon('truck', 16), can('po.create') ? 'Send without a PO' : 'Bought: send to stores'));
  if (has('add_bill')) buttons.push(h('button', { class: 'btn', onclick: () => billDialog(i, refresh) }, icon('upload', 16), 'Add bill'));
  if (has('receive')) buttons.push(h('a', { class: 'btn primary', href: '#/receipts/new/dispatch/' + id }, icon('package', 16), 'Receive material'));
  if (has('close_short')) buttons.push(h('button', { class: 'btn danger', onclick: withRemarks('close-short', { title: 'Close short', label: 'Why the balance will not be supplied', hint: 'Every item not yet received is closed short and the indent completes.', confirm: 'Close short', danger: true }, 'Closed short') }, 'Close short'));

  if (i.status !== 'draft' && can('indent.create')) buttons.push(h('button', { class: 'btn', onclick: async (e) => { const r = await run(e.currentTarget, () => POST('/indents/' + id + '/duplicate'), 'Copied to a new draft'); if (r) location.hash = '#/indents/' + r.id + '/edit'; } }, icon('copy', 16), 'Duplicate'));
  const waiting = i.status === 'pending_approval' ? h('div', { class: 'callout info' }, icon('clock'), h('div', null, h('b', null, 'Waiting for ' + i.waiting_on_name + '. '), i.waiting_on === S.me.id ? 'This is waiting for your decision.' : 'Only this person, or someone above them who takes it over, can decide it.')) : null;
  const sent = ['returned_for_revision', 'rejected', 'cancelled'].includes(i.status) ? h('div', { class: 'callout ' + (i.status === 'returned_for_revision' ? 'warn' : 'bad') }, icon('alert'), h('div', null, h('b', null, (i.status === 'rejected' ? 'Rejected' : i.status === 'cancelled' ? 'Cancelled' : 'Returned for revision') + ': '), i.last_remarks || '')) : null;

  const cut = i.items.some((x) => x.asked_quantity != null);
  const itemsTable = h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['#', 'Material', 'Unit', cut ? 'Asked' : 'Quantity', ...(cut ? ['Approved'] : []), 'On PO', 'Sent', 'Received', 'Short', 'To order', 'Progress'].map((t, k) => h('th', { class: k >= 3 && k < (cut ? 10 : 9) ? 'num' : '' }, t)))),
    h('tbody', null, i.items.map((x) => h('tr', null, h('td', null, x.line_no), h('td', null, x.description, x.remarks ? h('div', { class: 'cell-sub' }, x.remarks) : null, x.line_note ? h('div', { class: 'cell-sub' }, (x.quantity > 0 ? 'Approver: ' : 'Not approved: ') + x.line_note) : null), h('td', null, x.unit),
      h('td', { class: 'num' }, num(x.asked_quantity != null ? x.asked_quantity : x.quantity)), ...(cut ? [h('td', { class: 'num' }, x.quantity > 0 ? num(x.quantity) : h('span', { class: 'badge danger' }, 'Not approved'))] : []), h('td', { class: 'num' }, num(x.ordered)), h('td', { class: 'num' }, num(x.dispatched)), h('td', { class: 'num' }, num(x.received)), h('td', { class: 'num' }, num(x.closed_short)),
      h('td', { class: 'num' }, i.status === 'draft' ? '' : num(x.open_to_order)), h('td', null, h('div', { class: 'progress' }, h('i', { style: 'width:' + (x.quantity > 0 ? Math.min(100, Math.round((x.received + x.closed_short) / x.quantity * 100)) : 0) + '%' }))))))));

  const side = [
    section('Details', kv([['Site', i.site + ' (' + i.site_code + ')'], ['Raised by', i.creator], ['Needed by', fdate(i.required_date)], ['Sent from', i.dispatch_source], ['Expected at site', i.dispatch_expected ? fdate(i.dispatch_expected) : null], ['Priority', h('span', { class: 'pill ' + (i.priority === 'urgent' ? 'urgent' : '') }, i.priority)],
      ['Purpose', i.purpose], ['Amount', i.amount ? inr(i.amount) + (i.po_value && i.bill_value ? ' (PO ' + inr(i.po_value) + ', without PO ' + inr(i.bill_value) + ')' : '') : null], ['Submitted', fdatetime(i.submitted_at)], ['Handled by', i.assigned_to_name]])),
    section('Documents & Drawings', attachments({ docs: i.documents, entityType: 'indent', entityId: id, kinds: true, items: i.items, canAdd: has('edit') || has('create_po'), canRemove: has('edit') || has('create_po'), onChange: () => {} })),
  ];
  const discuss = i.status === 'draft' ? null : section('Discussion', commentsBox({ comments: i.comments, kind: 'indent', id }));
  const main = [
    section('Items', itemsTable),
    i.status === 'draft' ? null : section('Purchase orders (' + i.pos.length + ')', i.pos.length ? listTable({ columns: [
      { key: 'number', label: 'PO', render: (r) => h('a', { href: '#/pos/' + r.id, class: 'mono' }, r.number || 'Draft') }, { key: 'vendor', label: 'Vendor', render: (r) => r.vendor || '' },
      { key: 'total', label: 'Value', cls: 'num', render: (r) => r.total == null ? '' : inr(r.total) }, { key: 'status', label: 'Status', render: (r) => badge(r.status) }], rows: i.pos, onRow: (r) => { location.hash = '#/pos/' + r.id; } }) : h('p', { class: 'muted' }, 'No purchase order yet.')),
    i.bills.length ? section('Bills without a PO (' + i.bills.length + ')', billsTable(i, refresh)) : null,
    i.grns.length ? section('Receipts (' + i.grns.length + ')', listTable({ columns: [{ key: 'number', label: 'GRN', render: (r) => h('a', { href: '#/receipts/' + r.id, class: 'mono' }, r.number) }, { key: 'received_at', label: 'Received', render: (r) => fdatetime(r.received_at) },
      { key: 'received_by', label: 'By' }, { key: 'flagged', label: 'Condition', render: (r) => r.flagged ? h('span', { class: 'badge danger' }, 'Damaged or rejected') : h('span', { class: 'badge success' }, 'Good') }], rows: i.grns, onRow: (r) => { location.hash = '#/receipts/' + r.id; } })) : null,
  ];
  main.push(discuss);
  main.push(section('History', timelineView(i.timeline)));
  return h('div', null,
    printHead('Material Indent ' + (i.number || 'Draft')),
    h('button', { class: 'back', onclick: () => { location.hash = '#/indents'; } }, 'All indents'),
    pageHead((i.number || 'Draft indent'), i.site + ' · ' + i.items.length + ' item' + (i.items.length === 1 ? '' : 's'), badge(i.stage || i.status, i.overdue), pdfButtons('indent', id), h('button', { class: 'btn no-print', onclick: () => window.print() }, icon('printer', 16), 'Print')),
    steps(i.status), waiting, sent,
    buttons.length ? h('div', { class: 'actions', style: 'margin-bottom:16px' }, buttons) : null,
    h('div', { class: 'grid main-side' }, h('div', null, main), h('div', null, side)));
}

function assignDialog(i, done) {
  const canPick = can('po.close');
  const sel = select(S.lookups.buyers.map((b) => [b.id, b.local ? b.name + ' (local purchase)' : b.name]), S.me.id);
  const m = modal({ title: canPick ? 'Assign indent ' + i.number : 'Take indent ' + i.number, body: [h('p', { class: 'muted' }, canPick ? 'The buyer is notified and the indent moves to procurement.' : 'You will be recorded as the buyer handling this indent.'), canPick ? field('Buyer', sel) : null],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => { const r = await run(e.currentTarget, () => POST('/indents/' + i.id + '/assign', { buyer_id: canPick ? sel.value : S.me.id }), 'Assigned'); if (r) { m.close(); done(); } } }, canPick ? 'Assign' : 'Take')] });
}

function dispatchDialog(i, done) {
  const open = i.items.filter((x) => x.open_to_order > 0);
  const inputs = open.map((x) => h('input', { type: 'number', min: 0, max: x.open_to_order, step: 'any', class: 'num', 'aria-label': 'Quantity of ' + x.description }));
  const rem = h('textarea', { rows: 3, placeholder: 'What is being sent, vehicle or challan number' });
  const src = h('input', { placeholder: 'e.g. Own stock at Kokapet, or the vendor name' });
  const due = h('input', { type: 'date' });   // past dates too: earlier purchases are entered after the fact
  const bill = billFields('');
  const m = modal({ wide: true, title: 'Send material to site without a purchase order', body: [
    h('p', { class: 'muted' }, 'Use this for stock sent from another site or the central store. The storekeeper then receives it against a GRN.'),
    h('table', { class: 'table items' }, h('thead', null, h('tr', null, ['Material', 'Open', 'Send now'].map((t, k) => h('th', { class: k ? 'num' : '' }, t)))),
      h('tbody', null, open.map((x, k) => h('tr', null, h('td', null, x.description), h('td', { class: 'num' }, num(x.open_to_order) + ' ' + x.unit), h('td', { class: 'num' }, inputs[k]))))), h('div', { class: 'form-grid', style: 'margin-top:12px' }, field('Source: own stock, another site or a vendor', src, { required: true }), field('Expected at site on', due, { required: true })), field('Notes', rem, { required: true }),
      h('h4', { style: 'margin:14px 0 4px' }, 'Bill (if it was bought)'), h('p', { class: 'muted' }, 'Leave empty for own stock. You can also add it later with Add bill.'), bill.node],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
      const lines = open.map((x, k) => ({ item_id: x.id, quantity: Number(inputs[k].value || 0) }));
      const r = await run(e.currentTarget, () => POST('/indents/' + i.id + '/dispatch', { lines, remarks: rem.value, source: src.value, expected_date: due.value, bill: bill.filled() ? { ...bill.value(), vendor_name: bill.value().vendor_name || src.value } : null }), 'Recorded as sent to site'); if (r) { m.close(); done(); } } }, 'Mark as sent')] });
}
