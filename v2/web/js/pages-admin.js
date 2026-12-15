import { h, icon, mount, GET, POST, PUT, DEL, badge, fdate, fdatetime, ago, num, inr, field, select, section, empty, pageHead, kv, listTable, modal, confirmBox, run, toast, statusLabel, plural, periodPicker, PERIODS } from './lib.js';
import { S, can, loadLookups } from './state.js';
import { donut, hbars, columns, funnel, compact, STATUS_COLOR } from './charts.js';

export const adminRoutes = [['/vendors', vendors], ['/reports', reports], ['/admin/people', people], ['/admin/org', places], ['/admin/addresses', addresses], ['/admin/roles', roles], ['/admin/settings', settings], ['/admin/activity', activity]];

const SHORT = { 'local.buy': 'Buy locally', 'indent.create': 'Raise indents', 'indent.approve': 'Approve indents', 'indent.view_company': 'View all indents', 'po.create': 'Raise purchase orders', 'po.approve': 'Approve purchase orders', 'po.close': 'Close orders, assign indents', 'po.view_company': 'View all orders', 'receipt.record': 'Record receipts', 'vendor.manage': 'Manage vendors', 'admin.manage': 'Administer' };
const PERM = {
  'indent.create': 'Raise indents', 'indent.approve': 'Approve, return or reject indents waiting on them', 'indent.view_company': 'See every indent in the company',
  'po.create': 'Raise purchase orders and dispatch without a PO', 'po.approve': 'Approve or reject purchase orders within their limit', 'po.close': 'Close or short-close purchase orders; assign indents',
  'po.view_company': 'See every purchase order and local purchase', 'receipt.record': 'Record material received at their sites', 'vendor.manage': 'Add and edit vendors', 'admin.manage': 'Manage people, sites, roles and settings', 'local.buy': 'Buy locally the indents sent to them and send the material to stores',
};
const need = (perm) => { if (!can(perm)) throw new Error('Your role does not have access to this page'); };
const checkbox = (label, checked, onchange) => h('label', { class: 'inline-check' }, h('input', { type: 'checkbox', checked, onchange: (e) => onchange(e.target.checked) }), label);
const reload = () => window.dispatchEvent(new HashChangeEvent('hashchange'));

// ---------------------------------------------------------------- vendors
// The period picks which orders the figures count (by issue date); the vendor list itself is always complete.
async function vendors() {
  const box = h('div');
  const show = async (v) => {
    const [a, b] = v.range;
    box.style.opacity = '0.6';
    try { mount(box, await vendorTable(a || b ? '?from=' + a + '&to=' + b : '')); } finally { box.style.opacity = ''; }
  };
  const picker = periodPicker((v) => { show(v).catch(() => {}); }, { remember: 'vendors', label: 'Orders issued in' });
  await show(picker.value());
  const edit = can('vendor.manage');
  return h('div', null, pageHead('Vendors', 'Suppliers used on purchase orders.', edit ? h('button', { class: 'btn primary', onclick: () => vendorDialog() }, icon('plus', 16), 'Add a vendor') : null),
    h('div', { class: 'toolbar period-bar' }, h('span', { class: 'muted small' }, 'Order figures for'), picker), box);
}

async function vendorTable(q) {
  const rows = (await loadLookups()).vendors.map((v) => ({ ...v }));
  const stats = await GET('/vendor-stats' + q).catch(() => ({}));
  rows.forEach((r) => { r.st = stats[r.id] || {}; });
  const edit = can('vendor.manage');
  return h('div', null,
    listTable({ columns: [{ key: 'name', label: 'Vendor', render: (r) => [h('strong', null, r.name), r.active ? null : h('span', { class: 'badge neutral', style: 'margin-left:8px' }, 'Inactive')] }, { key: 'category', label: 'Supplies' }, { key: 'contact', label: 'Contact', render: (r) => [r.contact || '', r.phone ? h('div', { class: 'cell-sub' }, r.phone) : null] },
      { key: 'orders', label: 'Orders', cls: 'num', render: (r) => r.st.orders || 0, sortValue: (r) => r.st.orders || 0 }, { key: 'spend', label: 'Order value', cls: 'num', render: (r) => r.st.spend ? inr(r.st.spend) : '', sortValue: (r) => r.st.spend || 0 },
      { key: 'ontime', label: 'On time', cls: 'num', render: (r) => r.st.on_time_pct == null ? h('span', { class: 'muted' }, 'n/a') : h('span', { class: 'badge ' + (r.st.on_time_pct >= 80 ? 'success' : r.st.on_time_pct >= 50 ? 'warning' : 'danger') }, r.st.on_time_pct + '%'), sortValue: (r) => r.st.on_time_pct == null ? -1 : r.st.on_time_pct },
      { key: 'dmg', label: 'Damaged', cls: 'num', render: (r) => r.st.damaged_pct == null ? h('span', { class: 'muted' }, 'n/a') : r.st.damaged_pct + '%', sortValue: (r) => r.st.damaged_pct == null ? -1 : r.st.damaged_pct }],
    rows, searchKeys: ['name', 'category', 'contact', 'gstin'], csvName: 'vendors', onRow: edit ? (r) => vendorDialog(r) : null, emptyMsg: 'No vendors yet' }));
}
function vendorDialog(v) {
  const f = (k, ph) => h('input', { value: v ? v[k] || '' : '', placeholder: ph || '' });
  const els = { name: f('name'), category: f('category', 'cement, steel, electrical'), contact: f('contact'), phone: f('phone', '10 digit mobile'), email: f('email'), gstin: f('gstin', '15 characters'), address: h('textarea', { rows: 2 }) };
  els.address.value = v ? v.address || '' : '';
  let active = v ? !!v.active : true;
  const m = modal({ wide: true, title: v ? 'Edit vendor' : 'Add a vendor', body: [h('div', { class: 'form-grid' }, field('Name', els.name, { required: true }), field('Supplies', els.category), field('Contact person', els.contact), field('Phone (WhatsApp)', els.phone), field('Email', els.email), field('GSTIN', els.gstin), h('div', { class: 'wide' }, field('Address', els.address))),
    v ? checkbox('Active (can be chosen on new purchase orders)', active, (c) => { active = c; }) : null],
  actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
    const body = Object.fromEntries(Object.entries(els).map(([k, el]) => [k, el.value])); body.active = active;
    const r = await run(e.currentTarget, () => v ? PUT('/vendors/' + v.id, body) : POST('/vendors', body), 'Vendor saved'); if (r) { m.close(); await loadLookups(); reload(); } } }, 'Save')] });
}

