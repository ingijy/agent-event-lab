"""Same interpreter and trial root as shift.py. No credentials or new files."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from runpy import run_path
from threading import Event
import unittest
from unittest.mock import Mock, patch

from eventlab.replay import snapshot, verify
from eventlab.session import terminal


trial = run_path(str(Path(__file__).with_name("shift.py")))
run = trial["run"]
env = run.__globals__


def exercise(**kwargs):
    with redirect_stdout(StringIO()) as output, redirect_stderr(StringIO()):
        session, totals = run(capture=True, **kwargs)
    events, info = snapshot(session)
    return totals, events, info, output.getvalue()


class Shift(unittest.TestCase):
    def test_one_switch(self):
        for allowed in (False, True):
            with self.subTest(allow_once=allowed):
                totals, events, info, output = exercise(allow_once=allowed)
                self.assertEqual((totals["received"], totals["calls"], totals["unanswered"]), (23, 0, 0))
                self.assertEqual([e.value for e in events if e.source == "control"],
                                 ["我在赶稿，先暂停邮件提醒，其他照常", "暂停所有提醒"])
                self.assertEqual([e.value for e in events if e.source == "device"], [None, 24, 3, 20, 2])
                self.assertEqual([e.code for e in events if e.source == "process"], [23])
                self.assertEqual([events[i-1].source for i, _ in info["process_status"]], ["process"])
                self.assertEqual([tag for _, tag in info["process_status"]], ["queued"])
                self.assertEqual([direct for _, direct in info["recipients"]], [False, True, True, True])
                self.assertEqual([a[2:] for a in info["mail_checks"]], [["read", True]] if allowed else [])
                writes = info["terminal"]
                self.assertEqual(output, "".join(f"{r['at']:6} ms  {r['label']}  {r['text']}\n" for r in writes))
                self.assertEqual(output.count("东架"), int(allowed))
                for word in ("西架", "桌布", "合照", "纸袋", "收回展板"):
                    self.assertNotIn(word, output)
                pushed = [r for r in writes if r["kind"] == "push"]
                self.assertEqual(len(pushed), 4)
                self.assertIn("南门", pushed[0]["text"])
                self.assertTrue(all(any(word in r["text"] for r in pushed[1:])
                                    for word in ("签到表", "退出码 23", "3张")))
                controls = [r for r in writes if r["kind"] == "control"]
                self.assertTrue(all(controls[0]["admitted"] < r["admitted"] < controls[1]["admitted"]
                                    for r in pushed[1:]))
                answers = [r for r in writes if r["kind"] == "answer"]
                self.assertEqual(len(answers), 7)
                terms = ("24张", "东架" if allowed else "未读取", "未读取", "暂停", "3张", "暂停所有提醒", "2张")
                for row, term in zip(answers, terms):
                    self.assertIn(term, row["text"])
                self.assertLess(answers[0]["printed_ns"], events[-1].at * 1_000_000)
                self.assertLess(answers[1]["printed_ns"], events[-1].at * 1_000_000)
                with self.assertRaises(ValueError):
                    verify(events, dict(info, process_status=[]))
                with self.assertRaises(ValueError):
                    verify(events, dict(info, terminal=writes[:-1]))

    def test_only_change_the_first_scope(self):
        with patch.dict(env, SCRIPT=((3, "/停"), *env["SCRIPT"][1:])):
            totals, _, info, output = exercise(allow_once=True)
        self.assertEqual((totals["alerts"], totals["received"], totals["answers"]), (1, 23, 7))
        self.assertEqual([status for _, status in info["process_status"]], ["muted"])
        self.assertNotIn("签到表", output)
        self.assertNotIn("退出码", output)
        self.assertIn("东架", output)  # explicit one-off still allowed in this opted-in session
        self.assertIn("2张", output)

    def test_only_change_recipients(self):
        changed = []
        for row in env["FEED"]:
            if row[1] == "信" and row[2] in ("badge", "notice"):
                row = (*row[:3], not row[3], row[4])
            changed.append(row)
        with patch.dict(env, FEED=changed):
            totals, events, _, output = exercise(allow_once=True)
        self.assertEqual(totals["alerts"], 4)
        self.assertEqual(output.count("西架"), 1)
        self.assertNotIn("东架", output)
        self.assertEqual([e.value for e in events if e.source == "control"],
                         ["我在赶稿，先暂停邮件提醒，其他照常", "暂停所有提醒"])

    def test_live_exits_and_drains_even_with_a_slow_check(self):
        # Delay the real fixed child until a keyboard command was acknowledged.
        # If the keyboard waits on the child this test fails in two seconds.
        received = Event()
        original = env["post_check"]

        def slow(box, valid):
            self.assertTrue(received.wait(2))
            return original(box, valid)

        def deliver(message):
            ok = terminal(message)
            if message.kind == "control":
                received.set()
            return ok

        keys = Mock()
        keys.receive.side_effect = deliver
        keys.poll.side_effect = ["来信 不能冒充适配器", "暂停邮件提醒", "退出"]
        with patch.dict(env, FEED=((0, "校验"),), keyboard=lambda: keys, post_check=slow):
            totals, events, info, output = exercise(live=True)
        self.assertEqual([e.source for e in events], ["device", "control", "process"])
        self.assertEqual([r["kind"] for r in info["terminal"]], ["control", "push"])
        self.assertEqual(totals["calls"], 0)
        self.assertIn("退出码 23", output)

    def test_cli_refuses_pipe_conflicting_modes_or_existing_directory(self):
        with patch.object(env["sys"].stdin, "isatty", return_value=False), redirect_stderr(StringIO()):
            for args in (["--shift-live"], ["--shift", "--shift-live"], ["--shift", "--save", "."]):
                with self.subTest(args=args), self.assertRaises(SystemExit) as exc:
                    trial["main"](args)
                self.assertEqual(exc.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
