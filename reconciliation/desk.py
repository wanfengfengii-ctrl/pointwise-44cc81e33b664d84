from audience.groups import ensure_group_schema, get_group_members, get_group_targets, set_group
from audience.listeners import ensure_listener_schema
from audience.receivers import ensure_receiver_schema
from dispatch.delivery import confirm_delivery, deliver_task, ensure_delivery_schema, get_delivery_task, list_delivery_tasks
from dispatch.http_client import PlaybackClient
from dispatch.orders import dispatch_order, ensure_order_schema
from dispatch.retry import recover_task_receipt, retry_delivery
from dispatch.targets import ensure_target_schema
from playback.receipts import PlaybackReceipt
from program.freeze import ensure_manifest_schema, freeze_program, get_frozen_manifest
from program.screenings import ensure_screening_schema
from reconciliation.archive import ensure_book_schema, get_book, get_screening_book
from reconciliation.close import close_screening
from reconciliation.coverage import get_order
from reconciliation.intake import accept_receipt, ensure_receipt_schema
from service_core import BusinessError, open_database, require_id, transaction


def open_venue(database):
    db = open_database(database)
    try:
        with transaction(db):
            ensure_screening_schema(db)
            ensure_manifest_schema(db)
            ensure_listener_schema(db)
            ensure_receiver_schema(db)
            ensure_group_schema(db)
            ensure_order_schema(db)
            ensure_target_schema(db)
            ensure_delivery_schema(db)
            ensure_receipt_schema(db)
            ensure_book_schema(db)
    except BaseException:
        db.close()
        raise
    return db


class VenueDesk:
    def __init__(self, database, playback: PlaybackClient):
        self.db = open_venue(database)
        self.playback = playback

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        self.db.close()

    def freeze(self, screening, script):
        return freeze_program(self.db, screening, script)

    def get_manifest(self, screening):
        return get_frozen_manifest(self.db, screening)

    def set_group(self, screening, group_id, members):
        return set_group(self.db, screening, group_id, members)

    def group_members(self, screening, group_id):
        return get_group_members(self.db, screening, group_id)

    def group_targets(self, screening, group_id):
        return get_group_targets(self.db, screening, group_id)

    def submit(self, screening, cue, dispatch_id, group_id):
        return dispatch_order(
            self.db, screening, cue, dispatch_id, group_id,
            is_closed=get_screening_book, read_order=get_order,
        )

    def get_order(self, screening, dispatch_id):
        return get_order(self.db, screening, dispatch_id)

    def list_tasks(self, screening, dispatch_id):
        return list_delivery_tasks(self.db, screening, dispatch_id)

    def deliver(self, screening, dispatch_id, listener, *, reconcile=True):
        task = get_delivery_task(self.db, screening, dispatch_id, listener)
        receipt = deliver_task(self.db, self.playback, task)
        if reconcile:
            self._accept_task(task, receipt)
        return receipt

    def recover(self, screening, dispatch_id, listener, *, reconcile=True):
        task = get_delivery_task(self.db, screening, dispatch_id, listener)
        receipt = recover_task_receipt(self.playback, task)
        if reconcile and receipt is not None:
            self._accept_task(task, receipt)
        return receipt

    def resume(self, screening, dispatch_id, listener=None):
        if listener is not None:
            require_id(listener, 'listener')
        receipts = []
        for task, receipt in retry_delivery(self.db, self.playback, screening, dispatch_id, listener):
            self._accept_task(task, receipt)
            receipts.append(receipt)
        return tuple(receipts)

    def _accept_task(self, task, payload):
        receipt = PlaybackReceipt.from_payload(payload)
        if (receipt.screening, receipt.cue, receipt.listener) != (task.screening, task.cue, task.listener):
            raise BusinessError('receipt_task_mismatch', status=409)
        self.accept_receipt(task.screening, payload)
        confirm_delivery(self.db, task)

    def accept_receipt(self, screening, payload):
        return accept_receipt(self.db, self.playback, screening, payload)

    def close_screening(self, screening):
        return close_screening(self.db, screening)

    def get_book(self, book_id):
        return get_book(self.db, book_id)