// ---------------------------------------------------------------- reports
function bars(pairs, fmt = inr) {
  const max = Math.max(1, ...pairs.map((p) => p[1]));
  return pairs.length ? h('div', { class: 'bars' }, pairs.slice(0, 10).map(([k, v]) => h('div', { class: 'bar-row' }, h('span', { class: 'lbl', title: k }, k), h('div', { class: 'track' }, h('i', { style: 'width:' + (v / max * 100) + '%' })), h('span', { class: 'right' }, fmt(v))))) : h('p', { class: 'muted' }, 'No data yet');
}
export function budgetCard(rows) {
  const withB = rows.filter((x) => x.budget > 0);
  if (!withB.length) return h('p', { class: 'muted' }, 'No site has a budget yet. An administrator can set one under Sites and offices.');
  return h('div', null, withB.map((b) => {
    const pct = b.used_pct || 0, over = pct > 100, warn = pct >= 85;
    return h('div', { class: 'budget-row' }, h('div', null, h('strong', null, b.name), h('small', null, b.code)),
      h('div', null, h('div', { class: 'progress', style: 'height:9px' }, h('i', { style: 'width:' + Math.min(100, pct) + '%;background:' + (over ? '#8f1320' : warn ? '#c47f17' : '#bf1e2e') })),
        h('small', { style: 'margin-top:6px' }, 'Received so far ' + inr(b.received))),
      h('div', { class: 'nums' }, h('strong', null, inr(b.committed + b.local)), h('small', null, 'of ' + inr(b.budget) + ' · ' + pct + '%' + (over ? ' · over budget' : ''))));
  }));
}
// The period narrows the figures and charts; decisions waiting and indent ageing are always shown in full.
async function reports() {
  const box = h('div');
  const show = async (v) => {
    const [a, b] = v.range;
    box.style.opacity = '0.6';
    try { mount(box, await reportsBody(a || b ? '?from=' + a + '&to=' + b : '', v, picker)); } finally { box.style.opacity = ''; }
  };
  const picker = periodPicker((v) => { show(v).catch(() => {}); }, { remember: 'reports', label: 'Report period' });
  await show(picker.value());
  return box;
}

