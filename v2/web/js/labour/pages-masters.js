// Masters: the work heads of a project, the sub-heads of a work head (typed or uploaded),
// labour categories and the module's company settings.
import { h, GET, POST, PUT, api, forgetCache, run, toast, icon, num, modal, field, select, section, pageHead, kv, empty, listTable } from '../lib.js';

export const masterRoutes = [['/labour/work-heads/:id', workHead], ['/labour/settings', settingsPage]];

const TEMPLATE = 'name,unit,boq quantity,specification\r\nColumn shuttering,sq m,1200,12 mm ply\r\n';
const statusBadge = (s) => h('span', { class: 'badge ' + (s === 'active' ? 'success' : 'neutral') }, s === 'active' ? 'Active' : 'Closed');

// ---------------------------------------------------------------- work heads card, shown on the project page
export async function workHeadsCard(project) {
  const box = h('div');
  const draw = async () => {
    const data = await GET('/labour/projects/' + project.id + '/work-heads');
    const editable = data.can_edit && project.status !== 'closed';
    box.replaceChildren(section('Work heads',
      h('p', { class: 'muted' }, 'A work head is a trade on this project, such as Shuttering or Brickwork. Each work order sits under one work head.'),
      data.work_heads.length ? listTable({
        columns: [{ key: 'name', label: 'Work head', render: (w) => h('strong', null, w.name) }, { key: 'sub_heads', label: 'Sub-heads', cls: 'num' },
          { key: 'status', label: 'Status', render: (w) => statusBadge(w.status) }, { key: 'description', label: 'Description', render: (w) => w.description || '' }],
        rows: data.work_heads, searchKeys: ['name', 'description'], onRow: (w) => { location.hash = '#/labour/work-heads/' + w.id; },
      }) : empty('No work heads yet', editable ? 'Add the trades this project will give work orders for.' : 'The project manager or QS adds work heads.'),
      editable ? h('button', { class: 'btn primary sm', style: 'margin-top:12px', onclick: () => addDialog(project, draw) }, icon('plus', 15), 'Add a work head') : null));
  };
  await draw();
  return box;
}

async function addDialog(project, done) {
  const names = await GET('/labour/work-head-names');
  const pick = select([['', 'A new name (type it below)']].concat(names.filter((n) => n.active).map((n) => [n.id, n.name])), '');
  const fresh = h('input', { maxlength: 80, placeholder: 'For example: Plastering' });
  const desc = h('textarea', { rows: 2, maxlength: 500 });
  pick.onchange = () => { fresh.disabled = !!pick.value; if (pick.value) fresh.value = ''; };
  const save = h('button', { class: 'btn primary' }, 'Add');
  const m = modal({ title: 'Add a work head to ' + project.code,
    body: h('div', null, field('Work head', pick, { hint: 'Pick from the company list so reports compare across projects.' }), field('New name', fresh), field('Description', desc)),
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    await POST('/labour/projects/' + project.id + '/work-heads', pick.value ? { name_id: pick.value, description: desc.value } : { name: fresh.value, description: desc.value });
    m.close(); await done();
  }, 'Work head added');
}

