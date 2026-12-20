"""Who has to decide a work order (decisions A1, A1.1 and A1.5 in the design document).

The same idea as the rest of the MIS: a decision travels up the reporting line to the nearest
person who has the authority. Here the authority is a person's work order limit:

    None                 no authority of their own
    Decimal("Infinity")  no ceiling
    a rupee amount       may approve or issue a work order up to that value

Plain functions on plain data: `members` is the company's people, `limits` maps a member id to
their limit.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Optional

from ...domain.hierarchy import Members, chain_above
from ...domain.model import Member, RuleError

Limits = Dict[str, Optional[Decimal]]


def covers(limit: Optional[Decimal], value: Decimal) -> bool:
    """True when this limit is enough for a work order of this value."""
    return limit is not None and Decimal(value) <= limit


@dataclass(frozen=True)
class Route:
    """How a work order of a given value, submitted by a given person, becomes active."""
    direct: bool                       # within the submitter's own limit: active on submission
    approver: Optional[Member]         # otherwise, who must approve it
    skipped: tuple = ()                # people passed over because the value is above their limit


def route(submitter_id: str, value: Decimal, members: Members, limits: Limits) -> Route:
    """Where a work order goes when this person submits it."""
    if submitter_id not in members:
        raise RuleError("This user is not set up in the company")
    value = Decimal(value)
    if value <= 0:
        raise RuleError("A work order must have a value above zero")
    if covers(limits.get(submitter_id), value):
        return Route(direct=True, approver=None)
    skipped = []
    for boss in chain_above(submitter_id, members):
        if covers(limits.get(boss.id), value):
            return Route(direct=False, approver=boss, skipped=tuple(skipped))
        skipped.append(boss)
    raise RuleError("Nobody above %s has a work order limit that covers this value. "
                    "Ask the administrator to check the work order limits." % members[submitter_id].name)


def can_decide(member_id: str, waiting_on: Optional[str], value: Decimal, limits: Limits) -> None:
    """Raises unless this person may approve or return this work order now."""
    if waiting_on != member_id:
        raise RuleError("This work order is not waiting for your decision")
    if not covers(limits.get(member_id), value):
        raise RuleError("This work order is above your limit. Someone above you has to take it over.")


def can_take_over(member_id: str, waiting_on: Optional[str], value: Decimal, members: Members, limits: Limits) -> None:
    """Raises unless this person may take the decision over from whoever it is waiting on.

    Only someone above that person in the reporting line, whose own limit covers the value."""
    if not waiting_on:
        raise RuleError("This work order is not waiting on anyone")
    if waiting_on == member_id:
        raise RuleError("This work order is already waiting on you")
    if not any(boss.id == member_id for boss in chain_above(waiting_on, members)):
        raise RuleError("You can only take over work waiting on someone who reports to you")
    if not covers(limits.get(member_id), value):
        raise RuleError("This work order is above your limit")
