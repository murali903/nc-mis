// Labour home: what each role needs first. One page; a person sees a part for every role they hold.
//   Managing Partner   waiting approvals, this week's payments per project, advance outstanding, missing DLRs
//   PM and QS          today's DLR status, items returned or waiting, work orders on the watch list
//   Site Engineer      today's entry (with only that role, the page opens the entry screen directly)
//   Accounts           the payables queue and the last import
import { h, mount, GET, icon, inr, fdate, fdatetime, section, pageHead, empty } from '../lib.js';
import { L } from './state.js';

export const homeRoutes = [['/labour/home', home]];

// href: an address to open, or a function to run (for a card that points at something lower on the same page)
const stat = (label, value, sub, href, alert) => h(typeof href === 'string' ? 'a' : 'div', { class: 'stat' + (alert ? ' alert' : ''), href: typeof href === 'string' ? href : null,
  style: typeof href === 'function' ? 'cursor:pointer' : null, onclick: typeof href === 'function' ? href : null },
  h('div', { class: 'label' }, label), h('div', { class: 'value' }, value), sub ? h('div', { class: 'sub' }, sub) : null);
const jump = (id) => () => { const t = document.getElementById(id); if (t) t.scrollIntoView({ behavior: 'smooth' }); };
const named = (id, card) => { if (card) card.id = id; return card; };
const table = (head, rows) => h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, h('tr', null, head.map((x) => h('th', { class: x[1] || '' }, x[0])))), h('tbody', null, rows)));
const go = (href) => ({ style: 'cursor:pointer', onclick: () => { location.hash = href; } });
const DLR_TONE = { approved: 'success', awaiting: 'warn', no_work: 'neutral', not_entered: 'danger', partly: 'warn' };

function waitingCard(rows, title) {
  if (!rows.length) return null;
  return section(title + ' (' + rows.length + ')', table([['Type'], ['Number'], ['Details'], ['From'], ['Value', 'num']],
    rows.map((r) => h('tr', go(r.href), h('td', null, r.kind), h('td', null, h('strong', null, r.number)), h('td', null, r.what || ''), h('td', null, r.who || ''), h('td', { class: 'num' }, r.value == null ? '' : inr(r.value))))));
}

function missingCard(list) {
  return section('Daily labour reports missing', list.length ? table([['Project'], ['Days missing', 'num'], ['Dates']],
    list.map((m) => h('tr', go('#/labour/dlr'), h('td', null, h('strong', null, m.project_code), h('div', { class: 'muted small' }, m.project_name)), h('td', { class: 'num' }, m.days),
      h('td', null, m.dates.map((d) => fdate(d)).join(', ') + (m.days > m.dates.length ? ' and earlier' : '')))))
    : h('p', { class: 'muted' }, 'Every project has its daily labour report for each working day.'));
}

