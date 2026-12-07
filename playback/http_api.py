import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlsplit

from join_common import resolve_join_policy
from playback.history import ensure_history_schema, get_playback_by_sequence
from playback.inbox import ensure_inbox_schema
from playback.joins import ensure_join_schema, register_join, task_receipt_for_query
from playback.perform import perform_playback
from playback.receipts import make_receipt, receipt_for_task, serialize_receipt
from service_core import BusinessError, open_database, require_id, require_ordinal, transaction


class PlaybackRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # The committed result is available through the receipt endpoints.
            self.close_connection = True

    def _error(self, error):
        self._reply(error.status, {'error': error.code, 'details': error.details})

    def _read_json(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size < 1:
                raise ValueError('empty body')
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError('incomplete body')
            return json.loads(body)
        except (ValueError, OverflowError) as exc:
            raise BusinessError('invalid_json') from exc

    def do_POST(self):
        try:
            path = urlsplit(self.path).path
            if path == '/tasks':
                task = self._read_json()
                with closing(open_database(self.server.database)) as db:
                    result = perform_playback(db, task)
                payload = result if isinstance(result, dict) else serialize_receipt(result)
                self._reply(200, payload)
            elif path == '/joins':
                registration = self._read_json()
                with closing(open_database(self.server.database)) as db:
                    summary = register_join(db, registration)
                self._reply(200, summary)
            else:
                raise BusinessError('unknown_route', status=404)
        except BusinessError as error:
            self._error(error)

    def do_GET(self):
        try:
            path = urlsplit(self.path)
            if path.path not in ('/receipts/task', '/receipts/playback'):
                raise BusinessError('unknown_route', status=404)
            query = parse_qs(path.query, keep_blank_values=True)
            screening = self._query_id(query, 'screening')
            with closing(open_database(self.server.database)) as db:
                if path.path == '/receipts/task':
                    dispatch_id = self._query_id(query, 'dispatch_id')
                    listener = self._query_id(query, 'listener')
                    payload = task_receipt_for_query(db, screening, dispatch_id, listener)
                    if payload is None:
                        raise BusinessError('task_not_committed', status=404)
                    self._reply(200, payload)
                else:
                    raw_sequence = self._query_id(query, 'sequence')
                    try:
                        sequence = int(raw_sequence)
                    except ValueError as exc:
                        raise BusinessError('invalid_field', details='sequence') from exc
                    require_ordinal(sequence, 'sequence')
                    record = get_playback_by_sequence(db, screening, sequence)
                    if record is None:
                        raise BusinessError('playback_not_found', status=404)
                    self._reply(200, serialize_receipt(make_receipt(record)))
        except BusinessError as error:
            self._error(error)

    @staticmethod
    def _query_id(query, name):
        values = query.get(name, [])
        if len(values) != 1:
            raise BusinessError('invalid_field', details=name)
        return require_id(values[0], name)


def serve_playback(database, port=0, *, join_policy=None, **options):
    with closing(open_database(database)) as db, transaction(db):
        ensure_history_schema(db)
        ensure_inbox_schema(db)
        ensure_join_schema(db)
    server = ThreadingHTTPServer(('127.0.0.1', port), PlaybackRequestHandler)
    server.database = database
    server.join_policy = resolve_join_policy(
        join_policy or options.get('policy') or options.get('mode') or options.get('caliber'),
    )
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the cinema playback service on loopback.')
    parser.add_argument('--database', required=True)
    parser.add_argument('--port', type=int, default=8081)
    parser.add_argument('--join-policy', choices=('combine', 'separate'), default=None,
                        help='published join caliber (defaults to QINGHE_JOIN_POLICY/JOIN_POLICY or combine)')
    args = parser.parse_args()
    with serve_playback(args.database, args.port, join_policy=args.join_policy) as server:
        print(f'Playback listening on 127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