async function reportsBody(q, period, picker) {
  const [a, b] = period.range;
  const span = !period.key ? 'All time' : period.key === 'custom' ? (a ? fdate(a) : 'Start') + ' to ' + (b ? fdate(b) : 'today') : (PERIODS.find((p) => p[0] === period.key) || [, ''])[1] + ' (' + fdate(a) + ' to ' + fdate(b) + ')';
  const [r, bud] = await Promise.all([GET('/reports' + q), GET('/budgets').catch(() => [])]);
  const st = Object.entries(r.indents_by_status).map(([k, v]) => [statusLabel(k), v]);
  const stColors = Object.keys(r.indents_by_status).map((k) => STATUS_COLOR[k] || '#aab1bb');
  const pst = r.po_by_status.map(([k, v]) => [statusLabel(k), v]), pstColors = r.po_by_status.map(([k]) => STATUS_COLOR[k] || '#aab1bb');
  const month = (m) => { const [y, mm] = m.split('-'); return ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][+mm - 1] + ' ' + y.slice(2); };
  const kpi = (label, value, sub, ic) => h('div', { class: 'stat' }, h('div', { class: 'label' }, icon(ic, 15), label), h('div', { class: 'value' }, value), sub ? h('div', { class: 'sub' }, sub) : null);
  const totalPo = r.po_by_vendor.reduce((a, x) => a + x[1], 0);
  return h('div', null, pageHead('Reports', 'What you can see in your part of the company.', h('button', { class: 'btn', onclick: () => window.print() }, icon('printer', 16), 'Print or save as PDF')),
    h('div', { class: 'print-head' }, h('img', { src: 'img/navya-logo.png', alt: '' }), h('div', null, h('b', null, 'Navya Constructions'), h('div', null, 'Navya Procure report'), h('div', null, 'Period: ' + span))),
    h('div', { class: 'toolbar period-bar no-print' }, h('span', { class: 'muted small' }, 'Report period'), picker, period.key ? h('span', { class: 'muted small' }, 'Waiting on a decision and indent ageing always show everything open.') : null),
    h('div', { class: 'stats' }, kpi('Purchase orders raised', inr(totalPo), plural(r.po_by_vendor.length, 'vendor'), 'cart'), kpi('Waiting on a decision', r.pending.length, null, 'alert'),
      kpi('Damaged or rejected receipts', r.flagged_receipts.length, null, 'package'), kpi('Local purchases', inr(r.local_purchase_total), period.key ? 'in the period, approved and pending' : 'approved and pending', 'bag')),
    h('div', { class: 'grid two' }, section('Indents by status', donut({ data: st, colors: stColors, center: [st.reduce((a, x) => a + x[1], 0), 'indents'] })),
      section('From request to receipt', funnel({ data: r.funnel })),
      section('Purchase order value by month', columns({ data: r.po_by_month.map(([k, v]) => [month(k), v]), format: compact })),
      section('Indents raised by month', columns({ data: r.indents_by_month.map(([k, v]) => [month(k), v]), color: '#4a3f41', integer: true, format: (v) => Math.round(v) })),
      section('Purchase order value by vendor', hbars({ data: r.po_by_vendor, format: (v) => inr(v) })), section('Purchase order value by site', hbars({ data: r.po_by_site, format: (v) => inr(v), color: '#4a3f41' })),
      section('Purchase orders by status', donut({ data: pst, colors: pstColors, center: [pst.length ? compact(pst.reduce((a, x) => a + x[1], 0)) : 0, 'value'], format: (v) => inr(v) }))),
    section('Site budgets', budgetCard(bud)),
    section('Waiting on a decision', r.pending.length ? listTable({ columns: [{ key: 'kind', label: 'Type' }, { key: 'number', label: 'Number', render: (x) => h('a', { class: 'mono', href: x.link }, x.number || '') }, { key: 'site', label: 'Site' }, { key: 'waiting_on', label: 'Waiting on' }, { key: 'since', label: 'Since', render: (x) => fdatetime(x.since) }], rows: r.pending, csvName: 'pending-decisions' }) : h('p', { class: 'muted' }, 'Nothing is waiting')),
    section('Indent ageing', ageingTable(r.aging)), section('Material consumption', consumptionTable(r.consumption)),
    section('Damaged or rejected receipts', r.flagged_receipts.length ? listTable({ columns: [{ key: 'number', label: 'GRN', render: (x) => h('a', { class: 'mono', href: '#/receipts/' + x.id }, x.number) }, { key: 'site', label: 'Site' }, { key: 'po_number', label: 'PO' }, { key: 'received_at', label: 'Received', render: (x) => fdatetime(x.received_at) }], rows: r.flagged_receipts }) : h('p', { class: 'muted' }, 'None')));
}

