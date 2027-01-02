// Shared building blocks: element helper, icons, API client, formatting, and the
// small set of widgets every screen uses (table, modal, remarks prompt, forms).

// ---------------------------------------------------------------- element helper
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) for (const [k, v] of Object.entries(attrs)) {
    if (v === false || v == null) continue;
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'selected' || k === 'required' || k === 'readonly') el[k] = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    el.append(k.nodeType ? k : document.createTextNode(String(k)));
  }
}
export const $ = (sel, root = document) => root.querySelector(sel);
export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }
export function mount(el, ...kids) { clear(el); add(el, kids); return el; }

// ---------------------------------------------------------------- icons (24px, stroke)
const P = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h8M8 9h2"/>',
  cart: '<circle cx="9" cy="21" r="1"/><circle cx="20" cy="21" r="1"/><path d="M1 1h4l2.7 13.4a2 2 0 0 0 2 1.6h9.7a2 2 0 0 0 2-1.6L23 6H6"/>',
  package: '<path d="M21 8l-9-5-9 5v8l9 5 9-5z"/><path d="M3.3 7.5L12 12.5l8.7-5M12 22V12.5"/>',
  receipt: '<path d="M4 2v20l3-2 3 2 3-2 3 2 3-2V2l-3 2-3-2-3 2-3-2z"/><path d="M8 8h8M8 12h8M8 16h5"/>',
  truck: '<path d="M1 3h13v13H1zM14 8h5l4 4v4h-9"/><circle cx="5.5" cy="18.5" r="2"/><circle cx="18.5" cy="18.5" r="2"/>',
  users: '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
  building: '<rect x="4" y="2" width="16" height="20" rx="1"/><path d="M9 22v-4h6v4M8 6h.01M12 6h.01M16 6h.01M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14h.01"/>',
  sliders: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', check: '<path d="M20 6L9 17l-5-5"/>', x: '<path d="M18 6L6 18M6 6l12 12"/>',
  arrow: '<path d="M5 12h14M12 5l7 7-7 7"/>', down: '<path d="M6 9l6 6 6-6"/>', right: '<path d="M9 6l6 6-6 6"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  printer: '<path d="M6 9V2h12v7M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="8"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
  clip: '<path d="M21.4 11l-9.2 9.2a5.5 5.5 0 0 1-7.8-7.8l9.2-9.2a3.7 3.7 0 0 1 5.2 5.2l-9.2 9.2a1.8 1.8 0 0 1-2.6-2.6l8.5-8.5"/>',
  trash: '<path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6M10 11v6M14 11v6"/>',
  edit: '<path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
  send: '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4z"/>',
  alert: '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0zM12 9v4M12 17h.01"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  chart: '<path d="M3 3v18h18M7 15v3M12 9v9M17 5v13"/>',
  chat: '<path d="M21 11.5a8.4 8.4 0 0 1-12.4 7.4L3 21l2.1-5.4A8.4 8.4 0 1 1 21 11.5z"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
  undo: '<path d="M3 7v6h6M3 13a9 9 0 1 0 3-7.7L3 8"/>',
  eyeoff: '<path d="M17.9 17.9A10.1 10.1 0 0 1 12 20c-7 0-10-8-10-8a18 18 0 0 1 4.1-5.1M9.9 4.2A9 9 0 0 1 12 4c7 0 10 8 10 8a18 18 0 0 1-2.2 3.2M1 1l22 22"/>',
  eye: '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8S1 12 1 12z"/><circle cx="12" cy="12" r="3"/>',
  user: '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M10.8 12.2L21 2M16 7l3 3"/>',
  sitemap: '<rect x="9" y="2" width="6" height="5" rx="1"/><rect x="2" y="17" width="6" height="5" rx="1"/><rect x="16" y="17" width="6" height="5" rx="1"/><path d="M12 7v5M5 17v-5h14v5"/>',
  history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4M12 8h.01"/>',
  checkc: '<path d="M22 11.1V12a10 10 0 1 1-5.9-9.1M22 4L12 14l-3-3"/>',
  xc: '<circle cx="12" cy="12" r="9"/><path d="M15 9l-6 6M9 9l6 6"/>',
  up: '<path d="M7 17L17 7M8 7h9v9"/>',
  usercheck: '<path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="8.5" cy="7" r="4"/><path d="M17 11l2 2 4-4"/>',
  bag: '<path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4zM3 6h18M16 10a4 4 0 0 1-8 0"/>',
  store: '<path d="M3 9l1-5h16l1 5M3 9v11h18V9M3 9a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0M9 20v-6h6v6"/>',
  pin: '<path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
  filter: '<path d="M22 3H2l8 9.5V19l4 2v-8.5z"/>',
  sort: '<path d="M7 4v16M7 20l-3-3M7 20l3-3M17 20V4M17 4l-3 3M17 4l3 3"/>',
  left: '<path d="M15 18l-6-6 6-6"/>',
  shield: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
};
export function icon(name, size = 18) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('width', size); s.setAttribute('height', size);
  s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor'); s.setAttribute('stroke-width', '1.8');
  s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round'); s.setAttribute('aria-hidden', 'true');
  s.setAttribute('class', 'icon'); s.innerHTML = P[name] || P.info;
  return s;
}

