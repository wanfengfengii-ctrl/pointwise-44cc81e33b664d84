from contextlib import closing
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from dispatch.http_client import PlaybackClient
from playback.history import list_playbacks
from playback.http_api import serve_playback
from reconciliation.desk import VenueDesk
from service_core import BusinessError, open_database


SCRIPT = [
    {'beat': 8, 'text': '尾声。'},
    {'beat': 0, 'text': 'Zulu'},
    {'beat': 0, 'text': 'Alpha'},
    {'beat': 7, 'text': 'Zulu'},
]


def members(*listeners):
    return [{'listener': listener, 'receiver': 'R' + listener} for listener in listeners]


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        self.thread.start()

    def close(self):
        try:
            self.server.shutdown()
        finally:
            self.server.server_close()
            self.thread.join()


class DeliveryRelay(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        self._forward()

    def do_POST(self):
        mode = self.server.next_post
        self.server.next_post = None
        if mode == 'before':
            self.close_connection = True
            return
        self._forward(drop=mode == 'after')

    def _forward(self, *, drop=False):
        length = int(self.headers.get('Content-Length', '0'))
        body = self.rfile.read(length) if length else None
        with closing(http.client.HTTPConnection('127.0.0.1', self.server.upstream, timeout=3)) as upstream:
            upstream.request(self.command, self.path, body=body, headers={'Content-Type': 'application/json'})
            response = upstream.getresponse()
            data = response.read()
        if drop and response.status == 200:
            self.close_connection = True
            return
        self.send_response(response.status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class VenueTestCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='qinghe-tests-')
        self.addCleanup(directory.cleanup)
        self.venue_db = Path(directory.name) / 'venue.sqlite3'
        self.playback_db = Path(directory.name) / 'playback.sqlite3'
        self.services = []
        self.desk = None
        self.addCleanup(self.stop_services)
        self.start_services()

    def start_services(self):
        playback = RunningServer(serve_playback(self.playback_db))
        self.services.append(playback)
        relay = ThreadingHTTPServer(('127.0.0.1', 0), DeliveryRelay)
        relay.upstream = playback.server.server_port
        relay.next_post = None
        self.relay = relay
        self.services.append(RunningServer(relay))
        self.direct = PlaybackClient(playback.server.server_port)
        self.desk = VenueDesk(self.venue_db, PlaybackClient(relay.server_port))

    def stop_services(self):
        if self.desk is not None:
            self.desk.close()
            self.desk = None
        while self.services:
            self.services.pop().close()

    def reopen(self):
        self.stop_services()
        self.start_services()

    def prepare(self, screening='S'):
        self.desk.freeze(screening, SCRIPT)
        self.desk.set_group(screening, 'alpha', members('1', '2'))
        self.desk.set_group(screening, 'beta', members('1', '2', '3'))

    def history(self, screening='S'):
        with closing(open_database(self.playback_db)) as db:
            return list_playbacks(db, screening)

    def business_error(self, code, function, *args, **kwargs):
        with self.assertRaises(BusinessError) as error:
            function(*args, **kwargs)
        self.assertEqual(error.exception.code, code)
        return error.exception
