// Labour module: what the rest of the app needs from it. app.js imports only this file.
//   loadLabour()   asks the server what this person is in the labour module (once, at sign-in)
//   labourNav()    the menu group, or nothing when the module is off or the person has no role in it
//   labourRoutes   the module's pages
import { GET } from '../lib.js';
import { teamRoutes } from './pages-team.js';
import { L } from './state.js';

export async function loadLabour() {
  try { L.status = await GET('/labour/status'); } catch (e) { L.status = { installed: false }; }
  return L.status;
}

export const labourRoutes = [...teamRoutes];

export function labourNav() {
  const s = L.status;
  if (!s.installed || !s.member) return [];
  return [['Labour', [
    ['#/labour', 'Labour projects', 'building', true],
    ['#/labour/setup', 'Labour roles and limits', 'shield', !!(s.can && s.can.setup)],
  ]]];
}
