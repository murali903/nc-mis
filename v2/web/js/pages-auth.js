import { h, POST, session, field, icon } from './lib.js';

const PUBLIC_MODES = { '#/login': 'signin', '#/signup': 'signup', '#/forgot': 'forgot' };
export const authMode = () => PUBLIC_MODES[(location.hash || '').split('?')[0]] || 'signin';

function passwordInput(props) {
  const input = h('input', { type: 'password', ...props });
  const toggle = h('button', { type: 'button', class: 'pw-toggle', 'aria-label': 'Show password', onclick: () => {
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    toggle.replaceChildren(icon(show ? 'eyeoff' : 'eye', 17)); toggle.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
  } }, icon('eye', 17));
  return { input, node: h('div', { class: 'pw-wrap' }, input, toggle) };
}

const strength = (p) => {
  let n = 0;
  if (p.length >= 8) n++; if (/[A-Z]/.test(p) && /[a-z]/.test(p)) n++; if (/\d/.test(p)) n++; if (/[^A-Za-z0-9]/.test(p) || p.length >= 12) n++;
  return n;
};

function strengthMeter(input) {
  const bar = h('div', { class: 'meter' }, h('i'), h('i'), h('i'), h('i')); const txt = h('small', { class: 'muted' }, 'Use at least 8 characters with a letter and a number.');
  input.addEventListener('input', () => {
    const n = input.value ? strength(input.value) : 0;
    [...bar.children].forEach((b, i) => { b.className = i < n ? 'on l' + n : ''; });
    txt.textContent = !input.value ? 'Use at least 8 characters with a letter and a number.' : ['Too weak', 'Weak', 'Fair', 'Good', 'Strong'][n];
  });
  return h('div', null, bar, txt);
}

export function authView(onSignedIn) {
  const mode = authMode();
  const panel = h('section', { class: 'login-form' });
  const go = (hash) => (e) => { e.preventDefault(); location.hash = hash; };
  const link = (hash, text) => h('a', { href: hash, onclick: go(hash) }, text);
  const heading = (title, sub) => [h('img', { class: 'mark', src: 'img/navya-logo.png', alt: 'Navya Constructions' }), h('h1', null, title), h('p', { class: 'muted' }, sub)];

  if (mode === 'signin') {
    const id = h('input', { type: 'text', autocomplete: 'username', required: true, placeholder: 'Email or username', autocapitalize: 'none', spellcheck: false });
    const pw = passwordInput({ autocomplete: 'current-password', required: true });
    const err = h('div', { class: 'field-err', role: 'alert' });
    const btn = h('button', { class: 'btn primary block', type: 'submit' }, 'Sign in');
    panel.append(h('form', { onsubmit: async (e) => {
      e.preventDefault(); err.textContent = ''; btn.disabled = true;
      try { const r = await POST('/login', { identifier: id.value, password: pw.input.value }); session.set(r.token); await onSignedIn(r.user); }
      catch (x) { err.textContent = x.message; pw.input.value = ''; pw.input.focus(); } finally { btn.disabled = false; }
    } }, ...heading('Sign in to Navya Procure', 'Material procurement for Navya Constructions.'), field('Email or username', id), field('Password', pw.node), err, btn,
      h('div', { class: 'auth-links' }, link('#/forgot', 'Forgot your password?')), h('div', { class: 'auth-alt' }, 'New to Navya Procure? ', link('#/signup', 'Create an account'))));
  } else if (mode === 'signup') {
    const f = { name: h('input', { autocomplete: 'name', required: true }), email: h('input', { type: 'email', autocomplete: 'email', required: true, placeholder: 'name@navyacon.com' }),
      username: h('input', { autocomplete: 'off', placeholder: 'Optional', autocapitalize: 'none', spellcheck: false }), phone: h('input', { type: 'tel', autocomplete: 'tel', placeholder: 'Optional' }) };
    const pw = passwordInput({ autocomplete: 'new-password', required: true }), cf = passwordInput({ autocomplete: 'new-password', required: true });
    const err = h('div', { class: 'field-err', role: 'alert' });
    const btn = h('button', { class: 'btn primary block', type: 'submit' }, 'Create account');
    const form = h('form', { onsubmit: async (e) => {
      e.preventDefault(); err.textContent = '';
      if (pw.input.value !== cf.input.value) { err.textContent = 'The two passwords do not match'; return; }
      btn.disabled = true;
      try {
        const r = await POST('/signup', { name: f.name.value, email: f.email.value, username: f.username.value, phone: f.phone.value, password: pw.input.value, confirm: cf.input.value });
        panel.replaceChildren(h('div', { class: 'auth-done' }, h('div', { class: 'ok-badge' }, icon('check', 26)), h('h1', null, 'Request sent'),
          h('p', { class: 'muted' }, 'Your account is waiting for approval by an administrator. You will be able to sign in once it is approved.'),
          h('a', { class: 'btn primary block', href: '#/login', onclick: go('#/login') }, 'Back to sign in')));
      } catch (x) { err.textContent = x.message; } finally { btn.disabled = false; }
    } }, ...heading('Create your account', 'Your administrator approves new accounts. After that you can sign in with your email or a username.'),
      field('Full name', f.name, { required: true }), field('Email', f.email, { required: true }),
      h('div', { class: 'two-col' }, field('Username', f.username, { hint: 'Lets you sign in without the email' }), field('Phone', f.phone)),
      field('Password', pw.node, { required: true }), strengthMeter(pw.input), field('Confirm password', cf.node, { required: true }), err, btn,
      h('div', { class: 'auth-alt' }, 'Already have an account? ', link('#/login', 'Sign in')));
    panel.append(form);
  } else {
    const id = h('input', { type: 'text', required: true, placeholder: 'Email or username', autocapitalize: 'none', spellcheck: false });
    const err = h('div', { class: 'field-err', role: 'alert' });
    const btn = h('button', { class: 'btn primary block', type: 'submit' }, 'Send reset request');
    panel.append(h('form', { onsubmit: async (e) => {
      e.preventDefault(); err.textContent = ''; btn.disabled = true;
      try {
        await POST('/password-reset-request', { identifier: id.value });
        panel.replaceChildren(h('div', { class: 'auth-done' }, h('div', { class: 'ok-badge' }, icon('check', 26)), h('h1', null, 'Request sent'),
          h('p', { class: 'muted' }, 'If an account matches, your administrators have been told. They will give you a temporary password, and you will be asked to choose your own when you sign in.'),
          h('a', { class: 'btn primary block', href: '#/login', onclick: go('#/login') }, 'Back to sign in')));
      } catch (x) { err.textContent = x.message; } finally { btn.disabled = false; }
    } }, ...heading('Reset your password', 'Enter your email or username. Your administrator will issue a temporary password.'), field('Email or username', id), err, btn,
      h('div', { class: 'auth-alt' }, link('#/login', 'Back to sign in'))));
  }

  return h('div', { class: 'login' }, h('div', { class: 'login-card' }, panel, showcase()));
}