// ---------------------------------------------------------------- API client
let token = null;
try { token = localStorage.getItem('mis_token'); } catch (e) { /* storage blocked */ }
export const session = {
  get token() { return token; },
  set(t) { forgetCache(); token = t; try { t ? localStorage.setItem('mis_token', t) : localStorage.removeItem('mis_token'); } catch (e) { /* ignore */ } },
};
export class ApiError extends Error { constructor(m, status) { super(m); this.status = status; } }
export async function api(method, path, body, key) {
  const opt = { method, headers: {} };
  if (token) opt.headers.Authorization = 'Bearer ' + token;
  if (key) opt.headers['Idempotency-Key'] = key;
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  let res;
  try { res = await fetch('/api' + path, opt); } catch (e) { throw new ApiError('Cannot reach the server. Check your connection.', 0); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 504 || res.status === 502) throw new ApiError('The server took too long to answer. Check the list before trying again: the change may already have been saved.', res.status);
    const msg = typeof data.detail === 'string' ? data.detail : (Array.isArray(data.detail) ? 'Some fields are missing or invalid' : 'Something went wrong');
    if (res.status === 403 && /change your password/i.test(msg) && location.hash !== '#/account') { location.hash = '#/account'; }
    if (res.status === 403 && /sign in again/i.test(msg)) { session.set(null); location.hash = '#/login'; location.reload(); }
    throw new ApiError(msg, res.status);
  }
  return data;
}
// Pages open instantly: a GET answers from what this browser saw last time, then asks the server in the
// background and, if the answer changed, tells the page to redraw. Any change made here clears the memory.
const memo = new Map();
const inflight = new Map();
const KEY = 'mis_cache';
try { const saved = JSON.parse(sessionStorage.getItem(KEY) || '[]'); saved.forEach(([k, v]) => memo.set(k, v)); } catch (e) { /* none */ }
let saveTimer = null;
const persist = () => { clearTimeout(saveTimer); saveTimer = setTimeout(() => { try { sessionStorage.setItem(KEY, JSON.stringify([...memo].slice(-60))); } catch (e) { /* full */ } }, 300); };
export function forgetCache() { memo.clear(); inflight.clear(); try { sessionStorage.removeItem(KEY); } catch (e) { /* ignore */ } }
const NO_CACHE = /^\/(me$|notifications|search|pdf)/;
export async function GET(p) {
  if (NO_CACHE.test(p)) return api('GET', p);
  const k = (token || '') + ' ' + p;
  const hit = memo.get(k);
  const fetchFresh = () => { if (inflight.has(k)) return inflight.get(k); const pr = fetchOnce().finally(() => inflight.delete(k)); inflight.set(k, pr); return pr; };
  const fetchOnce = async () => { const d = await api('GET', p); const was = memo.get(k); memo.set(k, { at: Date.now(), d }); persist(); return { d, changed: !was || JSON.stringify(was.d) !== JSON.stringify(d) }; };
  if (hit) {
    if (Date.now() - hit.at > 4000) fetchFresh().then((r) => { if (r.changed) window.dispatchEvent(new CustomEvent('mis-data')); }).catch(() => {});
    return hit.d;
  }
  return (await fetchFresh()).d;   // the same page asked for twice at once shares one request
}
// Every change carries a one-time key. If the connection drops or times out, it is sent once more with the same
// key, and the server returns the first answer instead of saving the change twice.
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2));
const writer = (m) => async (p, b) => {
  const key = newKey();
  try {
    try { return await api(m, p, b, key); }
    catch (e) { if (e.status === 0 || e.status === 502 || e.status === 504) { if (b instanceof FormData) throw e; return await api(m, p, b, key); } throw e; }
  } finally { forgetCache(); }
};
export const POST = (p, b) => writer('POST')(p, b || {});
export const PUT = (p, b) => writer('PUT')(p, b || {});
export const DEL = (p) => writer('DELETE')(p);

// ---------------------------------------------------------------- formatting
export const inr = (n) => n == null ? '' : 'Rs. ' + Number(n).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const num = (n) => n == null ? '' : Number(n).toLocaleString('en-IN', { maximumFractionDigits: 3 });
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
// Stored times are UTC ("2026-12-07 05:30:00"); plain dates ("2026-12-07") are calendar dates. Both are shown as in India.
const asTime = (s) => { const t = String(s).replace(' ', 'T'); return new Date(/T\d/.test(t) && !/(Z|[+-]\d\d:?\d\d)$/.test(t) ? t + 'Z' : t); };
const IST = (d) => new Date(d.getTime() + (330 + d.getTimezoneOffset()) * 60000);
export function fdate(s) {
  if (!s) return '';
  const raw = String(s);
  const d = /[ T]\d/.test(raw) ? IST(asTime(raw)) : new Date(raw.slice(0, 10) + 'T00:00:00');
  return isNaN(d) ? s : d.getDate() + ' ' + MON[d.getMonth()] + ' ' + d.getFullYear();
}
export function fdatetime(s) {
  if (!s) return '';
  const d = asTime(s);
  if (isNaN(d)) return s;
  const t = d.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', hour12: true, timeZone: 'Asia/Kolkata' });
  return fdate(s) + ', ' + t.toUpperCase();
}
export function ago(s) {
  const d = asTime(s); if (isNaN(d)) return '';
  const m = Math.round((Date.now() - d) / 60000);
  if (m < 1) return 'just now'; if (m < 60) return m + ' min ago';
  if (m < 1440) return Math.round(m / 60) + ' h ago'; return Math.round(m / 1440) + ' d ago';
}
export function words(n) {
  const a = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen', 'Seventeen', 'Eighteen', 'Nineteen'];
  const b = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety'];
  const two = (x) => x < 20 ? a[x] : b[Math.floor(x / 10)] + (x % 10 ? ' ' + a[x % 10] : '');
  const three = (x) => (x >= 100 ? a[Math.floor(x / 100)] + ' Hundred' + (x % 100 ? ' ' : '') : '') + (x % 100 ? two(x % 100) : '');
  let rupees = Math.floor(n), paise = Math.round((n - rupees) * 100), out = [];
  const parts = [[10000000, 'Crore'], [100000, 'Lakh'], [1000, 'Thousand']];
  for (const [v, name] of parts) { if (rupees >= v) { out.push(three(Math.floor(rupees / v)) + ' ' + name); rupees %= v; } }
  if (rupees) out.push(three(rupees));
  let s = (out.join(' ') || 'Zero') + ' Rupees';
  if (paise) s += ' and ' + two(paise) + ' Paise';
  return s + ' Only';
}
export const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

