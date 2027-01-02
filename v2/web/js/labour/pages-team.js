// Labour projects, the team on each project, head-office roles and work order limits.
import { h, mount, GET, PUT, run, icon, inr, fdate, modal, field, select, section, pageHead, kv, empty, listTable } from '../lib.js';
import { L, ROLE_NAMES, canSetup } from './state.js';
import { workHeadsCard } from './pages-masters.js';

// the values of one column, for a filter's choices
const uniq = (rows, key) => [...new Set(rows.map((r) => r[key]).filter((v) => v != null && v !== ''))].sort().map((c) => [c, c]);

// '/labour' is kept as an older address of the project list
export const teamRoutes = [['/labour', home], ['/labour/projects', home], ['/labour/projects/:id', project], ['/labour/setup', setup]];

const STATUS_TONE = { active: 'success', on_hold: 'warn', closed: 'neutral' };
const statusBadge = (p) => h('span', { class: 'badge ' + (STATUS_TONE[p.status] || 'neutral') }, p.status_name);
// A labelled group of controls that carry their own labels. (field() wraps everything in one <label>,
// which would make a click anywhere in the group tick its first box.)
const group = (label, kids, hint) => h('div', { class: 'field' }, h('span', null, label), kids, hint ? h('small', null, hint) : null);
const woHref = (id) => '#/labour/work-orders/' + id;
const woNewHref = () => '#/labour/work-orders/new';
const chips = (items) => h('div', { class: 'chips' }, items.map((t) => h('span', { class: 'chip' }, t)));

// ---------------------------------------------------------------- home: my projects
async function home() {
  const s = L.status;
  const mine = s.projects || [];
  const head = pageHead('Projects', 'The same projects (sites) as the rest of the system, with their labour team and work orders.');
  const who = [].concat(s.admin ? ['Admin'] : [], (s.global_roles || []).map((r) => ROLE_NAMES[r] || r));
  const standing = section('Your role',
    who.length ? h('p', null, 'Across all projects: ', chips(who)) : null,
    mine.length ? listTable({ columns: [{ key: 'code', label: 'Project' }, { key: 'name', label: 'Name' }, { key: 'role_name', label: 'Your role' }], rows: mine, searchKeys: [] })
      : (who.length ? null : h('p', { class: 'muted' }, 'You have no role on any labour project yet.')));
  if (!(s.can && s.can.see_projects)) return h('div', null, head, standing);
  const projects = await GET('/labour/projects');
  const count = (p, role) => (p.team_counts && p.team_counts[role]) || 0;
  const table = listTable({
    columns: [
      { key: 'code', label: 'Code', render: (p) => h('strong', null, p.code) },
      { key: 'name', label: 'Project' },
      { key: 'client', label: 'Client', render: (p) => p.client || h('span', { class: 'muted' }, 'Not set') },
      { key: 'status', label: 'Status', render: statusBadge, csv: (p) => p.status_name },
      { key: 'team', label: 'Team', sortable: false, render: (p) => (count(p, 'pm') + count(p, 'qs') + count(p, 'site_engineer'))
        ? count(p, 'pm') + ' PM, ' + count(p, 'qs') + ' QS, ' + count(p, 'site_engineer') + ' engineers' : h('span', { class: 'muted' }, 'Nobody assigned'), csv: (p) => count(p, 'pm') + '/' + count(p, 'qs') + '/' + count(p, 'site_engineer') },
    ],
    rows: projects, searchKeys: ['code', 'name', 'client'], csvName: 'projects', filterKey: 'labour-projects',
    filters: [{ key: 'status_name', label: 'All statuses', options: uniq(projects, 'status_name') }, { key: 'client', label: 'All clients', options: uniq(projects, 'client') }],
    onRow: (p) => { location.hash = '#/labour/projects/' + p.id; },
    empty: 'No projects yet. Projects are the sites set up under Sites and offices.',
  });
  return h('div', null, head, section('All projects', table), standing);
}

