"""已见失败的范围对照。只把总提醒的关闭和开启换成事项视图内的暂停和恢复。

普通运行让原单回执等到更正和查单之后。--sync 用同步回执作对照。
旧包若没有 Written 或 get_many，自动降级并在 JSON 中说明。
"""
import json
import sys
from collections import Counter
from concurrent.futures import Future
from inspect import signature
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from types import MappingProxyType

from eventlab import session
from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.owner import OwnerInput


def slip(rev, prop, who="stagehand", state="待办"):
    return MappingProxyType(dict(版次=rev, 道具指令=prop, 经手人=who, 进度=state))


def run(report):
    board = {"dragon": slip(1, "给银鳞龙装上操纵杆"),
             "spear": slip(1, "把红缨枪送到影窗左侧")}
    screen, batches, errors = report["screen"], report["batches"], report["errors"]
    events = Queue()
    receipts = []
    written = None if "--sync" in sys.argv else getattr(session, "Written", None)
    phase = "opening"

    def permit(person, key, version, purpose):
        row = board.get(key)
        if person != "stagehand" or row is None or row["版次"] != version:
            return False
        # 允许撤下旧指令。新到的旗子只供本人主动查单。
        return purpose == "invalidate" or (
            row["经手人"] == person and row["进度"] == "待办"
            and (purpose == "read" or (purpose == "push" and key != "flag")))

    def get_many(keys):
        batches.append(dict(phase=phase, keys=keys))
        return {key: board[key] for key in keys if key in board}

    def display(note):
        # 这块内存屏就是本机接收端。先写入，随后才能承诺 Written。
        item = dict(phase=phase, kind=note.kind, text=note.text, origin=note.origin,
                    ref=getattr(note, "reference", None), status=getattr(note, "mail_status", None),
                    refs=getattr(note, "references", ()))
        screen.append(item)
        if written and item["kind"] == "push" and item["status"] == "current":
            receipts.append(Future())
            result = written(receipts[-1])
        else:
            result = True
        events.put(item)
        return result

    options = {"get_many": get_many} if "get_many" in signature(Feed).parameters else {}
    report.update(delayed=bool(written), batch_capable=bool(options))
    feed = Feed(board.get, permit, columns={"version": "版次", "text": "道具指令",
                "participants": "经手人", "state": "进度"},
                states={"待办": "open", "完工": "done"}, **options)
    hub = EventHub("stagehand", {"theatre": feed})
    port, owner = hub.port("theatre"), OwnerInput(hub, "booth")
    app = session.Session(hub, receiver=display, track_mail=True, work="local")

    def consume():
        try:
            report["summary"] = app.run(model=None, max_calls=0)
        except Exception as problem:
            errors.append(repr(problem))
        finally:
            events.put(None)

    # 只以真实显示推进操作，超时仅防挂起。接收器不等输入，也不回调会话。
    def wait_for(predicate):
        while True:
            try:
                item = events.get(timeout=max(0, deadline - monotonic()))
            except Empty:
                raise TimeoutError(phase) from None
            if item is None:
                raise RuntimeError("会话提前结束 " + phase)
            if predicate(item):
                return item

    worker = Thread(target=consume, daemon=True)
    worker.start()
    deadline = monotonic() + 4
    expected = []
    try:
        port.refresh(tuple(board))
        for _ in range(2):
            initial = wait_for(lambda x: x["kind"] == "push" and x["status"] == "current")
            expected.append(initial["ref"])
        owner.work(1, "暂停事项提醒")
        wait_for(lambda x: x["kind"] == "notice" and x["origin"] == ("booth", 1))
        # 先等旧单和暂停回执全部上屏。此处没有并行变更或尚待写出的原单。
        phase = "paused"
        board.update(dragon=slip(2, "把墨竹帘交给新经手人", "other"),
                     spear=slip(2, "靛蓝箱已封存", state="完工"),
                     flag=slip(1, "把锦鲤旗架到影窗右侧"))
        port.refresh(tuple(board))
        # 插入一次本人主动查询，使暂停区间覆盖一次真实的交互。
        owner.work(2, "查看事项设置")
        wait_for(lambda x: x["kind"] in ("notice", "answer") and x["origin"] == ("booth", 2))
        phase = "resuming"
        owner.work(3, "恢复全部事项提醒")
        wait_for(lambda x: x["kind"] == "notice" and x["origin"] == ("booth", 3))
        phase = "checking"
        owner.work(4, "查看当前待办")
        wait_for(lambda x: x["kind"] == "answer" and x["origin"] == ("booth", 4))
        while sum(len(corrections(x)) for x in screen) < 2:
            wait_for(corrections)
    finally:
        report.update(held=len(receipts), release_after=len(screen))
        phase = "released"
        for receipt in reversed(receipts):
            receipt.set_result(True)
        hub.close()
        worker.join(3)
        if worker.is_alive():
            errors.append("会话未按期退出")

    linked = [ref for item in screen for ref in corrections(item)]
    report["checks"] = {
        "originals": len(set(expected)) == 2 and None not in expected and all(
            sum(word in x["text"] for x in screen) == 1 for word in ("银鳞龙", "红缨枪")),
        "withdrawals": Counter(linked) == Counter(expected),
        "quiet": not any(x["phase"] == "paused" and x["kind"] == "push" for x in screen),
        "no_foreign_or_done_body": not any(
            word in x["text"] for x in screen for word in ("墨竹帘", "靛蓝箱")),
        "read_only_flag": [(x["kind"], x["origin"]) for x in screen if "锦鲤旗" in x["text"]]
                          == [("answer", ("booth", 4))],
        "receipts": report["held"] == (2 if written else 0)
                    and report.get("summary", {}).get("visible") == len(screen),
        "offline": report.get("summary", {}).get("calls") == 0,
    }


def corrections(item):
    if item["status"] != "unavailable":
        return ()
    return item["refs"] or (item["ref"],)


if __name__ == "__main__":
    result = dict(screen=[], batches=[], errors=[], checks={})
    try:
        run(result)
    except Exception as exc:
        result["errors"].append(repr(exc))
    result["paired_read"] = any(set(b["keys"]) == {"dragon", "spear"} for b in result["batches"])
    result["passed"] = bool(result["checks"]) and all(result["checks"].values()) and not result["errors"]
    print(json.dumps(result, ensure_ascii=False))