function ageingTable(rows) {
  if (!rows.length) return empty('No open indents', 'Every indent is completed or closed.');
  const avg = Math.round(rows.reduce((a, x) => a + x.days, 0) / rows.length);
  return h('div', null, h('p', { class: 'muted' }, rows.length + ' open, average age ' + plural(avg, 'day') + ', oldest ' + rows[0].days + ' days (' + rows[0].number + ').'),
    listTable({ columns: [{ key: 'number', label: 'Indent', render: (x) => h('a', { class: 'mono', href: '#/indents/' + x.id }, x.number || 'Draft') }, { key: 'site', label: 'Site' },
      { key: 'status', label: 'Status', render: (x) => badge(x.status), csv: (x) => statusLabel(x.status) }, { key: 'priority', label: 'Priority', render: (x) => x.priority.charAt(0).toUpperCase() + x.priority.slice(1) },
      { key: 'since', label: 'Raised', render: (x) => fdate(x.since) }, { key: 'days', label: 'Days open', cls: 'num' }], rows, searchKeys: ['number', 'site'], csvName: 'indent-ageing' }));
}
function consumptionTable(rows) {
  if (!rows.length) return empty('Nothing requested yet', 'Material appears here once indents are raised.');
  const sites = [...new Set(rows.map((x) => x.site))];
  const body = h('div');
  const sel = h('select', { 'aria-label': 'Site', onchange: () => draw() }, h('option', { value: '' }, 'All sites'), sites.map((s) => h('option', { value: s }, s)));
  const draw = () => {
    const m = new Map();
    rows.filter((x) => !sel.value || x.site === sel.value).forEach((x) => { const k = x.description.toLowerCase() + '|' + x.unit; const c = m.get(k) || { description: x.description, unit: x.unit, asked: 0, received: 0, indents: 0 }; c.asked += x.asked; c.received += x.received; c.indents += x.indents; m.set(k, c); });
    mount(body, listTable({ columns: [{ key: 'description', label: 'Material' }, { key: 'unit', label: 'Unit' }, { key: 'asked', label: 'Quantity asked', cls: 'num', render: (x) => num(x.asked) },
      { key: 'received', label: 'Quantity received', cls: 'num', render: (x) => num(x.received) }, { key: 'indents', label: 'Indents', cls: 'num' }], rows: [...m.values()], searchKeys: ['description'], csvName: 'material-consumption' }));
  };
  draw();
  return h('div', null, h('div', { class: 'toolbar no-print', style: 'margin-bottom:10px' }, sel), body);
}