// ---------------------------------------------------------------- statuses
const ST = {
  draft: ['Draft', 'neutral'], pending_approval: ['Pending approval', 'warn'], returned_for_revision: ['Returned', 'warn'],
  rejected: ['Rejected', 'danger'], approved: ['Approved', 'info'], in_procurement: ['In procurement', 'info'], completed: ['Completed', 'success'],
  issued: ['Issued', 'info'], partially_fulfilled: ['Part received', 'warn'], fulfilled: ['Fulfilled', 'success'], closed: ['Closed', 'neutral'],
  cancelled: ['Cancelled', 'neutral'], escalated: ['Escalated', 'warn'], closed_short: ['Closed short', 'neutral'], po_draft: ['PO draft', 'info'], po_pending: ['PO awaiting approval', 'warn'],
  po_approved: ['PO approved', 'info'], po_issued: ['PO issued', 'info'], dispatched: ['Dispatched', 'info'],
};
export const statusLabel = (s) => (ST[s] || [s.replace(/_/g, ' ')])[0];
export function badge(status, overdue) {
  const [label, tone] = ST[status] || [status, 'neutral'];
  const b = h('span', { class: 'badge ' + tone }, label);
  return overdue ? h('span', { style: 'display:inline-flex;gap:6px;flex-wrap:wrap' }, b, h('span', { class: 'badge overdue' }, 'Overdue')) : b;
}
export function avatar(name, size) {
  const n = name || '?'; let k = 0; for (const c of n) k = (k * 31 + c.charCodeAt(0)) % 6;
  return h('span', { class: 'avatar c' + (k + 1), style: size ? 'width:' + size + 'px;height:' + size + 'px;font-size:' + Math.round(size * .38) + 'px' : null }, n.split(/\s+/).map((w) => w[0]).slice(0, 2).join('').toUpperCase());
}
export const STATUS_OPTIONS = (list) => list.map((s) => [s, statusLabel(s)]);

