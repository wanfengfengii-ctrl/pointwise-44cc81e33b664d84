from playback.history import append_playback, find_playback, get_playback_by_sequence
from playback.inbox import get_task_result, parse_task, record_task_result
from playback.receipts import make_receipt
from service_core import BusinessError, transaction


def perform_playback(db, payload):
    task = parse_task(payload)
    with transaction(db):
        bound = get_task_result(db, task.screening, task.dispatch_id, task.listener)
        if bound is not None:
            if bound.task != task:
                raise BusinessError('task_conflict', status=409)
            return make_receipt(get_playback_by_sequence(db, task.screening, bound.sequence))
        event = find_playback(db, task.screening, task.cue, task.listener)
        if event is None:
            event = append_playback(db, task)
        elif event.text != task.text:
            raise BusinessError('cue_text_conflict', status=409)
        record_task_result(db, task, event.sequence)
        return make_receipt(event)