// ---------------------------------------------------------------- people
function pendingBox(all) {
  const reqs = all.filter((x) => x.signup_pending);
  if (!reqs.length) return null;
  return section('Account requests (' + reqs.length + ')', h('div', null, h('p', { class: 'muted', style: 'margin-bottom:10px' }, 'These people created an account themselves. They cannot sign in until you approve them and set their role and who they report to.'),
    reqs.map((x) => h('div', { class: 'budget-row', style: 'grid-template-columns: 1fr auto' }, h('div', null, h('strong', null, x.name), h('small', null, x.email + (x.phone ? ' · ' + x.phone : ''))),
      h('div', { class: 'actions' }, h('button', { class: 'btn sm primary', onclick: () => personDialog(x, all) }, 'Review and approve'),
        h('button', { class: 'btn sm danger', onclick: async (e) => { if (!(await confirmBox({ title: 'Decline account request', text: x.name + ' will be removed and will need to sign up again.', confirm: 'Decline', danger: true }))) return; const r = await run(e.currentTarget, () => DEL('/admin/signups/' + x.id), 'Request declined'); if (r) reload(); } }, 'Decline'))))));
}
async function people() {
  need('admin.manage');
  const [org, check] = await Promise.all([GET('/org'), GET('/structure-check'), loadLookups()]);
  const view = h('div'); let mode = 'list';
  const drawList = () => listTable({ columns: [{ key: 'name', label: 'Name', render: (p) => [h('strong', null, p.name), p.signup_pending ? h('span', { class: 'badge warning', style: 'margin-left:8px' }, 'Awaiting approval') : (p.active ? null : h('span', { class: 'badge neutral', style: 'margin-left:8px' }, 'Deactivated')), h('div', { class: 'cell-sub' }, p.email + (p.username ? ' · @' + p.username : ''))] }, { key: 'role', label: 'Role' }, { key: 'boss', label: 'Reports to', render: (p) => p.boss || h('span', { class: 'muted' }, 'Top of the line') },
    { key: 'sites', label: 'Sites', render: (p) => h('div', { class: 'chips' }, p.sites.map((s) => h('span', { class: 'chip' }, s))), sortable: false, csv: (p) => p.sites.join(' ') },
    { key: 'po_limit', label: 'PO limit', cls: 'num', render: (p) => p.po_unlimited ? 'No ceiling' : (p.po_limit ? inr(p.po_limit) : 'None'), sortValue: (p) => p.po_unlimited ? 1e12 : p.po_limit }],
  rows: org.people, searchKeys: ['name', 'email', 'role', 'boss'], csvName: 'people', onRow: (p) => personDialog(p, org.people), filters: [{ key: 'role', label: 'All roles', options: S.lookups.roles.map((r) => [r.name, r.name]) }] });
  const tree = () => {
    const kids = (id) => org.people.filter((p) => (p.reports_to || null) === id);
    const node = (p) => h('li', null, h('div', { class: 'node' + (p.active ? '' : ' off'), onclick: () => personDialog(p, org.people), style: 'cursor:pointer' }, h('span', { class: 'avatar' }, p.name.split(' ').map((w) => w[0]).slice(0, 2).join('')), h('div', null, h('strong', null, p.name), h('div', { class: 'cell-sub' }, p.role + (p.sites.length ? ' · ' + p.sites.join(', ') : '')))),
      kids(p.id).length ? h('ul', null, kids(p.id).map(node)) : null);
    return section('Reporting line', h('p', { class: 'muted' }, 'Approvals and escalations travel up this line. Click a person to change who they report to.'), h('ul', { class: 'tree' }, kids(null).map(node)));
  };
  const draw = () => view.replaceChildren(mode === 'list' ? drawList() : tree());
  draw();
  const tab = (k, label) => h('a', { href: 'javascript:void(0)', class: mode === k ? 'active' : '', onclick: (e) => { mode = k; tabs.querySelectorAll('a').forEach((a) => a.classList.remove('active')); e.currentTarget.classList.add('active'); draw(); } }, label);
  const tabs = h('div', { class: 'tabs' }, tab('list', 'People'), tab('tree', 'Reporting line')); tabs.firstChild.classList.add('active');
  return h('div', null, pageHead('People and reporting', 'Every person reports to one other person. That line decides who approves what.', h('button', { class: 'btn primary', onclick: () => personDialog(null, org.people) }, icon('plus', 16), 'Add a person')),
    pendingBox(org.people),
    check.problems.length ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, h('b', null, 'Check the reporting line. '), check.problems.join(' '))) : null, tabs, view);
}
function personDialog(p, all) {
  const roles = S.lookups.roles;
  const name = h('input', { value: p ? p.name : '' }), email = h('input', { type: 'email', value: p ? p.email : '' }), phone = h('input', { value: p ? p.phone || '' : '' }), uname = h('input', { value: p ? p.username || '' : '', placeholder: 'optional', autocomplete: 'off' }), pass = h('input', { type: 'text', autocomplete: 'off', placeholder: p ? 'Leave blank to keep the current one' : 'At least 8 characters' });
  const role = select(roles.map((r) => [r.key, r.name]), p ? p.role_key : roles[0].key);
  const boss = select([['', 'Nobody (top of the line)']].concat(all.filter((x) => x.active && (!p || x.id !== p.id)).map((x) => [x.id, x.name + ' (' + x.role + ')'])), p ? p.reports_to || '' : '');
  const limit = h('input', { type: 'number', min: 0, step: 1000, value: p ? p.po_limit : 0 });
  const pending = !!(p && p.signup_pending);
  let unl = p ? !!p.po_unlimited : false, active = pending ? true : (p ? !!p.active : true), sites = new Set(p ? p.site_ids : []);
  const unlBox = checkbox('No ceiling on purchase orders', unl, (c) => { unl = c; limit.disabled = c; }); limit.disabled = unl;
  role.addEventListener('change', () => { if (p) return; const r = roles.find((x) => x.key === role.value); limit.value = r.default_po_limit || 0; unl = !!r.unlimited; limit.disabled = unl; unlBox.querySelector('input').checked = unl; });
  const siteBoxes = h('div', { class: 'perm-grid' }, S.lookups.sites.filter((s) => s.active).map((s) => checkbox(s.name + ' (' + s.code + ')', sites.has(s.id), (c) => { c ? sites.add(s.id) : sites.delete(s.id); })));
  const m = modal({ wide: true, title: pending ? 'Review account request' : (p ? 'Edit ' + p.name : 'Add a person'), body: [h('div', { class: 'form-grid' }, field('Name', name, { required: true }), field('Email', email, { required: true }), field('Username', uname, { hint: 'They can sign in with this or the email' }), field('Phone', phone), field(p ? 'Set a temporary password' : 'Temporary password', pass, { required: !p }),
    field('Role', role, { required: true }), field('Reports to', boss, { hint: 'Their indents and decisions go to this person first' }), field('Purchase order limit (Rs.)', limit, { hint: 'Highest value they can approve or issue on their own' }), h('div', null, h('div', { style: 'height:22px' }), unlBox)),
    h('div', { class: 'field' }, h('span', null, 'Sites'), siteBoxes), p ? checkbox(pending ? 'Approve this account (they can sign in once saved)' : 'Active (can sign in)', active, (c) => { active = c; }) : null,
    h('p', { class: 'muted small' }, 'A password set here is temporary. The person must choose their own when they next sign in.')],
  actions: [p && !pending ? h('button', { class: 'btn danger', style: 'margin-right:auto', onclick: async (e) => {
    if (!(await confirmBox({ title: 'Remove ' + p.name, text: 'Only a person added by mistake, with no records, can be removed. Anyone else should be deactivated instead.', confirm: 'Remove', danger: true }))) return;
    const r = await run(e.currentTarget, () => DEL('/admin/users/' + p.id), 'Removed'); if (r) { m.close(); await loadLookups(); reload(); } } }, 'Remove') : null,
    h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
    const body = { name: name.value, email: email.value, phone: phone.value, username: uname.value, role_key: role.value, reports_to: boss.value, po_limit: Number(limit.value || 0), po_unlimited: unl, site_ids: [...sites] };
    if (pass.value) body.password = pass.value; if (p) { body.active = active; body.version = p.updated_at || undefined; }
    const r = await run(e.currentTarget, () => p ? PUT('/admin/users/' + p.id, body) : POST('/admin/users', body), pending ? 'Account approved' : 'Saved'); if (r) { m.close(); await loadLookups(); reload(); } } }, pending ? 'Approve account' : 'Save')] });
}

