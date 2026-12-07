import { GET } from './lib.js';

export const S = { me: null, lookups: null };
export const can = (p) => !!S.me && S.me.permissions.includes(p);
export const canAny = (...ps) => ps.some(can);

export async function loadLookups() { S.lookups = await GET('/lookups'); return S.lookups; }
export const siteName = (id) => (S.lookups.sites.find((s) => s.id === id) || {}).name || '';
export const mySites = () => S.lookups.sites.filter((s) => S.me.site_ids.includes(s.id) && s.active);
export const personName = (id) => (S.lookups.people.find((p) => p.id === id) || {}).name || '';
