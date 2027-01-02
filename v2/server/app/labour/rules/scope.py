"""Who may do what in the labour module.

Three kinds of standing, checked in this order (design document, section 5):

  * Admin: holds the MIS permission `admin.manage`. Sets the module up; takes no part in the work itself.
  * A head-office role (managing_partner, accounts, viewer, backup_approver): covers every project.
  * A project role (pm, qs, site_engineer): covers that one project and nothing else.

Everything here is plain data and functions, so each rule can be tested without a database.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Optional

PM, QS, SITE_ENGINEER = "pm", "qs", "site_engineer"
MANAGING_PARTNER, ACCOUNTS, VIEWER, BACKUP_APPROVER = "managing_partner", "accounts", "viewer", "backup_approver"
ADMIN = "admin"

PROJECT_ROLES = (PM, QS, SITE_ENGINEER)
GLOBAL_ROLES = (MANAGING_PARTNER, ACCOUNTS, VIEWER, BACKUP_APPROVER)
ROLE_NAMES = {
    PM: "Project Manager", QS: "QS / Billing Engineer", SITE_ENGINEER: "Site Engineer",
    MANAGING_PARTNER: "Managing Partner", ACCOUNTS: "Accounts", VIEWER: "Viewer",
    BACKUP_APPROVER: "Backup approver", ADMIN: "Admin",
}

# Actions. Company-wide ones need no project; the rest are asked about one project.
SETUP = "setup"                                  # team, head-office roles, limits, settings, labour categories, project fields
PROJECT_VIEW = "project.view"
MASTERS_VIEW = "masters.view"
MASTERS_EDIT = "masters.edit"                    # work heads and sub-heads
VENDOR_VIEW = "vendor.view"
VENDOR_PICK = "vendor.pick"                      # choose an existing vendor from a list, nothing more
VENDOR_EDIT = "vendor.edit"                      # general fields
VENDOR_EDIT_ACCOUNTS = "vendor.edit_accounts"    # tax, bank and Tally fields
WO_VIEW = "wo.view"
WO_DRAFT = "wo.draft"
WO_SUBMIT = "wo.submit"
WO_ASSIGN = "wo.assign_engineers"
ENTRY_ENTER = "entry.enter"
ENTRY_ON_BEHALF = "entry.on_behalf"
DLR_VIEW = "dlr.view"                            # the DLR register and status board
PAY_VIEW = "pay.view"                            # weekly payment lists and advance ledgers
PAY_PREPARE = "pay.prepare"                      # generate a list, edit its rows while it is a draft
PAY_PM_APPROVE = "pay.pm_approve"
PAY_FINAL = "pay.final"                          # final approval of a list; decide an ad hoc advance
PAY_MARK_PAID = "pay.mark_paid"
ADVANCE_REQUEST = "advance.request"
BILL_PREPARE = "bill.prepare"                    # make an RA bill, fill it, submit it
BILL_CERTIFY = "bill.certify"
SD_REQUEST = "sd.request_release"
TALLY_VIEW = "tally.view"                        # the payables queue, the register of payments and the import log (importing itself needs PAY_MARK_PAID)

_EVERYONE_BUT_SITE = {MANAGING_PARTNER, PM, QS, ACCOUNTS, VIEWER, BACKUP_APPROVER, ADMIN}
ALLOWED: Dict[str, FrozenSet[str]] = {k: frozenset(v) for k, v in {
    SETUP: {ADMIN},
    PROJECT_VIEW: _EVERYONE_BUT_SITE,
    MASTERS_VIEW: _EVERYONE_BUT_SITE,
    MASTERS_EDIT: {PM, QS},
    VENDOR_VIEW: _EVERYONE_BUT_SITE,
    VENDOR_PICK: {PM, QS, SITE_ENGINEER},
    VENDOR_EDIT: {PM, QS, ACCOUNTS},
    VENDOR_EDIT_ACCOUNTS: {ACCOUNTS},
    WO_VIEW: _EVERYONE_BUT_SITE | {SITE_ENGINEER},
    WO_DRAFT: {PM, QS},
    WO_SUBMIT: {PM},
    WO_ASSIGN: {PM},
    ENTRY_ENTER: {SITE_ENGINEER, QS, PM},
    ENTRY_ON_BEHALF: {QS, PM},
    DLR_VIEW: _EVERYONE_BUT_SITE,
    PAY_VIEW: {MANAGING_PARTNER, PM, QS, ACCOUNTS, VIEWER, BACKUP_APPROVER},
    PAY_PREPARE: {QS, PM},
    PAY_PM_APPROVE: {PM},
    PAY_FINAL: {MANAGING_PARTNER},
    PAY_MARK_PAID: {ACCOUNTS},
    ADVANCE_REQUEST: {PM},
    BILL_PREPARE: {QS, PM},
    BILL_CERTIFY: {PM},
    SD_REQUEST: {PM},
    TALLY_VIEW: {ACCOUNTS, MANAGING_PARTNER, BACKUP_APPROVER, VIEWER, ADMIN},      # the administrator, to roll back an import
}.items()}

# Roles whose holders never receive a rupee value, and those who may see vendor bank details.
NO_MONEY_ROLES = frozenset({SITE_ENGINEER})
BANK_ROLES = frozenset({ACCOUNTS, MANAGING_PARTNER})


@dataclass(frozen=True)
class Access:
    """One person's standing in the labour module."""
    member_id: str
    is_admin: bool = False
    global_roles: FrozenSet[str] = frozenset()
    project_roles: Dict[str, str] = field(default_factory=dict)      # site id -> pm / qs / site_engineer

    @property
    def any(self) -> bool:
        """False for someone with no place in the module at all."""
        return self.is_admin or bool(self.global_roles) or bool(self.project_roles)

    @property
    def all_projects(self) -> bool:
        return self.is_admin or bool(self.global_roles)

    def sees_project(self, site_id: str) -> bool:
        return self.all_projects or site_id in self.project_roles

    def roles_on(self, site_id: Optional[str]) -> FrozenSet[str]:
        """Every role that counts for this project (or, with no project, across the company)."""
        roles = set(self.global_roles)
        if self.is_admin:
            roles.add(ADMIN)
        if site_id is None:
            roles |= set(self.project_roles.values())
        elif site_id in self.project_roles:
            roles.add(self.project_roles[site_id])
        return frozenset(roles)

    def can(self, action: str, site_id: Optional[str] = None) -> bool:
        return bool(self.roles_on(site_id) & ALLOWED[action])

    def sees_money(self, site_id: Optional[str] = None) -> bool:
        """False when every role this person holds here is one that must never be sent a money value."""
        roles = self.roles_on(site_id)
        return bool(roles - NO_MONEY_ROLES)

    def sees_bank_details(self) -> bool:
        return bool(self.global_roles & BANK_ROLES)
