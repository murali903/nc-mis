import { filePicker, pdfButtons, fileActions, h, icon, GET, POST, PUT, badge, fdate, fdatetime, num, inr, words, field, select, section, empty, pageHead, kv, listTable, timelineView, attachments, askRemarks, confirmBox, modal, run, toast, rowsEditor, commentsBox, statusLabel, STATUS_OPTIONS, droppedTabs } from './lib.js';
import { S, can, loadLookups } from './state.js';
import { poCols } from './pages-home.js';

export const poRoutes = [['/pos', list], ['/pos/new', form], ['/pos/:id', detail], ['/pos/:id/edit', form], ['/pos/:id/print', printView]];

async function list({ query }) {
  const rows = await GET('/pos');
  const vendors = [...new Set(rows.map((r) => r.vendor).filter(Boolean))].map((v) => [v, v]);
  return h('div', null, pageHead('Purchase orders', 'Orders to vendors for approved indents, with approval by value.', can('po.create') ? h('a', { class: 'btn primary', href: '#/pos/new' }, icon('plus', 16), 'New purchase order') : null),
    droppedTabs({ route: '/pos', query, rows, isDropped: (r) => r.status === 'cancelled', label: 'Cancelled', table: (shown, dropped) => listTable({ columns: [...poCols().slice(0, 1), { key: 'indent_number', label: 'Indent', render: (r) => indentLinks(r) }, ...poCols().slice(1),
      { key: 'delivery_date', label: 'Delivery', render: (r) => fdate(r.delivery_date) }, { key: 'waiting_on_name', label: 'Waiting on', render: (r) => r.waiting_on_name || '' }, { key: 'creator', label: 'Raised by' }],
      rows: shown, searchKeys: ['vendor', 'site', 'indent_number', 'creator', 'delivery_date', 'created_at'], csvName: 'purchase-orders', dateKey: (r) => r.issued_at || r.created_at, dateLabel: 'Issued or created in',
      filters: [{ key: 'status', label: 'All statuses', options: STATUS_OPTIONS(dropped ? ['cancelled'] : ['draft', 'pending_approval', 'approved', 'issued', 'partially_fulfilled', 'fulfilled', 'closed']) }, { key: 'vendor', label: 'All vendors', options: vendors },
        { key: 'site', label: 'All sites', options: [...new Set(rows.map((r) => r.site))].sort().map((v) => [v, v]) },
        { key: 'waiting_on_name', label: 'Waiting on anyone', options: [...new Set(rows.map((r) => r.waiting_on_name).filter(Boolean))].sort().map((v) => [v, v]) }],
      onRow: (r) => { location.hash = '#/pos/' + r.id; }, emptyMsg: 'No purchase orders yet' }) }));
}

// The indents an order serves, each as a link.
function indentLinks(p) {
  if (!p.indents.length) return h('span', { class: 'muted' }, 'None');
  return h('div', null, p.indents.map((i) => h('div', null, h('a', { href: '#/indents/' + i.id, class: 'mono', onclick: (e) => e.stopPropagation() }, i.number || 'Draft'))));
}

// ---------------------------------------------------------------- form
const TERMS = [['payment', 'Payment terms', ['Advance', '7 days from receipt', '15 days from receipt', '30 days from receipt', '45 days from receipt', 'Against delivery']],
  ['delivery', 'Delivery terms', ['Delivered to site', 'Ex-works, our transport', 'Within 3 days of order', 'Within 7 days of order']],
  ['freight', 'Freight', ['Included in the rate', 'Extra at actuals', 'To pay at site']], ['warranty', 'Warranty or test certificates', ['Manufacturer test certificate with each lot', 'As per IS standard', 'Not applicable']]];

