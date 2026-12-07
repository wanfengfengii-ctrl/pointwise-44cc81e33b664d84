from dataclasses import dataclass

from dispatch.orders import get_accepted_order
from dispatch.targets import load_order_targets
from playback.receipts import PlaybackReceipt, serialize_receipt
from program.freeze import get_frozen_cue
from service_core import BusinessError


@dataclass(frozen=True)
class VerifiedPlayback(PlaybackReceipt):
    """A committed playback checked against the venue's accepted snapshot."""


def verify_receipt(db, client, screening, payload):
    receipt = PlaybackReceipt.from_payload(payload)
    if receipt.screening != screening:
        raise BusinessError('wrong_screening', status=409)
    cue = get_frozen_cue(db, screening, receipt.cue)
    if cue.text != receipt.text:
        raise BusinessError('receipt_cue_mismatch', status=409)
    origin = get_accepted_order(db, screening, receipt.first_dispatch)
    if origin is None or origin.cue != receipt.cue:
        raise BusinessError('receipt_dispatch_mismatch', status=409)
    targets = load_order_targets(db, screening, origin.dispatch_id)
    if not any(target.listener == receipt.listener and target.receiver == receipt.receiver for target in targets):
        raise BusinessError('receipt_target_mismatch', status=409)
    canonical = client.fetch_playback(screening, receipt.sequence)
    if canonical is None or PlaybackReceipt.from_payload(canonical) != receipt:
        raise BusinessError('unverified_receipt', status=409)
    return VerifiedPlayback(**serialize_receipt(receipt))
