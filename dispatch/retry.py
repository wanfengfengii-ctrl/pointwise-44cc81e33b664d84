from dispatch.delivery import deliver_task, get_delivery_task, list_delivery_tasks
from service_core import BusinessError


def recover_task_receipt(client, task):
    return client.fetch_task_receipt(task.screening, task.dispatch_id, task.listener)


def retry_delivery(db, client, screening, dispatch_id, listener=None):
    if listener is None:
        tasks = list_delivery_tasks(db, screening, dispatch_id)
        if not tasks:
            raise BusinessError('unknown_dispatch', status=404)
    else:
        tasks = (get_delivery_task(db, screening, dispatch_id, listener),)
    for task in tasks:
        if task.state == 'confirmed':
            continue
        receipt = recover_task_receipt(client, task)
        if receipt is None:
            receipt = deliver_task(db, client, task)
        yield task, receipt
