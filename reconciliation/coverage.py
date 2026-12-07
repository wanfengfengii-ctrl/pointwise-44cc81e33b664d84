from dataclasses import dataclass

from dispatch.orders import DispatchOrder, get_accepted_order, list_accepted_orders
from dispatch.targets import OrderTarget, load_order_targets
from reconciliation.evidence import VerifiedPlayback
from reconciliation.intake import list_verified_playbacks
from reconciliation.join import join_order_coverage
from service_core import BusinessError, require_id


@dataclass(frozen=True)
class OrderCoverage:
    order: DispatchOrder
    targets: tuple[OrderTarget, ...]
    verified: tuple[VerifiedPlayback, ...]
    pending: tuple[str, ...]
    join_basis: tuple = ()

    @property
    def complete(self):
        return not self.pending


def _fact_index(db, screening):
    return {(fact.cue, fact.listener): fact for fact in list_verified_playbacks(db, screening)}


def _coverage(db, order, facts):
    targets = load_order_targets(db, order.screening, order.dispatch_id)
    join_coverage = join_order_coverage(db, order, targets, facts)
    if join_coverage is not None:
        verified, pending, basis = join_coverage
        return OrderCoverage(order, targets, verified, pending, basis)

    verified = []
    pending = []
    for target in targets:
        fact = facts.get((order.cue, target.listener))
        if fact is None:
            pending.append(target.listener)
        else:
            verified.append(fact)
    return OrderCoverage(order, targets, tuple(verified), tuple(pending))


def get_order(db, screening, dispatch_id):
    require_id(screening, 'screening')
    require_id(dispatch_id, 'dispatch_id')
    order = get_accepted_order(db, screening, dispatch_id)
    if order is None:
        raise BusinessError('unknown_dispatch', status=404)
    return _coverage(db, order, _fact_index(db, screening))


def screening_pending(db, screening):
    facts = _fact_index(db, screening)
    pending = {}
    for order in list_accepted_orders(db, screening):
        coverage = _coverage(db, order, facts)
        if coverage.pending:
            pending[order.dispatch_id] = coverage.pending
    return pending
