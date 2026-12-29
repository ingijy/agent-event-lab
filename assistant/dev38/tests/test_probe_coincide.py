"""同刻温度答复与到期提醒。只替换时钟，用实际 Session 接收器核对写出。"""
import unittest

from eventlab.domain import Event
from eventlab.runtime import ReplayInput
from eventlab.session import Session


METHODS = ("rule_first", "focus")
ASK = "探头温度正常吗？"
SETTINGS = "现在的提醒设置是什么？"


class Clock(ReplayInput):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if active:
            raise AssertionError("本组不调用模型")
        if self.live():
            arrival = self.events[self.index].at
            deadline = arrival if deadline is None else min(arrival, deadline)
        if deadline is not None:
            if deadline <= self.now:
                raise AssertionError("逻辑时钟未前进")
            self.now = deadline


def sample(at, value):
    return Event(at, "probe", "case", at + 1, str(value))


def hot(start=0, last=310):
    # 第三次越线在 +100 ms，观察到 +350 ms。末次采样与第三次的值不同。
    return [sample(start + t, value) for t, value in
            ((0, 32), (50, 34), (100, 36), (170, 35), (240, 34), (last, 37))]


def question(at, text=ASK, seq=1):
    return Event(at, "chat", "me", seq, text)


class ProbeCoincideTests(unittest.TestCase):
    def receive(self, method, events):
        notes = []
        source = Clock(sorted(events, key=lambda e: e.at))
        session = Session(source, method, receiver=lambda note: notes.append(note) is None)
        result = session.run(None, max_calls=0)
        self.assertEqual((result["received"], result["visible"], result["calls"]),
                         (len(events), len(notes), 0))
        answers = [(n.at, n.text) for n in notes if n.kind == "answer"]
        pushes = [(n.at, n.text) for n in notes if n.kind == "push"]
        self.assertEqual((result["answers"], result["alerts"]), (len(answers), len(pushes)))
        return answers, pushes

    def assert_hot(self, messages, at=350, issued=310):
        self.assertEqual([t for t, _ in messages], [at])
        text = messages[0][1]
        self.assertIn("曾连续三次", text)
        self.assertIn(f"37.0 ℃（{issued} ms）", text)
        self.assertIn("告警尚未解除", text)
        self.assertIn("29 ℃", text)
        self.assertNotIn("当前温度未知", text)

    def test_answer_covers_only_the_same_tick(self):
        for method in METHODS:
            for at in (349, 350, 351):
                with self.subTest(method=method, at=at):
                    answers, pushes = self.receive(method, hot() + [question(at)])
                    self.assert_hot(answers, at)
                    if at == 350:
                        self.assertEqual(pushes, [])
                    else:
                        self.assert_hot(pushes)

    def test_freshness_boundary(self):
        for method in METHODS:
            for last in (250, 249):
                with self.subTest(method=method, last=last):
                    answers, pushes = self.receive(method, hot(last=last) + [question(350)])
                    if last == 250:  # 恰好 100 ms 仍然有效。
                        self.assert_hot(answers, issued=last)
                    else:
                        self.assertEqual([t for t, _ in answers], [350])
                        self.assertIn("当前温度未知", answers[0][1])
                        self.assertNotIn("37.0 ℃", answers[0][1])
                    self.assertEqual(pushes, [])

    def test_settings_answer_cannot_cover_temperature(self):
        for method in METHODS:
            with self.subTest(method=method):
                answers, pushes = self.receive(method, hot() + [question(350, SETTINGS)])
                self.assertEqual([t for t, _ in answers], [350])
                self.assertIn("提醒", answers[0][1])
                self.assert_hot(pushes)

    def test_two_questions_and_an_unrelated_due_letter(self):
        mail = Event(150, "inbox", "proof", 1, "@我 请核对新样张。")
        events = hot() + [mail, question(350, SETTINGS), question(350, ASK, 2)]
        for method in METHODS:
            with self.subTest(method=method):
                answers, pushes = self.receive(method, events)
                self.assertEqual([t for t, _ in answers], [350, 350])
                self.assertIn("提醒", answers[0][1])
                self.assert_hot(answers[1:])
                self.assertEqual(pushes, [(350, mail.value)])

    def test_recovery_rearms_the_next_round(self):
        events = hot() + [question(350), sample(390, 29)] + hot(start=420)
        for method in METHODS:
            with self.subTest(method=method):
                answers, pushes = self.receive(method, events)
                self.assert_hot(answers)
                self.assert_hot(pushes, at=770, issued=730)

    def test_unconfirmed_answer_is_not_a_successful_delivery(self):
        for method in METHODS:
            with self.subTest(method=method):
                attempted = []

                def refuse_answer(note):
                    attempted.append(note.kind)
                    return note.kind != "answer"

                session = Session(Clock(hot() + [question(350)]), method, receiver=refuse_answer)
                with self.assertRaises(OSError):
                    session.run(None, max_calls=0)
                self.assertEqual(attempted.count("answer"), 1)
                self.assertEqual(session.summary()["answers"], 0)


if __name__ == "__main__":
    unittest.main()
