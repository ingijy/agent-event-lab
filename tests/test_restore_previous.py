"""Black-box checks for restoring a standing reminder scope, offline."""

import unittest
from collections import deque
from itertools import product

from eventlab.owner import user_turn
from eventlab.session import LiveInbox, OwnerInput, Reply, Session, Source


REQUESTS = (
    "我开完会了，恢复之前的提醒设置吧",
    "帮我恢复原来的提醒范围",
    "恢复暂停前的提醒设置",
    "请恢复之前的提醒设置。",
    "恢复原来的提醒范围吧",
    "请帮我恢复暂停前的提醒设置。",
)
READ_ONLY = (
    "照常",
    "照常提醒吧",
    "我开完会了",
    "散会了。",
    "我已恢复之前的提醒设置。",
    "同事说帮我恢复原来的提醒范围",
    "“恢复暂停前的提醒设置”",
    "别帮我恢复原来的提醒范围",
    "我开完会了，先不要恢复之前的提醒设置。",
    "我希望以后能恢复暂停前的提醒设置。",
    "恢复暂停前的提醒设置，再打开所有提醒",
    "帮我恢复原来的提醒范围，顺便查一下来信。",
    "如果散会了，恢复之前的提醒设置吧",
    "等我开完会再恢复之前的提醒设置吧",
    "恢复暂停前的提醒设置？",
    "我开完会了，能帮我恢复原来的提醒范围吗",
)
METHODS = ("rule_first", "focus")
MAIL = "只提醒直接提到我的消息"
PLACE = "只提醒地点变更"
MUTE = "接下来1秒暂停所有提醒"
OLD = ("inbox", "a", 1, "@我 带走资料袋")
NEW = ("inbox", "b", 1, "@我 确认证件号")
NEXT = ("inbox", "c", 1, "@我 核对订单")
ROOM = ("organizer", "gate", 1, "东门")
LATE = ("organizer", "gate", 2, "西门")


class Timeline(LiveInbox):
    """Deliver each group together, advancing only the simulated clock."""

    def __init__(self, steps):
        super().__init__()
        self.steps = deque(steps)
        self.now = self.seq = 0
        self.owner = OwnerInput(self)

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            for future in active:
                future.result(timeout=5)
        elif self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, *batch = self.steps.popleft()
            for item in batch:
                if isinstance(item, str):
                    self.seq += 1
                    self.owner.post(self.seq, item)
                else:
                    Source(self, item[0]).post(*item[1:])
            if not self.steps:
                self.close()
        elif deadline is not None:
            if deadline <= self.now:
                raise AssertionError("Clock stalled")
            self.now = deadline


class RestorePreviousTests(unittest.TestCase):
    def observe(self, method, base, overlay, request, at=200):
        # Even with a request exactly at expiry (1100), take two snapshots.
        steps = (
            (0, *base, "/查"), (100, *overlay), (160, OLD),
            (at, *request, NEW), (at + 100, ROOM), (at + 200, "/查"),
            (1400, NEXT), (1500, LATE), (1600, "/查"),
        )
        notes = []

        def receive(note):
            notes.append(note)
            return True

        def offline(job):
            self.assertEqual(job.kind, "chat")
            return Reply("离线答复", finish_reason="stop")

        app = Session(Timeline(steps), method, window=40, receiver=receive)
        stats = app.run(offline, max_calls=1)
        self.assertEqual(stats["received"], sum(len(row) - 1 for row in steps))
        answers = {n.at: n.text for n in notes if n.kind == "answer"}
        settings = tuple(answers[t] for t in (0, at + 200, 1600))
        pushes = [(n.at, n.text) for n in notes if n.kind == "push"]
        return settings, pushes

    def test_explicit_owner_request_routes_to_control(self):
        for text in REQUESTS:
            with self.subTest(text=text):
                self.assertEqual(user_turn(text)[0], "control")

    def test_restore_latest_standing_scope_at_receiver(self):
        # Include an older scope so that restoring the first rule also fails.
        cases = (
            ((PLACE, MAIL), [NEW[-1], NEXT[-1]]),
            ((MAIL, PLACE), [ROOM[-1], LATE[-1]]),
            ((), [NEW[-1], ROOM[-1], NEXT[-1], LATE[-1]]),
            (("/停",), []),
        )
        for method, text, (base, expected) in product(METHODS, REQUESTS, cases):
            with self.subTest(method=method, text=text, base=base):
                settings, pushes = self.observe(method, base, (MUTE,), (text,))
                self.assertEqual(len(pushes), len(expected), pushes)
                for (at, body), token in zip(pushes, expected):
                    self.assertIn(token, body)
                    if token in (NEW[-1], ROOM[-1]):
                        self.assertLess(at, 1100)
                    else:
                        self.assertGreaterEqual(at, 1400)
                self.assertEqual(settings, (settings[0],) * 3)

    def test_no_current_timed_full_mute_preserves_scope_and_expiry(self):
        contexts = (
            (("/停",), (), 200),
            ((PLACE,), (), 200),
            ((PLACE,), ("接下来1秒" + MAIL,), 200),
            ((MAIL,), ("接下来1秒" + PLACE,), 200),
            (("/停",), ("接下来1秒恢复全部提醒",), 200),
            ((MAIL,), (MUTE,), 1100),
        )
        for method, (base, overlay, at) in product(METHODS, contexts):
            before = self.observe(method, base, overlay, (), at)
            for text in REQUESTS:
                with self.subTest(method=method, base=base, overlay=overlay, at=at, text=text):
                    self.assertEqual(self.observe(method, base, overlay, (text,), at), before)

    def test_ambiguous_owner_turn_or_external_message_cannot_resume(self):
        for method in METHODS:
            before = self.observe(method, (MAIL,), (MUTE,), ())
            self.assertEqual([body for _, body in before[1]], [NEXT[-1]])
            self.assertNotEqual(before[0][0], before[0][1])
            for item in (*READ_ONLY, *(("inbox", "request", 1, t) for t in REQUESTS)):
                with self.subTest(method=method, item=item):
                    if isinstance(item, str):
                        self.assertNotEqual(user_turn(item)[0], "control")
                    self.assertEqual(self.observe(method, (MAIL,), (MUTE,), (item,)), before)


if __name__ == "__main__":
    unittest.main()
