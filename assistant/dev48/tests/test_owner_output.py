"""Only synthetic inputs. No real provider or host writes."""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
import unittest

from eventlab import replay
from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.model import Reply
from eventlab.session import LiveInbox, MailMessage, OwnerInput, ReplyMessage, Session, Source
from eventlab.topics import FocusSession, FocusOwner, TopicReceipt


def route(n):
    return n.origin or (None, None)


def capture_sample(capture=True):
    box, writes = LiveInbox(), []
    a, b = OwnerInput(box, "east"), OwnerInput(box, "west")
    mail = Source(box, "inbox")
    mail.post("x", 1, "@我 封面木纹 W42")
    mail.post("y", 1, "@我 内芯棉纸 R78")
    a.post(1, "查来信 封面")
    b.post_once(1, "只查一次来信 内芯")
    box.close()
    app = Session(box, receiver=lambda n: writes.append(n) or True, track_mail=True,
                  allow_once=True, capture=capture)
    app.run(None, max_calls=0)
    return app, writes


class Routing(unittest.TestCase):
    def test_interleaved_same_number_and_legacy_replay(self):
        app, notes = capture_sample()
        live, plain = capture_sample(False)
        def fields(rows):
            return [(route(n), n.kind, n.text, getattr(n, "reference", None)) for n in rows]
        self.assertEqual(fields(notes), fields(plain))
        answers = [n for n in notes if n.kind == "answer"]
        self.assertEqual([(route(n), n.reference) for n in answers],
                         [(("east", 1), "R1"), (("west", 1), "R2")])
        self.assertTrue(all(isinstance(n, MailMessage) and n.admitted == 4 for n in answers))
        self.assertIn("W42", answers[0].text)
        self.assertIn("R78", answers[1].text)
        self.assertNotIn("east", answers[0].line())
        self.assertEqual([route(n) for n in notes if n.kind == "chat"], [("east", 1), ("west", 1)])
        _, info = replay.snapshot(app)
        self.assertTrue(all("owner_key" not in r and "answer_to" not in r and "input_seq" not in r for r in info["terminal"]))
        self.assertEqual((app.usage()["calls"], live.usage()["calls"]), (0, 0))

    def test_correction_after_callback_does_not_inherit_port(self):
        box, notes = LiveInbox(), []
        mail = Source(box, "inbox")
        mail.post("cover", 1, "@我 新封面 M82")
        OwnerInput(box, "left").post(1, "查来信 新封面")
        OwnerInput(box, "right").post(1, "查来信 新封面")

        # Admit the revision during the first confirmed write, with another read parked.
        def receive(n):
            notes.append(n)
            if n.kind == "answer" and route(n) == ("left", 1):
                mail.post("cover", 2, "改派他人。")
            if n.kind == "answer" and route(n) == ("right", 1):
                box.close()
            return True

        app = Session(box, track_mail=True, receiver=receive)
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(app.run, None, max_calls=0)
            try:
                future.result(timeout=4)
            finally:
                box.close()
        first, second = [n for n in notes if n.kind == "answer"]
        self.assertIn("M82", first.text)
        self.assertNotIn("M82", second.text)
        self.assertEqual(route(second), ("right", 1))
        correction, = [n for n in notes if n.kind == "push"]
        self.assertEqual((route(correction), correction.reference, correction.mail_status),
                         ((None, None), "R1", "unavailable"))
        self.assertNotIn("M82", correction.text)

    def test_once_while_muted_denied_read_and_untyped_input(self):
        box, notes, checks = LiveInbox(), [], []
        a, b = OwnerInput(box, "a"), OwnerInput(box, "b")
        a.post(1, "/停")
        mail = Source(box, "inbox")
        mail.post("m", 1, "@我 纹样 K73")
        mail.post("z", 1, "@我 碧玉 X19")
        a.post_once(2, "只查一次来信 纹样")
        b.post_once(2, "只查一次来信 碧玉")
        b.post(3, "查来信 纹样")
        box.post("chat", "untyped", 1, "只查一次来信 纹样")
        box.close()

        def permit(k, v, purpose):
            checks.append((k, v, purpose))
            return (k, v, purpose) == ("m", 1, "read")

        app = Session(box, receiver=lambda n: notes.append(n) or True, allow_once=True,
                      track_mail=True, check_mail=permit)
        app.run(None, max_calls=0)
        rows = [n for n in notes if n.kind == "answer"]
        self.assertEqual([route(n) for n in rows], [("a", 2), ("b", 2), ("b", 3), (None, None)])
        self.assertIn("K73", rows[0].text)
        self.assertTrue(all("K73" not in n.text for n in rows[1:]))
        self.assertTrue(all("X19" not in n.text for n in notes))
        self.assertFalse(app.state.mail_allowed)
        self.assertEqual(checks, [("m", 1, "read"), ("z", 1, "read")])

    def test_refused_write_cannot_acknowledge_read(self):
        box, offered = LiveInbox(), []
        Source(box, "inbox").post("m", 1, "@我 抽屉 N04")
        OwnerInput(box, "a").post(1, "查来信 抽屉")
        box.close()
        def refuse(n):
            offered.append(n)
            return n.kind != "answer"
        app = Session(box, receiver=refuse, track_mail=True)
        with self.assertRaises(OSError):
            app.run(None, max_calls=0)
        self.assertEqual((route(offered[-1]), offered[-1].reference), (("a", 1), "R1"))
        self.assertEqual(app.summary()["answers"], 0)
        self.assertFalse(app.state.changes.shown)

    def test_echo_draft_and_selected_revision(self):
        box, notes = LiveInbox(), []
        desk, other = OwnerInput(box, "desk"), OwnerInput(box, "other")
        desk.post(1, "起草 J21。")
        other.post(1, "起草 B51。")
        def receive(n):
            notes.append(n)
            if n.kind == "answer" and route(n) == ("desk", 1):
                desk.edit_line(2, "改答 1 调成 W12。")
                box.close()
            return True

        def reply(job):
            text = '{"action":"EDIT","text":"改稿"}' if getattr(job, "intent_only", False) else "初稿"
            return Reply(text, usage=(8, 3), finish_reason="stop")

        app = Session(box, receiver=receive, slots=2, conversation=True)
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(app.run, reply, max_calls=3)
            try:
                future.result(timeout=4)
            finally:
                box.close()
        echoes = [n for n in notes if n.kind == "chat"]
        self.assertEqual([route(n) for n in echoes], [("desk", 1), ("other", 1), ("desk", 2)])
        self.assertIn("W12", echoes[-1].text)
        self.assertFalse(any(isinstance(n, ReplyMessage) or hasattr(n, "answer_to") for n in echoes))
        self.assertCountEqual([route(n) for n in notes if isinstance(n, ReplyMessage)], [route(n) for n in echoes])
        self.assertEqual(app.usage()["calls"], 3)

    def test_work_and_topic_reads_retain_their_own_references(self):
        rows = {"f": dict(version=1, text="木盒 P91"), "r": dict(version=1, text="铜框 Q65", participants=["p"])}
        box = EventHub("p", {"press": Feed(rows.get, lambda p, k, v, op: p == "p")})
        a, b, inbox = FocusOwner(box, "a"), FocusOwner(box, "b"), Queue()
        app = FocusSession(box, receiver=lambda n: inbox.put(n) or True, allow_once=True)
        def send(fn, *args):
            fn(*args)
            return inbox.get(timeout=3)
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(app.run, None, max_calls=0)
            try:
                send(a.follow, 1, "press", "木盒")
                alert = send(box.port("press").notify, "f")
                self.assertEqual((alert.kind, alert.reference, route(alert)), ("push", "F1", (None, None)))
                for n, who in [(send(a.work, 2, "F1"), ("a", 2)),
                               (send(b.post_once, 2, "只查一次来信 F1"), ("b", 2)),
                               (send(a.post_once, 3, "只查一次来信 木盒"), ("a", 3))]:
                    self.assertIsInstance(n, TopicReceipt)
                    self.assertEqual((n.kind, n.reference, route(n)), ("answer", "F1", who))
                push = send(box.port("press").notify, "r")
                self.assertEqual((push.kind, route(push)), ("push", (None, None)))
                shown = send(b.work, 3, push.reference)
                self.assertIsInstance(shown, MailMessage)
                self.assertEqual((shown.reference, route(shown)), (push.reference, ("b", 3)))
            finally:
                box.close()
                future.result(timeout=4)


if __name__ == "__main__":
    unittest.main()
