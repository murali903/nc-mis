// Labour module: what the rest of the app needs from it. app.js imports only this file.
//   loadLabour()   asks the server what this person is in the labour module (once, at sign-in)
//   labourNav()    the menu group, or nothing when the module is off or the person has no role in it
//   labourRoutes   the module's pages
//   labourHomeCard()  a short card for the main dashboard (today's entry for a Site Engineer)
import { GET } from '../lib.js';
import { teamRoutes } from './pages-team.js';
import { masterRoutes } from './pages-masters.js';
import { vendorRoutes } from './pages-vendors.js';
import { woRoutes } from './pages-wo.js';
import { entryRoutes } from './pages-entry.js';
import { dlrRoutes } from './pages-dlr.js';
import { payRoutes } from './pages-pay.js';
import { billRoutes } from './pages-bills.js';
import { tallyRoutes } from './pages-tally.js';
import { homeRoutes, labourHomeCard } from './pages-lhome.js';
import { L } from './state.js';

export async function loadLabour() {
  try { L.status = await GET('/labour/status'); } catch (e) { L.status = { installed: false }; }
  return L.status;
}

// Everything waiting on this person in the labour module, as rows the main dashboard and "My approvals" can show.
// Empty when the module is off or the person has nothing to decide.
export async function labourWaiting() {
  if (!L.status.installed || !L.status.member) return [];
  try { return await GET('/labour/waiting'); } catch (e) { return []; }
}

export const labourRoutes = [...teamRoutes, ...masterRoutes, ...vendorRoutes, ...woRoutes, ...entryRoutes, ...dlrRoutes, ...payRoutes, ...billRoutes, ...tallyRoutes, ...homeRoutes];
export { labourHomeCard };

export function labourNav() {
  const s = L.status;
  if (!s.installed || !s.member) return [];
  return [['Labour', [
    ['#/labour/home', 'Labour home', 'grid', true],
    ['#/labour/entry', 'Daily labour entry', 'users', !!(s.can && s.can.enter)],
    ['#/labour/board', 'DLR status board', 'grid', !!(s.can && s.can.board)],
    ['#/labour/dlr', 'DLR register' + (s.dlr_waiting ? ' (' + s.dlr_waiting + ' waiting)' : ''), 'history', !!(s.can && s.can.board) || !!s.dlr_waiting],
    ['#/labour/work-orders', 'Work orders' + (s.waiting ? ' (' + s.waiting + ' waiting)' : ''), 'file', true],
    ['#/labour/payments', 'Weekly payments', 'receipt', !!(s.can && s.can.pay)],
    ['#/labour/bills', 'RA bills', 'file', !!(s.can && s.can.pay)],
    ['#/labour/payables', 'Payables', 'receipt', !!(s.can && s.can.tally)],
    ['#/labour/tally', 'Tally import', 'upload', !!(s.can && s.can.tally)],
    ['#/labour/projects', 'Projects', 'building', !!(s.can && (s.can.see_projects || s.can.board))],
    ['#/labour/vendors', 'Labour vendors', 'store', !!(s.can && s.can.see_vendors)],
    ['#/labour/settings', 'Labour settings', 'sliders', !!(s.can && s.can.see_masters)],
    ['#/labour/setup', 'Labour roles and limits', 'shield', !!(s.can && s.can.setup)],
  ]]];
}
