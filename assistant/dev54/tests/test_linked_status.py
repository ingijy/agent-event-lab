"""Explicit first reads must not widen the audience or resurrect old status."""
import unittest
from eventlab.hub import EventHub, Feed
from eventlab.session import Session


class LinkedStatus(unittest.TestCase):
    def setUp(self):
        self.access = {"read", "push", "status"}
        self.current = dict(v=2, flag="ok", private="not an instruction")
        self.source_reads = []
        self.item = dict(version=1, participants="owner", text="签收零件",
                         requires=[("intake", "order")])
        self.messages = []

        def read(key):
            self.source_reads.append(key)
            return self.current

        def grant(person, key, version, purpose):
            self.assertEqual(person, "owner")
            self.assertEqual(key, "order")
            return purpose in self.access

        self.source = Feed(read, grant, columns={"version": "v", "state": "flag"},
                           states={"ok": "done", "pending": "open", "lost": "unverified"})
        self.task = Feed(lambda k: self.item, grant)

    def launch(self, links=(("desk", "intake"),)):
        self.box = EventHub("owner", {"intake": self.source, "desk": self.task, "other": self.task},
                            status_links=links)
        self.s = Session(self.box, track_mail=True, receiver=lambda n: self.messages.append(n) is None)
        self.port = self.box.port("desk")

    def finish(self):
        self.box.close()
        summary = self.s.run(None, max_calls=0)
        self.assertEqual(summary["alerts"], len(self.messages))
        self.assertEqual(summary["calls"], 0)
        self.assertNotIn("not an instruction", str(self.messages))
        return [n.text for n in self.messages]

    def test_explicit_link_does_not_publish_a_fact_to_other_feeds(self):
        self.access.remove("read")
        self.launch()
        self.assertEqual(self.port.notify("order")[0].status, "active")
        n = len(self.source_reads)
        self.assertEqual(self.box.port("other").refresh(["order"])[0].issue, "unconfirmed")
        self.assertEqual(n, len(self.source_reads))
        result = self.finish()
        self.assertEqual(len(result), 1)
        self.assertIn("签收零件", result[0])
        self.assertEqual(set(self.source_reads), {"order"})

    def test_default_no_lookup_and_late_report_still_works(self):
        self.launch(())
        self.assertEqual(self.port.notify("order")[0].issue, "unconfirmed")
        self.assertEqual(self.source_reads, [])
        self.box.port("intake").notify("order")
        self.assertEqual(len(self.finish()), 1)

    def test_no_child_access_or_not_mine(self):
        self.launch()
        self.access = {"status"}
        self.port.notify("order")
        self.item.update(version=2, participants="other")
        self.access.add("push")
        self.port.notify("order")
        self.assertEqual(self.finish(), [])
        self.assertEqual(self.source_reads, [])

    def test_conflict_or_newer_unusable_fact_prevents_rollback(self):
        for case in ("conflict", "lost", "denied"):
            with self.subTest(case=case):
                self.current.update(v=2, flag="ok")
                self.launch()
                self.port.notify("order")
                if case == "conflict":
                    self.current.update(flag="pending")
                else:
                    self.current.update(v=3)
                    if case == "lost":
                        self.current.update(flag="lost")
                    else:
                        self.access.remove("status")
                self.port.notify("order")
                self.current.update(v=2, flag="ok")
                self.access.add("status")
                self.assertIn(self.port.notify("order")[0].issue, ("rollback", "conflict"))
                self.assertEqual(self.finish(), [])

    def test_pending_first_then_done_and_repeated_hints(self):
        self.current.update(flag="pending")
        self.launch()
        # Intake only signals whether an action is active. The waiting
        # state is private to the authorized owner.
        self.assertEqual(self.port.notify("order")[0].status, "inactive")
        self.current.update(v=3, flag="ok")
        self.box.port("intake").notify("order")
        self.port.notify("order")
        self.assertEqual(len(self.finish()), 1)

    def test_explicit_parent_must_still_be_updated(self):
        self.launch()
        self.box.port("intake").notify("order")
        self.current.update(v=3)
        self.assertEqual(self.port.notify("order")[0].issue, "unconfirmed")
        self.assertEqual(self.finish(), [])

    def test_authority_and_version_must_survive_until_display(self):
        for case in ("status", "change"):
            with self.subTest(case=case):
                self.access.add("status")
                self.launch()
                self.port.refresh(["order"])
                if case == "status":
                    self.access.remove("status")
                else:
                    self.current.update(v=3)
                self.assertEqual(self.finish(), [])

    def test_reject_ambiguous_or_overbroad_links(self):
        for bad in (["ab"], [("a", "a")], [("a", "none")], [("b", "a")], [(1, "b")]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                EventHub("me", {"a": self.task, "b": self.source}, status_links=bad)
