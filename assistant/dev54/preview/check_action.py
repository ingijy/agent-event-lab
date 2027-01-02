"""dev54 合成例。全程无更正权。只查，不替用户执行，也不把查询当作执行授权。"""
from concurrent.futures import ThreadPoolExecutor
import json
from queue import Queue

from eventlab.duties import Basis, DutyBoard
from eventlab.hub import EventHub
from eventlab.session import MailMessage
from eventlab.topics import FocusOwner, FocusSession

ME, OTHER = "u17", "u28"
KEY, SCOPE, ROLE = "lens7", "影像馆", "归档员"
BODY = "请把七号底片夹送到暗房"


class SyntheticHub(EventHub):
    offset = 0

    def clock(self):
        return super().clock() + self.offset


def check(person, borrowed=None):
    # 每个身份一个独立会话。号码仅在原会话中有意义。
    basis = Basis(KEY, 1, SCOPE, ROLE, 1)
    grants = {"read", "push"}

    def allow(who, fact, purpose):
        return who == person and fact == basis and purpose in grants

    board = DutyBoard(allow)
    box = SyntheticHub(person, {"archive": board.feed})
    board.bind(box, "archive")
    owner = FocusOwner(box)
    inbox, signal = [], Queue()

    def receive(message):
        inbox.append(message)
        signal.put(message)
        return True

    app = FocusSession(box, receiver=receive, track_mail=True, work="local", window=10)
    seq = 0

    def ask(prompt, readable):
        nonlocal seq
        seq += 1
        owner.submit(seq, prompt)
        msg = signal.get(timeout=5)
        assert msg.origin == ("manual", seq), msg
        if readable:
            assert isinstance(msg, MailMessage) and msg.kind == "answer", msg
            assert msg.mail_status == "current" and msg.previous is None, msg
            assert msg.text == f"{msg.reference} · {BODY}", msg
            assert prompt in (msg.reference, "查看待办"), msg
            return msg.reference
        assert msg.kind == "notice" and "暂时无法核实" in msg.text, msg
        assert all(x not in msg.text for x in (BODY, ME, OTHER, "取消", "已完成")), msg
        return msg.text

    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(app.run, None, max_calls=0)
        try:
            board.roster(SCOPE, ROLE, 1, ME)
            board.job(KEY, 1, SCOPE, ROLE, BODY)  # 来源没有声明截止时间
            if borrowed:
                old, neutral = borrowed
                assert ask(old, False) == neutral  # 旁人不能凭另一会话的号取到正文
            else:
                first = signal.get(timeout=5)
                assert isinstance(first, MailMessage) and first.kind == "push", first
                assert first.mail_status == "current" and BODY in first.text, first
                old = first.reference
                box.offset += 86_400_000  # 模拟过一天，事实和许可仍然有效
                ask(old, True)

                grants.remove("push")
                basis = Basis(KEY, 1, SCOPE, ROLE, 2)
                board.roster(SCOPE, ROLE, 2, OTHER)
                neutral = ask(old, False)
                basis = Basis(KEY, 1, SCOPE, ROLE, 3)
                board.roster(SCOPE, ROLE, 3, None)
                assert ask(old, False) == neutral
                basis = Basis(KEY, 1, SCOPE, ROLE, 4)
                board.roster(SCOPE, ROLE, 4, ME)
                assert ask(old, False) == neutral  # 同文交回不能复活旧号
                current = ask("查看待办", True)
                assert current != old
                ask(current, True)

                grants.clear()
                board.refresh([KEY])
                assert ask(current, False) == neutral
        finally:
            box.close()
            result = worker.result()
    assert result["calls"] == 0 and signal.empty(), inbox
    print(json.dumps({"person": person, "calls": result["calls"], "writes": [
        [m.origin, m.kind, getattr(m, "reference", None), m.text] for m in inbox
    ]}, ensure_ascii=False))
    return old, neutral


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("请保留断言")
    check(OTHER, check(ME))