// ---------------------------------------------------------------- one work head: its sub-heads
async function workHead({ id }) {
  const view = h('div');
  const draw = (w) => {
    const subs = w.sub_heads;
    const table = subs.length ? listTable({
      columns: [{ key: 'name', label: 'Sub-head', render: (s) => [h('strong', null, s.name), s.active ? null : h('span', { class: 'badge neutral', style: 'margin-left:8px' }, 'Inactive')] },
        { key: 'unit', label: 'Unit' }, { key: 'boq_quantity', label: 'BOQ quantity', cls: 'num', render: (s) => num(s.boq_quantity) },
        { key: 'specification', label: 'Specification', render: (s) => s.specification || '' }],
      rows: subs, searchKeys: ['name', 'unit', 'specification'], csvName: 'sub-heads-' + w.name, onRow: w.can_edit ? (s) => subDialog(w, s, draw) : null,
    }) : empty('No sub-heads yet', w.can_edit ? 'Add the measurable items of this work head, one by one or from a sheet.' : 'The project manager or QS adds sub-heads.');
    const actions = w.can_edit ? [
      h('button', { class: 'btn primary sm', onclick: () => subDialog(w, null, draw) }, icon('plus', 15), 'Add a sub-head'),
      h('button', { class: 'btn sm', onclick: () => uploadDialog(w, draw) }, icon('upload', 15), 'Upload from a sheet'),
      h('button', { class: 'btn sm', onclick: () => run(null, async () => draw(await PUT('/labour/work-heads/' + w.id, { status: w.status === 'active' ? 'closed' : 'active' })), 'Saved') },
        w.status === 'active' ? 'Close this work head' : 'Reopen this work head')] : [];
    view.replaceChildren(h('a', { class: 'back', href: '#/labour/projects/' + w.project.id }, w.project.code + ' · ' + w.project.name),
      pageHead(w.name, 'Work head on ' + w.project.code, ...actions),
      section('Details', kv([['Project', w.project.code + ' · ' + w.project.name], ['Status', statusBadge(w.status)], ['Description', w.description]]),
        w.status === 'closed' ? h('p', { class: 'muted' }, 'No new work order can be raised on a closed work head.') : null),
      section('Sub-heads', h('p', { class: 'muted' }, 'A sub-head is a measurable item with its BOQ quantity. Manpower taken on daily wages is not a sub-head; it goes on the work order.'), table));
  };
  draw(await GET('/labour/work-heads/' + id));
  return view;
}

