"""Real dispatcher threads, finite synthetic mail and blocked local replies only."""
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
import unittest

from eventlab.model import Reply
from eventlab.session import LiveInbox, MailMessage, OwnerInput, Session, Source


WATCHDOG = 10  # Deadlock guard in seconds. Only the order of events is scored.
QUESTIONS = ("给茶园取个名字。", "用一句话描写雪山。")
FIXED = "本地固定回答。"
ASK = "只查一次来信 木版"
CURRENT = "@我 木版交给石青，柜号 AX73"
BURST = 12


class ReadBoundaryInbox(LiveInbox):
    """Let a producer post after the request is consumed, before the read snapshot."""

    def __init__(self):
        super().__init__()
        self.reading = Event()
        self.posted = Event()
        self.requested = False

    def pop_due(self, at):
        event = super().pop_due(at)
        if event is not None and event.source == "chat" and event.value == ASK:
            self.requested = True
        return event

    def read_boundary(self):
        if self.requested:
            self.requested = False
            self.reading.set()
            if not self.posted.wait(WATCHDOG):
                raise AssertionError("producer did not finish the burst")
        return super().read_boundary()


class ConversationPressureTests(unittest.TestCase):
    def test_owner_reads_while_all_callbacks_are_busy(self):
        for slots in (1, 2):
            for mode in ("current", "reassigned", "refused"):
                with self.subTest(slots=slots, mode=mode):
                    self.exercise(slots, mode)

    def exercise(self, slots, mode):
        box = ReadBoundaryInbox()
        owner, mail = OwnerInput(box), Source(box, "inbox")
        entered, receipts = Queue(), Queue()
        release, finished = Event(), Event()
        checks, writes = [], []

        def blocked(job):
            entered.put((job.kind, job.events[0].value))
            try:
                if not release.wait(4 * WATCHDOG):
                    raise AssertionError("test did not release the callbacks")
                return Reply(FIXED, finish_reason="stop")
            finally:
                finished.set()

        def permit(key, seq, purpose):
            checks.append((key, seq, purpose))
            return mode != "refused"

        def receive(note):
            writes.append(note)
            if note.kind in ("control", "answer"):
                receipts.put(note)
            return True

        def before_release(kind, expected):
            note = receipts.get(timeout=WATCHDOG)
            self.assertFalse(release.is_set() or finished.is_set())
            self.assertEqual(note.kind, kind)
            self.assertIn(expected, note.text)
            return note

        app = Session(box, slots=slots, allow_once=True, track_mail=True,
                      check_mail=permit, receiver=receive)
        with ThreadPoolExecutor(1) as scheduler:
            task = scheduler.submit(app.run, blocked, max_calls=slots)
            try:
                for i, question in enumerate(QUESTIONS[:slots], 1):
                    owner.post(i, question)
                calls = [entered.get(timeout=WATCHDOG) for _ in range(slots)]
                self.assertCountEqual(calls, [("chat", q) for q in QUESTIONS[:slots]])
                owner.post(slots + 1, "/停")
                before_release("control", "暂停所有提醒")
                mail.post("block", 1, "@我 木版交给云松，柜号 BX19")
                mail.post("block", 2, CURRENT, issued=0)
                owner.post(slots + 2, ASK)
                self.assertTrue(box.reading.wait(WATCHDOG), "missing lookup boundary")
                # Put any late reassignment beyond the first eight-row batch.
                for i in range(BURST):
                    mail.post(f"other-{i}", 1, f"@我 印泥到库 CQ{i}", timeout=0)
                if mode == "reassigned":
                    mail.post("block", 3, "@陆川 木版转到南仓 DZ31", timeout=0)
                    mail.post("block", 2, CURRENT, issued=0, timeout=0)
                box.posted.set()
                answer = before_release("answer", CURRENT if mode == "current" else "未读取正文")
                # Keep the input open. Another arrival must not inherit read permission.
                mail.post("last", 1, "@我 砚台入库 EF25")
                for i, question in enumerate(("刚才那封有更新吗？", "查来信 木版"), slots + 3):
                    owner.post(i, question)
                    before_release("answer", "未读取正文")
                owner.post(slots + 5, "/查")
                status = before_release("answer", "已暂停所有提醒")
            finally:
                box.posted.set()
                release.set()
                box.close()
            result = task.result(timeout=WATCHDOG)

        expected = slots + 8 + BURST + (2 if mode == "reassigned" else 0)
        self.assertEqual((status.admitted, result["received"]), (expected, expected))
        self.assertTrue(box.status()["complete"])
        self.assertEqual((result["alerts"], result["answers"], result["calls"]), (0, 4 + slots, slots))
        self.assertEqual(result["visible"], len(writes))
        self.assertEqual([n.text for n in writes if n.label == "只读答复"], [FIXED] * slots)
        self.assertEqual(checks, [] if mode == "reassigned" else [("block", 2, "read")])
        allowed = [answer] if mode == "current" else []
        self.assertEqual([n for n in writes if isinstance(n, MailMessage)], allowed)
        if allowed:
            self.assertEqual(answer.mail_status, "current")
            self.assertEqual(answer.text.count(CURRENT), 1)
        for note in writes:
            self.assertNotRegex(note.line(), r"云松|BX19|印泥|CQ\d|陆川|南仓|DZ31|砚台|EF25")
            if note not in allowed:
                self.assertNotRegex(note.line(), r"石青|AX73|R\d")


if __name__ == "__main__":
    unittest.main()
