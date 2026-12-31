"""虚构派车台。直接运行看会话，--self-test 只验证宿主，不导入 eventlab。"""
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Access:
    seq: int
    read: bool
    push: bool


class DispatchDesk:
    """派车台是唯一写者。每次登录都为已认证的本人和信箱建立一份新表。"""

    def __init__(self):
        self.sign_in()

    def sign_in(self):
        self.current = {}
        self.online = True

    def issue(self, key, text, *, read, push):
        # 先提交来源状态，再交给投递队列。改口、改权限、改回相同文字都升版。
        prior = self.current.get(key)
        seq = 1 if prior is None else prior.seq + 1
        self.current[key] = Access(seq, read, push)
        return key, seq, "@我 " + text if read is True else "不再直送本人"

    def bind(self):
        bound = self.current

        def guard(key, seq, purpose):
            # 与当前登录绑定。只读本机权威表，不等网络，不解析正文或会话编号。
            if self.online is not True or self.current is not bound:
                return False
            if type(key) is not str or type(seq) is not int or type(purpose) is not str:
                return False
            row = bound.get(key)
            if row is None or row.seq != seq or row.read is not True:
                return False
            return purpose == "read" or (purpose == "push" and row.push is True)

        return guard


def demo():
    from concurrent.futures import ThreadPoolExecutor
    from queue import Empty, Queue
    from eventlab.ingress import LiveInbox
    from eventlab.session import MailMessage, OwnerInput, Session, Source, terminal

    desk, box, receipts = DispatchDesk(), LiveInbox(), Queue()
    me, mail, group = OwnerInput(box), Source(box, "inbox"), Source(box, "group")

    def show(note):
        if terminal(note) is not True:
            return False
        receipts.put(note)
        return True

    def expect(kind):
        try:
            note = receipts.get(timeout=4)
        except Empty:
            raise TimeoutError(f"没有等到 {kind} 回执") from None
        if note.kind != kind:
            raise RuntimeError(f"应收到 {kind}，实际为 {note.kind}")
        return note

    def ask(turn, original=None):
        me.post(turn, "只查一次来信 派车单")
        expect("chat")
        note = expect("answer")
        delivered = isinstance(note, MailMessage) and note.mail_status == "current"
        if original is None:
            if delivered or "3 号口" in note.text or "7 号口" in note.text:
                raise RuntimeError("未通过核对却写出了派车单")
        elif not delivered or original not in note.text or "3 号口" in note.text:
            raise RuntimeError("没有收到新版原文")

    app = Session(box, track_mail=True, allow_once=True, check_mail=desk.bind(), receiver=show)
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(app.run, model=None, max_calls=0)
        try:
            me.post(1, "/停")
            expect("control")
            mail.post(*desk.issue("d71", "派车单，去 3 号口。", read=True, push=True))
            revised = desk.issue("d71", "派车单，去 7 号口。", read=True, push=False)
            print("派车台已改口，新信还在路上。", flush=True)
            ask(2)
            mail.post(*revised)
            print("新版已送入会话，本人重新查一次。", flush=True)
            ask(3, revised[2])

            delayed = desk.issue("d88", "请核对油卡。", read=True, push=True)
            desk.online = False
            print("派车台已离线，再查一次。随后恢复提醒，群聊仍在线。", flush=True)
            ask(4)
            me.post(5, "/开")
            expect("control")
            mail.post(*delayed)
            group.post("count", 1, "@我 请参加仓库盘点。")
        finally:
            box.close()
            stats = worker.result(timeout=4)

    alert = expect("push")
    if ("仓库盘点" not in alert.text or "油卡" in alert.text or not receipts.empty()
            or stats["received"] != 9 or stats["answers"] != 3
            or stats["alerts"] != 1 or stats["calls"] != 0):
        raise RuntimeError("请检查来信与群聊的实收")
    print("三次查件只在第二次收到原文。恢复后只收到群聊的盘点提醒。")
    return stats


def self_test():
    import unittest

    class HostTests(unittest.TestCase):
        def setUp(self):
            self.desk = DispatchDesk()
            self.guard = self.desk.bind()
            self.old = self.desk.issue("d71", "原单", read=True, push=True)

        def test_out_of_order_delivery(self):
            self.assertIs(self.guard("d71", 1, "push"), True)
            new = self.desk.issue("d71", "新单", read=True, push=False)
            self.assertIs(self.guard(*self.old[:2], "read"), False)
            self.assertIs(self.guard(*new[:2], "read"), True)
            self.assertIs(self.guard(*new[:2], "push"), False)
            self.assertEqual(self.desk.current["d71"], Access(2, True, False))

        def test_revoke_and_restore(self):
            self.desk.issue("d71", "", read=False, push=True)
            self.assertIs(self.guard("d71", 2, "read"), False)
            self.assertIs(self.guard("d71", 2, "push"), False)
            self.desk.issue("d71", "原单", read=True, push=True)
            self.assertIs(self.guard("d71", 1, "read"), False)
            self.assertIs(self.guard("d71", 3, "read"), True)

        def test_offline_and_switch(self):
            self.desk.online = False
            for purpose in ("read", "push"):
                self.assertIs(self.guard("d71", 1, purpose), False)
            self.desk.sign_in()
            self.desk.issue("d71", "原单", read=True, push=True)
            self.assertIs(self.guard("d71", 1, "read"), False)
            self.assertIs(self.desk.bind()("d71", 1, "read"), True)

        def test_only_exact_grants(self):
            self.desk.issue("other", "原单", read=1, push=True)
            self.desk.issue("manual", "原单", read=True, push=1)
            for request in [("other", 1, "read"), ("manual", 1, "push"), ("missing", 1, "read"),
                            ("d71", True, "push"), ("d71", 1, "invalidate")]:
                self.assertIs(self.guard(*request), False)
            self.assertIs(self.guard("d71", 1, "push"), True)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(HostTests)
    return unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        sys.exit(0 if self_test() else 1)
    if sys.argv[1:]:
        raise SystemExit("用法：checked_mail.py [--self-test]")
    demo()
