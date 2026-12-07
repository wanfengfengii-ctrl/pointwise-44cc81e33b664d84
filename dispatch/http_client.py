import http.client
import json
from urllib.parse import urlencode

from service_core import BusinessError


class TransportUnknown(Exception):
    """The remote operation may have committed without a usable response."""


class PlaybackClient:
    def __init__(self, port, *, timeout=3):
        self.port = port
        self.timeout = timeout

    def _request(self, method, route, *, payload=None, absent=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=self.timeout)
        body = None if payload is None else json.dumps(payload).encode('utf-8')
        headers = {} if body is None else {'Content-Type': 'application/json'}
        try:
            connection.request(method, route, body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            data = json.loads(response.read())
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise TransportUnknown('playback response unavailable') from exc
        finally:
            connection.close()
        if not isinstance(data, dict) or status >= 500:
            raise TransportUnknown('unusable playback response')
        if status == 200:
            return data
        code = data.get('error')
        if not isinstance(code, str):
            raise TransportUnknown('unusable playback error')
        if status == 404 and code == absent:
            return None
        raise BusinessError(code, status=status, details=data.get('details'))

    def send_task(self, payload):
        return self._request('POST', '/tasks', payload=payload)

    def register_join(self, payload):
        return self._request('POST', '/joins', payload=payload)

    def fetch_task_receipt(self, screening, dispatch_id, listener):
        query = urlencode({'screening': screening, 'dispatch_id': dispatch_id, 'listener': listener})
        return self._request('GET', '/receipts/task?' + query, absent='task_not_committed')

    def fetch_playback(self, screening, sequence):
        query = urlencode({'screening': screening, 'sequence': sequence})
        return self._request('GET', '/receipts/playback?' + query, absent='playback_not_found')