// Right-hand panel of the sign-in card: shapes, a sample of the app, and captions that rotate.
const SHAPES = `<svg class="shapes" viewBox="0 0 480 400" preserveAspectRatio="xMidYMin slice" aria-hidden="true">
  <rect x="0" y="0" width="480" height="400" fill="#7d1a27"/>
  <path d="M0 0h210v210z" fill="#bf1e2e"/>
  <circle cx="330" cy="92" r="58" fill="#f1c9cd"/>
  <path d="M330 34a58 58 0 0 1 0 116z" fill="#e58b94"/>
  <path d="M480 0v190a110 110 0 0 1-110-110V0z" fill="#2a2123"/>
  <rect x="40" y="170" width="120" height="120" fill="#e58b94" opacity=".9"/>
  <path d="M0 400V250a120 120 0 0 1 120 120v30z" fill="#bf1e2e"/>
  <g fill="#f6e4e2"><circle cx="64" cy="40" r="3.5"/><circle cx="84" cy="40" r="3.5"/><circle cx="104" cy="40" r="3.5"/><circle cx="64" cy="60" r="3.5"/><circle cx="84" cy="60" r="3.5"/><circle cx="104" cy="60" r="3.5"/><circle cx="64" cy="80" r="3.5"/><circle cx="84" cy="80" r="3.5"/><circle cx="104" cy="80" r="3.5"/></g>
  <g fill="#f1c9cd"><circle cx="410" cy="250" r="3.5"/><circle cx="430" cy="250" r="3.5"/><circle cx="450" cy="250" r="3.5"/><circle cx="410" cy="270" r="3.5"/><circle cx="430" cy="270" r="3.5"/><circle cx="450" cy="270" r="3.5"/></g>
  <path d="M420 330l22-38 22 38z" fill="#f1c9cd"/><path d="M420 360l22-38 22 38z" fill="#bf1e2e" opacity=".8"/>
</svg>`;

const CAPTIONS = [
  ['Raise a request in minutes', 'Site teams list the material, attach drawings and send it to the right approver.'],
  ['Approval follows your reporting line', 'Every decision carries a name, a time and a reason, and nothing is approved twice.'],
  ['Track it through to receipt', 'Purchase orders, deliveries and goods receipt notes stay linked to the original request.'],
];

function showcase() {
  const art = h('div', { class: 'art-illus' });
  art.innerHTML = SHAPES;
  const row = (no, what, st, cls) => h('div', { class: 'mock-row' }, h('span', { class: 'mock-no' }, no), h('span', { class: 'mock-what' }, what), h('span', { class: 'mock-st ' + cls }, st));
  const mock = h('div', { class: 'mock', 'aria-hidden': 'true' },
    h('div', { class: 'mock-bar' }, h('i'), h('i'), h('i'), h('span', null, 'Navya Procure')),
    h('div', { class: 'mock-title' }, 'Indents'),
    row('NC-IND-GCB-2627-0001', 'OPC 53 grade cement', 'Approved', 'ok'),
    row('NC-IND-KPH-2627-0004', 'TMT bar Fe500D', 'Pending', 'wait'),
    row('NC-IND-VZG-2627-0002', 'Shuttering plywood', 'Received', 'ok'),
    row('NC-IND-GCB-2627-0007', 'Binding wire', 'Returned', 'back'));
  const title = h('h2'), text = h('p');
  const dots = CAPTIONS.map((_, i) => h('button', { type: 'button', class: 'pager', 'aria-label': 'Show message ' + (i + 1), onclick: () => show(i, true) }));
  let cur = 0, timer = null;
  function show(i, user) {
    cur = i; title.textContent = CAPTIONS[i][0]; text.textContent = CAPTIONS[i][1];
    dots.forEach((d, k) => d.classList.toggle('on', k === i));
    if (user) { clearInterval(timer); timer = setInterval(next, 6000); }
  }
  function next() { if (!title.isConnected) { clearInterval(timer); return; } show((cur + 1) % CAPTIONS.length); }
  show(0); timer = setInterval(next, 6000);
  return h('aside', { class: 'login-showcase' }, art, mock, h('div', { class: 'cap' }, title, text, h('div', { class: 'dots' }, dots)));
}
