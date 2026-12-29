import { h, forgetCache, $, mount, icon, GET, POST, api, session, toast, run, field, fdatetime, ago, ApiError, empty, avatar, skeleton, setCatalogue, badge as stBadge } from './lib.js';
import { S, can, canAny, loadLookups } from './state.js';
import { dashboardRoutes } from './pages-home.js';
import { indentRoutes } from './pages-indent.js';
import { poRoutes } from './pages-po.js';
import { stockRoutes } from './pages-stock.js';
import { adminRoutes } from './pages-admin.js';
import { accountRoutes } from './pages-account.js';
import { authView, authMode } from './pages-auth.js';
import { labourRoutes, labourNav, loadLabour, labourWaiting } from './labour/index.js';

const routes = [...dashboardRoutes, ...indentRoutes, ...poRoutes, ...stockRoutes, ...adminRoutes, ...accountRoutes, ...labourRoutes];
const root = $('#root');
let shell = null, badge = { approvals: 0 };

function match(full) {
  const [path, qs] = full.split('?');
  const parts = path.split('/').filter(Boolean);
  for (const [pattern, handler, nav] of routes) {
    const pp = pattern.split('/').filter(Boolean);
    if (pp.length !== parts.length) continue;
    const params = { query: new URLSearchParams(qs || '') };
    if (pp.every((seg, i) => seg.startsWith(':') ? ((params[seg.slice(1)] = decodeURIComponent(parts[i])), true) : seg === parts[i])) return { handler, params, nav };
  }
  return null;
}