// ---------------------------------------------------------------- sites and offices
async function places() {
  need('admin.manage');
  const l = await loadLookups();
  return h('div', null, pageHead('Sites and offices', 'Each office and site has a short code that appears in document numbers, for example NC-IND-GCB-2627-0042.', h('button', { class: 'btn', onclick: () => officeDialog() }, icon('plus', 16), 'Add an office'), h('button', { class: 'btn primary', onclick: () => siteDialog() }, icon('plus', 16), 'Add a site')),
    section('Offices', listTable({ columns: [{ key: 'code', label: 'Code', render: (o) => h('span', { class: 'mono' }, o.code) }, { key: 'name', label: 'Office' }, { key: 'city', label: 'City' }, { key: 'gstin', label: 'GSTIN', render: (o) => h('span', { class: 'mono' }, o.gstin || '') }, { key: 'active', label: 'Status', render: (o) => o.active ? h('span', { class: 'badge success' }, 'Active') : h('span', { class: 'badge neutral' }, 'Inactive') }], rows: l.offices, onRow: (o) => officeDialog(o) })),
    section('Sites', listTable({ columns: [{ key: 'code', label: 'Code', render: (s) => h('span', { class: 'mono' }, s.code) }, { key: 'name', label: 'Site' }, { key: 'location', label: 'Location' }, { key: 'office_name', label: 'Office' }, { key: 'budget', label: 'Budget', cls: 'num', render: (s) => s.budget ? inr(s.budget) : h('span', { class: 'muted' }, 'None') }, { key: 'active', label: 'Status', render: (s) => s.active ? h('span', { class: 'badge success' }, 'Active') : h('span', { class: 'badge neutral' }, 'Inactive') }], rows: l.sites, onRow: (s) => siteDialog(s) })));
}
function simpleDialog(title, fields, saveFn, extra) {
  const els = Object.fromEntries(fields.map(([k, label, val, opt = {}]) => [k, h('input', { value: val || '', placeholder: opt.ph || '', maxlength: opt.max || null, style: opt.upper ? 'text-transform:uppercase' : null })]));
  let active = extra ? extra.active : true;
  const m = modal({ title, body: [fields.map(([k, label, , opt = {}]) => field(label, els[k], { required: opt.req, hint: opt.hint })), extra && extra.select ? field(extra.select.label, extra.select.el) : null, extra && extra.showActive ? checkbox('Active', active, (c) => { active = c; }) : null],
    actions: [extra && extra.remove ? h('button', { class: 'btn danger', style: 'margin-right:auto', onclick: async (e) => {
      if (!(await confirmBox({ title: extra.remove.label, text: extra.remove.what + ' will be deleted permanently. This only works for a site that has never been used.', confirm: 'Delete', danger: true }))) return;
      const r = await run(e.currentTarget, extra.remove.run, 'Deleted'); if (r) { m.close(); await loadLookups(); reload(); } } }, icon('trash', 15), extra.remove.label) : null,
      h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
      const body = Object.fromEntries(Object.entries(els).map(([k, el]) => [k, el.value])); if (extra && extra.select) body[extra.select.key] = extra.select.el.value; body.active = active;
      const r = await run(e.currentTarget, () => saveFn(body), 'Saved'); if (r) { m.close(); await loadLookups(); reload(); } } }, 'Save')] });
}
// ---------------------------------------------------------------- office addresses
// Each state office has its own address and GSTIN. A purchase order prints the letterhead of the office it is issued from.
const STATES = ['Andhra Pradesh', 'Chhattisgarh', 'Delhi', 'Gujarat', 'Karnataka', 'Kerala', 'Madhya Pradesh', 'Maharashtra', 'Odisha', 'Tamil Nadu', 'Telangana', 'West Bengal'];
function addressBlock(o) {
  return h('div', { class: 'addr-block' },
    (o.address || '').split('\n').filter(Boolean).map((l) => h('div', null, l)),
    h('div', null, [[o.city, o.pincode].filter(Boolean).join(' '), o.state].filter(Boolean).join(', ')),
    o.gstin ? h('div', { class: 'muted small' }, 'GSTIN ', h('span', { class: 'mono' }, o.gstin)) : h('div', { class: 'muted small' }, 'No GSTIN entered'),
    h('div', { class: 'muted small' }, [o.phone, o.email].filter(Boolean).join(' · ')));
}
async function addresses() {
  need('admin.manage');
  const l = await loadLookups();
  const offices = l.offices.slice().sort((a, b) => (b.active - a.active) || a.name.localeCompare(b.name));
  const sitesOf = (o) => l.sites.filter((s) => s.office_id === o.id && s.active).map((s) => s.code);
  return h('div', null, pageHead('Office addresses', 'Our address and GSTIN in each state. A purchase order prints the address of the office it is issued from; by default that is the office of the site.',
    h('button', { class: 'btn', onclick: () => officeDialog() }, icon('plus', 16), 'Add an office')),
    h('div', { class: 'grid two' }, offices.map((o) => section(null,
      h('div', { style: 'display:flex;justify-content:space-between;gap:12px;align-items:flex-start' },
        h('div', null, h('h3', { style: 'margin:0 0 6px' }, o.name, ' ', h('span', { class: 'mono muted small' }, o.code), o.active ? null : h('span', { class: 'badge neutral', style: 'margin-left:6px' }, 'Inactive')), addressBlock(o),
          h('div', { class: 'muted small', style: 'margin-top:8px' }, sitesOf(o).length ? 'Sites: ' + sitesOf(o).join(', ') : 'No active sites')),
        h('button', { class: 'btn sm', onclick: () => officeDialog(o) }, icon('edit', 15), 'Edit'))))));
}
function officeDialog(o) {
  o = o || {};
  const inp = (v, attrs = {}) => h('input', Object.assign({ value: v || '' }, attrs));
  const el = { code: inp(o.code, { maxlength: 5, style: 'text-transform:uppercase', placeholder: 'HYD' }), name: inp(o.name, { placeholder: 'Hyderabad' }),
    address: h('textarea', { rows: 3, placeholder: 'Unit, building\nStreet, area' }), city: inp(o.city), pincode: inp(o.pincode, { maxlength: 7, inputmode: 'numeric' }),
    state: select([['', 'Choose a state']].concat(STATES.map((s) => [s, s])), o.state || ''), gstin: inp(o.gstin, { maxlength: 15, style: 'text-transform:uppercase', placeholder: '15 characters' }),
    phone: inp(o.phone), email: inp(o.email, { type: 'email' }) };
  el.address.value = o.address || '';
  let active = o.id ? !!o.active : true;
  const m = modal({ wide: true, title: o.id ? 'Edit ' + o.name + ' office' : 'Add an office', body: [h('div', { class: 'form-grid' },
    field('Code', el.code, { required: true, hint: '2 to 5 letters or digits; it appears in PO numbers' }), field('Name', el.name, { required: true }),
    field('Address', el.address, { hint: 'One line per row, as it should print' }), h('div', null, field('City', el.city), field('PIN code', el.pincode)),
    field('State', el.state), field('GSTIN', el.gstin, { hint: 'Registration in this state; it prints on POs issued from here' }),
    field('Phone', el.phone), field('Email', el.email)), o.id ? checkbox('Active (POs can be issued from it)', active, (c) => { active = c; }) : null],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
      const body = Object.fromEntries(Object.entries(el).map(([k, x]) => [k, x.value])); body.code = body.code.toUpperCase(); body.gstin = body.gstin.toUpperCase(); body.active = active;
      const r = await run(e.currentTarget, () => o.id ? PUT('/admin/offices/' + o.id, body) : POST('/admin/offices', body), 'Saved');
      if (r) { m.close(); await loadLookups(); reload(); } } }, 'Save')] });
}
function siteDialog(s) {
  const el = select(S.lookups.offices.filter((x) => x.active).map((x) => [x.id, x.name]), s ? s.office_id : '');
  simpleDialog(s ? 'Edit site' : 'Add a site', [['code', 'Code', s && s.code, { req: true, hint: '2 to 5 letters or digits, e.g. GCB', max: 5, upper: true }], ['name', 'Name', s && s.name, { req: true }], ['location', 'Location', s && s.location], ['budget', 'Budget (Rs)', s && s.budget ? String(s.budget) : '', { hint: 'Total spend planned for this site. Leave empty for no budget.' }]],
    (b) => s ? PUT('/admin/sites/' + s.id, b) : POST('/admin/sites', b), { active: s ? !!s.active : true, showActive: !!s, remove: s ? { label: 'Delete site', what: s.name, run: () => DEL('/admin/sites/' + s.id) } : null, select: { key: 'office_id', label: 'Office (its code is used on purchase orders)', el } });
}