async function form({ id, query }) {
  let po = null, ind = null;
  if (id) { po = await GET('/pos/' + id); if (!po.actions.includes('edit')) throw new Error('This purchase order can no longer be edited'); }
  // One order can serve several indents of the same site. `more` holds the extra ones, comma separated in the address.
  const indentId = po ? po.indent_id : query.get('indent');
  if (indentId) ind = await GET('/indents/' + indentId);
  const extra = (query.get('more') !== null ? query.get('more').split(',') : po ? po.indents.slice(1).map((i) => i.id) : []).filter((x) => x && x !== indentId);
  const inds = ind ? [ind, ...await Promise.all(extra.map((x) => GET('/indents/' + x)))] : [];
  const here = po ? '#/pos/' + po.id + '/edit' : '#/pos/new';
  const goWith = (ids) => { location.hash = here + '?' + (po ? '' : 'indent=' + indentId + '&') + 'more=' + ids.join(','); };
  const v = S.lookups.vendors.filter((x) => x.active || (po && x.id === po.vendor_id));
  const vendor = select([['', 'Select a vendor']].concat(v.map((x) => [x.id, x.name])), po ? po.vendor_id || '' : '');
  const date = h('input', { type: 'date', value: po ? po.delivery_date || '' : '' });
  const remarks = h('textarea', { rows: 2, placeholder: 'Anything the approver should know. Instructions for the vendor go in the terms.' }); remarks.value = po ? po.remarks || '' : '';
  const decl = h('textarea', { rows: 2, placeholder: 'Only if there is no quotation: say why' }); decl.value = po ? po.quotation_declaration || '' : '';
  const reason = h('textarea', { rows: 2, placeholder: 'Why is this being bought without an indent' }); reason.value = po ? po.no_indent_reason || '' : '';
  // The office the PO is issued from: its address and GSTIN print on the PO. It follows the site until changed by hand.
  const officeOf = (siteId) => (S.lookups.sites.find((s) => s.id === siteId) || {}).office_id || '';
  const officeSel = select([['', 'Office of the delivery site']].concat(S.lookups.offices.filter((o) => o.active || (po && o.id === po.office_id)).map((o) => [o.id, o.name + (o.state ? ', ' + o.state : '')])), po ? po.office_id : officeOf(ind ? ind.site_id : ''));
  let officeTouched = !!po;
  officeSel.addEventListener('change', () => { officeTouched = true; });
  const siteSel = select([['', 'Choose a site']].concat(S.lookups.sites.filter((s) => s.active).map((s) => [s.id, s.name + ' (' + s.code + ')'])), po ? po.site_id : '');
  // Under the choice, the address that will print, so the buyer sees exactly which letterhead goes out.
  const officePreview = h('div', { class: 'muted small', style: 'margin-top:6px;white-space:pre-line' });
  const showOffice = () => {
    const o = S.lookups.offices.find((x) => x.id === (officeSel.value || officeOf(ind ? ind.site_id : siteSel.value)));
    officePreview.textContent = o ? [o.name + ' office', o.address, [[o.city, o.pincode].filter(Boolean).join(' '), o.state].filter(Boolean).join(', '), o.gstin ? 'GSTIN ' + o.gstin : 'No GSTIN entered for this office'].filter(Boolean).join(String.fromCharCode(10)) : 'Choose the delivery site, or an office.';
  };
  siteSel.addEventListener('change', () => { if (!officeTouched) officeSel.value = officeOf(siteSel.value); showOffice(); });
  officeSel.addEventListener('change', showOffice);
  showOffice();
  const terms = Object.fromEntries(TERMS.map(([k]) => [k, h('input', { list: 'terms-' + k, value: po ? po.terms[k] || '' : '', placeholder: 'Choose or type' })]));
  const notes = h('textarea', { rows: 2, placeholder: 'Other terms' }); notes.value = po ? (po.terms.notes || '') : '';
  const gstDefault = Number(S.lookups.settings.default_gst || 18);

  let rows;
  if (ind) {
    const existing = new Map((po ? po.items : []).map((x) => [x.indent_item_id, x]));
    rows = inds.flatMap((from) => from.items.map((x) => {
      const mine = existing.get(x.id);
      const room = x.open_to_order + (mine ? mine.quantity : 0);
      // a line of an indent just added to a saved order starts ticked, like a new order
      const fresh = !po || !po.indents.some((i) => i.id === from.id);
      return { indent_number: from.number, indent_item_id: x.id, asked_as: x.description, description: mine ? mine.description : x.description, unit: x.unit, asked: x.quantity, room, include: mine ? true : x.open_to_order > 0 && fresh, quantity: mine ? mine.quantity : (x.open_to_order || ''), rate: mine ? mine.rate : '', gst_pct: mine ? mine.gst_pct : gstDefault, over_reason: mine ? mine.over_reason || '' : '' };
    }));
  } else {
    rows = po && po.items.length ? po.items.map((x) => ({ description: x.description, unit: x.unit, quantity: x.quantity, rate: x.rate, gst_pct: x.gst_pct })) : [{ description: '', unit: '', quantity: '', rate: '', gst_pct: gstDefault }];
  }
  const totalBox = h('div', { class: 'right', style: 'font-size:13.5px' });
  const lineAmt = (r) => (Number(r.quantity) || 0) * (Number(r.rate) || 0) * (1 + (Number(r.gst_pct) || 0) / 100);
  const used = (r) => (ind ? r.include : true);
  const footer = (rs) => {
    const live = rs.filter(used); const sub = live.reduce((a, r) => a + (Number(r.quantity) || 0) * (Number(r.rate) || 0), 0); const tot = live.reduce((a, r) => a + lineAmt(r), 0);
    const onThem = new Map(inds.flatMap((i) => i.pos).map((p) => [p.id, p]));
    const others = [...onThem.values()].filter((p) => !['cancelled', 'closed'].includes(p.status) && (!po || p.id !== po.id)).reduce((a, p) => a + (p.total || 0), 0);
    const limit = S.me.po_limit;
    const hint = S.me.permissions.includes('po.approve') ? (limit == null ? 'No ceiling on your approval.' : (others + tot <= limit ? 'Within your limit of ' + inr(limit) + ': you can issue it directly.' : 'Above your limit of ' + inr(limit) + ': it goes up for approval.')) : 'It goes up the reporting line for approval.';
    return [h('tr', null, h('td', { colspan: ind ? 7 : 6, class: 'right' }, 'Subtotal'), h('td', { class: 'num' }, inr(sub)), h('td')),
      h('tr', null, h('td', { colspan: ind ? 7 : 6, class: 'right' }, 'GST'), h('td', { class: 'num' }, inr(tot - sub)), h('td')),
      h('tr', null, h('td', { colspan: ind ? 7 : 6, class: 'right' }, 'Total'), h('td', { class: 'num' }, inr(tot)), h('td')),
      h('tr', null, h('td', { colspan: (ind ? 9 : 8), class: 'muted small' }, (others ? 'Other live POs on ' + (inds.length > 1 ? 'these indents' : 'this indent') + ': ' + inr(others) + '. ' : '') + hint))];
  };
  const cols = ind ? [
    { label: 'Use', static: (r) => { const c = h('input', { type: 'checkbox', checked: r.include, 'aria-label': 'Include ' + r.description, onchange: () => { r.include = c.checked; ed.redraw(); } }); return c; }, width: '48px' },
    { key: 'description', label: 'Material (name on the PO)', width: '34%', locked: (r) => !r.include, sub: (r) => (inds.length > 1 ? r.indent_number + ': ' : 'Indent: ') + r.asked_as + '. Asked ' + num(r.asked) + ' ' + r.unit + ', open ' + num(r.room) },
    { key: 'quantity', label: 'Quantity', type: 'number', cls: 'num', width: '100px', locked: (r) => !r.include },
    { key: 'unit', label: 'Unit', static: (r) => r.unit, width: '60px' },
    { key: 'rate', label: 'Rate (Rs.)', type: 'number', cls: 'num', width: '110px', locked: (r) => !r.include },
    { key: 'gst_pct', label: 'GST %', type: 'number', cls: 'num', width: '80px', locked: (r) => !r.include },
    { label: 'Amount', cls: 'num', calc: (r) => r.include ? inr(lineAmt(r)) : '' },
  ] : [
    { key: 'description', label: 'Material / description', width: '34%', catalogue: true }, { key: 'quantity', label: 'Quantity', type: 'number', cls: 'num', width: '100px' }, { key: 'unit', label: 'Unit', list: 'units', width: '90px' },
    { key: 'rate', label: 'Rate (Rs.)', type: 'number', cls: 'num', width: '110px' }, { key: 'gst_pct', label: 'GST %', type: 'number', cls: 'num', width: '80px' }, { label: 'Amount', cls: 'num', calc: (r) => inr(lineAmt(r)) }];
  const ed = rowsEditor({ rows, columns: cols, blank: () => ({ description: '', unit: '', quantity: '', rate: '', gst_pct: gstDefault }), canAdd: !ind, canRemove: () => !ind, footer, onChange: () => overBox() });
  const overWrap = h('div');
  function overBox() {
    if (!ind) return;
    const over = rows.filter((r) => r.include && Number(r.quantity) > r.room);
    overWrap.replaceChildren(...over.map((r) => h('div', { class: 'callout warn' }, icon('alert'), h('div', { style: 'flex:1' }, h('b', null, r.description + ': '), 'more than the indent asked for or has left.',
      h('input', { style: 'margin-top:6px', placeholder: 'Reason for ordering more (shown to the approver)', value: r.over_reason || '', oninput: (e) => { r.over_reason = e.target.value; } })))));
  }
  overBox();

  const payload = () => ({
    office_id: officeSel.value || undefined, indent_id: ind ? ind.id : null, indent_ids: inds.map((i) => i.id), site_id: ind ? ind.site_id : siteSel.value, vendor_id: vendor.value, delivery_date: date.value, remarks: remarks.value, quotation_declaration: decl.value,
    version: po ? po.version : undefined, no_indent_reason: reason.value, terms: { ...Object.fromEntries(Object.entries(terms).map(([k, el]) => [k, el.value])), notes: notes.value },
    items: rows.filter(used).filter((r) => ind ? Number(r.quantity) > 0 : true).map((r) => ({ indent_item_id: r.indent_item_id, description: r.description, unit: r.unit, quantity: r.quantity, rate: r.rate, gst_pct: r.gst_pct, over_reason: r.over_reason })),
  });
  const picker = filePicker({ category: 'quotation' });
  const save = async (btn) => {
    const r = await run(btn, async () => {
      const out = po ? await PUT('/pos/' + po.id, payload()) : await POST('/pos', payload());
      if (picker.count) { const bad = await picker.upload('po', out.id, []); if (bad) toast(bad + ' file(s) could not be attached; add them from the order page', 'err'); }
      return out;
    }, 'Draft saved');
    if (r) location.hash = '#/pos/' + r.id;
  };
  let indentBox = null;
  if (ind) {
    const taken = new Set(inds.map((i) => i.id));
    const choices = (await GET('/indents')).filter((i) => ['approved', 'in_procurement'].includes(i.status) && i.site === ind.site && !taken.has(i.id));
    const pick = select([['', 'Choose an indent to add']].concat(choices.map((i) => [i.id, i.number + ' · ' + (i.first_item || '')])), '');
    pick.addEventListener('change', () => { if (pick.value) goWith([...inds.slice(1).map((i) => i.id), pick.value]); });
    indentBox = section('Indents on this order',
      h('ul', { class: 'files' }, inds.map((i, k) => h('li', null, h('a', { class: 'mono', href: '#/indents/' + i.id }, i.number), h('span', { class: 'muted small' }, i.items.length + ' item' + (i.items.length === 1 ? '' : 's')),
        k ? h('button', { class: 'btn sm', onclick: () => goWith(inds.slice(1).filter((x) => x.id !== i.id).map((x) => x.id)) }, 'Remove') : null))),
      choices.length ? field('Add another indent', pick, { hint: 'Approved indents of ' + ind.site + '. Add them before typing rates: the lines are loaded again.' }) : h('p', { class: 'muted small' }, 'No other approved indent is open for this site.'));
  }
  return h('div', null,
    h('button', { class: 'back', onclick: () => history.back() }, 'Back'),
    pageHead(po ? (po.number ? 'Amend ' + po.number : 'Edit draft purchase order') : 'New purchase order', ind ? 'For indent' + (inds.length > 1 ? 's ' : ' ') + inds.map((i) => i.number).join(', ') + ' · ' + ind.site : 'Not tied to an indent: a reason is required and the MD always approves.'),
    po && po.last_remarks ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Sent back: '), po.last_remarks)) : null,
    indentBox,
    section('Order', h('div', { class: 'form-grid' },
      field('Vendor', vendor, { required: true, hint: can('vendor.manage') ? h('a', { href: '#/vendors' }, 'Add a vendor') : null }), field('Delivery date', date, { required: true }),
      ind ? null : field('Delivery site', siteSel, { required: true }),
      po && po.number ? field('Issued from', h('div', null, officeSel.selectedOptions[0] ? officeSel.selectedOptions[0].textContent : ''), { hint: 'Fixed once the PO has a number' })
        : h('div', null, field('Issued from', officeSel, { hint: 'Its address and GSTIN print on the PO' }), officePreview), ind ? null : h('div', { class: 'wide' }, field('Reason for buying without an indent', reason, { required: true })),
      h('div', { class: 'wide' }, field('Remarks', remarks, { required: true, hint: 'For approvers only. Not printed on the PO.' })))),
    section('Items', overWrap, ed.node),
    section('Terms', h('div', { class: 'form-grid' }, TERMS.map(([k, label, opts]) => [h('datalist', { id: 'terms-' + k }, opts.map((o) => h('option', { value: o }))), field(label, terms[k])]), h('div', { class: 'wide' }, field('Other terms', notes)))),
    section('Quotation', h('p', { class: 'muted' }, 'Attach the vendor\'s quotation and any comparison (PDF or image), or explain here why there is none.'), po ? null : picker.node, field('Reason there is no quotation', decl)),
    h('div', { class: 'actions', style: 'justify-content:flex-end' }, h('button', { class: 'btn', onclick: () => history.back() }, 'Cancel'), h('button', { class: 'btn primary', onclick: (e) => save(e.currentTarget) }, icon('check', 16), 'Save draft')));
}