// ---------------------------------------------------------------- one project: labour fields and team
async function project({ id }) {
  const p = await GET('/labour/projects/' + id);
  const setupOk = canSetup();
  const people = setupOk ? (await GET('/labour/people')) : null;
  const view = h('div');
  const heads = L.status.can && L.status.can.see_masters ? await workHeadsCard(p) : null;
  const draw = (proj) => {
    const details = section('Project',
      kv([['Code', proj.code], ['Name', proj.name], ['Location', proj.location], ['Client', proj.client || 'Not set'],
        ['Start date', proj.start_date ? fdate(proj.start_date) : 'Not set'], ['Tally cost centre', proj.tally_cost_centre || 'Not set'], ['Status', statusBadge(proj)]]),
      setupOk ? h('button', { class: 'btn sm', onclick: () => projectDialog(proj, draw) }, icon('edit', 15), 'Edit labour details') : null);
    const rows = proj.team || [];
    const team = section('Labour team',
      h('p', { class: 'muted' }, 'A person holds one labour role on a project, and can hold a different one on another project.'),
      rows.length ? listTable({
        columns: [{ key: 'name', label: 'Name', render: (m) => h('strong', null, m.name) }, { key: 'role_name', label: 'Labour role' },
          { key: 'reports_to_name', label: 'Reports to', render: (m) => m.reports_to_name || h('span', { class: 'muted' }, 'Nobody') }],
        rows, searchKeys: ['name', 'role_name'], onRow: setupOk ? (m) => memberDialog(proj, people, draw, m) : null,
      }) : empty('Nobody assigned yet', setupOk ? 'Add the project manager, QS and site engineers for this project.' : 'The administrator assigns the team.'),
      setupOk ? h('button', { class: 'btn primary sm', style: 'margin-top:12px', onclick: () => memberDialog(proj, people, draw, null) }, icon('plus', 15), 'Add a person') : null);
    const orders = proj.work_orders || p.work_orders || [];
    const canDraft = (L.status.projects || []).some((x) => x.site_id === proj.id && x.role !== 'site_engineer');
    const wos = section('Work orders (' + orders.length + ')',
      orders.length ? listTable({
        columns: [{ key: 'number', label: 'Work order', render: (w) => h('strong', null, w.number || 'Draft') }, { key: 'vendor', label: 'Vendor' }, { key: 'work_head', label: 'Work head' },
          { key: 'value', label: 'Value', cls: 'num', render: (w) => (w.value == null ? '' : inr(w.value)) },
          { key: 'status_name', label: 'Status', render: (w) => h('span', { class: 'badge ' + ({ active: 'success', pending_approval: 'warn', expired: 'danger', draft: 'neutral' }[w.shown_status] || 'neutral') }, w.status_name) },
          { key: 'expiry_date', label: 'Valid until', render: (w) => (w.expiry_date ? fdate(w.expiry_date) : '') }],
        rows: orders, searchKeys: ['number', 'vendor', 'work_head'], onRow: (w) => { location.hash = woHref(w.id); },
      }) : empty('No work orders on this project yet', 'A work order is raised for one vendor under one work head.'),
      canDraft ? h('a', { class: 'btn primary sm', style: 'margin-top:12px', href: woNewHref() }, icon('plus', 15), 'New work order') : null);
    mount(view, h('a', { class: 'back', href: '#/labour/projects' }, 'All projects'),
      pageHead(proj.code + ' · ' + proj.name, 'Work orders, work heads, labour details and team'), details, wos, heads, team);
  };
  draw(p);
  return view;
}

function projectDialog(p, done) {
  const client = h('input', { value: p.client || '', maxlength: 200 });
  const start = h('input', { type: 'date', value: p.start_date || '' });
  const tally = h('input', { value: p.tally_cost_centre || '', maxlength: 200 });
  const status = select([['active', 'Active'], ['on_hold', 'On hold'], ['closed', 'Closed']], p.status);
  const save = h('button', { class: 'btn primary' }, 'Save');
  const m = modal({ title: 'Labour details: ' + p.code,
    body: h('div', { class: 'form-grid' }, field('Client', client), field('Start date', start),
      field('Tally cost centre', tally, { hint: 'The name of this project in Tally, exactly as it is there.' }),
      field('Status', status, { hint: 'A closed project is read-only in the labour module.' })),
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    const out = await PUT('/labour/projects/' + p.id, { client: client.value, start_date: start.value, tally_cost_centre: tally.value, status: status.value });
    m.close(); done(out);
  }, 'Saved');
}

