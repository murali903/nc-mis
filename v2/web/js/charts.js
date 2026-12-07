// Small SVG chart set: donut, horizontal bars, columns, funnel. No library, works offline,
// reads colours from the page theme so charts match the rest of the app.
import { h } from './lib.js';

const NS = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}, ...kids) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  kids.flat().forEach((k) => k && el.append(k.nodeType ? k : document.createTextNode(k)));
  return el;
};
export const PALETTE = ['#bf1e2e', '#4a3f41', '#c9892b', '#2f7d5b', '#7a6f73', '#8a2c3a', '#9a7b6a', '#b8a99a'];
export const STATUS_COLOR = { draft: '#aab1bb', pending_approval: '#c9892b', returned_for_revision: '#d9a85c', rejected: '#a32f29', approved: '#9a7b6a', in_procurement: '#4a3f41', completed: '#2f7d5b',
  issued: '#4a3f41', partially_fulfilled: '#c9892b', fulfilled: '#2f7d5b', closed: '#7a6f73', cancelled: '#aab1bb' };
const compact = (n) => n >= 1e7 ? (n / 1e7).toFixed(2) + ' Cr' : n >= 1e5 ? (n / 1e5).toFixed(2) + ' L' : n >= 1e3 ? (n / 1e3).toFixed(1) + ' K' : String(Math.round(n));
export { compact };

export function legend(items) {
  return h('ul', { class: 'legend' }, items.map(([label, color, value]) => h('li', null, h('i', { style: 'background:' + color }), h('span', null, label), value != null ? h('b', null, value) : null)));
}

export function donut({ data, colors, center, size = 170, format = (v) => v }) {
  const total = data.reduce((a, d) => a + d[1], 0);
  const r = 62, c = 2 * Math.PI * r;
  let off = 0;
  const arcs = total ? data.map(([k, v], i) => {
    const len = v / total * c;
    const a = svg('circle', { cx: 85, cy: 85, r, fill: 'none', stroke: colors[i % colors.length], 'stroke-width': 22, 'stroke-dasharray': len + ' ' + (c - len), 'stroke-dashoffset': -off, transform: 'rotate(-90 85 85)' }, svg('title', {}, k + ': ' + format(v)));
    off += len; return a;
  }) : [svg('circle', { cx: 85, cy: 85, r, fill: 'none', stroke: '#e6e9ee', 'stroke-width': 22 })];
  const s = svg('svg', { viewBox: '0 0 170 170', width: size, height: size, role: 'img', 'aria-label': 'Donut chart' }, arcs,
    svg('text', { x: 85, y: 82, 'text-anchor': 'middle', class: 'chart-big' }, center ? center[0] : total),
    svg('text', { x: 85, y: 100, 'text-anchor': 'middle', class: 'chart-sub' }, center ? center[1] : 'total'));
  return h('div', { class: 'donut' }, s, legend(data.map(([k, v], i) => [k, colors[i % colors.length], format(v)])));
}

export function hbars({ data, format = (v) => v, color = '#bf1e2e', limit = 8 }) {
  if (!data.length) return h('p', { class: 'muted' }, 'No data yet');
  const rows = data.slice(0, limit), max = Math.max(...rows.map((d) => d[1]), 1);
  return h('div', { class: 'hbars' }, rows.map(([k, v]) => h('div', { class: 'hbar' }, h('span', { class: 'lbl', title: k }, k),
    h('div', { class: 'track' }, h('i', { style: 'width:' + Math.max(2, v / max * 100) + '%;background:' + color })), h('b', null, format(v)))));
}

export function columns({ data, format = (v) => v, color = '#bf1e2e', height = 190, integer = false }) {
  if (!data.length) return h('p', { class: 'muted' }, 'No data yet');
  const W = 520, H = height, pad = { l: 44, r: 8, t: 14, b: 26 };
  let max = Math.max(...data.map((d) => d[1]), 1);
  const ticks = integer ? Math.min(4, Math.ceil(max)) : 4;
  if (integer) max = Math.ceil(max / ticks) * ticks;
  const bw = Math.min(46, (W - pad.l - pad.r) / data.length * 0.6), step = (W - pad.l - pad.r) / data.length;
  const parts = [];
  for (let i = 0; i <= ticks; i++) {
    const y = pad.t + (H - pad.t - pad.b) * (1 - i / ticks), val = max * i / ticks;
    parts.push(svg('line', { x1: pad.l, x2: W - pad.r, y1: y, y2: y, stroke: '#e6e9ee' }), svg('text', { x: pad.l - 6, y: y + 4, 'text-anchor': 'end', class: 'chart-axis' }, format(val)));
  }
  data.forEach(([k, v], i) => {
    const bh = (H - pad.t - pad.b) * v / max, x = pad.l + step * i + (step - bw) / 2, y = H - pad.b - bh;
    parts.push(svg('rect', { x, y, width: bw, height: Math.max(bh, 1), rx: 2, fill: color }, svg('title', {}, k + ': ' + format(v))),
      svg('text', { x: x + bw / 2, y: H - 8, 'text-anchor': 'middle', class: 'chart-axis' }, k.length > 7 ? k.slice(2) : k));
  });
  return svg('svg', { viewBox: '0 0 ' + W + ' ' + H, class: 'columns', role: 'img', 'aria-label': 'Column chart' }, parts);
}

export function funnel({ data }) {
  const max = Math.max(...data.map((d) => d[1]), 1);
  return h('div', { class: 'funnel' }, data.map(([k, v], i) => h('div', { class: 'f-row' }, h('span', { class: 'lbl' }, k),
    h('div', { class: 'f-track' }, h('i', { style: 'width:' + Math.max(v / max * 100, v ? 4 : 0) + '%;opacity:' + (1 - i * 0.14) }, '')),
    h('b', null, v), h('small', null, i && data[i - 1][1] ? Math.round(v / data[i - 1][1] * 100) + '%' : ''))));
}