// ---------------------------------------------------------------- detail
const FLOW = [['draft', 'Draft'], ['pending_approval', 'Approval'], ['approved', 'Approved'], ['issued', 'Issued'], ['fulfilled', 'Received'], ['closed', 'Closed']];
function steps(status, direct) {
  const idx = { draft: 0, pending_approval: 1, approved: 2, issued: 3, partially_fulfilled: 4, fulfilled: 4, closed: 5, cancelled: 0 }[status];
  return h('div', { class: 'steps' }, FLOW.map(([k, label], i) => h('div', { class: 'step ' + (status === 'cancelled' ? '' : i < idx ? 'done' : i === idx ? (status === 'closed' ? 'done' : 'now') : '') }, k === 'fulfilled' && status === 'partially_fulfilled' ? 'Part received' : label)));
}
function checklist(p) {
  const hasQuote = p.documents.some((d) => d.category === 'quotation');
  const items = [['Vendor chosen', !!p.vendor_id], ['Delivery date', !!p.delivery_date], ['Remarks', !!p.remarks], ['Every item has quantity and rate', p.items.length > 0 && p.items.every((x) => x.quantity > 0 && x.rate > 0)],
    ['Quotation attached, or reason given', hasQuote || !!p.quotation_declaration]].concat(p.indent_id ? [] : [['Reason for no indent', !!p.no_indent_reason]]);
  return h('ul', { class: 'files' }, items.map(([t, ok]) => h('li', null, icon(ok ? 'checkc' : 'xc', 17), h('span', { style: 'color:' + (ok ? 'var(--ok)' : 'var(--bad)') }, t))));
}