function partner(p, waiting) {
  const late = p.unpaid.buckets.slice(2).reduce((n, b) => n + b.count, 0);
  const old = late ? { count: late } : null;
  return [h('div', { class: 'stats' },
    stat('Waiting for your approval', waiting.length, waiting.length ? 'Listed below' : 'Nothing waiting', null, waiting.length > 0),
    stat('This week\'s labour payments', inr(p.week_total), p.week_payments.length + (p.week_payments.length === 1 ? ' project' : ' projects'), '#/labour/payments'),
    stat('Advance outstanding', inr(p.advance_outstanding), 'Paid and not yet recovered in bills', '#/labour/payments'),
    stat('Approved, not yet paid', inr(p.payables_total), old ? old.count + (old.count === 1 ? ' item' : ' items') + ' waiting more than 15 days' : 'With Accounts', jump('lh-unpaid'), !!old),
    stat('Projects with a missing DLR', p.missing_dlr.length, null, '#/labour/dlr', p.missing_dlr.length > 0)),
  waitingCard(waiting, 'Waiting for your approval'),
  section('This week\'s payment per project', p.week_payments.length ? table([['Project'], ['List'], ['Period'], ['Status'], ['To pay', 'num']],
    p.week_payments.map((w) => h('tr', go('#/labour/payments/' + w.list_id), h('td', null, h('strong', null, w.project_code), h('div', { class: 'muted small' }, w.project_name)), h('td', null, w.number),
      h('td', null, fdate(w.period_from) + ' to ' + fdate(w.period_to)), h('td', null, h('span', { class: 'badge ' + (w.status === 'approved' ? 'success' : 'warn') }, w.status_name)), h('td', { class: 'num' }, inr(w.list_total)))))
    : h('p', { class: 'muted' }, 'No weekly payment list in the last ten days.')),
  p.vendor_approvals.length ? section('Vendors waiting for your approval (' + p.vendor_approvals.length + ')', table([['Vendor'], ['Type'], ['Number'], ['Project'], ['Amount', 'num']],
    p.vendor_approvals.map((g) => g.items.map((i, n) => h('tr', null, h('td', null, n ? '' : [h('strong', null, g.vendor), g.total ? h('div', { class: 'muted small' }, 'Total ' + inr(g.total)) : null]),
      h('td', null, i.kind), h('td', null, h('a', { href: i.href }, i.number)), h('td', null, i.project_code), h('td', { class: 'num' }, i.amount == null ? '' : inr(i.amount))))))) : null,
  named('lh-unpaid', section('Approved and not yet paid', p.unpaid.count ? [
    h('div', { class: 'stats' }, p.unpaid.buckets.map((b, n) => stat(b.label, inr(b.amount), b.count + (b.count === 1 ? ' item' : ' items'), null, n >= 2 && b.count > 0))),
    h('p', { class: 'muted' }, 'Waiting longest:'),
    table([['Reference'], ['Vendor'], ['Work order'], ['Waiting', 'num'], ['To pay', 'num']],
      p.unpaid.oldest.map((x) => h('tr', go(x.href), h('td', null, h('strong', null, x.reference), h('div', { class: 'muted small' }, x.type_name + (x.part_paid ? ' · part paid' : ''))), h('td', null, x.vendor),
        h('td', null, x.wo_number), h('td', { class: 'num' }, x.age_days === 0 ? 'Today' : x.age_days + (x.age_days === 1 ? ' day' : ' days')), h('td', { class: 'num' }, inr(x.amount))))),
    h('p', { style: 'margin-top:10px' }, h('a', { href: '#/labour/payables' }, 'Open the full payables queue'))]
    : h('p', { class: 'muted' }, 'Everything approved has been paid.'))),
  p.cancelled.length ? section('Payments cancelled in the last 30 days (' + p.cancelled.length + ')', table([['Reference'], ['Vendor'], ['Not paid', 'num'], ['Reason'], ['Cancelled by']],
    p.cancelled.map((x) => h('tr', go(x.href), h('td', null, h('strong', null, x.reference), h('div', { class: 'muted small' }, x.wo_number)), h('td', null, x.vendor), h('td', { class: 'num' }, inr(x.amount)),
      h('td', null, x.cancel_reason || ''), h('td', null, (x.cancelled_by_name || ''), h('div', { class: 'muted small' }, fdatetime(x.cancelled_at))))))) : null,
  p.advances.length ? section('Advance outstanding per project', table([['Project'], ['Outstanding', 'num']],
    p.advances.map((a) => h('tr', null, h('td', null, h('strong', null, a.project_code), h('div', { class: 'muted small' }, a.project_name)), h('td', { class: 'num' }, inr(a.advance_outstanding)))))) : null,
  missingCard(p.missing_dlr)];
}

