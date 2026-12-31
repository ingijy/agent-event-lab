"""The owner's permission to see an incident is not blanket access to a rule."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
import unittest

from eventlab.hub import EventHub, Feed, Watch
from eventlab.topics import FocusOwner, FocusSession


@contextmanager
def desk(route="notify", *, options=None, gate=True, scoped=True):
    row = dict(version=1, value=234)
    grants = {"read", "status", "invalidate", "push"}
    gate_ok = [True]
    writes, log, locked = Queue(), [], []

    def permit(person, key, version, purpose):
        return (person, key, version) == ("me", "unit", row["version"]) and purpose in grants

    def receive(note):
        log.append((note.text, tuple(locked)))
        writes.put(note)
        return True

    @contextmanager
    def live(access):
        locked.append(access)
        try:
            if callable(gate_ok[0]):
                gate_ok[0]()
            yield gate_ok[0] is not False
        finally:
            locked.pop()

    box = EventHub("me", {"press": Feed(lambda k:dict(row), permit)},
                   watches={"press": Watch(">", 783, "计数（份）")}, **(options or {}))
    owner = FocusOwner(box)
    app = FocusSession(box, work="local", receiver=receive, topic_gate=live if gate else None,
                       status_sources=("press",) if scoped else (),
                       readings=(("press", "unit", "三楼 · 计数（份）"),))

    def publish(**change):
        row.update(change)
        port = box.port("press")
        return port.refresh(["unit"]) if route=="refresh" else port.notify("unit")

    seq = 0
    def ask(text):
        nonlocal seq
        seq += 1
        owner.submit(seq, text)
        return writes.get(timeout=3).text

    with ThreadPoolExecutor(1) as pool:
        run = pool.submit(app.run, None, max_calls=0)
        try:
            publish()
            yield ask, publish, grants, gate_ok, log, writes
        finally:
            box.close()
        assert run.result(4)["calls"] == 0


class RuleScope(unittest.TestCase):
    def test_status_names_do_not_publish_private_conditions(self):
        for route in ("notify", "refresh"):
            with self.subTest(route=route), desk(route) as (ask, update, rights, ok, log, _):
                self.assertNotIn("783", ask("监测设置"))
                self.assertIn("条件 M", log[-1][0])
                line = ask("条件 M1")
                self.assertIn("> 783", line)
                self.assertNotIn("234", line)
                auth, = log[-1][1]
                self.assertEqual((auth.person,auth.source,auth.key,auth.version), ("me","press","unit",1))
                self.assertEqual(auth.purposes, {"read","status"})
                for name in ("status", "read"):
                    rights.remove(name)
                    update()
                    self.assertNotIn("783", ask("条件 M1"))
                    self.assertNotIn("234", ask("查读数 M1"))
                    rights.add(name)
                    update()
                    self.assertIn("783", ask("条件 M1"))
                ok[0] = False
                self.assertNotIn("783", ask("条件 M1"))
                ok[0] = lambda: rights.remove("read")
                self.assertNotIn("783", ask("条件 M1"))

    def test_feed_status_and_receiver_guard_are_all_required(self):
        for arg in (dict(gate=False),dict(scoped=False)):
            with self.subTest(arg=arg), desk(**arg) as (ask, *_):
                self.assertNotIn("783", ask("条件 M1"))
                self.assertNotIn("783", ask("监测设置"))

    def test_incident_lifecycle_keeps_the_limit_private(self):
        for route in ("notify","refresh"):
            with self.subTest(route=route), desk(route) as (ask, put, rights, _, log, writes):
                rights.remove("read")
                put(version=2, value=801)
                note = writes.get(timeout=3)
                self.assertIn("计数", note.text)
                self.assertNotIn("801", note.text)
                self.assertNotIn("783", note.text)
                self.assertNotIn("783", ask("条件 M1"))
                rights.add("read")
                put(version=3, value=234)
                clear = writes.get(timeout=3).text
                self.assertIn("已解除", clear)
                self.assertIn("234", clear)
                self.assertNotIn("783", clear)
                self.assertIn("783", ask("条件 M1"))
                self.assertNotIn("783", ask("查读数 M1"))

    def test_switches_ask_again_and_never_reuse_the_last_grant(self):
        with desk() as (ask, update, rights, _, log, _):
            self.assertIn("234", ask("M1"))
            rights.remove("status")
            self.assertNotIn("783", ask("改为提醒条件是什么？"))
            self.assertFalse(log[-1][1])
            rights.add("status")
            self.assertIn("783", ask("条件 M1"))
            update(version=2, value=673)
            line = ask("改为现在有多少份？")
            self.assertIn("673", line)
            self.assertNotIn("783", line)
            self.assertEqual(log[-1][1][0].version, 2)

    def test_unverified_context_cannot_bind_a_bare_choice(self):
        with desk() as (ask, _, _, _, log, _):
            for query in ("把三楼的提醒条件翻译一下", "不要查三楼的条件", "三楼的报警条件以前是什么？",
                          "计数超过几公斤会提醒我？"):
                for follow in ("三楼", "M1"):
                    with self.subTest(query=query, follow=follow):
                        self.assertNotIn("783", ask(query))
                        result = ask(follow)
                        self.assertNotIn("234", result)
                        self.assertNotIn("783", result)
                        self.assertFalse(log[-1][1])

    def test_explicit_public_rules_do_not_read_or_grant_access_to_values(self):
        with desk(options={"public_rules": ("press",)}) as (ask, _, rights, ok, log, _):
            rights.clear()
            ok[0] = False
            self.assertIn("783", ask("监测设置"))
            self.assertIn("783", ask("条件 M1"))
            self.assertFalse(log[-1][1])
            self.assertNotIn("234", ask("查读数 M1"))
        for invalid in ("press", ["unknown"], [1], {"press":False}):
            with self.subTest(invalid=invalid), self.assertRaises((TypeError, ValueError)):
                with desk(options={"public_rules":invalid}):
                    self.fail("No implicit opt-in")