function subDialog(w, s, done) {
  const name = h('input', { value: s ? s.name : '', maxlength: 200 });
  const unit = select(w.units.map((u) => [u, u]), s ? s.unit : w.units[0]);
  const qty = h('input', { type: 'number', min: 0, step: 'any', value: s ? s.boq_quantity : '' });
  const spec = h('textarea', { rows: 2, maxlength: 1000 }, s ? s.specification || '' : '');
  const active = h('input', { type: 'checkbox', checked: s ? s.active : true });
  const save = h('button', { class: 'btn primary' }, 'Save');
  const m = modal({ title: s ? 'Sub-head: ' + s.name : 'Add a sub-head to ' + w.name,
    body: h('div', null, field('Name', name, { required: true }),
      h('div', { class: 'form-grid' }, field('Unit', unit, { required: true }), field('BOQ quantity', qty, { required: true, hint: 'Total for the project. Used for percentage complete.' })),
      field('Specification', spec),
      s ? h('label', { class: 'inline-check' }, active, ' In use (untick to retire it; it is never deleted)') : null),
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
  save.onclick = () => run(save, async () => {
    const body = { name: name.value, unit: unit.value, boq_quantity: qty.value, specification: spec.value };
    const out = s ? await PUT('/labour/sub-heads/' + s.id, Object.assign(body, { active: active.checked })) : await POST('/labour/work-heads/' + w.id + '/sub-heads', body);
    m.close(); done(out);
  }, 'Saved');
}

function uploadDialog(w, done) {
  const file = h('input', { type: 'file', accept: '.xlsx,.csv' });
  const template = h('a', { href: 'data:text/csv;charset=utf-8,' + encodeURIComponent(TEMPLATE), download: 'sub-heads-template.csv' }, 'Download the template');
  const problems = h('div');
  const save = h('button', { class: 'btn primary' }, 'Upload');
  const m = modal({ title: 'Upload sub-heads for ' + w.name,
    body: h('div', null,
      h('p', null, 'An Excel (.xlsx) or CSV file whose first row has these headings: ', h('b', null, 'name, unit, boq quantity, specification'), '. ', template, '.'),
      h('p', { class: 'muted' }, 'Units: ' + w.units.join(', ') + '. If any row is wrong nothing is added, and every problem is listed here.'),
      field('File', file, { required: true }), problems),
    actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
  save.onclick = async () => {
    if (!file.files[0]) { toast('Choose a file first', 'err'); return; }
    save.disabled = true; problems.replaceChildren();
    try {
      const fd = new FormData(); fd.append('file', file.files[0]);
      const out = await api('POST', '/labour/work-heads/' + w.id + '/sub-heads/upload', fd);
      forgetCache(); m.close(); toast(out.added + ' sub-heads added'); done(out);
    } catch (e) {
      problems.replaceChildren(h('div', { class: 'callout bad' }, icon('alert'), h('div', null, e.message || 'The file could not be uploaded')));
    } finally { save.disabled = false; }
  };
}

// ---------------------------------------------------------------- labour categories and company settings
async function settingsPage() {
  const view = h('div');
  let [cats, sets] = await Promise.all([GET('/labour/labour-categories'), GET('/labour/settings')]);
  const draw = () => {
    const catTable = listTable({
      columns: [{ key: 'name', label: 'Labour category', render: (c) => [h('strong', null, c.name), c.active ? null : h('span', { class: 'badge neutral', style: 'margin-left:8px' }, 'Inactive')] },
        { key: 'skill_level_name', label: 'Skill level' }],
      rows: cats.categories, searchKeys: ['name', 'skill_level_name'], onRow: cats.can_edit ? (c) => catDialog(c) : null,
    });
    const inputs = {};
    const fields = sets.settings.map((s) => {
      const c = s.kind === 'weekday' ? select(sets.weekdays.map((d) => [d, d[0].toUpperCase() + d.slice(1)]), s.value)
        : h('input', s.kind === 'time' ? { type: 'time', value: s.value } : { type: 'number', min: 0, step: s.kind === 'percent' ? 'any' : 1, value: s.value });
      c.disabled = !sets.can_edit; inputs[s.key] = c;
      return field(s.label, c, { hint: 'Default: ' + s.default });
    });
    const save = h('button', { class: 'btn primary' }, 'Save settings');
    save.onclick = () => run(save, async () => {
      sets = await PUT('/labour/settings', Object.fromEntries(Object.entries(inputs).map(([k, c]) => [k, c.value]))); draw();
    }, 'Saved');
    view.replaceChildren(pageHead('Labour settings', 'Labour categories and the company-wide settings of the labour module.'),
      section('Labour categories', h('p', { class: 'muted' }, 'The types of worker counted in the daily labour entry and supplied on daily wages.'), catTable,
        cats.can_edit ? h('button', { class: 'btn primary sm', style: 'margin-top:12px', onclick: () => catDialog(null) }, icon('plus', 15), 'Add a category') : null),
      section('Company settings', h('div', { class: 'form-grid' }, fields), sets.can_edit ? save : h('p', { class: 'muted' }, 'The administrator changes these.')));
  };
  function catDialog(c) {
    const name = h('input', { value: c ? c.name : '', maxlength: 80 });
    const skill = select(cats.skill_levels, c ? c.skill_level : 'skilled');
    const active = h('input', { type: 'checkbox', checked: c ? c.active : true });
    const save = h('button', { class: 'btn primary' }, 'Save');
    const m = modal({ title: c ? 'Labour category: ' + c.name : 'Add a labour category',
      body: h('div', null, h('div', { class: 'form-grid' }, field('Name', name, { required: true }), field('Skill level', skill, { required: true })),
        c ? h('label', { class: 'inline-check' }, active, ' In use (untick to retire it; it is never deleted)') : null),
      actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'), save] });
    save.onclick = () => run(save, async () => {
      const body = { name: name.value, skill_level: skill.value };
      cats = c ? await PUT('/labour/labour-categories/' + c.id, Object.assign(body, { active: active.checked })) : await POST('/labour/labour-categories', body);
      m.close(); draw();
    }, 'Saved');
  }
  draw();
  return view;
}