function memberDialog(p, people, done, current) {
  const taken = new Set((p.team || []).map((t) => t.member_id));
  const options = people.people.filter((x) => current ? x.member_id === current.member_id : !taken.has(x.member_id)).map((x) => [x.member_id, x.name]);
  const who = select(options, current ? current.member_id : (options[0] || [''])[0], current ? { disabled: true } : {});
  const role = select(people.project_roles, current ? current.role : 'site_engineer');
  const save = h('button', { class: 'btn primary' }, 'Save');
  const put = (body, msg) => run(save, async () => { const out = await PUT('/labour/projects/' + p.id + '/team', body); m.close(); done(out); }, msg);
  const remove = current ? h('button', { class: 'btn danger', onclick: () => put({ member_id: current.member_id, role: null }, 'Taken off the project') }, 'Take off this project') : null;
  const m = modal({ title: (current ? 'Change role: ' : 'Add to ') + p.code,
    body: options.length ? h('div', { class: 'form-grid' }, field('Person', who, { required: true }), field('Labour role on this project', role, { required: true }))
      : h('p', { class: 'muted' }, 'Every active person is already on this project.'),
    actions: [remove, h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), options.length ? save : null] });
  save.onclick = () => put({ member_id: who.value, role: role.value }, 'Saved');
}

// ---------------------------------------------------------------- setup: head-office roles and limits
async function setup() {
  let data = await GET('/labour/people');
  const view = h('div');
  const limitText = (x) => x.wo_unlimited ? 'No ceiling' : (x.wo_limit != null ? inr(x.wo_limit) : 'None');
  const draw = () => mount(view, 
    pageHead('Labour roles and limits', 'Head-office roles cover every project. A work order limit is how large a work order a person may approve or issue on their own.'),
    h('div', { class: 'callout info' }, icon('info'), h('div', null, h('b', null, 'Project roles are set on each project. '),
      'Open a project from ', h('a', { href: '#/labour/projects' }, 'Labour projects'), ' to add its project manager, QS and site engineers.')),
    listTable({
      columns: [
        { key: 'name', label: 'Name', render: (x) => h('strong', null, x.name) },
        { key: 'reports_to_name', label: 'Reports to', render: (x) => x.reports_to_name || h('span', { class: 'muted' }, 'Nobody') },
        { key: 'global_roles', label: 'Head-office roles', sortable: false, render: (x) => x.global_roles.length ? chips(x.global_roles.map((r) => ROLE_NAMES[r] || r)) : h('span', { class: 'muted' }, 'None'), csv: (x) => x.global_roles.join(' ') },
        { key: 'wo_limit', label: 'Work order limit', cls: 'num', render: limitText, sortValue: (x) => x.wo_unlimited ? 1e15 : (x.wo_limit || 0), csv: limitText },
      ],
      rows: data.people, searchKeys: ['name', 'reports_to_name'], csvName: 'labour-roles', onRow: (x) => personDialog(x),
    }));
  function personDialog(x) {
    const boxes = data.global_roles.map(([key, label]) => {
      const c = h('input', { type: 'checkbox', checked: x.global_roles.includes(key) });
      return [key, c, h('label', { class: 'inline-check' }, c, ' ', label)];
    });
    const limit = h('input', { type: 'number', min: 0, step: 1000, value: x.wo_limit != null ? x.wo_limit : '', placeholder: 'None' });
    const unl = h('input', { type: 'checkbox', checked: x.wo_unlimited });
    unl.onchange = () => { limit.disabled = unl.checked; }; limit.disabled = unl.checked;
    const save = h('button', { class: 'btn primary' }, 'Save');
    const m = modal({ title: 'Labour roles: ' + x.name,
      body: h('div', null,
        group('Head-office roles', boxes.map((b) => h('div', null, b[2])), 'Leave all unticked for someone who only works on projects.'),
        h('div', { class: 'form-grid' },
          field('Work order limit (Rs.)', limit, { hint: 'Empty = cannot approve or issue a work order on their own.' }),
          group('No ceiling', h('label', { class: 'inline-check' }, unl, ' Can approve a work order of any value')))),
      actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
    save.onclick = () => run(save, async () => {
      for (const [key, c] of boxes) {
        if (c.checked !== x.global_roles.includes(key)) data = await PUT('/labour/global-roles', { member_id: x.member_id, role: key, on: c.checked });
      }
      const newLimit = limit.value === '' ? null : Number(limit.value);
      if (unl.checked !== x.wo_unlimited || newLimit !== x.wo_limit) data = await PUT('/labour/limits', { member_id: x.member_id, wo_limit: unl.checked ? null : limit.value, wo_unlimited: unl.checked });
      m.close(); draw();
    }, 'Saved');
  }
  draw();
  return view;
}