// ---------------------------------------------------------------- roles
async function roles() {
  need('admin.manage');
  const l = await loadLookups();
  return h('div', null, pageHead('Roles and limits', 'A role is a named set of permissions. The purchase order limit is the highest value a person can approve or issue on their own; above it the order moves up the reporting line.', h('button', { class: 'btn primary', onclick: () => roleCard(null) }, icon('plus', 16), 'Add a role')),
    l.roles.map((r) => section(r.name, h('div', { class: 'chips', style: 'margin-bottom:10px' }, r.permissions.map((p) => h('span', { class: 'chip', title: p }, SHORT[p] || p))), h('p', { class: 'muted' }, 'Purchase order limit: ' + (r.unlimited ? 'No ceiling' : (r.default_po_limit ? inr(r.default_po_limit) : 'Not applicable'))), h('button', { class: 'btn sm', onclick: () => roleCard(r) }, icon('edit', 15), 'Edit'))));
}
function roleCard(r) {
  const name = h('input', { value: r ? r.name : '' }), key = h('input', { value: '', placeholder: 'e.g. senior_engineer' }), limit = h('input', { type: 'number', min: 0, step: 1000, value: r ? r.default_po_limit || 0 : 0 });
  let unl = r ? !!r.unlimited : false; const perms = new Set(r ? r.permissions : []);
  limit.disabled = unl;
  const m = modal({ wide: true, title: r ? 'Edit role: ' + r.name : 'Add a role', body: [h('div', { class: 'form-grid' }, field('Role name', name, { required: true }), r ? null : field('Key', key, { required: true, hint: 'Letters, digits and underscores' }), field('Default PO limit (Rs.)', limit), h('div', null, h('div', { style: 'height:22px' }), checkbox('No ceiling', unl, (c) => { unl = c; limit.disabled = c; }))),
    h('div', { class: 'field' }, h('span', null, 'Permissions'), h('div', { class: 'perm-grid' }, Object.keys(PERM).map((p) => checkbox(PERM[p], perms.has(p), (c) => { c ? perms.add(p) : perms.delete(p); }))))],
  actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
    const k = r ? r.key : key.value.trim().toLowerCase().replace(/\s+/g, '_');
    const x = await run(e.currentTarget, () => PUT('/admin/roles/' + encodeURIComponent(k || 'new'), { name: name.value, permissions: [...perms], default_po_limit: Number(limit.value || 0), unlimited: unl }), 'Role saved'); if (x) { m.close(); await loadLookups(); reload(); } } }, 'Save')] });
}