function site(s, waiting) {
  const pending = s.dlr_today.reduce((n, d) => n + d.engineers_pending, 0);
  const todo = s.dlr_today.filter((d) => d.engineers_pending > 0);
  return [h('div', { class: 'stats' },
    stat('Waiting on you', waiting.length, waiting.length ? 'Listed below' : null, null, waiting.length > 0),
    stat('Returned to correct', s.returned.length, null, null, s.returned.length > 0),
    // one project with someone still to enter: straight to its board for today (who is pending, remind, fill on behalf). Several: the table just below names each.
    stat('Engineers yet to enter today', pending, pending ? todo.map((d) => d.project_code + ': ' + d.pending_names.join(', ')).join(' · ') : 'Everyone has entered',
      todo.length === 1 ? '#/labour/board/' + todo[0].site_id + '/' + todo[0].day : (todo.length ? jump('lh-today') : null), pending > 0),
    stat('Work orders to watch', s.watch.length, 'Expiring, or nearly fully billed', '#/labour/work-orders', s.watch.length > 0)),
  named('lh-today', section('Today\'s daily labour report', s.dlr_today.length ? table([['Project'], ['Status'], ['Entered', 'num'], ['Still to enter']],
    s.dlr_today.map((d) => h('tr', go(d.engineers_pending ? '#/labour/board/' + d.site_id + '/' + d.day : '#/labour/dlr/' + d.site_id + '/' + d.day), h('td', null, h('strong', null, d.project_code), h('div', { class: 'muted small' }, d.project_name)),
      h('td', null, h('span', { class: 'badge ' + (DLR_TONE[d.shown_status] || 'neutral') }, d.status_name)), h('td', { class: 'num' }, d.engineers_done + ' of ' + (d.engineers_done + d.engineers_pending)),
      h('td', null, d.pending_names.join(', ') || h('span', { class: 'muted' }, 'Everyone has entered')))))
    : h('p', { class: 'muted' }, 'No active work order on your projects yet.'))),
  waitingCard(waiting, 'Waiting on you'),
  s.returned.length ? section('Returned to correct (' + s.returned.length + ')', table([['Type'], ['Number'], ['What to change']],
    s.returned.map((r) => h('tr', go(r.href), h('td', null, r.kind), h('td', null, h('strong', null, r.number)), h('td', null, r.remarks))))) : null,
  section('Work orders on the watch list', s.watch.length ? table([['Work order'], ['Vendor'], ['Why']],
    s.watch.map((w) => h('tr', go(w.href), h('td', null, h('strong', null, w.number), h('div', { class: 'muted small' }, w.project_code)), h('td', null, w.vendor), h('td', null, w.why.map((x) => h('div', null, x))))))
    : h('p', { class: 'muted' }, 'No work order expires within 30 days, and none has more than 90% of a quantity billed.')),
  s.missing_dlr.length ? missingCard(s.missing_dlr) : null];
}

function engineer(list) {
  return section('Today\'s labour entry', list.length ? list.map((e) => h('div', { style: 'display:flex;gap:14px;align-items:center;justify-content:space-between;flex-wrap:wrap;padding:8px 0' },
    h('div', null, h('strong', null, e.project_code + ' · ' + e.project_name), h('div', { class: 'muted' }, e.vendors ? e.filled + ' of ' + e.vendors + ' vendors filled' + (e.entry_due ? ' · morning count due by ' + e.entry_due : '') : 'No vendor assigned to you today')),
    h('a', { class: 'btn primary', href: e.href }, icon('users', 15), e.vendors && e.filled === e.vendors ? 'Open today\'s entry' : 'Enter today\'s labour')))
    : h('p', { class: 'muted' }, 'You are not assigned to an active project.'));
}