async function detail({ id }) {
  const p = await GET('/pos/' + id);
  const has = (a) => p.actions.includes(a);
  const refresh = () => window.dispatchEvent(new HashChangeEvent('hashchange'));
  const act = (path, msg, body) => async (e) => { const r = await run(e.currentTarget, () => POST('/pos/' + id + '/' + path, body || {}), msg); if (r) refresh(); };
  const withRemarks = (path, cfg, msg) => async (e) => { const v = await askRemarks(cfg); if (v == null) return; const r = await run(e.currentTarget, () => POST('/pos/' + id + '/' + path, { remarks: v }), msg); if (r) refresh(); };
  const b = [];
  if (has('edit')) b.push(h('a', { class: 'btn', href: '#/pos/' + id + '/edit' }, icon('edit', 16), 'Edit'));
  if (has('submit')) b.push(h('button', { class: 'btn primary', onclick: async (e) => { if (await confirmBox({ title: 'Submit for approval', text: 'It goes to the nearest person above you whose limit covers ' + inr(p.value_for_limit) + '.', confirm: 'Submit' })) act('submit', 'Submitted for approval')(e); } }, icon('send', 16), 'Submit for approval'));
  if (has('issue')) b.push(h('button', { class: 'btn ' + (has('submit') ? '' : 'primary'), onclick: async (e) => { if (await confirmBox({ title: 'Issue purchase order', text: p.status === 'draft' ? 'This is within your limit, so you can issue it directly. The people above you are told.' : 'Issue this approved purchase order to the vendor?', confirm: 'Issue' })) act('issue', 'Purchase order issued')(e); } }, icon('check', 16), p.status === 'draft' ? 'Issue directly' : 'Issue'));
  if (has('approve')) b.push(h('button', { class: 'btn ok', onclick: withRemarks('approve', { title: 'Approve ' + p.number, label: 'Remarks', hint: 'Value for limit: ' + inr(p.value_for_limit), confirm: 'Approve' }, 'Approved') }, icon('check', 16), 'Approve'));
  if (has('return')) b.push(h('button', { class: 'btn', onclick: withRemarks('return', { title: 'Return ' + p.number + ' for correction', label: 'What should be corrected', hint: 'It goes back to ' + (p.creator || 'its raiser') + ' as a draft with your remarks, to correct and send up again.', confirm: 'Return for correction' }, 'Returned for correction') }, icon('undo', 16), 'Return for correction'));
  if (has('reject')) b.push(h('button', { class: 'btn danger', onclick: withRemarks('reject', { title: 'Reject ' + p.number, label: 'Reason', hint: 'It goes back to draft with your remarks.', confirm: 'Reject', danger: true }, 'Sent back to draft') }, icon('xc', 16), 'Reject'));
  if (has('escalate')) b.push(h('button', { class: 'btn', onclick: withRemarks('escalate', { title: 'Escalate ' + p.number, label: 'Why are you escalating', confirm: 'Escalate' }, 'Escalated') }, icon('up', 16), 'Escalate'));
  if (has('take_over')) b.push(h('button', { class: 'btn', onclick: withRemarks('take-over', { title: 'Take over ' + p.number, label: 'Why are you taking this over', confirm: 'Take over' }, 'You now hold this order') }, icon('usercheck', 16), 'Take over'));
  if (has('receive')) b.push(h('a', { class: 'btn primary', href: '#/receipts/new/po/' + id }, icon('package', 16), 'Receive material'));
  if (has('amend')) b.push(h('button', { class: 'btn', onclick: withRemarks('amend', { title: 'Amend ' + p.number, label: 'What is being changed and why', hint: 'It returns to draft and must be approved again if it now needs approval.', confirm: 'Reopen as draft' }, 'Reopened as draft') }, icon('edit', 16), 'Amend'));
  if (has('close')) b.push(h('button', { class: 'btn', onclick: withRemarks('close', { title: p.status === 'fulfilled' ? 'Close ' + p.number : 'Short-close ' + p.number, label: 'Closing remarks', hint: p.status === 'fulfilled' ? null : 'The balance not received will be closed short on the indent.', confirm: 'Close' }, 'Closed') }, p.status === 'fulfilled' ? 'Close' : 'Short-close'));
  if (has('link_indent')) b.push(h('button', { class: 'btn', onclick: () => linkDialog(p, refresh) }, icon('link', 16), 'Link to an indent'));
  if (has('cancel')) b.push(h('button', { class: 'btn danger', onclick: withRemarks('cancel', { title: 'Cancel ' + (p.number || 'draft'), label: 'Reason for cancelling', hint: p.status === 'draft' ? null : 'The vendor, the site and the approvers are told.', confirm: 'Cancel PO', danger: true }, 'Cancelled') }, 'Cancel'));
  if (p.number && p.status !== 'draft') b.push(h('a', { class: 'btn', href: '#/pos/' + id + '/print' }, icon('printer', 16), 'View and print'));
  if (has('share')) b.push(h('button', { class: 'btn', onclick: () => sendDialog(p, refresh) }, icon('send', 16), 'Send to vendor'));

  const canQuote = p.status === 'draft' && (has('edit'));
  const body = [];
  if (p.status === 'pending_approval') body.push(h('div', { class: 'callout info' }, icon('clock'), h('div', null, h('b', null, 'Waiting for ' + p.waiting_on_name + '. '), 'Value for the limit check is ' + inr(p.value_for_limit) + ' (all live purchase orders on the same indents added together).')));
  if (p.needs_reapproval && ['draft', 'pending_approval'].includes(p.status)) body.push(h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Amended after issue. '), 'It must be approved again before it is re-issued' + (p.approved_by_name ? ' (last approved by ' + p.approved_by_name + ').' : '.'))));
  if (p.status === 'draft' && p.last_remarks) body.push(h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Sent back: '), p.last_remarks)));
  const money = p.total != null;
  const table = h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, ['#', 'Material', 'Unit', 'Quantity', ...(money ? ['Rate', 'GST', 'Amount'] : []), 'Received'].map((t, k) => h('th', { class: k >= 3 ? 'num' : '' }, t)))),
    h('tbody', null, p.items.map((x) => h('tr', null, h('td', null, x.line_no), h('td', null, x.description, x.indent_description && (p.indents.length > 1 || x.indent_description !== x.description) ? h('div', { class: 'cell-sub' }, 'On ' + (p.indents.length > 1 ? x.indent_number : 'the indent') + ': ' + x.indent_description) : null, x.over_reason ? h('div', { class: 'cell-sub' }, 'More than asked: ' + x.over_reason) : null), h('td', null, x.unit), h('td', { class: 'num' }, num(x.quantity)),
      money ? [h('td', { class: 'num' }, inr(x.rate)), h('td', { class: 'num' }, num(x.gst_pct) + '%'), h('td', { class: 'num' }, inr(x.line_total))] : null, h('td', { class: 'num' }, num(x.received), (x.damaged || x.rejected) ? h('div', { class: 'cell-sub' }, [x.damaged ? num(x.damaged) + ' damaged' : null, x.rejected ? num(x.rejected) + ' rejected' : null].filter(Boolean).join(', ') + ', not counted') : null)))),
    money ? h('tfoot', null, h('tr', null, h('td', { colspan: 6, class: 'right' }, 'Subtotal'), h('td', { class: 'num' }, inr(p.subtotal)), h('td')), h('tr', null, h('td', { colspan: 6, class: 'right' }, 'Total including GST'), h('td', { class: 'num' }, inr(p.total)), h('td'))) : null));
  const termRows = Object.entries(p.terms || {}).map(([k, v]) => [({ payment: 'Payment', delivery: 'Delivery', freight: 'Freight', warranty: 'Warranty', notes: 'Other' })[k] || k, v]);
  const side = [
    section('Details', kv([[p.indents.length > 1 ? 'Indents' : 'Indent', indentLinks(p)], ['Vendor', p.vendor], ['Site', p.site], ['Delivery by', fdate(p.delivery_date)], ['Raised by', p.creator],
      ['Remarks', p.remarks], ['Reason, no indent', p.no_indent_reason], ['Quotation note', p.quotation_declaration], ...termRows])),
    section('Documents', attachments({ docs: p.documents, entityType: 'po', entityId: id, category: 'quotation', kinds: true, items: p.items, canAdd: canQuote || has('amend') || p.status === 'approved', canRemove: canQuote,  })),
  ];
  const main = [section('Items', table)];
  if (p.status === 'draft') main.unshift(section('Ready to send?', checklist(p)));
  else main.push(section('Discussion', commentsBox({ comments: p.comments, kind: 'po', id })));
  if (p.grns.length) main.push(section('Receipts (' + p.grns.length + ')', listTable({ columns: [{ key: 'number', label: 'GRN', render: (r) => h('a', { href: '#/receipts/' + r.id, class: 'mono' }, r.number) }, { key: 'received_at', label: 'Received', render: (r) => fdatetime(r.received_at) }, { key: 'received_by', label: 'By' },
    { key: 'flagged', label: 'Condition', render: (r) => r.flagged ? h('span', { class: 'badge danger' }, 'Damaged or rejected') : h('span', { class: 'badge success' }, 'Good') }], rows: p.grns, onRow: (r) => { location.hash = '#/receipts/' + r.id; } })));
  main.push(section('History', timelineView(p.timeline)));
  return h('div', null, h('button', { class: 'back', onclick: () => { location.hash = '#/pos'; } }, 'All purchase orders'),
    pageHead(p.number || 'Draft purchase order', [p.vendor || 'No vendor yet', p.site].join(' · '), badge(p.status, p.overdue), money ? h('strong', { style: 'font-size:18px' }, inr(p.total)) : null, p.status !== 'draft' ? pdfButtons('po', id) : null),
    steps(p.status), body, b.length ? h('div', { class: 'actions', style: 'margin-bottom:16px' }, b) : null, h('div', { class: 'grid main-side' }, h('div', null, main), h('div', null, side)));
}

