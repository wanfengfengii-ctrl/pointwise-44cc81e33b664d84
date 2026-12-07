from dataclasses import dataclass

from audience.listeners import get_listener
from audience.receivers import get_assignment


@dataclass(frozen=True)
class EligibleListener:
    listener: str
    receiver: str


def eligible_listeners(db, screening, members):
    targets = []
    for member in members:
        listener = get_listener(db, screening, member.listener)
        if listener is None:
            continue
        assignment = get_assignment(db, screening, listener.listener)
        if assignment is not None and assignment.active:
            targets.append(EligibleListener(listener.listener, assignment.receiver))
    return tuple(targets)
