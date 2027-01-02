"""Two independent, already admitted questions. No real service or output channel."""
import unittest
from threading import Barrier, Event, Lock
from time import perf_counter_ns

from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.session import Session


class Declined(OSError):
    """Explicit test-only owner refusal, distinct from an absent receipt."""


def trial(case, *, slots=2, meter=True, session=Session):
    if case not in ("normal", "false", "lost", "declined", "bug") or slots not in (1, 2):
        raise ValueError("invalid trial")
    origin = perf_counter_ns()
    box = LiveInbox()
    owner = OwnerInput(box)
    owner.post(1, "给木刻展取个标题。")
    owner.post(2, "另给自行车保养册取个书名。")
    box.close()
    ledger, attempts, screen, confirmed = [], [], [], []
    first_attempt, lock = Event(), Lock()
    both = Barrier(2, timeout=5) if slots == 2 else None

    def provider(job):
        n = job.events[0].seq
        row = dict(seq=n, start_ns=perf_counter_ns()-origin)
        with lock:
            ledger.append(row)
        if both:
            both.wait()  # Neither call can finish until both have entered the provider.
        if n == 2 and not first_attempt.wait(5):
            raise AssertionError("missing first attempt")
        usage = (8, n+1) if n == 1 or meter else None
        reply = Reply(("木纹四季", "骑行养护手册")[n-1], usage=usage, finish_reason="stop")
        row.update(usage=usage, end_ns=perf_counter_ns()-origin)
        return reply

    def receive(note):
        if note.kind != "answer":
            return True
        n = note.answer_to
        attempts.append(dict(seq=n, at_ns=perf_counter_ns()-origin))
        if n == 1:
            first_attempt.set()
            if case == "false":
                return False
            if case == "bug":
                raise ValueError("application fault")
            if case == "declined":
                raise Declined()
        screen.append((n, note.text))
        if n == 1 and case == "lost":
            raise TimeoutError("write completed, receipt lost")
        confirmed.append(n)
        return True

    app = session(box, receiver=receive, slots=slots, on_chat_limit="report")
    error = None
    try:
        app.run(provider, max_calls=2)
    except (OSError, ValueError) as exc:
        error = type(exc).__name__
    ledger.sort(key=lambda entry: entry["seq"])
    overlap = len(ledger) == 2 and max(r["start_ns"] for r in ledger) < min(r["end_ns"] for r in ledger)
    known = [r["usage"] for r in ledger if r["usage"] is not None]
    bill = dict(calls=len(ledger), unknown=len(ledger)-len(known),
                known_input=sum(i for i, _ in known), known_output=sum(o for _, o in known),
                total=sum(map(sum, known)) if len(known) == len(ledger) else None)
    return dict(case=case, session=session.__name__, slots=slots, meter=meter, error=error,
                attempts=attempts, screen=screen, confirmed=confirmed,
                overlap=overlap, provider=ledger, bill=bill, usage=app.usage(),
                summary=app.summary(), ingress=box.status())


class FailedDelivery(unittest.TestCase):
    def test_join_and_charge_without_publishing(self):
        for case, error in (("normal", None), ("false", "OSError"), ("lost", "TimeoutError"),
                            ("declined", "Declined"), ("bug", "ValueError")):
            for billed in (False, True):
                with self.subTest(case=case, billed=billed):
                    out = trial(case, meter=billed)
                    self.assertEqual(out["error"], error)
                    self.assertTrue(out["overlap"])
                    self.assertEqual(out["usage"], dict(out["bill"], cancelled=0))
                    self.assertEqual(out["usage"]["total"], 21 if billed else None)
                    self.assertEqual(len(out["confirmed"]), 2 if not error else 0)
                    self.assertEqual(len(out["attempts"]), 2 if not error else 1)
                    self.assertEqual(len(out["screen"]), 2 if not error else int(case=="lost"))

    def test_no_charge_for_unstarted_question(self):
        out = trial("false", slots=1)
        self.assertEqual(len(out["attempts"]), 1)
        self.assertEqual(out["usage"]["total"], 10)
        self.assertEqual(out["summary"]["answers"], 0)

    def test_early_failure_cannot_hide_a_started_request(self):
        box = LiveInbox()
        owner = OwnerInput(box)
        owner.post(1, "请推荐一条参观路线")
        writes = []

        def provider(job):
            owner.post(2, "/停")
            box.close()
            return Reply("中庭", usage=(9, 3))

        def receiver(note):
            if note.kind == "control":
                raise OSError("unconfirmed control")
            writes.append(note.kind)
            return True

        app = Session(box, receiver=receiver)
        with self.assertRaisesRegex(OSError, "unconfirmed control"):
            app.run(provider)
        self.assertNotIn("answer", writes)
        self.assertEqual(app.usage()["total"], 12)
        self.assertEqual(len(app.out["calls"]), 1)
