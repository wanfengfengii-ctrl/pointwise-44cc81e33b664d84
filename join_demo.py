"""清河社区电影馆「沿 蓝线 / 蓝线 前行」接句办理演练。

按原题与 JOIN.md 执行一次完整办理：

* 每场只办一对：``qinghe`` 场为听众 L/RL 的原单 A（任次1）、B（任次2）登记接句 J；
* 公布一种口径（``--policy``，默认 ``separate`` 分播）；
* 后句 B 先投返回 202，前句 A 首播后再办 B；
* 显式分次核回 A、B，封册并在重开后读回同一册与原执；
* 另开 ``qinghe-interrupt`` 场演示同耳机插话（C 暂候）后的完整后句与伪引用拒收；
* 分播口径下再开 ``qinghe-other`` 场，把插话 C 送给另一位听众 M/RM，
  验证其他听众的声音不影响 L 的接句省词。

直接运行：``python3 -B join_demo.py --directory ./practice-join --policy separate``
不带 ``--directory`` 时使用临时目录，仅打印结果。
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from dispatch.http_client import PlaybackClient
from playback.http_api import serve_playback
from reconciliation.desk import VenueDesk
from service_core import BusinessError


SCRIPT = [
    {"beat": 1, "text": "沿 蓝线"},
    {"beat": 2, "text": "蓝线 前行"},
    {"beat": 3, "text": "暂候"},
]


def members(*listeners):
    return [{"listener": listener, "receiver": "R" + listener} for listener in listeners]


def receipt_summary(receipt):
    return {
        key: receipt.get(key)
        for key in ("sequence", "cue", "listener", "receiver", "text",
                    "first_dispatch", "join_id", "dispatch_id", "word_refs")
        if key in receipt
    }


def book_summary(book):
    return {
        "book_id": book.book_id,
        "screening": book.screening,
        "records": [
            {
                "sequence": row.sequence,
                "cue": row.cue,
                "listener": row.listener,
                "receiver": row.receiver,
                "text": row.text,
                "first_dispatch": row.first_dispatch,
            }
            for row in book.records
        ],
        "joins": [entry.to_dict() for entry in book.joins],
    }


def run_canonical(desk, policy):
    """The exact task pair on screening ``qinghe``."""
    screening = "qinghe"
    desk.freeze(screening, SCRIPT)
    desk.set_group(screening, "pair-target", members("L"))
    desk.submit(screening, 1, "A", "pair-target")
    desk.submit(screening, 2, "B", "pair-target")

    registration = desk.submit_join(screening, "J", "A", "B", "L", policy=policy)

    trace = {"registration": dict(registration), "steps": []}

    # 后句先到：202，无实声。
    early_status = None
    try:
        desk.deliver(screening, "B", "L", reconcile=False)
    except BusinessError as error:
        early_status = {"status": error.status, "code": error.code}
    assert early_status == {"status": 202, "code": "join_waiting_first"}, early_status
    trace["steps"].append({"step": "B_first", "response": early_status})

    # 前句首播，再办后句。
    a = desk.deliver(screening, "A", "L", reconcile=False)
    b = desk.deliver(screening, "B", "L", reconcile=False)
    trace["steps"].append({"step": "A_play", "receipt": receipt_summary(a)})
    trace["steps"].append({"step": "B_play", "receipt": receipt_summary(b)})

    if policy == "combine":
        assert a["text"] == "沿 蓝线 前行"
        assert a["word_refs"] == [[1, 1], [1, 2]]
        assert b["sequence"] == 1 and b["word_refs"] == [[1, 2], [1, 3]]
        expected_records = [
            (1, 1, "沿 蓝线 前行", "A"),
        ]
        expected_b_refs = [[1, 2], [1, 3]]
        expected_a_refs = [[1, 1], [1, 2]]
    else:
        assert a["text"] == "沿 蓝线" and a["word_refs"] == [[1, 1], [1, 2]]
        assert b["text"] == "前行" and b["word_refs"] == [[1, 2], [2, 1]]
        expected_records = [
            (1, 1, "沿 蓝线", "A"),
            (2, 2, "前行", "B"),
        ]
        expected_b_refs = [[1, 2], [2, 1]]
        expected_a_refs = [[1, 1], [1, 2]]

    # 先只核回 A，B 仍待核。
    desk.accept_receipt(screening, a)
    order_a = desk.get_order(screening, "A")
    order_b = desk.get_order(screening, "B")
    assert order_a.complete and order_b.pending == ("L",), (order_a.pending, order_b.pending)
    trace["steps"].append({"step": "accept_A_only", "A_complete": order_a.complete,
                           "B_pending": list(order_b.pending)})

    desk.accept_receipt(screening, b)
    assert desk.get_order(screening, "B").complete

    book = desk.close_screening(screening)
    actual_records = [(r.sequence, r.cue, r.text, r.first_dispatch) for r in book.records]
    assert actual_records == expected_records, actual_records
    entry = book.joins[0]
    assert entry.word_refs["A"] == expected_a_refs
    assert entry.word_refs["B"] == expected_b_refs
    trace["book"] = book_summary(book)
    return {"screening": screening, "book_id": book.book_id, "book": book, "trace": trace}


def run_interruption(desk, policy):
    """A、C、B 投递给同一听众同一副耳机；C 是同耳机插话。"""
    screening = "qinghe-interrupt"
    desk.freeze(screening, SCRIPT)
    desk.set_group(screening, "pair-target", members("L"))
    desk.set_group(screening, "interrupter", members("L"))
    for cue, dispatch, group in ((1, "A", "pair-target"), (2, "B", "pair-target"),
                                 (3, "C", "interrupter")):
        desk.submit(screening, cue, dispatch, group)
    desk.submit_join(screening, "JI", "A", "B", "L", policy=policy)

    a = desk.deliver(screening, "A", "L", reconcile=False)
    c = desk.deliver(screening, "C", "L", reconcile=False)
    b = desk.deliver(screening, "B", "L", reconcile=False)

    report = {"screening": screening, "receipts": [receipt_summary(r) for r in (a, c, b)]}

    if policy == "separate":
        assert [r["text"] for r in (a, c, b)] == ["沿 蓝线", "暂候", "蓝线 前行"]
        assert b["word_refs"] == [[3, 1], [3, 2]]
        # 伪引用 [[1,2],[3,2]] 能拼出同句，馆台仍须拒收。
        forged = dict(b)
        forged["word_refs"] = [[1, 2], [3, 2]]
        try:
            desk.accept_receipt(screening, forged)
            raise AssertionError("forged word_refs were accepted")
        except BusinessError as error:
            report["forgery_rejected"] = {"code": error.code, "status": error.status}
            assert error.status == 409
        desk.accept_receipt(screening, a)
        desk.accept_receipt(screening, c)
        desk.accept_receipt(screening, b)
        expected_records = [(1, "沿 蓝线", "A"), (2, "暂候", "C"), (3, "蓝线 前行", "B")]
    else:
        assert a["text"] == "沿 蓝线 前行" and a["word_refs"] == [[1, 1], [1, 2]]
        assert c["text"] == "暂候"
        assert b["sequence"] == 1 and b["word_refs"] == [[1, 2], [1, 3]]
        for receipt in (a, c, b):
            desk.accept_receipt(screening, receipt)
        expected_records = [(1, "沿 蓝线 前行", "A"), (2, "暂候", "C")]

    book = desk.close_screening(screening)
    actual = [(r.sequence, r.text, r.first_dispatch) for r in book.records]
    assert actual == expected_records, actual
    report["book"] = book_summary(book)
    report["book_id"] = book.book_id
    return {"screening": screening, "book_id": book.book_id, "book": book, "report": report}


def run_other_listener(desk):
    """分播时把插话 C 送给另一位听众 M：L 的耳机仍紧接 A 念省词后句。"""
    policy = "separate"
    screening = "qinghe-other"
    desk.freeze(screening, SCRIPT)
    desk.set_group(screening, "pair-target", members("L"))
    desk.set_group(screening, "interrupter", members("M"))
    desk.submit(screening, 1, "A", "pair-target")
    desk.submit(screening, 2, "B", "pair-target")
    desk.submit(screening, 3, "C", "interrupter")
    desk.submit_join(screening, "JO", "A", "B", "L", policy=policy)

    a = desk.deliver(screening, "A", "L", reconcile=False)
    c = desk.deliver(screening, "C", "M", reconcile=False)
    b = desk.deliver(screening, "B", "L", reconcile=False)
    assert (a["sequence"], a["listener"]) == (1, "L")
    assert (c["sequence"], c["listener"], c["receiver"], c["text"]) == (2, "M", "RM", "暂候")
    assert (b["sequence"], b["listener"], b["receiver"], b["text"]) == (3, "L", "RL", "前行")
    assert b["word_refs"] == [[1, 2], [3, 1]]
    for receipt in (a, c, b):
        desk.accept_receipt(screening, receipt)
    book = desk.close_screening(screening)
    assert [(r.sequence, r.listener, r.text) for r in book.records] == [
        (1, "L", "沿 蓝线"), (2, "M", "暂候"), (3, "L", "前行"),
    ]
    return {"screening": screening, "book_id": book.book_id, "book": book,
            "report": {"B_word_refs": b["word_refs"], "book": book_summary(book)}}


def start_services(directory):
    playback = serve_playback(directory / "playback.sqlite3")
    worker = Thread(target=playback.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    worker.start()
    desk = VenueDesk(directory / "venue.sqlite3", PlaybackClient(playback.server_port))
    return playback, worker, desk


def stop_services(playback, worker, desk):
    desk.close()
    playback.shutdown()
    worker.join()
    playback.server_close()


def run(directory: Path, policy: str):
    directory.mkdir(parents=True, exist_ok=True)
    playback, worker, desk = start_services(directory)
    try:
        canonical = run_canonical(desk, policy)
        interrupted = run_interruption(desk, policy)
        other = run_other_listener(desk) if policy == "separate" else None
        books_phase1 = {
            canonical["book_id"]: canonical["book"],
            interrupted["book_id"]: interrupted["book"],
        }
        if other is not None:
            books_phase1[other["book_id"]] = other["book"]
        phase1 = {
            "canonical": canonical["trace"],
            "interruption": interrupted["report"],
            "other_listener": other["report"] if other else None,
        }
    finally:
        stop_services(playback, worker, desk)

    # 重开两库：原册读回同一结果，J 的原参数续办返回同一受理依据，原执可查回。
    playback, worker, desk = start_services(directory)
    try:
        reopened_books = {}
        for book_id, original in books_phase1.items():
            reread = desk.get_book(book_id)
            assert reread == original, book_id
            reopened_books[book_id] = book_summary(reread)
        replayed = desk.submit_join("qinghe", "J", "A", "B", "L", policy=policy)
        assert dict(replayed) == dict(canonical["trace"]["registration"])
        recovered_a = desk.recover("qinghe", "A", "L")
        recovered_b = desk.recover("qinghe", "B", "L")
        if policy == "combine":
            assert recovered_a["word_refs"] == [[1, 1], [1, 2]]
            assert recovered_b["word_refs"] == [[1, 2], [1, 3]]
        else:
            assert recovered_a["word_refs"] == [[1, 1], [1, 2]]
            assert recovered_b["word_refs"] == [[1, 2], [2, 1]]
        reopen = {
            "books": reopened_books,
            "join_replayed": dict(replayed),
            "recovered_task_refs": {
                "A": recovered_a.get("word_refs"),
                "B": recovered_b.get("word_refs"),
            },
        }
    finally:
        stop_services(playback, worker, desk)

    return {
        "case_id": "qinghe-join-v1",
        "directory": str(directory),
        "published_policy": policy,
        "rule": "每场一位听众一对；同原耳机；相邻未实播提示；共词逐字相接；"
                "后句先到 202；核齐两单词位出处才封册；每段实声只列一次。",
        "phase1": phase1,
        "reopen": reopen,
        "assertions": "all documented JOIN.md examples and 409/202 rules verified",
    }


def main():
    parser = argparse.ArgumentParser(description="Qinghe cinema join scenario drill.")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--policy", choices=("combine", "separate"), default="separate")
    args = parser.parse_args()
    if args.directory is None:
        with TemporaryDirectory(prefix="qinghe-join-") as directory:
            report = run(Path(directory), args.policy)
    else:
        report = run(args.directory, args.policy)
    print("POINTWISE_JOIN_SCENARIO " + json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
