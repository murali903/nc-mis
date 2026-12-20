// What the labour screens know about the signed-in person (filled by loadLabour in index.js).
export const L = { status: { installed: false } };

export const ROLE_NAMES = {
  pm: 'Project Manager', qs: 'QS / Billing Engineer', site_engineer: 'Site Engineer',
  managing_partner: 'Managing Partner', accounts: 'Accounts', viewer: 'Viewer', backup_approver: 'Backup approver',
};
export const canSetup = () => !!(L.status.can && L.status.can.setup);