async function linkDialog(p, done) {
  const all = await GET('/indents');
  const options = all.filter((i) => ['approved', 'in_procurement'].includes(i.status) && i.site_id === p.site_id);
  if (!options.length) { toast('There is no approved indent for ' + p.site + ' to link to', 'err'); return; }
  const sel = select(options.map((i) => [i.id, i.number + ' · ' + (i.first_item || '')]), options[0].id);
  const m = modal({ title: 'Link ' + (p.number || 'purchase order') + ' to an indent', body: [h('p', { class: 'muted' }, 'Lines with the same description are matched to the indent so its progress updates.'), field('Approved indent', sel)],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => { const r = await run(e.currentTarget, () => POST('/pos/' + p.id + '/link-indent', { indent_id: sel.value }), 'Linked'); if (r) { m.close(); done(); } } }, 'Link')] });
}

function waText(p) {
  const lines = ['*Purchase Order ' + p.number + '*', p.company.name, '', 'Vendor: ' + p.vendor, 'Delivery site: ' + p.site_detail.name + (p.site_detail.location ? ', ' + p.site_detail.location : ''), 'Delivery by: ' + fdate(p.delivery_date), '', '*Items*']
    .concat(p.items.map((x, k) => (k + 1) + '. ' + x.description + ' : ' + num(x.quantity) + ' ' + x.unit + (x.rate != null ? ' @ Rs. ' + num(x.rate) : '')))
    .concat(['', 'Total including GST: ' + inr(p.total)], Object.entries(p.terms).map(([k, v]) => k[0].toUpperCase() + k.slice(1) + ': ' + v), ['', 'Please confirm receipt of this order.', p.company.name]);
  return lines.join('\n');
}
// Send the order to the vendor on a mobile number (WhatsApp) or by email. The message leaves from the sender's own
// WhatsApp or mail app, so no paid service is needed; the order's history notes where it was addressed.
function sendDialog(p, done) {
  const v = p.vendor_detail || {};
  const number = h('input', { type: 'tel', value: v.phone || '', placeholder: '10 digit mobile' });
  const email = h('input', { type: 'email', value: v.email || '', placeholder: 'name@example.com' });
  const ta = h('textarea', { rows: 12, style: 'font-family:var(--mono);font-size:12.5px' }); ta.value = waText(p);
  const note = (channel, to) => POST('/pos/' + p.id + '/sent', { channel, to }).then(() => { m.close(); done(); }).catch((e) => toast(e.message, 'err'));
  const byNumber = () => {
    const digits = number.value.replace(/\D/g, '');
    if (digits.length < 10) { toast('Enter the mobile number', 'err'); return; }
    window.open('https://wa.me/' + (digits.length === 10 ? '91' + digits : digits) + '?text=' + encodeURIComponent(ta.value), '_blank', 'noopener');
    note('whatsapp', digits);
  };
  const byEmail = async (ev) => {
    const to = email.value.trim();
    if (!to.includes('@')) { toast('Enter the email address', 'err'); return; }
    if (p.email_ready) {                       // sent by the application, from the company mailbox, with the PDF
      const btn = ev.currentTarget; btn.disabled = true;
      try { await POST('/pos/' + p.id + '/email', { to, message: ta.value.replace(/\*/g, '') }); toast('Emailed to ' + to); m.close(); done(); }
      catch (e) { toast(e.message, 'err'); btn.disabled = false; }
      return;
    }
    window.location.href = 'mailto:' + encodeURIComponent(to).replace('%40', '@') + '?subject=' + encodeURIComponent('Purchase Order ' + p.number + ' from ' + p.company.name) + '&body=' + encodeURIComponent(ta.value.replace(/\*/g, ''));
    note('email', to);
  };
  const m = modal({ wide: true, title: 'Send ' + p.number + ' to ' + (p.vendor || 'the vendor'), body: [
    h('div', { class: 'form-grid' }, field('Mobile number (WhatsApp)', number), field('Email', email)),
    h('p', { class: 'muted' }, p.email_ready ? 'Email goes from the company mailbox with the PDF attached. WhatsApp opens on your own phone or computer: download the PDF here and attach it there.' : 'Your own WhatsApp or mail app opens with the message below. To send the order as a file, download the PDF here and attach it there.'), pdfButtons('po', p.id), ta],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Close'), h('button', { class: 'btn', onclick: async () => { try { await navigator.clipboard.writeText(ta.value); toast('Copied'); } catch (e) { ta.select(); } } }, 'Copy text'),
      h('button', { class: 'btn', onclick: byEmail }, icon('send', 16), p.email_ready ? 'Send email with PDF' : 'Open email'), h('button', { class: 'btn primary', onclick: byNumber }, icon('chat', 16), 'Open WhatsApp')] });
}