// Pages that only some roles can use. Opening one without the right shows why, instead of a form that cannot be saved.
const REPORTS = () => canAny('indent.approve', 'po.approve', 'po.close', 'admin.manage');
const GUARDS = [
  [/^\/indents\/(new|[^/]+\/edit)$/, () => can('indent.create'), 'Raising and editing indents is for site engineers, storekeepers and project managers.'],
  [/^\/pos\/(new|[^/]+\/edit)$/, () => can('po.create'), 'Purchase orders are raised by procurement.'],
  [/^\/receipts\/new/, () => can('receipt.record') && S.me.site_ids.length > 0, 'Receiving material is for storekeepers assigned to a site.'],
  [/^\/local\/new$/, () => can('receipt.record') || can('po.close'), 'Local purchases are recorded by the storekeeper or the procurement manager.'],
  [/^\/vendors$/, () => canAny('vendor.manage', 'po.create', 'po.view_company', 'admin.manage'), 'The vendor list is for procurement and management.'],
  [/^\/reports$/, REPORTS, 'Reports are for approvers, the procurement manager and administrators.'],
  [/^\/admin\/activity$/, REPORTS, 'The activity log is for approvers, the procurement manager and administrators.'],
  [/^\/admin\//, () => can('admin.manage'), 'Administration is for administrators.'],
];
function blocked(path) { const g = GUARDS.find(([re]) => re.test(path)); return g && !g[1]() ? g[2] : null; }

function navItems() {
  const po = canAny('po.create', 'po.approve', 'po.view_company', 'admin.manage');
  return [
    ['Work', [
      ['#/', 'Dashboard', 'grid', true], ['#/approvals', 'My approvals', 'usercheck', canAny('indent.approve', 'po.approve'), 'approvals'],
      ['#/indents', 'Indents', 'file', true], ['#/pos', 'Purchase orders', 'cart', po || true],
      ['#/without-po', 'Without PO', 'file', true],
      ['#/receipts', 'Receipts (GRN)', 'package', true], ['#/local', 'Local purchases', 'bag', true]]],
    ['Procurement', [['#/vendors', 'Vendors', 'store', canAny('vendor.manage', 'po.create', 'po.view_company', 'admin.manage')]]],
    ['Insight', [['#/reports', 'Reports', 'chart', REPORTS()]]],
    ...labourNav(),
    ['Administration', [['#/admin/people', 'People and reporting', 'users', can('admin.manage')], ['#/admin/org', 'Sites and offices', 'building', can('admin.manage')], ['#/admin/addresses', 'Office addresses', 'store', can('admin.manage')],
      ['#/admin/roles', 'Roles and limits', 'shield', can('admin.manage')], ['#/admin/settings', 'Settings', 'sliders', can('admin.manage')],
      ['#/admin/activity', 'Activity log', 'history', REPORTS()]]],
  ].map(([t, items]) => [t, items.filter((i) => i[3])]).filter(([, items]) => items.length);
}

function buildShell() {
  const side = h('aside', { class: 'side', id: 'side' },
    h('div', { class: 'brand' }, h('img', { src: 'img/navya-logo-t.png', alt: '' }), h('div', null, h('b', null, 'Navya Procure'), h('span', null, S.me.company.name))),
    h('nav', { class: 'nav', 'aria-label': 'Main' }, navItems().map(([title, items]) => [h('h4', null, title), items.map(([href, label, ic, , key]) =>
      h('a', { href, 'data-href': href }, icon(ic, 17), label, key ? h('span', { class: 'count', 'data-badge': key, style: 'display:none' }) : null))])),
    h('div', { class: 'side-foot' }, 'Navya Procure'));
  const bell = h('button', { class: 'icon-btn', 'aria-label': 'Notifications', onclick: toggleNotifications }, icon('bell', 20), h('span', { class: 'dot', id: 'bell-dot', style: 'display:none' }));
  const user = h('button', { class: 'userbtn', onclick: toggleMenu, 'aria-haspopup': 'true' }, avatar(S.me.name),
    h('div', { class: 'who' }, h('span', null, S.me.name), h('small', null, S.me.role_name)), icon('down', 15));
  const top = h('header', { class: 'top' },
    h('button', { class: 'icon-btn menu-btn', 'aria-label': 'Menu', onclick: () => side.classList.toggle('open') }, icon('menu', 20)),
    h('img', { src: 'img/navya-logo.png', alt: 'Navya Constructions', style: 'height:30px' }), h('div', { class: 'crumbs', id: 'crumbs' }), h('span', { class: 'grow' }),
    searchBox(), bell, user);
  const view = h('main', { class: 'content', id: 'view', tabindex: '-1' });
  shell = { side, view, top };
  mount(root, h('div', { class: 'app' }, side, h('div', { class: 'main' }, top, view)));
  document.addEventListener('click', (e) => { if (!e.target.closest('.pop,.icon-btn,.userbtn')) closePops(); if (e.target.closest('.nav a')) side.classList.remove('open'); });
}

// Search lives in the top bar: type and the matches drop down right below, no dialog.
let searchInput = null;
function searchBox() {
  const input = h('input', { type: 'search', placeholder: 'Search indents, purchase orders, receipts, vendors', 'aria-label': 'Search', autocomplete: 'off', spellcheck: 'false' });
  const list = h('ul', { class: 'search-drop', hidden: true });
  const wrap = h('div', { class: 'search-box' }, icon('search', 15), input, h('kbd', null, 'Ctrl K'), list);
  let sel = 0, items = [], timer = null, seq = 0;
  const show = (on) => { list.hidden = !on; };
  const close = () => { show(false); };
  const hint = (t) => { list.replaceChildren(h('li', { class: 'hint' }, t)); show(true); };
  const go = (r) => { location.hash = r.link; input.value = ''; items = []; close(); input.blur(); };
  const paint = () => { list.replaceChildren(...items.map((r, i) => h('li', null, h('a', { href: r.link, class: i === sel ? 'sel' : '', onmousedown: (e) => e.preventDefault(), onclick: (e) => { e.preventDefault(); go(r); } }, h('span', { class: 'k' }, r.kind), h('span', { style: 'flex:1;min-width:0' }, h('div', { class: 't' }, r.title), h('div', { class: 's' }, r.sub)), r.status ? stBadge(r.status) : null)))); show(true); };
  input.addEventListener('input', () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { items = []; q.length ? hint('Keep typing') : close(); return; }
    const mine = ++seq;
    timer = setTimeout(async () => {
      const found = await GET('/search?q=' + encodeURIComponent(q)).catch(() => []);
      if (mine !== seq) return;
      items = found; sel = 0;
      items.length ? paint() : hint('Nothing matches "' + q + '"');
    }, 160);
  });
  input.addEventListener('focus', () => { if (items.length) paint(); });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { input.value = ''; items = []; close(); input.blur(); }
    else if (e.key === 'ArrowDown' && items.length) { e.preventDefault(); sel = (sel + 1) % items.length; paint(); }
    else if (e.key === 'ArrowUp' && items.length) { e.preventDefault(); sel = (sel - 1 + items.length) % items.length; paint(); }
    else if (e.key === 'Enter' && items[sel]) { e.preventDefault(); go(items[sel]); }
  });
  document.addEventListener('mousedown', (e) => { if (!wrap.contains(e.target)) close(); });
  searchInput = input;
  return wrap;
}
document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && S.me && searchInput) { e.preventDefault(); searchInput.focus(); searchInput.select(); } });