// ---------------------------------------------------------------- toasts, modals
let toastBox;
let lastToast = { msg: '', at: 0 };
export const plural = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));
export function toast(msg, kind = 'ok') {
  if (msg === lastToast.msg && Date.now() - lastToast.at < 2000) return;     // the same message twice in a row shows once
  lastToast = { msg, at: Date.now() };
  if (!toastBox) { toastBox = h('div', { class: 'toasts', role: 'status', 'aria-live': 'polite' }); document.body.append(toastBox); }
  const t = h('div', { class: 'toast ' + kind }, icon(kind === 'err' ? 'alert' : 'checkc', 18), h('span', null, msg));
  toastBox.append(t);
  setTimeout(() => t.classList.add('out'), kind === 'err' ? 6000 : 3200);
  setTimeout(() => t.remove(), kind === 'err' ? 6400 : 3600);
}
export function modal({ title, body, actions = [], wide = false, onClose }) {
  const back = h('div', { class: 'modal-back' });
  const close = (v) => { back.remove(); document.removeEventListener('keydown', onKey); onClose && onClose(v); };
  const onKey = (e) => { if (e.key === 'Escape') close(null); };
  const box = h('div', { class: 'modal' + (wide ? ' wide' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    h('div', { class: 'modal-head' }, h('h3', null, title), h('button', { class: 'icon-btn', 'aria-label': 'Close', onclick: () => close(null) }, icon('x'))),
    h('div', { class: 'modal-body' }, body),
    actions.length ? h('div', { class: 'modal-foot' }, actions) : null);
  back.append(box);
  back.addEventListener('mousedown', (e) => { if (e.target === back) close(null); });
  document.addEventListener('keydown', onKey);
  document.body.append(back);
  const first = box.querySelector('textarea, input, select'); if (first) first.focus();
  return { close, box };
}
export function askRemarks({ title, label = 'Remarks', hint, confirm = 'Confirm', danger = false, required = true, extra }) {
  return new Promise((resolve) => {
    const ta = h('textarea', { rows: 4, placeholder: 'Write your remarks' });
    const err = h('div', { class: 'field-err' });
    let done = false;
    const m = modal({
      title, onClose: (v) => { if (!done) resolve(null); },
      body: [hint ? h('p', { class: 'muted' }, hint) : null, extra || null, h('label', { class: 'field' }, h('span', null, label + (required ? ' *' : '')), ta, err)],
      actions: [
        h('button', { class: 'btn', onclick: () => m.close(null) }, 'Cancel'),
        h('button', { class: 'btn ' + (danger ? 'danger' : 'primary'), onclick: () => {
          const v = ta.value.trim();
          if (required && !v) { err.textContent = 'This is required: ' + label.replace(/[?:]$/, '') + '.'; ta.focus(); return; }
          done = true; m.close(v); resolve(v);
        } }, confirm)],
    });
  });
}
export function confirmBox({ title, text, confirm = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    let done = false;
    const m = modal({ title, onClose: () => { if (!done) resolve(false); }, body: h('p', null, text),
      actions: [h('button', { class: 'btn', onclick: () => m.close() }, 'Cancel'),
        h('button', { class: 'btn ' + (danger ? 'danger' : 'primary'), onclick: () => { done = true; m.close(); resolve(true); } }, confirm)] });
  });
}

// Runs an async action on a button: disables it, shows errors as a toast.
export async function run(btn, fn, okMsg) {
  if (btn) btn.disabled = true;
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { toast(e.message || 'Something went wrong', 'err'); return undefined; }
  finally { if (btn) btn.disabled = false; }
}

// ---------------------------------------------------------------- forms
export function field(label, control, { hint, required, cls = '' } = {}) {
  return h('label', { class: 'field ' + cls }, h('span', null, label, required ? h('b', { class: 'req' }, ' *') : null), control, hint ? h('small', null, hint) : null);
}
export function select(options, value, attrs = {}) {
  const s = h('select', attrs, options.map(([v, l]) => h('option', { value: v, selected: String(v) === String(value) }, l)));
  return s;
}
export function section(title, ...kids) { return h('section', { class: 'card' }, title ? h('div', { class: 'card-head' }, h('h2', null, title)) : null, h('div', { class: 'card-body' }, kids)); }
export function empty(title, text, action) {
  return h('div', { class: 'empty' }, h('div', { class: 'art' }, icon('package', 26)), h('strong', null, title), text ? h('p', null, text) : null, action || null);
}
export function pageHead(title, sub, ...actions) {
  return h('div', { class: 'page-head' }, h('div', null, h('h1', null, title), sub ? h('p', { class: 'muted' }, sub) : null), h('div', { class: 'page-actions' }, actions));
}
export function kv(pairs) {
  return h('dl', { class: 'kv' }, pairs.filter((p) => p && p[1] != null && p[1] !== '').map(([k, v]) => [h('dt', null, k), h('dd', null, v)]));
}
export function link(href, text) { return h('a', { href }, text); }

// ---------------------------------------------------------------- list table with search, sort, filter, CSV
// ---------------------------------------------------------------- time periods
// A stored time (UTC) or date as the India calendar day, 'YYYY-MM-DD'.
export function istDay(raw) {
  if (!raw) return '';
  if (!/[ T]\d/.test(String(raw))) return String(raw).slice(0, 10);
  const d = IST(asTime(raw)); if (isNaN(d)) return '';
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}
const ymd = (d) => d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
export const PERIODS = [['', 'All time'], ['today', 'Today'], ['week', 'This week'], ['month', 'This month'], ['last_month', 'Last month'], ['quarter', 'Last 3 months'], ['fy', 'This financial year'], ['custom', 'Custom dates']];
// The first and last India day of a period; '' means open at that end.
export function periodRange(key, from, to) {
  const t = IST(new Date()), y = t.getFullYear(), m = t.getMonth();
  if (key === 'today') return [ymd(t), ymd(t)];
  if (key === 'week') { const s = new Date(t); s.setDate(t.getDate() - ((t.getDay() + 6) % 7)); return [ymd(s), ymd(t)]; }
  if (key === 'month') return [ymd(new Date(y, m, 1)), ymd(t)];
  if (key === 'last_month') return [ymd(new Date(y, m - 1, 1)), ymd(new Date(y, m, 0))];
  if (key === 'quarter') { const s = new Date(t); s.setMonth(m - 3); return [ymd(s), ymd(t)]; }
  if (key === 'fy') return [ymd(new Date(m >= 3 ? y : y - 1, 3, 1)), ymd(t)];
  if (key === 'custom') return [from || '', to || ''];
  return ['', ''];
}
// A period choice with two date boxes for custom dates. remember: a name to keep the choice for this browser tab.
export function periodPicker(onChange, { remember, label = 'Period' } = {}) {
  let saved = {};
  try { saved = JSON.parse(sessionStorage.getItem('mis_period_' + remember) || '{}'); } catch (e) { /* none */ }
  const sel = select(PERIODS, saved.key || '', { 'aria-label': label });
  const from = h('input', { type: 'date', value: saved.from || '', 'aria-label': 'From date' });
  const to = h('input', { type: 'date', value: saved.to || '', 'aria-label': 'To date' });
  const custom = h('span', { class: 'period-custom' }, from, h('span', { class: 'muted small' }, 'to'), to);
  const value = () => ({ key: sel.value, range: periodRange(sel.value, from.value, to.value) });
  const fire = () => {
    custom.style.display = sel.value === 'custom' ? '' : 'none';
    if (remember) { try { sessionStorage.setItem('mis_period_' + remember, JSON.stringify({ key: sel.value, from: from.value, to: to.value })); } catch (e) { /* full */ } }
    onChange(value());
  };
  sel.addEventListener('change', fire); from.addEventListener('change', fire); to.addEventListener('change', fire);
  custom.style.display = sel.value === 'custom' ? '' : 'none';
  const el = h('span', { class: 'period' }, sel, custom);
  el.value = value;
  return el;
}
export const inRange = (raw, [a, b]) => { if (!a && !b) return true; const d = istDay(raw); if (!d) return false; return (!a || d >= a) && (!b || d <= b); };

// Two tabs over one list: what is still in play, and what was rejected or cancelled. The choice is kept in the address,
// so Back from a record returns to the same tab. `table(rows, dropped)` draws the list for one of them.
export function droppedTabs({ route, query, rows, isDropped, label, table }) {
  const dropped = query.get('view') === 'dropped';
  const gone = rows.filter(isDropped);
  const tab = (on, href, text) => h('a', { href, class: on ? 'active' : '', 'aria-current': on ? 'page' : null }, text);
  return h('div', null, h('div', { class: 'tabs' }, tab(!dropped, '#' + route, 'Current (' + (rows.length - gone.length) + ')'), tab(dropped, '#' + route + '?view=dropped', label + ' (' + gone.length + ')')),
    table(dropped ? gone : rows.filter((r) => !isDropped(r)), dropped));
}

export function listTable({ columns, rows, filters = [], searchKeys = [], empty: emptyMsg, csvName, onRow, initialSort, dateKey, dateLabel, filterKey }) {
  const state = { q: '', sort: initialSort || null, dir: 1, filter: {} };
  // filterKey: a name under which the chosen filters are kept for this browser tab, so coming back to the page shows the same view
  if (filterKey) { try { state.filter = JSON.parse(sessionStorage.getItem('mis_filter_' + filterKey) || '{}') || {}; } catch (e) { state.filter = {}; } }
  const keep = () => { if (filterKey) { try { sessionStorage.setItem('mis_filter_' + filterKey, JSON.stringify(state.filter)); } catch (e) { /* full */ } } };
  let range = ['', ''];
  const period = dateKey ? periodPicker((v) => { range = v.range; draw(); }, { remember: csvName || dateKey, label: dateLabel || 'Period' }) : null;
  if (period) range = period.value().range;
  const body = h('tbody'); const count = h('span', { class: 'muted small' });
  const search = h('input', { type: 'search', class: 'search', placeholder: 'Search', 'aria-label': 'Search' });
  const selects = filters.map((f) => {
    const had = state.filter[f.key];
    const known = had && f.options.some((o) => String(o[0]) === String(had));          // a remembered choice that is no longer on offer is dropped
    if (had && !known) delete state.filter[f.key];
    const s = select([['', f.label]].concat(f.options), known ? had : '', { 'aria-label': f.label });
    s.addEventListener('change', () => { state.filter[f.key] = s.value; keep(); draw(); });
    return s;
  });
  const val = (r, c) => (c.sortValue ? c.sortValue(r) : r[c.key]);
  function filtered() {
    let out = rows.filter((r) => {
      for (const [k, v] of Object.entries(state.filter)) if (v && String(r[k]) !== v) return false;
      if (dateKey && !inRange(typeof dateKey === 'function' ? dateKey(r) : r[dateKey], range)) return false;
      if (state.q) {
        const q = state.q.toLowerCase();
        if (q.startsWith('*')) return String(r.number || '').toLowerCase().endsWith(q.slice(1));
        return searchKeys.some((k) => { const v = String(r[k] ?? ''); return v.toLowerCase().includes(q) || (/date|_at$/.test(k) && fdate(v).toLowerCase().includes(q)); }) || String(r.number || '').toLowerCase().includes(q);
      }
      return true;
    });
    if (state.sort) {
      const c = columns.find((x) => x.key === state.sort);
      out = out.slice().sort((a, b) => {
        const x = val(a, c), y = val(b, c);
        if (x == null && y == null) return 0; if (x == null) return 1; if (y == null) return -1;
        return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true })) * state.dir;
      });
    }
    return out;
  }
  const head = h('tr', null, columns.map((c) => {
    const th = h('th', { class: (c.cls || '') + (c.sortable === false ? '' : ' sortable'), 'aria-sort': 'none', tabindex: c.sortable === false ? null : 0 }, c.label);
    if (c.sortable !== false) {
      const go = () => { state.dir = state.sort === c.key ? -state.dir : 1; state.sort = c.key; draw(); };
      th.addEventListener('click', go); th.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    }
    return th;
  }));
  function draw() {
    const list = filtered();
    mount(body, list.length ? list.map((r) => {
      const tr = h('tr', { class: onRow ? 'click' : '', tabindex: onRow ? 0 : null }, columns.map((c) => h('td', { class: c.cls || '', 'data-label': c.label }, c.render ? c.render(r) : (r[c.key] ?? ''))));
      if (onRow) { tr.addEventListener('click', (e) => { if (!e.target.closest('a,button')) onRow(r); }); tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') onRow(r); }); }
      return tr;
    }) : h('tr', null, h('td', { colspan: columns.length, class: 'empty-cell' }, emptyMsg || 'Nothing to show')));
    count.textContent = list.length + (list.length === 1 ? ' record' : ' records');
    [...head.children].forEach((th, i) => { const c = columns[i]; th.setAttribute('aria-sort', state.sort === c.key ? (state.dir > 0 ? 'ascending' : 'descending') : 'none'); });
  }
  search.addEventListener('input', () => { state.q = search.value.trim(); draw(); });
  draw();
  const csv = () => {
    const cols = columns.filter((c) => c.csv !== false);
    const q = (v) => '"' + String(v ?? '').replace(/"/g, '""') + '"';
    const text = [cols.map((c) => q(c.label)).join(',')].concat(filtered().map((r) => cols.map((c) => q(c.csv ? c.csv(r) : val(r, c))).join(','))).join('\r\n');
    const a = h('a', { href: URL.createObjectURL(new Blob([text], { type: 'text/csv' })), download: (csvName || 'export') + '.csv' });
    document.body.append(a); a.click(); a.remove();
  };
  return h('div', { class: 'list' },
    (searchKeys.length || filters.length || csvName || dateKey) ? h('div', { class: 'toolbar' }, h('div', { class: 'search-wrap' }, icon('search', 16), search), period, selects, h('span', { class: 'grow' }), count,
      csvName ? h('button', { class: 'btn ghost sm', onclick: csv }, icon('download', 15), 'Export CSV') : null) : null,
    h('div', { class: 'table-wrap' }, h('table', { class: 'table' }, h('thead', null, head), body)));
}

// ---------------------------------------------------------------- timeline and attachments
export function timelineView(items) {
  if (!items || !items.length) return h('p', { class: 'muted' }, 'Nothing yet');
  return h('ol', { class: 'timeline' }, items.slice().reverse().map((t) => h('li', null,
    h('div', { class: 'tl-dot' }), h('div', { class: 'tl-body' }, h('div', { class: 'tl-top' }, h('strong', null, t.action), h('span', { class: 'muted small' }, fdatetime(t.at))),
      h('div', { class: 'muted small' }, t.actor), t.remarks ? h('div', { class: 'tl-remarks' }, t.remarks) : null))));
}
// Documents open through a one-time link that lasts two minutes, so the sign-in token never goes into a URL
// (where it would sit in browser history and server logs).
export async function openDoc(path, download) {
  const win = download ? null : window.open('', '_blank');
  try {
    const { ticket } = await api('POST', '/ticket', { path });
    const url = path + '?ticket=' + encodeURIComponent(ticket) + (download ? '&download=1' : '');
    if (win) win.location = url; else location.href = url;
  } catch (e) { if (win) win.close(); toast(e.message, 'err'); }
}
// An image shown on the page is fetched with the sign-in header and drawn from memory.
export function authImage(path, attrs) {
  const img = h('img', attrs);
  fetch(path, { headers: { Authorization: 'Bearer ' + token } }).then((r) => r.ok ? r.blob() : null).then((b) => { if (b) img.src = URL.createObjectURL(b); }).catch(() => {});
  return img;
}
const filePath = (d) => '/api/documents/' + d.id + '/file';
const docLink = (path, dl, attrs, ...kids) => h('a', Object.assign({ href: '#', onclick: (e) => { e.preventDefault(); openDoc(path, dl); } }, attrs), ...kids);
export function fileLink(d) {
  return docLink(filePath(d), false, { class: 'file', title: 'View ' + d.filename }, icon('clip', 15), d.filename);
}
// View and download actions for a stored file
export function fileActions(d) {
  return h('span', { class: 'file-actions' },
    docLink(filePath(d), false, { class: 'icon-btn', title: 'View', 'aria-label': 'View ' + d.filename }, icon('eye', 15)),
    docLink(filePath(d), true, { class: 'icon-btn', title: 'Download', 'aria-label': 'Download ' + d.filename }, icon('download', 15)));
}
// "View PDF" and "Download PDF" for a generated document: kind is grn, po, indent or local
export function pdfButtons(kind, id) {
  const path = '/api/pdf/' + kind + '/' + id;
  return h('span', { class: 'pdf-actions no-print' },
    docLink(path, false, { class: 'btn' }, icon('eye', 16), 'View PDF'),
    docLink(path, true, { class: 'btn' }, icon('download', 16), 'Download PDF'));
}
export const DOC_KINDS = [['drawing', 'Drawing'], ['shop_drawing', 'Shop Drawing'], ['sketch', 'Sketch'], ['specification', 'Specification'], ['photo', 'Photo'], ['quotation', 'Quotation'],
  ['comparative_statement', 'Comparative Statement'], ['purchase_order', 'Purchase Order'], ['proforma_invoice', 'Proforma Invoice'], ['estimate', 'Estimate'], ['delivery_challan', 'Delivery Challan'], ['other', 'Other']];
const kindLabel = (k) => (DOC_KINDS.find((x) => x[0] === k) || [0, (k || 'other').replace(/_/g, ' ')])[1];
// Files on a record. With `items` the person can say which line a file belongs to; with `kinds` they choose the type of document.
export function attachments({ docs, entityType, entityId, category = 'other', items, kinds, canAdd, canRemove, onChange, label = 'Upload' }) {
  const list = h('ul', { class: 'files' });
  const draw = () => mount(list, docs.length ? docs.map((d) => h('li', null, fileLink(d), fileActions(d),
    h('span', { class: 'muted small' }, [d.category && d.category !== 'other' ? kindLabel(d.category) : null, d.item ? 'For ' + d.item : (items ? 'Whole ' + (entityType === 'po' ? 'order' : 'indent') : null), d.uploader].filter(Boolean).join(' · ')),
    canRemove ? h('button', { class: 'icon-btn', title: 'Remove', 'aria-label': 'Remove ' + d.filename, onclick: async (e) => {
      if (!(await confirmBox({ title: 'Remove file', text: d.filename + ' will be removed.', confirm: 'Remove', danger: true }))) return;
      await run(e.currentTarget, async () => { await DEL('/documents/' + d.id); docs.splice(docs.indexOf(d), 1); draw(); onChange && onChange(); });
    } }, icon('trash', 15)) : null)) : h('li', { class: 'muted' }, 'No documents attached'));
  draw();
  const input = h('input', { type: 'file', accept: '.pdf,.png,.jpg,.jpeg,.webp,.doc,.docx,.xls,.xlsx,.csv,.dwg,.txt' });
  const target = items ? h('select', null, h('option', { value: '' }, 'Whole ' + (entityType === 'po' ? 'order' : 'indent')), items.map((it, n) => h('option', { value: it.id }, (n + 1) + '. ' + it.description))) : null;
  const kind = kinds ? h('select', null, DOC_KINDS.map(([v, t]) => h('option', { value: v }, t))) : null;
  if (kind) kind.value = category === 'other' ? 'drawing' : category;
  const send = async (e) => {
    const f = input.files[0]; if (!f) { toast('Choose a file first', 'err'); return; }
    const fd = new FormData(); fd.append('file', f); fd.append('category', kind ? kind.value : category);
    if (target && target.value) fd.append('item_id', target.value);
    if (entityType) { fd.append('entity_type', entityType); fd.append('entity_id', entityId); }
    const d = await run(e.currentTarget, () => api('POST', '/documents', fd), 'File attached');
    if (d) { d.uploader = 'You'; if (d.item_id && items) { const it = items.find((x) => x.id === d.item_id); d.item = it && it.description; } docs.push(d); draw(); onChange && onChange(d); }
    input.value = '';
  };
  if (!(items || kinds)) { // simple one-click attach
    input.classList.add('sr');
    input.addEventListener('change', (e) => send({ currentTarget: null }));
    return h('div', { class: 'attach' }, list, canAdd ? h('button', { class: 'btn sm', type: 'button', onclick: () => input.click() }, icon('upload', 15), label) : null, input);
  }
  return h('div', { class: 'attach' }, canAdd ? h('div', { class: 'upload-panel' },
    h('label', { class: 'fld' }, h('span', null, 'File'), input),
    target ? h('label', { class: 'fld' }, h('span', null, 'Applies to'), target) : null,
    kind ? h('label', { class: 'fld' }, h('span', null, 'Type'), kind) : null,
    h('button', { class: 'btn primary', type: 'button', onclick: send }, icon('upload', 15), 'Upload')) : null, list);
}

// Files chosen before the record exists: listed here, uploaded by upload() once it has been saved.
// `rows` is the live list of item rows (optional) so a file can be tied to a line; itemIds are the saved ids in the same order.
export function filePicker({ rows, category = 'drawing' } = {}) {
  const queue = [];
  const list = h('ul', { class: 'files' });
  const input = h('input', { type: 'file', accept: '.pdf,.png,.jpg,.jpeg,.webp,.doc,.docx,.xls,.xlsx,.csv,.dwg,.txt' });
  const kind = h('select', null, DOC_KINDS.map(([v, t]) => h('option', { value: v }, t)));
  kind.value = category;
  const target = rows ? h('select', null) : null;
  const fillTargets = () => { if (!target) return; const keep = target.value; mount(target, h('option', { value: '' }, 'Whole indent'), rows.map((r, n) => h('option', { value: String(n) }, (n + 1) + '. ' + (r.description || 'Item ' + (n + 1))))); target.value = keep; };
  if (target) { fillTargets(); target.addEventListener('focus', fillTargets); target.addEventListener('mousedown', fillTargets); }
  const draw = () => mount(list, queue.length ? queue.map((q, n) => h('li', null, icon('clip', 15), q.file.name,
    h('span', { class: 'muted small' }, [kindLabel(q.kind), q.index !== '' ? 'For item ' + (Number(q.index) + 1) : null].filter(Boolean).join(' · ')),
    h('button', { class: 'icon-btn', type: 'button', title: 'Remove', onclick: () => { queue.splice(n, 1); draw(); } }, icon('trash', 15)))) : h('li', { class: 'muted' }, 'No documents added yet'));
  draw();
  const add = () => { const f = input.files[0]; if (!f) { toast('Choose a file first', 'err'); return; } queue.push({ file: f, kind: kind.value, index: target ? target.value : '' }); input.value = ''; draw(); };
  const node = h('div', { class: 'attach' }, h('div', { class: 'upload-panel' },
    h('label', { class: 'fld' }, h('span', null, 'File'), input), target ? h('label', { class: 'fld' }, h('span', null, 'Applies to'), target) : null,
    h('label', { class: 'fld' }, h('span', null, 'Type'), kind), h('button', { class: 'btn', type: 'button', onclick: add }, icon('plus', 15), 'Add')), list);
  const upload = async (entityType, entityId, itemIds = []) => {
    let failed = 0;
    for (const q of queue) {
      const fd = new FormData(); fd.append('file', q.file); fd.append('category', q.kind); fd.append('entity_type', entityType); fd.append('entity_id', entityId);
      if (q.index !== '' && itemIds[Number(q.index)]) fd.append('item_id', itemIds[Number(q.index)]);
      try { await api('POST', '/documents', fd); } catch (e) { failed++; toast(q.file.name + ': ' + e.message, 'err'); }
    }
    queue.length = 0; return failed;
  };
  return { node, upload, get count() { return queue.length; } };
}

// ---------------------------------------------------------------- editable rows (items on an indent, PO, bill)
export const CAT = new Map();
export function setCatalogue(rows) {
  CAT.clear(); rows.forEach((r) => { if (!CAT.has(r.description.toLowerCase())) CAT.set(r.description.toLowerCase(), r.unit); });
  let dl = document.getElementById('catalogue');
  if (!dl) { dl = h('datalist', { id: 'catalogue' }); document.body.append(dl); }
  dl.replaceChildren(...[...new Set(rows.map((r) => r.description))].slice(0, 300).map((d) => h('option', { value: d })));
}
export const UNITS = ['nos', 'bag', 'kg', 'tonne', 'cum', 'sqm', 'sqft', 'rmt', 'm', 'ltr', 'set', 'box', 'sheet', 'bundle', 'pair', 'roll', 'trip', 'day'];
export function rowsEditor({ columns, rows, blank, onChange, footer, canAdd = true, canRemove = () => true }) {
  const body = h('tbody'); const foot = footer ? h('tfoot') : null;
  const calcCells = [];
  function refresh() {
    calcCells.forEach(([td, c, r]) => { td.textContent = c.calc(r); });
    if (foot) mount(foot, footer(rows));
  }
  function draw() {
    calcCells.length = 0;
    mount(body, rows.map((r, i) => h('tr', null,
      h('td', { class: 'n-cell' }, h('span', { class: 'muted small' }, i + 1)),
      columns.map((c) => {
        const td = h('td', { class: c.cls || '' });
        if (c.calc) { td.textContent = c.calc(r); calcCells.push([td, c, r]); return td; }
        if (c.static) { td.append(c.static(r)); return td; }
        let el;
        const lock = c.locked && c.locked(r);
        if (c.type === 'select') el = select(c.options, r[c.key] ?? '', { 'aria-label': c.label, disabled: lock });
        else if (c.type === 'textarea') el = h('textarea', { rows: 1, 'aria-label': c.label, disabled: lock, style: 'height:32px;min-height:32px' });
        else el = h('input', { type: c.type || 'text', step: c.type === 'number' ? 'any' : null, min: c.type === 'number' ? '0' : null, list: c.list || (c.catalogue ? 'catalogue' : null), 'aria-label': c.label, placeholder: c.placeholder || '', disabled: lock, class: c.type === 'number' ? 'num' : '' });
        if (c.type !== 'select') el.value = r[c.key] ?? '';
        const set = () => { r[c.key] = c.type === 'number' ? (el.value === '' ? '' : Number(el.value)) : el.value; refresh(); onChange && onChange(rows); };
        el.addEventListener(c.type === 'select' ? 'change' : 'input', set);
        if (c.key === 'description' && c.catalogue) el.addEventListener('change', () => { const u = CAT.get(String(el.value).toLowerCase()); if (u && !r.unit) { r.unit = u; draw(); onChange && onChange(rows); } });
        td.append(el);
        if (c.sub) td.append(h('div', { class: 'cell-sub' }, c.sub(r)));
        return td;
      }),
      h('td', { class: 'rm' }, canRemove(r) && rows.length > 1 ? h('button', { type: 'button', class: 'icon-btn', 'aria-label': 'Remove row ' + (i + 1), onclick: () => { rows.splice(i, 1); draw(); onChange && onChange(rows); } }, icon('trash', 16)) : null))));
    refresh();
  }
  draw();
  const table = h('table', { class: 'table items' }, h('thead', null, h('tr', null, h('th', null, '#'), columns.map((c) => h('th', { class: c.cls || '', style: c.width ? 'width:' + c.width : null }, c.label)), h('th', null))), body, foot);
  const node = h('div', null, h('div', { class: 'table-wrap' }, table),
    canAdd ? h('div', { style: 'margin-top:10px' }, h('button', { type: 'button', class: 'btn sm', onclick: () => { rows.push(blank()); draw(); onChange && onChange(rows); } }, icon('plus', 15), 'Add a line')) : null,
    h('datalist', { id: 'units' }, UNITS.map((u) => h('option', { value: u }))));
  return { node, redraw: draw, rows };
}

export function printHead(title) {
  return h('div', { class: 'print-head' }, h('img', { src: 'img/navya-logo.png', alt: '' }), h('div', null, h('b', null, 'Navya Constructions'), h('div', null, title)));
}

export function skeleton() { return h('div', { class: 'skel' }, h('i', { class: 'a' }), h('i', { class: 'b' }), h('i', { class: 'c' })); }
export function commentsBox({ comments, kind, id, onChange }) {
  const thread = h('div', { class: 'thread' });
  const draw = () => thread.replaceChildren(...(comments.length ? comments.map((c) => h('div', { class: 'cmt' }, avatar(c.author, 30), h('div', { class: 'bubble' }, h('div', null, h('span', { class: 'who' }, c.author), h('span', { class: 'when' }, ago(c.at))), h('p', null, c.body)))) : [h('p', { class: 'muted' }, 'No comments yet. Use this to ask a question or leave a note for the people on this record.')]));
  draw();
  const ta = h('textarea', { rows: 2, placeholder: 'Write a comment', maxlength: 2000 });
  const btn = h('button', { class: 'btn primary', onclick: async () => {
    if (!ta.value.trim()) { ta.focus(); return; }
    const r = await run(btn, () => POST('/comments/' + kind + '/' + id, { body: ta.value }));
    if (r) { comments.splice(0, comments.length, ...r); ta.value = ''; draw(); toast('Comment added'); }
  } }, icon('send', 15), 'Post');
  return h('div', null, thread, h('div', { class: 'composer' }, h('div', { style: 'flex:1' }, ta), btn));
}
