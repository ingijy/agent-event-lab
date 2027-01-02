"""What a recipient actually learned must survive, independently of future permissions."""
import unittest

from eventlab.replay import snapshot, verify
from eventlab.session import Mailboxes, OwnerInput, Session


class MailboxClock(Mailboxes):
    def __init__(self, events, blocked=()):
        self.now = self.turn = self.index = 0
        self.steps, self.checks = events, []
        def host(account):
            def check(key, revision, purpose):
                tag = (account, revision, purpose)
                self.checks.append(tag)
                return tag not in blocked
            return check
        super().__init__({name: host(name) for name in ("hall", "counter")}, explicit_recipients=True)
        self.owner = OwnerInput(self)

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active or self.due(self.now):
            raise AssertionError("Unexpected work")
        end = self.index == len(self.steps)
        if end:
            self.close()
        if deadline is not None and (end or deadline < self.steps[self.index][0]):
            if deadline <= self.now:
                raise AssertionError("No progress")
            self.now = deadline
        elif not end:
            self.now, post = self.steps[self.index]
            self.index += 1
            if isinstance(post, str):
                self.turn += 1
                self.owner.post(self.turn, post)
            else:
                account, revision, body, direct = post
                self.mailbox(account).post("card", revision, body, direct=direct)


def send(num, body, *, direct=True, account="hall"):
    return account, num, body, direct


TASK = "请把包裹留在西柜。"
END = "包裹已经取走，你无需处理。"
CANCEL = "撤回上一条交接指令。"
ONCE = "只查一次来信 包裹"


class DeliveryTests(unittest.TestCase):
    def collect(self, events, blocked=()):
        box = MailboxClock(events, blocked)
        receipts = []
        session = Session(box, method="focus", track_mail=True, capture=True, allow_once=True,
                          receiver=lambda note: receipts.append(note) is None)
        final = session.run(None, max_calls=0)
        self.assertEqual(verify(*snapshot(session)), final)
        return [n.text for n in receipts if n.kind == "push"], [n.text for n in receipts if n.kind == "answer"], box.checks

    def test_one_time_read_is_a_receipt_but_cannot_authorize_a_push(self):
        rows = [(0, "/停"), (10, send(1, TASK)), (20, ONCE), (35, "查来信 包裹"),
                (50, "/开"), (130, send(2, END))]
        for allow in (True, False):
            blocked = () if allow else (("hall", 2, "push"),)
            notices, answers, checks = self.collect(rows, blocked)
            self.assertIn(TASK, answers[0])
            self.assertIn("未读取正文", answers[1])
            self.assertEqual(checks, [("hall", 1, "read"), ("hall", 2, "push")])
            self.assertEqual(notices, ["来信 R2 · " + END] if allow else [])

    def test_muted_update_is_not_a_delivery_or_a_deferred_push(self):
        rows = [(0, send(1, TASK)), (300, "/停"), (400, send(2, END)), (500, "/开")]
        notices, _, _ = self.collect(rows)
        self.assertEqual(notices, ["来信 R1 · " + TASK])
        notices, _, _ = self.collect(rows + [(850, send(3, END))])
        self.assertEqual(notices, ["来信 R1 · " + TASK, "来信 R3 · " + END])

    def test_receipt_of_end_or_no_open_action_suppresses_next_retraction(self):
        for first in (END, "包裹已签收，无需回复。", "包裹编号仅供参考。"):
            rows = [(0, "/停"), (50, send(1, first)), (100, ONCE), (200, "/开"), (300, send(2, CANCEL))]
            notices, answers, _ = self.collect(rows)
            self.assertIn(first, answers[0])
            self.assertEqual(notices, [])
        self.assertEqual(self.collect([(0, send(1, CANCEL))])[0], ["来信 R1 · " + CANCEL])

    def test_same_subject_key_on_another_account_is_independent(self):
        rows = [(0, "/停"), (10, send(1, TASK)), (20, ONCE),
                (40, send(1, "包裹仅供参考。", account="counter")), (50, "/开"),
                (100, send(2, END, account="counter")), (120, send(2, END))]
        notices, _, checks = self.collect(rows)
        self.assertEqual(notices, ["来信 R4 · " + END])
        self.assertEqual(checks, [("hall", 1, "read"), ("hall", 2, "push")])

    def test_successful_invalidation_also_settles_the_action(self):
        rows = [(0, send(1, TASK)), (350, send(2, "内部处理", direct=False)), (700, send(3, CANCEL))]
        notices, _, checks = self.collect(rows)
        self.assertEqual(len(notices), 2)
        self.assertIn("R1", notices[1])
        self.assertNotIn("内部处理", notices[1])
        self.assertEqual(checks, [("hall", 1, "push"), ("hall", 2, "invalidate")])

    def test_do_not_transfer_a_copy_to_a_new_personal_assignment(self):
        for other in ("统计人员不变，", "小谷仅抄送。", "仍由原经办人负责录入。", ""):
            task = other + "封箱改派给你。"
            for prior in ([], [(0, send(1, "只抄送，封箱由小齐负责。"))]):
                notices, _, _ = self.collect(prior + [(500, send(2, task))])
                self.assertEqual(len(notices), 1)
                self.assertTrue(notices[0].endswith(task))

    def test_info_only_scope_does_not_erase_a_pending_action(self):
        for revision in ("你仍仅抄送。", "依旧按原分工。", "包装人员不变。"):
            before = [(0, send(1, "你仅抄送，封装由小齐负责。"))]
            self.assertFalse(self.collect(before + [(300, send(2, revision))])[0])
        for phrase in ("仅供参考，请你把标签贴好。", "标签仅供参考。封箱交由你。"):
            self.assertEqual(len(self.collect([(0, send(1, phrase))])[0]), 1)
