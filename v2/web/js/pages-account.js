import { h, GET, POST, PUT, field, section, pageHead, run, icon, kv, avatar } from './lib.js';
import { S } from './state.js';

export const accountRoutes = [['/account', account]];

async function account() {
  const me = await GET('/me'); Object.assign(S.me, me);
  const uname = h('input', { value: me.username || '', placeholder: 'Choose a username', autocomplete: 'off', autocapitalize: 'none', spellcheck: false });
  const name = h('input', { value: me.name }), phone = h('input', { type: 'tel', value: me.phone || '' }), email = h('input', { type: 'email', value: me.email });
  const curForEmail = h('input', { type: 'password', autocomplete: 'current-password', placeholder: '' });
  const pErr = h('div', { class: 'field-err', role: 'alert' });
  const saveProfile = h('button', { class: 'btn primary', onclick: async () => {
    pErr.textContent = '';
    const body = { name: name.value, phone: phone.value, username: uname.value };
    if (email.value.trim().toLowerCase() !== me.email.toLowerCase()) { body.email = email.value; body.current_password = curForEmail.value; }
    const r = await run(saveProfile, () => PUT('/me/profile', body), 'Profile updated');
    if (r) { Object.assign(S.me, r); window.dispatchEvent(new HashChangeEvent('hashchange')); location.reload(); }
  } }, 'Save changes');

  const cur = h('input', { type: 'password', autocomplete: 'current-password' }), nw = h('input', { type: 'password', autocomplete: 'new-password' }), again = h('input', { type: 'password', autocomplete: 'new-password' });
  const wErr = h('div', { class: 'field-err', role: 'alert' });
  const savePw = h('button', { class: 'btn primary', onclick: async () => {
    wErr.textContent = '';
    if (nw.value !== again.value) { wErr.textContent = 'The two new passwords do not match'; return; }
    const r = await run(savePw, () => POST('/me/password', { current: cur.value, new: nw.value }), 'Password changed');
    if (r) { cur.value = nw.value = again.value = ''; const first = S.me.must_change_password; S.me.must_change_password = false; document.getElementById('force-pw')?.remove(); if (first) { location.hash = '#/'; location.reload(); } }   // the lists, sites and catalogue could not load before this
  } }, 'Change password');

  return h('div', null, pageHead('Account settings', 'Your profile and how you sign in.'),
    me.must_change_password ? h('div', { class: 'callout warn', id: 'force-pw' }, icon('alert'), h('div', null, h('b', null, 'Choose a new password. '), 'An administrator set a temporary password for you. Please replace it below before you continue.')) : null,
    h('div', { class: 'grid two' },
      section('Profile', h('div', null, h('div', { class: 'profile-head' }, avatar(me.name, 52), h('div', null, h('strong', null, me.name), h('div', { class: 'muted' }, me.role_name + ' · ' + me.company.name))),
        field('Full name', name), field('Username', uname, { hint: 'Optional. You can sign in with either your username or your email.' }), field('Email', email), field('Current password', curForEmail, { hint: 'Only needed if you change your email' }), field('Phone', phone), pErr, saveProfile)),
      h('div', null,
        section('Password', h('div', null, field('Current password', cur), field('New password', nw, { hint: 'At least 8 characters, with a letter and a number' }), field('Repeat new password', again), wErr, savePw)),
        section('Your position', kv([['Role', me.role_name], ['Reports to', me.reports_to || 'Top of the reporting line'], ['Signs in with', me.username ? 'Email or username (' + me.username + ')' : 'Email'], ['Purchase order limit', me.po_limit == null ? 'No ceiling' : 'Rs. ' + me.po_limit.toLocaleString('en-IN')]])))));
}
