"""A later group item can answer a question under a different key."""
import unittest
from eventlab.model import Reply
from eventlab.session import Session, Source
from test_group_review import Clock, exercise


class GroupWindowTests(unittest.TestCase):
    def test_distinct_item_may_answer_question_under_review(self):
        app, notes, jobs = exercise(mutate=lambda room, _: room.post("reply", 1, "第二车查完了，不用再查。"))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(notes), 2)
        self.assertIn("核对第二车", notes[0])
        self.assertIn("不用再查", notes[1])
        self.assertNotIn("先核对", "".join(notes))
        self.assertIsNone(app.out["digests"][0]["suggested"])

    def test_exact_redelivery_does_not_invalidate_window(self):
        app, notes, jobs = exercise(mutate=lambda room, _: room.post("second", 1, "请组长在闭店前核对第二车"))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(len(notes), 1)
        self.assertIn("先核对第 2 条", notes[0])
        self.assertEqual(app.out["digests"][0]["suggested"], 2)

    def test_pending_new_item_at_both_permission_checks(self):
        for during in ("review", "preview"):
            with self.subTest(during=during):
                class WindowClock(Clock):
                    def pause(self, active, deadline):
                        if self.live() and not active and deadline is None and not self.due(self.now):
                            raise RuntimeError("expected a preview check")
                        super().pause(active, deadline)

                box = WindowClock()
                feed = Source(box, "group")
                feed.post("left", 1, "谁去归还相机？")
                feed.post("right", 1, "照片已经存好了。")
                sent, calls, shown = [], [], []

                def allow(key, seq, why):
                    if not sent and why == during:
                        feed.post("answer", 1, "相机已归还。")
                        sent.append(why)
                        box.close()
                    return True

                def answer(job):
                    calls.append(job)
                    return Reply('{"pick":1}', usage=(1, 1), finish_reason="stop")

                app = Session(box, group_review=allow, receiver=lambda note: shown.append(note.text) is None)
                app.run(answer, max_calls=2)
                self.assertEqual(sent, [during])
                self.assertEqual(len(calls), int(during == "preview"))
                self.assertEqual(len(shown), 2)
                self.assertIn("相机已归还", shown[1])
                self.assertNotIn("先核对", "".join(shown))