function closePops() { document.querySelectorAll('.pop').forEach((p) => p.remove()); }
async function toggleNotifications(e) {
  e.stopPropagation();
  if (document.querySelector('.pop.notes')) return closePops();
  closePops();
  const items = await GET('/notifications').catch(() => []);
  const pop = h('div', { class: 'pop notes' }, h('header', null, 'Notifications', h('button', { class: 'btn sm ghost', onclick: async () => { await POST('/notifications/read'); pop.remove(); refreshBadges(); } }, 'Mark all read')),
    items.length ? items.map((n) => h('a', { class: 'item' + (n.read ? '' : ' unread'), href: n.link || '#/', onclick: async () => { await POST('/notifications/read', { id: n.id }); closePops(); refreshBadges(); } }, n.text, h('small', null, ago(n.at)))) : h('div', { class: 'item muted' }, 'You are all caught up'));
  shell.top.append(pop);
}
function toggleMenu(e) {
  e.stopPropagation();
  if (document.querySelector('.pop.menu')) return closePops();
  closePops();
  shell.top.append(h('div', { class: 'pop menu' },
    h('div', { class: 'item' }, h('b', null, S.me.name), h('small', null, S.me.email), h('small', null, S.me.reports_to ? 'Reports to ' + S.me.reports_to : 'Top of the reporting line')),
    h('a', { class: 'item', href: '#/account', onclick: closePops }, icon('user', 16), 'Account settings'),
    h('button', { class: 'item', onclick: () => { closePops(); passwordDialog(); } }, icon('key', 16), 'Change password'),
    h('button', { class: 'item', onclick: signOut }, icon('logout', 16), 'Sign out')));
}
async function signOut() { try { await POST('/logout'); } catch (e) { /* already gone */ } session.set(null); S.me = null; location.hash = '#/login'; start(); }

import { modal } from './lib.js';
function passwordDialog() {
  const cur = h('input', { type: 'password', autocomplete: 'current-password' }), nw = h('input', { type: 'password', autocomplete: 'new-password' }), again = h('input', { type: 'password', autocomplete: 'new-password' });
  const err = h('div', { class: 'field-err' });
  const m = modal({ title: 'Change password', body: [field('Current password', cur), field('New password', nw, { hint: 'At least 8 characters' }), field('Repeat new password', again), err],
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), h('button', { class: 'btn primary', onclick: async (e) => {
      if (nw.value !== again.value) { err.textContent = 'The two new passwords do not match'; return; }
      const r = await run(e.currentTarget, () => POST('/me/password', { current: cur.value, new: nw.value }), 'Password changed'); if (r) m.close(); } }, 'Change password')] });
}

export async function refreshBadges() {
  if (!S.me) return;
  try {
    const me = await GET('/me'); S.me.unread = me.unread;
    const dot = $('#bell-dot'); if (dot) { dot.textContent = me.unread; dot.style.display = me.unread ? '' : 'none'; }
    if (canAny('indent.approve', 'po.approve')) {
      const d = await GET('/dashboard'); badge.approvals = d.waiting.indents.length + d.waiting.pos.length + d.waiting.local.length + (await labourWaiting()).length;
      document.querySelectorAll('[data-badge=approvals]').forEach((b) => { b.textContent = badge.approvals; b.style.display = badge.approvals ? '' : 'none'; });
    }
    document.title = (badge.approvals ? '(' + badge.approvals + ') ' : '') + 'Navya Procure | Navya Constructions';
  } catch (e) { /* badges are a convenience */ }
}