// ---------------------------------------------------------------- settings
async function settings() {
  need('admin.manage');
  const l = await loadLookups(), c = l.company;
  const f = (k) => h('input', { value: c[k] || '' }); const co = { name: f('name'), legal_name: f('legal_name'), gstin: f('gstin'), pan: f('pan'), phone: f('phone'), email: f('email'), address: f('address') };
  const lim = h('input', { type: 'number', min: 0, value: l.settings.local_purchase_limit || 10000 }), gst = h('input', { type: 'number', min: 0, max: 100, value: l.settings.default_gst || 18 });
  return h('div', null, pageHead('Settings', 'Company details used on printed documents, and the organisation limits.'),
    section('Organisation limits', h('div', { class: 'form-grid' }, field('Local purchase limit (Rs.)', lim, { hint: 'The most a single local purchase bill may be. Larger purchases need an indent.' }), field('Default GST on a purchase order line (%)', gst)),
      h('button', { class: 'btn primary', onclick: async (e) => { const r = await run(e.currentTarget, () => PUT('/admin/settings', { local_purchase_limit: lim.value, default_gst: gst.value }), 'Settings saved'); if (r) await loadLookups(); } }, 'Save limits')),
    section('Company', h('div', { class: 'form-grid' }, field('Name', co.name), field('Legal name', co.legal_name), field('GSTIN', co.gstin), field('PAN', co.pan), field('Phone', co.phone), field('Email', co.email), h('div', { class: 'wide' }, field('Registered address (optional)', co.address, { hint: 'Documents print the address of the office they are issued from. Office addresses are kept under Office addresses.' }))),
      h('p', null, h('a', { href: '#/admin/addresses' }, 'Manage office addresses by state')),
      h('button', { class: 'btn primary', onclick: async (e) => { const r = await run(e.currentTarget, () => PUT('/admin/company', Object.fromEntries(Object.entries(co).map(([k, el]) => [k, el.value]))), 'Company saved'); if (r) await loadLookups(); } }, 'Save company')));
}

// ---------------------------------------------------------------- activity
async function activity() {
  const rows = await GET('/events?limit=300');
  const EV = { indent: 'Indent', po: 'Purchase order', grn: 'Receipt', lp: 'Local purchase' };
  const label = (type) => { const [a, b] = type.split('.'); const w = (b || a).replace(/_/g, ' '); return (EV[a] ? EV[a] + ' ' : '') + (b ? w : ''); };
  return h('div', null, pageHead('Activity log', 'An append-only record of business events: who did what, and when.'),
    listTable({ columns: [{ key: 'at', label: 'When', render: (e) => fdatetime(e.at) }, { key: 'type', label: 'Event', render: (e) => label(e.type), sortValue: (e) => label(e.type) }, { key: 'actor', label: 'By' }, { key: 'ref', label: 'Reference', render: (e) => e.payload.number || '' }, { key: 'entity_type', label: 'Record', render: (e) => EV[e.entity_type] || e.entity_type }],
      rows: rows.map((e) => ({ ...e, ref: e.payload.number || '' })), searchKeys: ['type', 'actor', 'ref'], csvName: 'activity-log', dateKey: 'at', emptyMsg: 'Nothing recorded yet', filters: [{ key: 'entity_type', label: 'All records', options: [...new Set(rows.map((e) => e.entity_type))].map((x) => [x, EV[x] || x]) }] }));
}
