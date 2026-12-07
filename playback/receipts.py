from dataclasses import asdict, dataclass

from playback.history import PlaybackRecord, get_playback_by_sequence
from playback.inbox import get_task_result
from service_core import require_id, require_object, require_ordinal, require_text


@dataclass(frozen=True)
class PlaybackReceipt(PlaybackRecord):
    @classmethod
    def from_payload(cls, payload):
        fields = require_object(payload)
        return cls(
            screening=require_id(fields.get('screening'), 'screening'),
            sequence=require_ordinal(fields.get('sequence'), 'sequence'),
            cue=require_ordinal(fields.get('cue'), 'cue'),
            listener=require_id(fields.get('listener'), 'listener'),
            receiver=require_id(fields.get('receiver'), 'receiver'),
            text=require_text(fields.get('text'), 'text'),
            first_dispatch=require_id(fields.get('first_dispatch'), 'first_dispatch'),
        )


def make_receipt(record):
    return PlaybackReceipt(**asdict(record))


def receipt_for_task(db, screening, dispatch_id, listener):
    result = get_task_result(db, screening, dispatch_id, listener)
    if result is None:
        return None
    return make_receipt(get_playback_by_sequence(db, screening, result.sequence))


def serialize_receipt(receipt):
    return asdict(receipt)
