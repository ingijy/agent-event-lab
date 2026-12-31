"""A resume is a single control receipt, never a replay of the quiet interval."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.topics import FocusOwner, FocusSession


class Resume(unittest.TestCase):
    def exchange(self, state, *, route="notify", lost=None, hidden=False, drop=False,
                 change=True, pinned=True, reopen=False, second=False):
        current = {"x": dict(version=1, state="open", text="轮候接洽")}
        grants = {"read", "push", "invalidate", "status"}
        checks, seen = [], []
        first, paused, resumed = Event(), Event(), Event()
        box = EventHub("me", {"bench": Feed(current.get,
            lambda who,k,v,p: who=="me" and current[k]["version"]==v and p in grants)})
        owner = FocusOwner(box, "desk")
        port = box.port("bench")
        send = port.notify if route=="notify" else lambda key: port.refresh([key])

        @contextmanager
        def gate(a):
            checks.append(a)
            if a.version == 2:
                grants.discard(lost)
                if reopen:
                    current["x"].update(version=3, state="open")
            yield (a.person=="me" and a.source=="bench" and a.version==current[a.key]["version"]
                   and a.purposes <= grants)

        def receive(n):
            seen.append(n)
            if n.kind=="push":
                first.set()
            if n.kind=="control":
                (resumed if paused.is_set() else paused).set()
            return True

        app = FocusSession(box, receiver=receive, topic_gate=gate,
                           topic_outcomes=("bench",) if pinned else (), window=4)
        with ThreadPoolExecutor(1) as pool:
            done = pool.submit(app.run, None, max_calls=0)
            try:
                owner.follow(1, "bench", "轮候")
                if not hidden:
                    send("x")
                    self.assertTrue(first.wait(2), seen)
                owner.submit(2,"/停")
                self.assertTrue(paused.wait(2), seen)
                if drop:
                    owner.unfollow(3,"bench","轮候")
                    owner.follow(4,"bench","轮候")
                if change:
                    current["x"].update(version=2, state=state, text="轮候 保密尾注")
                    send("x")
                    send("x")
                if second:
                    current["y"] = dict(version=1, state="open", text="轮候 保密新件")
                    send("y")
                owner.submit(5,"/开")
                self.assertTrue(resumed.wait(2), seen)
                owner.submit(6,"/开")
            finally:
                box.close()
            done.result(3)
        self.assertNotIn("保密", str(seen))
        self.assertEqual([n.kind for n in seen if n.kind=="push"], [] if hidden else ["push"])
        control = [n for n in seen if n.kind=="control"]
        self.assertEqual(len(control),3)
        self.assertNotIn("F1",control[0].text+control[2].text)
        return control[1], checks

    def test_resume_reports_current_terminal_or_pending_without_replaying(self):
        for route in ("notify","refresh"):
            for state, label in (("done","已完成"),("cancelled","已取消"),("open","仍有匹配")):
                with self.subTest(route=route, state=state):
                    n, checks = self.exchange(state,route=route,second=True)
                    self.assertIn("F1 已失效",n.text)
                    self.assertIn(label,n.text)
                    self.assertEqual(checks[-1].purposes, {"read","status","push","invalidate"})
                    self.assertEqual(checks[-1].version,2)
                    if state=="open":
                        self.assertIn("查看关注",n.text)

    def test_no_new_authority_and_no_implied_business_result(self):
        for option in (dict(hidden=True),dict(change=False),dict(drop=True),
                       dict(pinned=False),dict(reopen=True),dict(lost="invalidate")):
            with self.subTest(option=option):
                n,_ = self.exchange("done",**option)
                self.assertNotIn("F1",n.text)
                self.assertNotIn("已完成",n.text)
        for lost in ("status","read","push"):
            for state in ("open","done"):
                n,_ = self.exchange(state,lost=lost)
                self.assertNotIn("已完成",n.text)
                self.assertNotIn("仍有匹配",n.text)