function accounts(a) {
  const imp = a.last_import;
  return [h('div', { class: 'stats' },
    stat('To pay', inr(a.payables_total), a.payables_count + (a.payables_count === 1 ? ' item' : ' items') + (a.oldest_days ? ' · oldest ' + a.oldest_days + ' days' : ''), '#/labour/payables', a.payables_count > 0),
    a.by_type.map((t) => stat(t.type_name, inr(t.amount), t.count + (t.count === 1 ? ' item' : ' items'), '#/labour/payables')),
    stat('Tally payments to review', a.review_count, a.review_count ? 'Not matched to a payable yet' : 'Nothing to review', '#/labour/tally', a.review_count > 0)),
  section('Last Tally import', imp ? h('div', { style: 'display:flex;gap:14px;align-items:center;justify-content:space-between;flex-wrap:wrap' },
    h('div', null, h('strong', null, imp.filename || 'Import'), ' ', h('span', { class: 'badge ' + (imp.status === 'posted' ? 'success' : 'neutral') }, imp.status_name),
      h('div', { class: 'muted' }, fdatetime(imp.imported_at) + ' · ' + (imp.imported_by_name || '') + ' · ' + imp.row_count + ' rows: ' + imp.rows_matched + ' matched, ' + imp.rows_review + ' to review, ' + (imp.rows_ignored + imp.rows_duplicate) + ' ignored')),
    h('a', { class: 'btn primary', href: '#/labour/tally' }, icon('upload', 15), 'Import Tally payments'))
    : empty('No Tally import yet', 'Pay from the payables queue, then upload the list of payments.', h('a', { class: 'btn primary', href: '#/labour/tally' }, 'Go to Tally import')))];
}

async function home() {
  const d = await GET('/labour/home');
  // A person who is only a Site Engineer has one thing to do here: the entry screen opens directly.
  if (d.engineer && !d.partner && !d.site && !d.accounts && !d.waiting.length) {
    const e = d.engineer.find((x) => x.vendors && x.filled < x.vendors) || d.engineer[0];
    if (e) { location.replace(e.href); return h('div'); }
  }
  const view = h('div');
  const parts = [d.partner ? partner(d.partner, d.waiting) : null, d.site ? site(d.site, d.partner ? [] : d.waiting) : null, d.engineer ? engineer(d.engineer) : null, d.accounts ? accounts(d.accounts) : null];
  const shownWaiting = d.partner || d.site;
  mount(view, pageHead('Labour home', d.roles.join(' · ')), parts,
    !shownWaiting ? waitingCard(d.waiting, 'Waiting on you') : null,
    !d.partner && !d.site && !d.engineer && !d.accounts && !d.waiting.length ? (L.status.admin
      ? empty('You administer the labour module', 'Give people their roles and limits, and set up projects. To see the work itself, give yourself a role.', h('a', { class: 'btn primary', href: '#/labour/setup' }, 'Labour roles and limits'))
      : empty('Nothing for you here yet', 'You have no role on a labour project. Ask the administrator.')) : null);
  return view;
}

// A short card for the main dashboard: today's entry for a Site Engineer, a way in for everyone else in the module.
export async function labourHomeCard() {
  if (!L.status.installed || !L.status.member) return null;
  let d;
  try { d = await GET('/labour/home'); } catch (e) { return null; }
  if (d.engineer && d.engineer.length) {
    const open = d.engineer.filter((e) => e.vendors && e.filled < e.vendors);
    return h('div', { class: 'callout ' + (open.length ? 'warn' : 'ok') }, icon('users'), h('div', { style: 'flex:1' }, h('b', null, 'Today\'s labour entry. '),
      d.engineer.map((e) => e.project_code + ': ' + (e.vendors ? e.filled + ' of ' + e.vendors + ' vendors filled' : 'no vendor assigned')).join(' · ')),
    h('a', { class: 'btn sm primary', href: (open[0] || d.engineer[0]).href }, open.length ? 'Enter now' : 'Open'));
  }
  const bits = [];
  if (d.partner) bits.push('this week\'s payments ' + inr(d.partner.week_total), 'advance outstanding ' + inr(d.partner.advance_outstanding));
  if (d.site) bits.push(d.site.dlr_today.reduce((n, x) => n + x.engineers_pending, 0) + ' engineers yet to enter today', d.site.returned.length + ' returned to correct');
  if (d.accounts) bits.push(inr(d.accounts.payables_total) + ' to pay', d.accounts.review_count + ' Tally payments to review');
  if (!bits.length) return null;
  return h('div', { class: 'callout info' }, icon('users'), h('div', { style: 'flex:1' }, h('b', null, 'Labour: '), bits.join(' · ')), h('a', { class: 'btn sm', href: '#/labour/home' }, 'Labour home'));
}
