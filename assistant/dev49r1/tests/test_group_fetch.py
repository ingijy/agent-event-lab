"""One user's old instructions across a pause, using only the local public SDK.

Every R number below must have reached the receiver. A simultaneous right to
withdraw a message cannot establish that a still-valid task has ended.
Snapshots, principals and acknowledgements are synthetic. No I/O or model.
"""
from types import MappingProxyType
import re
import unittest

from eventlab import replay
from eventlab.hub import EventHub, Feed
from eventlab.session import MailCorrections, OwnerInput, Session


class Clock(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, action = self.steps.pop(0)
            action()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


def row(version, text, person="lin", state="open"):
    return MappingProxyType(dict(version=version, participants=(person,), text=text, state=state))


class GroupFetch(unittest.TestCase):
    def exercise(self, mode, grouped=True):
        # Two accounts use exactly the same nine local keys. The first
        # correction can go out alone while a different write is admitted.
        keys = tuple(str(i) for i in range(1, 10))
        feeds = ("dock", "yard")
        old = {(s, k): row(1, f"旧件[{s}/{k}]") for s in feeds for k in keys}
        current = old.copy()
        notes, batches, checks, effects = [], [], [], []

        def bind(source):
            def get(key):
                if mode == "offline" and box.clock() >= 300 and source == "dock" and key != "1":
                    return None
                return current[source, key]

            def many(requested):
                batches.append((box.clock(), source, requested))
                if source == "dock" and mode == "offline":
                    raise LookupError("合成的来源故障")
                result = {k: current[source, k] for k in reversed(requested)}
                if source == "dock" and mode == "partial":
                    # A complete scalar copy must not silently bless a missing
                    # member, bad schema, rollback, conflict or unadmitted head.
                    result.pop("2", None)
                    for k, bad in (("3", {"version": True}), ("4", old[source, "4"]),
                                   ("5", row(2, "同版冲突")), ("6", row(3, "未经接收"))):
                        if k in result:
                            result[k] = bad
                return result

            def permit(person, key, version, purpose):
                now = box.clock()
                checks.append((now, source, person, key, version, purpose))
                if person != "lin" or current[source, key]["version"] != version:
                    return False
                if source == "dock" and mode == "lost" and key == "3" and now >= 150:
                    return purpose == "invalidate"
                if source == "dock" and mode == "grant" and purpose == "invalidate" and now >= 300:
                    if key == "3":
                        return False
                    if key == "4":
                        return 1  # Truthy, but not an explicit boolean grant.
                    if key == "5":
                        raise LookupError("合成的授权故障")
                return purpose in ("read", "push", "invalidate")

            return Feed(get, permit, **({"get_many": many} if grouped else {}))

        box = Clock("lin", {s: bind(s) for s in feeds})
        owner = OwnerInput(box)
        for source in feeds:
            box.port(source).refresh(keys)

        def change():
            for s, k in old:
                if mode == "lost" and (s, k) == ("dock", "3"):
                    continue  # No change to the assignment, only to grants.
                current[s, k] = (row(2, "改派私文", person="other") if k == "7"
                                 else row(2, "撤回私文", state="cancelled"))
            for s in feeds:
                box.port(s).refresh(keys)

        def receive(note):
            notes.append(note)
            if note.kind == "push" and note.label == "更正" and not effects:
                effects.append(note.at)
                if mode == "pause":
                    owner.work(3, "暂停事项提醒")
                if mode == "reopen":
                    current["dock", "3"] = row(3, "新交办")
                    box.port("dock").notify("3")
            return True

        box.steps = [(100, lambda: owner.work(1, "暂停事项提醒")), (150, change),
                     (300, lambda: owner.work(2, "恢复全部事项提醒"))]
        if mode == "pause":
            box.steps.append((400, lambda: owner.work(4, "恢复全部事项提醒")))
        app = Session(box, work="local", window=20, receiver=receive, capture=True, track_mail=True)
        summary = app.run(None, max_calls=0)
        self.assertEqual(summary["calls"], 0)
        self.assertEqual(summary, replay.verify(*replay.snapshot(app)))

        pushes = [n for n in notes if n.kind == "push"]
        seen = {}
        for n in pushes:
            if n.at < 100:
                identity, = [ref for ref, data in old.items() if data["text"] in n.text]
                self.assertNotIn(n.reference, seen)
                seen[n.reference] = identity
        self.assertCountEqual(seen.values(), old.keys())
        corrections = [n for n in pushes if n.label == "更正"]
        self.assertTrue(corrections)
        retired = []
        for n in corrections:
            self.assertGreaterEqual(n.at, 300)
            ids = n.references if isinstance(n, MailCorrections) else (n.reference,)
            self.assertTrue(1 <= len(ids) <= 8)
            self.assertEqual(tuple(re.findall(r"R[0-9]+", n.text)), ids)
            self.assertNotRegex(n.text, "旧件|私文|新交办|冲突|未经接收")
            retired.extend(seen[r] for r in ids)
        self.assertEqual(len(retired), len(set(retired)))
        self.assertEqual(bool(batches), grouped)
        for at, source, requested in batches:
            self.assertGreaterEqual(at, 300)
            self.assertIs(type(requested), tuple)
            self.assertTrue(1 <= len(requested) <= 8)
            self.assertEqual(len(set(requested)), len(requested))
            self.assertTrue(set(requested) <= set(keys))
        if mode == "grant":
            for s in feeds:
                for k in ("3", "4", "5"):
                    self.assertIn((300, s, "lin", k, 2, "invalidate"), checks)
        if mode == "pause":
            self.assertEqual([n.at for n in corrections if n.at < 400], [300])
            self.assertFalse(isinstance(corrections[0], MailCorrections))
        if mode == "reopen":
            self.assertEqual(sum("新交办" in n.text for n in pushes), 1)
        omitted = {"grant": "345", "lost": "3", "partial": "23456",
                   "offline": "23456789", "reopen": "3"}.get(mode, "")
        self.assertCountEqual(retired, set(old) - {("dock", k) for k in omitted})

    def test_grants_are_per_principal_source_item_version_and_use(self):
        for grouped in (False, True):
            with self.subTest(grouped=grouped):
                self.exercise("grant", grouped)

    def test_unreadable_is_not_retired(self):
        for grouped in (False, True):
            with self.subTest(grouped=grouped):
                self.exercise("lost", grouped)

    def test_incomplete_fetch_and_source_outage(self):
        for mode in ("partial", "offline"):
            with self.subTest(mode=mode):
                self.exercise(mode)

    def test_new_work_or_pause_before_next_acknowledgement(self):
        for mode in ("reopen", "pause"):
            for grouped in (False, True):
                with self.subTest(mode=mode, grouped=grouped):
                    self.exercise(mode, grouped)


if __name__ == "__main__":
    unittest.main()
