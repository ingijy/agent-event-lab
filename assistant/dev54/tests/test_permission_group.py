"""Only body-free retirement can use an optional multi-item permission check."""
import unittest

from eventlab import replay
from eventlab.hub import Feed
from eventlab.session import MailCorrections, OwnerInput, Session
from test_group_fetch import Clock, row


def scenario(case="ok", *, batched_facts=True, grouped=True, slots=1):
    sources = ("camp", "clinic") if case == "different" else ("camp",)
    keys = ("a", "b", "c", "d")
    data = {(s, k): row(1, f"任务[{s}/{k}]") for s in sources for k in keys}
    calls, regular, notes = [], [], []

    def bind(s):
        def read(k):
            return data[s, k]

        def group(q):
            out = {k: read(k) for k in q}
            if case == "old_row" and "c" in q:
                out["c"] = row(1, "过期详情")
            return out

        def owner(person, k, rev, purpose):
            regular.append((box.clock(), s, person, k, rev, purpose))
            return (person == "lin" and rev == data[s, k]["version"]
                    and not (s == "camp" and k == "d" and rev == 2 and case in ("prior", "different")))

        def check(person, pairs):
            calls.append((box.clock(), s, person, pairs))
            good = {t: owner_decision(t, s, person, case) for t in reversed(pairs)}
            if case == "offline":
                raise TimeoutError
            if case == "missing":
                good.pop(("b", 2), None)
            if case == "repeated_deny" or (case == "truthy" and ("b", 2) in good):
                good["b", 2] = 1
            if case == "extra":
                good["b", 9] = True
            if case == "invalid":
                return True
            if len(calls) == 2:
                if case == "later":
                    good["c", 2] = False
                if case == "pause":
                    owner_port.work(3, "暂停事项提醒")
                if case == "reopened":
                    data[s, "c"] = row(3, "新任务已回来")
                    box.port(s).notify("c")
            return good

        return Feed(read, owner, get_many=group if batched_facts else None,
                    check_invalidations=check)

    def owner_decision(t, s, person, mode):
        k, rev = t
        if mode == "different" and s == "camp" and k == "d":
            return False
        return person == "lin" and data[s, k]["version"] == rev

    box = Clock("lin", {s: bind(s) for s in sources})
    owner_port = OwnerInput(box)
    for s in sources:
        box.port(s).refresh(keys)

    def cancel():
        for s in sources:
            for k in keys:
                data[s, k] = row(2, "内部原因", state="cancelled")
            box.port(s).refresh(keys)

    box.steps = [(100, lambda: owner_port.work(1, "暂停事项提醒")),
                 (150, cancel), (300, lambda: owner_port.work(2, "恢复全部事项提醒"))]
    if case == "pause":
        box.steps.append((500, lambda: owner_port.work(4, "恢复全部事项提醒")))
    session = Session(box, slots=slots, work="local", window=20, group_resume=grouped,
                      capture=True, track_mail=True, receiver=lambda n: notes.append(n) is None)
    summary = session.run(None, max_calls=0)
    # Playback consumes each recorded boolean, never calls check() or a live source.
    n = len(calls)
    replay.snapshot(session)
    if summary["calls"] or n != len(calls):
        raise AssertionError("replay performed live work")
    original = {}
    retired = []
    for item in notes:
        if any(word in item.text for word in ("内部原因", "过期详情")):
            raise AssertionError("hidden row disclosed")
        if item.kind == "push" and item.at < 100:
            loc, = [(s, k) for s in sources for k in keys if f"[{s}/{k}]" in item.text]
            original[item.reference] = loc
        if item.kind == "push" and item.label == "更正":
            ids = item.references if isinstance(item, MailCorrections) else (item.reference,)
            retired.extend((item.at, original[r]) for r in ids)
    if len(original) != len(data):
        raise AssertionError("missing prerequisite")
    return retired, notes, calls, regular


class PermissionGroupTests(unittest.TestCase):
    def check(self, case, expected, **kwargs):
        retired, notes, calls, regular = scenario(case, **kwargs)
        self.assertCountEqual([subject for at, subject in retired], [("camp", k) for k in expected])
        self.assertTrue(calls)
        for at, source, person, items in calls:
            self.assertGreaterEqual(at, 300)
            self.assertEqual((source, person), ("camp", "lin"))
            self.assertIs(type(items), tuple)
            self.assertEqual(len(items), len(set(items)))
            self.assertTrue(set(items) <= {(k, 2) for k in "abcd"})
        return retired, notes, calls, regular

    def test_two_checks_and_no_reuse_for_another_capability(self):
        for facts in (False, True):
            for slots in (1, 2):
                with self.subTest(facts=facts, slots=slots):
                    _, _, calls, regular = self.check("ok", "abcd", batched_facts=facts, slots=slots)
                    self.assertEqual(len(calls), 2)
                    self.assertCountEqual(calls[0][-1], calls[1][-1])
                    self.assertFalse(any(t[0] >= 300 for t in regular))
                    self.assertTrue({"push", "read", "invalidate"} <= {t[-1] for t in regular})
        self.check("ok", "abcd", grouped=False)

    def test_missing_truthy_old_and_late_grants_fail_closed(self):
        for case, expected in (("missing", "acd"), ("truthy", "acd"), ("later", "abd"),
                               ("old_row", "abd"), ("prior", "abc"), ("invalid", ""),
                               ("offline", ""), ("extra", ""), ("repeated_deny", "")):
            with self.subTest(case=case):
                self.check(case, expected)

    def test_pause_or_new_version_during_final_confirmation(self):
        retired, _, _, _ = self.check("pause", "abcd")
        self.assertTrue(all(at >= 500 for at, _ in retired))
        _, notes, _, _ = self.check("reopened", "abd")
        self.assertEqual(sum("新任务已回来" in n.text for n in notes if n.kind == "push"), 1)

    def test_different_sources_with_identical_keys(self):
        retired, _, _, _ = scenario("different")
        self.assertCountEqual([t for _, t in retired], [(s, k) for s in ("camp", "clinic")
                              for k in "abcd" if (s, k) != ("camp", "d")])

    def test_asynchronous_authorization_is_not_a_boolean_grant(self):
        async def bad(*args):
            return True
        with self.assertRaises(TypeError):
            Feed(lambda k: None, lambda *_: True, check_invalidations=bad)
