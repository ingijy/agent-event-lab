"""The normal SDK's optional model lane may only select an authorized excerpt."""
import unittest

from eventlab.ingress import LiveInbox
from eventlab.model import Reply, StreamError
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source


class Clock(LiveInbox):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if deadline is not None:
            self.now = max(self.now, deadline)
        else:
            super().pause(active, deadline)


def exercise(*, pick='{"pick":2}', gate=lambda *_: True, calls=2, mutate=None):
    box = Clock()
    group = Source(box, "group")
    owner = OwnerInput(box)
    notes, jobs = [], []
    for key, text in [("first", "红色已归档"), ("private", "不在范围"),
                      ("second", "请组长在闭店前核对第二车")]:
        group.post(key, 1, text)

    def decide(key, seq, why):
        if key == "private":
            return False
        return gate(key, seq, why)

    app = Session(box, group_review=decide, receiver=lambda note: notes.append(note) is None)

    def provider(job):
        jobs.append(job)
        if mutate:
            mutate(group, owner)
            box.close()
        if isinstance(pick, Exception):
            raise pick
        return Reply(pick, usage=(20, 4), finish_reason="stop")

    if not mutate:
        box.close()
    app.run(provider, max_calls=calls)
    return app, [n.text for n in notes if n.kind == "preview"], jobs


class GroupTests(unittest.TestCase):
    def test_model_only_sees_approved_excerpts_and_can_choose_one(self):
        app, notes, jobs = exercise()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].kind, "digest")
        self.assertNotIn("private", str(jobs[0].messages()))
        self.assertNotIn("不在范围", str(jobs[0].messages())+str(notes))
        self.assertIn("第二车", notes[0])
        self.assertIn("先核对第 2 条", notes[0])
        self.assertLess(notes[0].index("红色"), notes[0].index("第二车"))
        self.assertEqual(app.out["digests"][-1]["omitted"], 0)
        self.assertEqual(app.out["digests"][-1]["suggested"], 2)
        self.assertEqual(app.usage()["total"], 24)
        self.assertEqual(app.summary()["by_kind"], {"preview": 1})

    def test_hallucinations_failures_duplicates_or_no_pick_never_write_model_text(self):
        for bad in ['{"pick":1,"text":"伪造"}', '{"pick":1,"pick":2}', '{"pick":true}',
                    '{"pick":0}', '{"pick":-1}', '{"pick":3}', "/停",
                    TimeoutError(), StreamError("不可用")]:
            with self.subTest(bad=bad):
                app, notes, jobs = exercise(pick=bad)
                self.assertEqual(len(jobs), 1)
                self.assertIn("红色", notes[0])
                self.assertIn("第二车", notes[0])
                self.assertNotIn("伪造", notes[0])
                self.assertNotIn("/停", notes[0])
                if isinstance(bad, Exception):
                    self.assertEqual(app.usage()["unknown"], 1)
                    self.assertIsNone(app.usage()["total"])

    def test_reserve_or_never_grant_disclosure_from_review(self):
        for n in (0, 1):
            app, notes, jobs = exercise(calls=n)
            self.assertFalse(jobs)
            self.assertEqual(app.summary()["calls"], 0)
            self.assertEqual(len(notes), 1)
        _, notes, jobs = exercise(gate=lambda k, s, why: why == "review")
        self.assertEqual(len(jobs), 1)
        self.assertFalse(notes)
        _, notes, jobs = exercise(gate=lambda k, s, why: 1)
        self.assertFalse(notes or jobs)

    def test_mute_and_aba_during_model_invalidate_all_samples(self):
        def revoke(_, owner):
            owner.post(1, "/停")
            owner.post(2, "/开")
        app, notes, jobs = exercise(mutate=revoke)
        self.assertFalse(notes)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(app.usage()["total"], 24)

    def test_new_revision_while_busy_never_borrows_old_decision(self):
        app, notes, jobs = exercise(mutate=lambda g, _: g.post("second", 2, "已经核过"))
        self.assertEqual(len(jobs), 1)
        self.assertNotIn("第二车", str(notes))
        self.assertIn("红色", str(notes))
        self.assertIn("已经核过", str(notes))

    def test_later_resolution_remains_visible_and_revocation_discards_hint(self):
        box = Clock()
        group = Source(box, "group")
        group.post("one", 1, "请留人贴门签。")
        group.post("two", 1, "门签已经贴了，不用留人。")
        box.close()
        notes = []
        app = Session(box, group_review=lambda *a: True, receiver=lambda n: notes.append(n) is None)
        app.run(lambda job: Reply('{"pick":1}', usage=(40, 5), finish_reason="stop"), max_calls=2)
        self.assertEqual(len(notes), 1)
        self.assertIn("待办未确认", notes[0].text)
        self.assertLess(notes[0].text.index("请留人"), notes[0].text.index("不用留人"))
        app, shown, jobs = exercise(gate=lambda k,s,p: p == "review" or k == "second")
        self.assertEqual(len(jobs), 1)
        self.assertIn("第二车", shown[0])
        self.assertNotIn("红色", shown[0])
        self.assertNotIn("先核对", shown[0])
        self.assertIsNone(app.out["digests"][-1]["suggested"])

    def test_no_implicit_opt_in_or_grants_from_capture(self):
        with self.assertRaises(TypeError):
            Session(Clock(), group_review=True)
        with self.assertRaises(ValueError):
            Session(Clock(), group_review=lambda *_: True, capture=True)
