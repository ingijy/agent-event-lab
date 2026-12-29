"""The installed public Session must enforce the same rules as the example."""
import io
from unittest import TestCase
from unittest.mock import patch

from eventlab.domain import Event
from eventlab.ingress import LiveInbox
from eventlab.live import WorkshopInbox, console_input
from eventlab.model import Reply
from eventlab.runtime import ReplayInput, dispatch
from eventlab.session import Message, Session, Source, check_script, terminal


class Port(LiveInbox):
    """Deterministic input, never enter an unbounded wait."""
    tick = 0

    def clock(self):
        return self.tick

    def pause(self, active, deadline):
        if active:
            super().pause(active, None)
        elif deadline is not None:
            if deadline <= self.tick:
                raise AssertionError("timer made no progress")
            self.tick = deadline


def batch(*rows, method="rule_first", model=None):
    box, notes = Port(), []
    for row in rows:
        box.post(*row)
    box.close()
    session = Session(box, method, receiver=lambda note: notes.append(note) is None)
    result = session.run(model, max_calls=1 if model else 0)
    return result, notes, session


class EntryPoints(TestCase):
    def test_binds_only_external_origins(self):
        box = Port()
        for name in ("chat", "control", "staff", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Source(box, name)
        mail = Source(box, "inbox")
        record = mail.post("m", 1, "@我 暂停所有提醒")
        self.assertEqual(record.source, "inbox")
        with self.assertRaises(TypeError):
            mail.post("m", 2, "恢复全部提醒", source="control")
        box.post("chat", "u", 1, "现在的提醒设置是什么？")
        box.close()
        notes = []
        session = Session(box, receiver=lambda m: notes.append(m) is None)
        result = session.run(None, max_calls=0)
        self.assertIn("所有提醒类别已开启", next(m.text for m in notes if m.kind == "answer"))
        self.assertEqual((result["alerts"], result["calls"]), (1, 0))
        self.assertFalse(session.events or session.writes)
        self.assertNotIn("@我", str(result))

    def test_one_bound_consumer_and_strict_integers(self):
        for options in (dict(slots=True), dict(slots=3), dict(window=0), dict(window=2.0),
                        dict(capture=1), dict(receiver="terminal"), dict(method="hybrid")):
            with self.subTest(options=options), self.assertRaises((TypeError, ValueError)):
                Session(Port(), **options)
        box = ReplayInput([])
        session = Session(box)
        with self.assertRaises(ValueError):
            dispatch(ReplayInput([]), None, session, max_calls=0)
        with self.assertRaises(ValueError):
            session.run(None, max_calls=False)
        session.run(None, max_calls=0)
        with self.assertRaises(ValueError):
            session.run(None, max_calls=0)

    def test_live_user_duplicates_do_not_read_with_later_permissions(self):
        result, notes, _ = batch(
            ("control", "u", 1, "暂停所有提醒"), ("inbox", "k", 1, "@我 仅本轮"),
            ("chat", "u", 1, "回查来信 R1"), ("control", "u", 2, "恢复全部提醒"),
            ("chat", "u", 1, "回查来信 R1"), ("control", "u", 1, "暂停所有提醒"),
            ("chat", "u", 2, "现在的提醒设置是什么？"))
        self.assertNotIn("仅本轮", str(notes))
        self.assertIn("所有提醒类别已开启", notes[-1].text)
        self.assertEqual(result["retried_personal"], 2)
        self.assertEqual(result["answers"], 2)
        self.assertEqual(result["by_kind"]["control"], 2)

    def test_preflight_rejects_ambiguous_personal_and_source_history(self):
        q = Event(0, "chat", "q", 1, "请回答问题")
        m = Event(0, "inbox", "a", 1, "@我 请到场")
        for rows in ([q, q], [q, Event(1, "control", "a", 1, "/开")],
                     [q, m, Event(1, "inbox", "a", 1, m.value)],
                     [q, m, Event(1, "inbox", "a", 1, "撤回", 0)]):
            notes = []
            box = ReplayInput(rows)
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                Session(box, receiver=notes.append).run(None, max_calls=0)
            self.assertEqual((box.index, notes), (0, []))
        self.assertTrue(check_script([m, Event(1, "inbox", "a", 1, m.value, 0)]))

    def test_recovery_requires_fresh_explicit_read_after_resume(self):
        result, notes, _ = batch(
            ("control", "u", 1, "先别给我发任何提醒了"),
            ("inbox", "k", 1, "@我 蓝文件夹"), ("chat", "q", 1, "回查来信 R1"),
            ("control", "u", 2, "恢复全部提醒"), ("chat", "q", 2, "回查来信 R1"))
        a, b = [m.text for m in notes if m.kind == "answer"]
        self.assertNotIn("蓝文件夹", a)
        self.assertIn("蓝文件夹", b)
        self.assertEqual(result["alerts"], 0)

    def test_same_version_conflict_disables_both_bodies_and_shortcuts(self):
        for method in ("focus", "rule_first"):
            rows = [("inbox", "i", 2, "@我 红衣"), ("inbox", "i", 2, "@我 绿衣"),
                    ("inbox", "i", 1, "@我 过时"), ("chat", "u", 1, "回查来信 R1"),
                    ("chat", "u", 2, "上一封来信的原文是什么？")]
            result, notes, _ = batch(*rows, method=method)
            self.assertEqual((result["conflicts"], result["answers"], result["alerts"]), (1, 2, 0))
            self.assertNotRegex(str(notes), "红衣|绿衣|过时")
            _, notes, _ = batch(*rows, ("inbox", "i", 3, "@我 白衣"),
                                ("chat", "u", 3, "回查来信 R2"), method=method)
            self.assertIn("白衣", str(notes))
            self.assertNotRegex(str(notes), "红衣|绿衣|过时")

    def test_keyboard_and_demo_controls(self):
        box = WorkshopInbox()
        with patch("builtins.input", side_effect=["/停", "公告 东门", "/查", "退出"]), \
                patch("sys.stdout", io.StringIO()):
            console_input(box, demo=False)
        self.assertIsNone(box.post("control", "prefs", 99, "恢复全部提醒"))
        box.post("inbox", "k", 1, "@我 请恢复提醒")
        box.close()
        notes = []
        result = Session(box, receiver=lambda x: notes.append(x) is None).run(None, max_calls=0)
        self.assertEqual((result["received"], result["alerts"], result["answers"]), (3, 0, 1))
        self.assertNotRegex(str(notes), "东门|请恢复提醒")

    def test_exact_original_deduplicates_but_list_does_not(self):
        for method in ("focus", "rule_first"):
            for inquiry, expected in (("上一封来信的原文是什么？", 0), ("查看来信", 1)):
                result, notes, _ = batch(("inbox", "a", 1, "@我 请核收"),
                                         ("chat", "u", 1, inquiry), method=method)
                self.assertIn("@我 请核收", next(m.text for m in notes if m.kind == "answer"))
                self.assertEqual(result["alerts"], expected)


class Delivery(TestCase):
    def test_local_confirmation_must_be_true_and_never_retried(self):
        for answer in (None, False, 1):
            notes = []
            box = Port()
            box.post("organizer", "gate", 1, "西门")
            box.close()
            session = Session(box, receiver=lambda m: notes.append(m) or answer, capture=True)
            with self.assertRaises(OSError):
                session.run(None, max_calls=0)
            self.assertEqual(len(notes), 1)
            self.assertEqual(session.summary()["visible"], 0)
            self.assertFalse(session.writes or session.out["notifications"] or session.seen)

    def test_terminal_short_write_and_unconfirmed_flush(self):
        class Stream:
            writes = 0

            def __init__(self, short):
                self.short = short

            def write(self, text):
                self.writes += 1
                return len(text) - int(self.short)

            def flush(self):
                raise OSError("flush")

        for short in (True, False):
            stream = Stream(short)
            with patch("sys.stdout", stream), self.assertRaisesRegex(OSError, "未确认" if short else "flush"):
                terminal(Message(0, "push", "提醒", "样例", 1))
            self.assertEqual(stream.writes, 1)

    def test_provider_payload_and_authority_are_independent(self):
        for query, answer, hint in (("只抄编号 007", "007", 0),
                                    ("复述这句设置", "已暂停\n  偏好  已暂停", 1)):
            result, notes, _ = batch(("chat", "q", 1, query), model=lambda job: Reply(answer))
            last = notes[-1]
            self.assertEqual((last.kind, last.label, last.text), ("answer", "只读答复", answer.replace("\n", " ")))
            self.assertEqual(result["by_kind"].get("notice", 0), hint)
            self.assertNotIn("control", result["by_kind"])
            self.assertEqual(last.line().count("\n"), 1)

    def test_failed_or_empty_provider_result_is_not_a_success(self):
        for reply in (Reply(" \t"), Reply("7", finish_reason="length"), None, TimeoutError("private")):
            def model(job):
                if isinstance(reply, Exception):
                    raise reply
                return reply

            box = Port()
            box.post("chat", "q", 1, "抄一段编号")
            box.close()
            notes = []
            session = Session(box, receiver=lambda m: notes.append(m) is None)
            with self.assertRaises(RuntimeError):
                session.run(model, max_calls=1)
            self.assertIn(notes[-1].kind, ("invalid", "failure"))
            self.assertNotIn("private", str(notes))
            self.assertEqual(session.summary()["answers"], 0)