// ---------------------------------------------------------------- printed order
// Same state for our issuing office and the vendor: CGST and SGST. Different states: IGST.
function taxRows(o, v, tot) {
  const a = (o.gstin || '').slice(0, 2), b = (v.gstin || '').slice(0, 2);
  if (!/^\d\d$/.test(a) || !/^\d\d$/.test(b)) return [['GST', tot]];
  if (a !== b) return [['IGST', tot]];
  const half = Math.round(tot * 50) / 100;
  return [['CGST', half], ['SGST', tot - half]];
}
async function printView({ id }) {
  const p = await GET('/pos/' + id);
  if (p.status === 'draft') throw new Error('A draft has no printed form yet');
  const co = p.company, v = p.vendor_detail || {}, o = p.issuing_office || {};
  const sub = (x) => Number(x.quantity) * Number(x.rate);
  const gst = p.items.map((x) => ({ pct: x.gst_pct, amt: sub(x) * x.gst_pct / 100 }));
  const gstTot = gst.reduce((a, g) => a + g.amt, 0);
  const T = (k, l) => p.terms[k] ? h('div', null, h('b', null, l + ': '), p.terms[k]) : null;
  return h('div', null,
    h('div', { class: 'page-head no-print' }, h('div', null, h('button', { class: 'back', onclick: () => { location.hash = '#/pos/' + id; } }, 'Back to purchase order'), h('h1', null, 'Print ' + p.number)),
      h('div', { class: 'page-actions' }, pdfButtons('po', id), h('button', { class: 'btn primary', onclick: () => window.print() }, icon('printer', 16), 'Print'))),
    h('article', { class: 'doc' },
      h('div', { class: 'doc-head' }, h('div', null, h('div', { class: 'co' }, co.name.toUpperCase()), h('div', { class: 'addr' }, h('b', null, (o.name || '') + ' office')), (o.address || '').split('\n').filter(Boolean).map((l) => h('div', { class: 'addr' }, l)),
          h('div', { class: 'addr' }, [[o.city, o.pincode].filter(Boolean).join(' '), o.state].filter(Boolean).join(', ')),
          h('div', { class: 'addr' }, 'GSTIN ' + (o.gstin || co.gstin || '') + (co.pan ? ' · PAN ' + co.pan : '')), h('div', { class: 'addr' }, [o.phone || co.phone, o.email || co.email].filter(Boolean).join(' · '))), h('img', { src: 'img/navya-logo.png', alt: 'Navya Constructions' })),
      h('h2', null, 'PURCHASE ORDER'),
      h('div', { class: 'box', style: 'margin-bottom:12px' }, h('h5', null, 'Order'), h('div', null, h('b', null, 'PO No: '), p.number), h('div', null, h('b', null, 'Date: '), fdate(p.issued_at || p.created_at)), p.indent_number ? h('div', null, h('b', null, 'Indent: '), p.indent_number) : null, h('div', null, h('b', null, 'Delivery by: '), fdate(p.delivery_date))),
      h('div', { class: 'two' }, [['Bill to', p.bill_to], ['Ship to', p.ship_to]].map(([t, w]) => h('div', { class: 'box' }, h('h5', null, t), h('div', null, h('b', null, w.name)), w.lines.map((l) => h('div', null, l))))),
      h('div', { class: 'box', style: 'margin-bottom:12px' }, h('h5', null, 'Vendor'), h('div', null, h('b', null, p.vendor)), h('div', null, v.address || ''), h('div', null, ['GSTIN ' + (v.gstin || 'not on record'), v.phone ? 'Phone ' + v.phone : ''].filter(Boolean).join(' · '))),
      h('table', null, h('thead', null, h('tr', null, ['Sr', 'Description', 'Unit', 'Qty', 'Rate', 'GST %', 'Amount'].map((t, k) => h('th', { class: k >= 3 ? 'n' : '' }, t)))),
        h('tbody', null, p.items.map((x, k) => h('tr', null, h('td', null, k + 1), h('td', null, x.description), h('td', null, x.unit), h('td', { class: 'n' }, num(x.quantity)), h('td', { class: 'n' }, num(x.rate)), h('td', { class: 'n' }, num(x.gst_pct)), h('td', { class: 'n' }, num(sub(x).toFixed(2))))),
          h('tr', null, h('td', { colspan: 6, class: 'n' }, 'Sub total'), h('td', { class: 'n' }, inr(p.subtotal).replace('Rs. ', ''))), ...taxRows(o, v, gstTot).map(([l, a]) => h('tr', null, h('td', { colspan: 6, class: 'n' }, l), h('td', { class: 'n' }, a.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })))),
          h('tr', null, h('td', { colspan: 6, class: 'n' }, h('b', null, 'Total')), h('td', { class: 'n' }, h('b', null, inr(p.total).replace('Rs. ', '')))))),
      h('p', null, h('b', null, 'Amount in words: '), words(p.total)),
      h('div', { class: 'box' }, h('h5', null, 'Terms and conditions'), T('payment', 'Payment'), T('delivery', 'Delivery'), T('freight', 'Freight'), T('warranty', 'Warranty'), T('notes', 'Other'))));
}
