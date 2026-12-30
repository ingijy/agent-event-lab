"""One unchanged alert can acquire an earlier deadline while the desk is asleep."""
from concurrent.futures import Future, wait, FIRST_COMPLETED
from unittest import TestCase
from unittest.mock import patch

from eventlab.hub import EventHub, Feed, Watch
from eventlab.ingress import LiveInbox


class TimerWake(TestCase):
    def test_before_wait_unchanged_and_earlier_only(self):
        for original in (None, 40000):
            for new in (30000, 50000):
                with self.subTest(original=original, new=new):
                    rows = {"one": dict(version=1, value=2, until=original)}
                    hub = EventHub("viewer", {"probe":Feed(rows.get, lambda *args:True)},
                                   watches={"probe": Watch("<", 9, "余量")})
                    port = hub.port("probe")
                    port.notify("one")
                    hub.pop_due(hub.clock())
                    self.assertIsNone(hub.pop_due(hub.clock()))
                    observed = []
                    base = LiveInbox.pause

                    def before_sleep(box, active, due, **options):
                        # Host updates after deadline selection, before wait().
                        rows["one"] = dict(version=2, value=3, until=new)
                        self.assertEqual(port.notify("one")[0].status, "unchanged")
                        return base(box, active, due, **options)

                    def sample(waiters, due, clock):
                        observed.append((due, bool(wait(waiters, timeout=0, return_when=FIRST_COMPLETED).done)))

                    with patch.object(LiveInbox, "pause", before_sleep), patch("eventlab.ingress.wait_for_work", sample):
                        hub.pause({Future():object()}, None)
                    self.assertEqual(observed, [(original, original is None or new < original)])
                    self.assertEqual(hub.deadline(), new)
                    self.assertEqual(hub.status()["accepted"], 1)
                    self.assertIsNone(hub._sleeping)
                    hub.close()

    def test_close_in_wait_gap_leaves_no_pending_future(self):
        hub = EventHub("me", {"a":Feed({}.get, lambda *args:False)})
        base = LiveInbox.pause
        def before(box, active, due, **options):
            box.close()
            return base(box, active, due, **options)
        with patch.object(LiveInbox, "pause", before), patch("eventlab.ingress.wait_for_work") as pause:
            hub.pause({}, None)
        self.assertEqual(pause.call_args.args[0], [])
