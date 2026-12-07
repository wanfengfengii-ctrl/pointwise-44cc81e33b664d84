import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from dispatch.http_client import PlaybackClient
from playback.http_api import serve_playback
from reconciliation.desk import VenueDesk


SAMPLE = Path(__file__).with_name('samples') / 'evening.json'


def run(directory):
    sample = json.loads(SAMPLE.read_text(encoding='utf-8'))
    screening = sample['screening']
    directory.mkdir(parents=True, exist_ok=True)
    with serve_playback(directory / 'playback.sqlite3') as server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        worker.start()
        try:
            with VenueDesk(directory / 'venue.sqlite3', PlaybackClient(server.server_port)) as desk:
                manifest = desk.freeze(screening, sample['script'])
                for group_id, entries in sample['groups'].items():
                    if desk.group_members(screening, group_id) is None:
                        desk.set_group(screening, group_id, entries)
                desk.submit(screening, 1, 'A', 'alpha')
                desk.deliver(screening, 'A', '1', reconcile=False)
                desk.submit(screening, 1, 'B', 'beta')
                returned = [desk.deliver(screening, 'B', listener, reconcile=False) for listener in ('1', '2', '3')]
                for index in (0, 2, 1):
                    desk.accept_receipt(screening, returned[index])
                views = {dispatch_id: desk.get_order(screening, dispatch_id) for dispatch_id in ('A', 'B')}
                book = desk.close_screening(screening)
                reread = desk.get_book(book.book_id)
        finally:
            server.shutdown()
            worker.join()

    expected = {
        'cue_positions': [2, 3, 1, 4],
        'returned': [['1', 1, 'A'], ['2', 2, 'B'], ['3', 3, 'B']],
        'pending': {'A': [], 'B': []},
    }
    actual = {
        'cue_positions': [cue.source_position for cue in manifest.cues],
        'returned': [[row['listener'], row['sequence'], row['first_dispatch']] for row in returned],
        'pending': {key: list(view.pending) for key, view in views.items()},
    }
    downstream_expected = {'book_id': 'book-evening', 'records': [['1', 1, 'A'], ['2', 2, 'B'], ['3', 3, 'B']]}
    downstream_actual = {
        'book_id': reread.book_id,
        'records': [[row.listener, row.sequence, row.first_dispatch] for row in reread.records],
    }
    if actual != expected or downstream_actual != downstream_expected:
        raise AssertionError({'actual': actual, 'book': downstream_actual})
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': 'v5',
        'input': dict(sample, deliveries=['A/1', 'B/1', 'B/2', 'B/3'], receipt_order=['1', '3', '2']),
        'expected': expected,
        'actual': actual,
        'downstream_expected': downstream_expected,
        'downstream_actual': downstream_actual,
        'code_paths': ['program/sequence.py', 'dispatch/orders.py', 'playback/perform.py',
                       'reconciliation/coverage.py', 'reconciliation/close.py', 'reconciliation/archive.py'],
        'oracle': '原行 2、3 同拍，先于原行 1、4。A 先播 1，B 复领 1 并首播 2、3。核回顺序 1、3、2，册页仍按实播顺序 1、2、3。',
    }, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description='Run the evening screening sample.')
    parser.add_argument('--directory', type=Path)
    args = parser.parse_args()
    if args.directory is not None:
        run(args.directory)
    else:
        with TemporaryDirectory(prefix='qinghe-demo-') as directory:
            run(Path(directory))


if __name__ == '__main__':
    main()
