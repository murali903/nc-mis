import { h, icon, GET, badge, inr, fdate, ago, num, section, empty, pageHead, listTable, statusLabel, periodPicker, mount, PERIODS } from './lib.js';
import { S, can, canAny } from './state.js';
import { labourWaiting, labourHomeCard } from './labour/index.js';
import { donut, STATUS_COLOR } from './charts.js';
import { budgetCard } from './pages-admin.js';

export const dashboardRoutes = [['/', dashboard], ['/approvals', approvals]];

const go = (href) => () => { location.hash = href; };
const greeting = () => { const hr = new Date().getHours(); return hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : 'Good evening'; };

export const indentCols = (extra = []) => [
  { key: 'number', label: 'Indent', render: (r) => h('a', { href: '#/indents/' + r.id, class: 'mono' }, r.number || 'Draft') },
  { key: 'site', label: 'Site', render: (r) => [r.site, h('div', { class: 'cell-sub' }, r.site_code)] },
  { key: 'first_item', label: 'Material', render: (r) => [r.first_item || '(no items)', r.items > 1 ? h('span', { class: 'cell-sub' }, ' +' + (r.items - 1) + ' more') : null] },
  { key: 'required_date', label: 'Needed by', render: (r) => fdate(r.required_date) },
  { key: 'status', label: 'Status', render: (r) => badge(r.stage || r.status, r.overdue), sortValue: (r) => statusLabel(r.stage || r.status) },
  ...extra,
];
export const poCols = () => [
  { key: 'number', label: 'PO', render: (r) => h('a', { href: '#/pos/' + r.id, class: 'mono' }, r.number || 'Draft') },
  { key: 'vendor', label: 'Vendor', render: (r) => r.vendor || h('span', { class: 'muted' }, 'Not chosen') },
  { key: 'site', label: 'Site' },
  { key: 'total', label: 'Value', cls: 'num', render: (r) => r.total == null ? '' : inr(r.total) },
  { key: 'status', label: 'Status', render: (r) => badge(r.status, r.overdue), sortValue: (r) => statusLabel(r.status) },
];

function stat(label, value, ic, href, { alert, sub } = {}) {
  const body = [h('div', { class: 'label' }, label), h('div', { class: 'value' }, value), sub ? h('div', { class: 'sub' }, sub) : null, h('div', { class: 'tile' }, icon(ic, 20))];
  return href ? h('a', { class: 'stat' + (alert ? ' alert' : ''), href }, body) : h('div', { class: 'stat' }, body);
}

function mini(title, rows, cols, href, hint) {
  return h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, title + (rows.length ? ' (' + rows.length + ')' : '')), href ? h('a', { href, class: 'small' }, 'View all') : null),
    h('div', { class: 'card-body flush' }, rows.length ? listTable({ columns: cols, rows: rows.slice(0, 6), onRow: (r) => { location.hash = r._href; } }) : h('div', { class: 'empty' }, h('span', { class: 'muted' }, hint || 'Nothing here'))));
}

// The period narrows the counts, totals and charts; work waiting on someone is always shown in full.
async function dashboard() {
  const box = h('div');
  const show = async (v) => {
    const [a, b] = v.range;
    const q = a || b ? '?from=' + a + '&to=' + b : '';
    box.style.opacity = '0.6';
    try { mount(box, await dashboardBody(q, v.key, picker)); } finally { box.style.opacity = ''; }
  };
  const picker = periodPicker((v) => { show(v).catch(() => {}); }, { remember: 'dashboard', label: 'Show figures for' });
  await show(picker.value());
  return box;
}