let navToken = 0;
async function render(quiet) {
  const full = (location.hash || '#/').slice(1) || '/';
  const path = full.split('?')[0];
  if (['/login', '/signup', '/forgot'].includes(path)) return start();
  if (!S.me) return start();
  const m = match(full);
  const view = shell.view;
  const mine = ++navToken;
  document.querySelectorAll('.nav a').forEach((a) => {
    const href = a.getAttribute('data-href').slice(1);
    a.classList.toggle('active', href === '/' ? path === '/' : path === href || path.startsWith(href + '/'));
  });
  const active = document.querySelector('.nav a.active');
  $('#crumbs').replaceChildren(h('b', null, active ? active.textContent : 'Navya Procure'));
  closePops();
  if (!m) { mount(view, empty('Page not found', 'That address does not exist.', h('a', { class: 'btn', href: '#/' }, 'Go to the dashboard'))); return; }
  const why = blocked(path);
  if (why) { mount(view, empty('Not available for your role', why, h('a', { class: 'btn', href: '#/' }, 'Go to the dashboard'))); return; }
  if (!quiet) mount(view, skeleton());
  try {
    const node = await m.handler(m.params);
    if (mine !== navToken) return;
    mount(view, node);
    view.querySelectorAll('.back').forEach((b) => { if (!b.querySelector('svg')) b.prepend(icon('left', 15)); });
    if (!quiet) window.scrollTo(0, 0);
  } catch (e) {
    if (mine !== navToken) return;
    mount(view, h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, e.status === 404 ? 'Not found. ' : 'Could not open this page. '), e.message)),
      h('a', { class: 'btn', href: '#/' }, 'Back to the dashboard'));
  }
  refreshBadges();
}

async function signedIn(user) {
  S.me = user; GET('/dashboard').catch(() => {}); await loadLookups().catch(() => null); await loadLabour();   // not allowed until a temporary password is replaced GET('/catalogue').then(setCatalogue).catch(() => {});
  buildShell(); location.hash = user.must_change_password ? '#/account' : '#/'; render(); warm();
}

async function start() {
  if (session.token && !S.me) {
    try { GET('/dashboard').catch(() => {}); const lk = loadLookups().catch(() => null); S.me = await GET('/me'); await lk; await loadLabour(); GET('/catalogue').then(setCatalogue).catch(() => {}); } catch (e) { session.set(null); }
  }
  if (!S.me) {
    shell = null;
    if (!['#/login', '#/signup', '#/forgot'].includes((location.hash || '').split('?')[0])) history.replaceState(null, '', '#/login');
    mount(root, authView(signedIn)); return;
  }
  if (!shell || !document.getElementById('view')) buildShell();
  if (['#/login', '#/signup', '#/forgot'].includes(location.hash) || !location.hash) location.hash = '#/';
  if (S.me.must_change_password && location.hash !== '#/account') location.hash = '#/account';
  render(); warm();
}

// the server has newer data than the page on screen: redraw quietly unless someone is typing or a dialog is open
let redrawTimer = null;
window.addEventListener('mis-data', () => {
  clearTimeout(redrawTimer);
  redrawTimer = setTimeout(() => {
    const path = (location.hash || '#/').split('?')[0];
    const a = document.activeElement;
    if (!S.me || !shell || /\/(new|edit)|\/account|\/print/.test(path) || document.querySelector('.modal, .overlay, dialog[open]') || (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && shell.view.contains(a))) return;
    render(true);
  }, 150);
});
// warm the pages people open most, so the first visit is as quick as the second
function warm() { ['/indents', '/pos', '/receipts', '/local'].forEach((p, i) => setTimeout(() => GET(p).catch(() => {}), 1500 + i * 300)); }
window.addEventListener('hashchange', () => { if (S.me && shell) render(); else start(); });
setInterval(() => { if (S.me && !document.hidden) refreshBadges(); }, 45000);
start();