async function dashboardBody(q, periodKey, picker) {
  const label = periodKey ? (PERIODS.find((p) => p[0] === periodKey) || [, ''])[1].toLowerCase() : '';
  const [d, bud] = await Promise.all([GET('/dashboard' + q), canAny('po.view_company', 'indent.approve', 'admin.manage') ? GET('/budgets').catch(() => []) : []]);
  const lw = await labourWaiting();          // labour work orders and daily labour reports waiting on this person
  const labourCard = await labourHomeCard().catch(() => null);      // today's labour entry for a Site Engineer; a way in to the labour home for the rest
  const w = d.waiting, nWait = w.indents.length + w.pos.length + w.local.length + lw.length;
  const tag = (rows, base) => rows.map((r) => ({ ...r, _href: base + r.id }));
  const m = d.more, stats = [];
  const add = (...x) => stats.push(stat(...x));
  if (canAny('indent.approve', 'po.approve') || lw.length) add('Awaiting your decision', nWait, 'usercheck', '#/approvals', { alert: nWait > 0 });
  if (can('indent.create')) { add('My drafts', m.my_drafts, 'file', '#/indents'); add('Returned to me', m.returned, 'alert', '#/indents', { alert: m.returned > 0 }); }
  add('Open indents', d.totals.open_indents, 'file', '#/indents', { sub: m.urgent ? m.urgent + ' urgent' : null });
  if (can('po.create')) {
    add('Indents to procure', (d.buy.to_procure || []).length, 'truck', '#/indents');
    add('Orders to issue', m.to_issue, 'send', '#/pos', { alert: m.to_issue > 0 });
    add('Awaiting delivery', m.awaiting_delivery, 'package', '#/pos');
  }
  if (d.totals.po_value_open || can('po.create')) add('Live purchase orders', d.totals.open_pos, 'cart', '#/pos', { sub: d.totals.po_value_open ? inr(d.totals.po_value_open) + ' on order' : null });
  if (m.period) { add('Indents raised', m.indents_raised, 'file', '#/indents', { sub: label }); if (can('po.create') || can('po.view_company')) add('Orders issued', m.pos_issued, 'send', '#/pos', { sub: label }); }
  if (can('po.create') || can('po.view_company')) add(m.period ? 'Value ordered' : 'Ordered this month', inr((m.po_value_month || 0) + (m.local_value_month || 0)), 'cart', '#/pos', { sub: [m.period ? label : null, m.local_value_month ? inr(m.local_value_month) + ' bought without a PO' : null].filter(Boolean).join(' · ') || null });
  if (can('receipt.record')) add('Deliveries to receive', d.store.length, 'package', '#/receipts/new', { alert: d.store.length > 0 });
  add(m.period ? 'Receipts' : 'Receipts, last 30 days', m.receipts_30d, 'package', '#/receipts', { sub: m.flagged_receipts ? m.flagged_receipts + ' damaged or rejected' : null });
  add('Completed indents', m.completed_indents, 'checkc', '#/indents');
  if (m.local_pending || m.local_spend_30d) add('Local purchases', m.local_pending ? m.local_pending + ' waiting' : inr(m.local_spend_30d), 'bag', '#/local', { sub: m.local_pending ? inr(m.local_spend_30d) + (m.period ? ' ' + label : ' in 30 days') : (m.period ? label : 'in the last 30 days'), alert: m.local_pending > 0 && canAny('indent.approve', 'po.approve') });
  if (m.overdue) add('Overdue', m.overdue, 'alert', '#/indents', { alert: true });

  const left = [];
  if (nWait) {
    left.push(h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Awaiting your decision')), h('div', { class: 'card-body flush' }, listTable({
      columns: [{ key: 'kind', label: 'Type', sortable: false }, { key: 'number', label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number || '') }, { key: 'what', label: 'Details' }, { key: 'who', label: 'From' }, { key: 'val', label: 'Value', cls: 'num' }],
      rows: [...w.indents.map((r) => ({ kind: 'Indent', number: r.number, what: r.site + ': ' + (r.first_item || ''), who: r.creator, val: '', _href: '#/indents/' + r.id })),
        ...w.pos.map((r) => ({ kind: 'Purchase order', number: r.number, what: (r.vendor || '') + ', ' + r.site, who: r.creator, val: inr(r.total), _href: '#/pos/' + r.id })),
        ...w.local.map((r) => ({ kind: 'Local purchase', number: r.number, what: r.vendor_name + ', ' + r.site, who: r.recorded_by, val: inr(r.total), _href: '#/local/' + r.id })),
        ...lw.map((r) => ({ kind: r.kind, number: r.number, what: r.what, who: r.who, val: r.value == null ? '' : inr(r.value), _href: r.href }))],
      onRow: (r) => { location.hash = r._href; } }))));
  }
  if (d.store.length) left.push(h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Material to receive at your sites'), h('a', { class: 'btn sm primary', href: '#/receipts/new' }, 'Record a receipt')),
    h('div', { class: 'card-body flush' }, listTable({ columns: [{ key: 'number', label: 'Document', render: (r) => h('span', { class: 'mono' }, r.number || '') }, { key: 'kind', label: 'Type', render: (r) => r.kind === 'po' ? 'Purchase order' : 'Sent without a PO' },
      { key: 'site', label: 'Site' }, { key: 'vendor', label: 'Vendor', render: (r) => r.vendor || '' }, { key: 'delivery_date', label: 'Due', render: (r) => fdate(r.delivery_date) }],
    rows: d.store, onRow: (r) => { location.hash = '#/receipts/new/' + r.kind + '/' + r.id; } }))));
  if (can('po.create')) {
    left.push(mini('Approved indents to procure', tag(d.buy.to_procure || [], '#/indents/'), indentCols([{ key: 'progress', label: 'Done', render: (r) => h('div', { class: 'progress' }, h('i', { style: 'width:' + r.progress + '%' })), sortable: false }]), '#/indents', 'No approved indents are waiting'));
    if ((d.buy.to_issue || []).length) left.push(mini('Approved purchase orders to issue', tag(d.buy.to_issue, '#/pos/'), poCols(), '#/pos'));
    left.push(mini('Awaiting delivery', tag(d.buy.awaiting_delivery || [], '#/pos/'), poCols(), '#/pos', 'No purchase orders awaiting delivery'));
  }
  const mine = [...tag(d.mine.drafts, '#/indents/')];
  if (mine.length) left.push(mini('My drafts and returned indents', mine, indentCols(), '#/indents'));
  if (d.mine.po_drafts.length) left.push(mini('My draft purchase orders', tag(d.mine.po_drafts, '#/pos/'), poCols(), '#/pos'));
  if (!left.length) left.push(h('section', { class: 'card' }, h('div', { class: 'card-body' }, empty('You are all caught up', can('indent.create') ? 'Raise an indent when the site needs material.' : 'New work will appear here.',
    can('indent.create') ? h('a', { class: 'btn primary', href: '#/indents/new' }, icon('plus', 16), 'New indent') : null))));

  const recentCard =     h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Recent activity')), h('div', { class: 'card-body' },
      d.recent.length ? h('ul', { class: 'files' }, d.recent.slice(0, 6).map((r) => h('li', { style: 'display:block' }, h('div', null, h('strong', null, r.action), ' ', h('a', { class: 'mono', href: '#/indents/' + r.entity_id }, r.ref)),
        h('div', { class: 'muted small' }, r.actor + ' · ' + ago(r.at))))) : h('span', { class: 'muted' }, 'Nothing yet')));
  const od = d.overdue || { indents: [], pos: [] };
  if (od.indents.length || od.pos.length) left.unshift(h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Overdue (' + (od.indents.length + od.pos.length) + ')')), h('div', { class: 'card-body flush' }, listTable({
    columns: [{ key: 'kind', label: 'Type', sortable: false }, { key: 'number', label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number || '') }, { key: 'what', label: 'Details' }, { key: 'due', label: 'Was due', render: (r) => fdate(r.due) }],
    rows: [...od.indents.map((r) => ({ kind: 'Indent', number: r.number, what: r.site + ': ' + (r.first_item || ''), due: r.required_date, _href: '#/indents/' + r.id })), ...od.pos.map((r) => ({ kind: 'Purchase order', number: r.number, what: (r.vendor || '') + ', ' + r.site, due: r.delivery_date, _href: '#/pos/' + r.id }))],
    onRow: (r) => { location.hash = r._href; } }))));
  const counts = d.indent_counts, total = Object.values(counts).reduce((a, b) => a + b, 0) || 1;
  const order = ['draft', 'pending_approval', 'returned_for_revision', 'approved', 'in_procurement', 'completed', 'rejected', 'cancelled'];
  const right = [
    h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Indents by status')), h('div', { class: 'card-body' },
      Object.keys(counts).length ? donut({ data: order.filter((s) => counts[s]).map((s) => [statusLabel(s), counts[s]]), colors: order.filter((s) => counts[s]).map((s) => STATUS_COLOR[s]), center: [total === 1 && !Object.keys(counts).length ? 0 : Object.values(counts).reduce((a, b) => a + b, 0), 'indents'], size: 150 }) : h('span', { class: 'muted' }, 'No indents yet'))),
    Object.keys(d.po_counts).length ? h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Purchase orders by status')), h('div', { class: 'card-body' },
      donut({ data: Object.entries(d.po_counts).map(([k, v]) => [statusLabel(k), v]), colors: Object.keys(d.po_counts).map((k) => STATUS_COLOR[k] || '#aab1bb'), center: [Object.values(d.po_counts).reduce((a, b) => a + b, 0), 'orders'], size: 150 }))) : null,
    bud.some((b) => b.budget > 0) ? h('section', { class: 'card' }, h('div', { class: 'card-head' }, h('h2', null, 'Site budgets'), h('a', { href: '#/reports', class: 'small' }, 'Reports')), h('div', { class: 'card-body' }, budgetCard(bud))) : null,
  ];
  return h('div', null,
    pageHead(greeting() + ', ' + S.me.name, S.me.role_name + ' · ' + S.me.company.name + (S.me.reports_to ? ' · reports to ' + S.me.reports_to : ''),
      can('indent.create') ? h('a', { class: 'btn primary', href: '#/indents/new' }, icon('plus', 16), 'New indent') : null,
      can('po.create') ? h('a', { class: 'btn', href: '#/pos/new' }, icon('plus', 16), 'New purchase order') : null),
    (can('indent.create') && !(S.me.site_ids || []).length) ? h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'Your account is not linked to a site yet. '), 'An administrator needs to assign your site and reporting line before you can raise indents. They have been notified.')) : null,
    labourCard,
    h('div', { class: 'toolbar period-bar' }, h('span', { class: 'muted small' }, 'Show figures for'), picker),
    h('div', { class: 'stats' }, stats), h('div', { class: 'grid main-side' }, h('div', null, left, recentCard), h('div', null, right)));
}

async function approvals() {
  const d = await GET('/dashboard'), w = d.waiting, lw = await labourWaiting();
  const opts = (rows, k) => [...new Set(rows.map((r) => r[k]).filter(Boolean))].sort().map((v) => [v, v]);
  const cardFor = (title, rows, cols, base, extra = []) => section(title + ' (' + rows.length + ')', rows.length ? listTable({ columns: cols, rows, onRow: (r) => { location.hash = base + r.id; },
    searchKeys: ['number', 'site', 'creator', 'vendor', 'vendor_name', 'recorded_by', 'first_item'],
    filters: [{ key: 'site', label: 'All sites', options: opts(rows, 'site') }, ...extra.map(([k, l]) => ({ key: k, label: l, options: opts(rows, k) }))] }) : h('p', { class: 'muted' }, 'Nothing waiting'));
  return h('div', null, pageHead('My approvals', 'Items awaiting your decision. They are routed to you by your position in the reporting line.'),
    cardFor('Indents', w.indents, indentCols([{ key: 'creator', label: 'Raised by' }]), '#/indents/', [['priority', 'All priorities']]),
    cardFor('Purchase orders', w.pos, [...poCols(), { key: 'creator', label: 'Raised by' }], '#/pos/', [['vendor', 'All vendors']]),
    cardFor('Local purchases', w.local, [{ key: 'number', label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number) }, { key: 'vendor_name', label: 'Shop' }, { key: 'site', label: 'Site' }, { key: 'total', label: 'Bill', cls: 'num', render: (r) => inr(r.total) }, { key: 'recorded_by', label: 'Recorded by' }], '#/local/'),
    lw.length ? section('Labour (' + lw.length + ')', listTable({ columns: [{ key: 'kind', label: 'Type' }, { key: 'number', label: 'Number', render: (r) => h('span', { class: 'mono' }, r.number || '') }, { key: 'what', label: 'Details' },
      { key: 'who', label: 'From' }, { key: 'value', label: 'Value', cls: 'num', render: (r) => (r.value == null ? '' : inr(r.value)) }], rows: lw, onRow: (r) => { location.hash = r.href; } })) : null);
}
