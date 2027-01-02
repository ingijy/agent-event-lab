"""Single-use permission and version binding, at observable foreground writes."""
from copy import deepcopy
import unittest

from eventlab.replay import snapshot, verify
from eventlab.session import LiveInbox, MailMessage, Session
from test_mail_changes import Steps


A = ("oil", 5, "@我 松脂暂存西库")
COPY = ("oil", 6, A[2])
AWAY = ("oil", 8, "@他 松脂转到北站")
OTHER = ("glue", 3, "@我 松脂放在车上")
OTHER_AWAY = ("glue", 4, "已撤销")
UNRELATED = ("key", 44, "@我 新锁已到")
LOOKUP = "只查一次来信 松脂"
NORMAL = "查来信 松脂"


class OnceRead(unittest.TestCase):
    def play(self, *steps, track=True, method="rule_first", consumer=None):
        box = Steps(steps)
        self.notes = []

        def receive(note):
            self.notes.append(note)
            if consumer:
                consumer(box, note)
            return True

        app = Session(box, method, allow_once=True, receiver=receive, capture=True,
                      track_mail=track, window=40)
        summary = app.run(None, max_calls=0)
        self.saved = snapshot(app)
        self.assertEqual(summary, verify(*self.saved))
        self.answers = [m for m in self.notes if m.kind == "answer"]
        self.pushes = [m for m in self.notes if m.kind == "push"]
        self.assertEqual(len(self.pushes), summary["alerts"])
        self.assertNotIn("北站", str(self.notes))

    def no_body(self):
        self.assertFalse(self.pushes)
        self.assertTrue(self.answers)
        self.assertFalse(any(isinstance(n, MailMessage) for n in self.answers))
        self.assertNotRegex(str(self.notes), "西库|车上|北站|新锁|R[0-9]+")

    def test_no_coercion_of_feature_flag(self):
        for obj in (1, None, "yes", []):
            with self.assertRaises(ValueError):
                Session(LiveInbox(), allow_once=obj)

    def test_no_new_scope_from_followup_or_adjacent_requests(self):
        self.play((0, "/停", A, LOOKUP, NORMAL, "刚才那封有更新吗？"),
                  (80, "/开", "刚才那封有更新吗？"))
        self.assertEqual(4, len(self.answers))
        self.assertIn(A[2], self.answers[0].text)
        self.assertEqual("R1", self.answers[0].reference)
        self.assertFalse(any("西库" in n.text for n in self.answers[1:]))
        self.assertEqual([], self.pushes)

    def test_confirmation_and_future_corrections_are_distinct_permissions(self):
        self.play((0, "/停", A, LOOKUP), (50, "/开"), (90, AWAY))
        self.assertEqual([(n.reference,n.mail_status) for n in self.pushes], [("R1", "unavailable")])
        self.assertNotIn("西库", self.pushes[0].text)
        self.play((0, "/停", A, LOOKUP), (50, AWAY), (90, "/开"))
        self.assertIn("西库", self.answers[0].text)
        self.assertFalse(self.pushes)

    def test_mute_expires_on_time(self):
        self.play((0, "接下来1秒暂停所有提醒", A), (10, LOOKUP),
                  (500, NORMAL, "/查"), (1000, UNRELATED, "/查"))
        self.assertEqual(4, len(self.answers))
        self.assertIn("西库", self.answers[0].text)
        self.assertIn("未读取", self.answers[1].text)
        self.assertIn("1000 毫秒", self.answers[2].text)
        self.assertIn("类别已开启", self.answers[3].text)
        self.assertEqual(1, len(self.pushes))
        self.assertIn("新锁", self.pushes[0].text)

    def test_unknown_disputed_changed_or_revoked_never_binds_later(self):
        for rows in ((LOOKUP, A), (A, LOOKUP, COPY), (A, LOOKUP, OTHER),
                     (A, OTHER, LOOKUP, OTHER_AWAY), (A, LOOKUP, AWAY, OTHER),
                     (A, ("oil",5,"不同"), OTHER, LOOKUP),
                     (A, LOOKUP, "/停"), (A, LOOKUP, "/停", "/开"),
                     (A, LOOKUP, "只提醒设备异常"), (A, "回查来信 " + LOOKUP)):
            with self.subTest(rows=rows):
                self.play((0, "/停", *rows))
                self.no_body()

    def test_ties_and_malformed_terms(self):
        for request in ("只查一次来信", "只查一次来信 松", "只查一次来信 松脂？",
                        "只查一次来信 松脂 第1页", "只查一次来信 说明", "只查一次来信 松脂 暂停所有提醒"):
            with self.subTest(request=request):
                self.play((0, "/停", A, request))
                self.no_body()
        self.play((0, "/停", A, LOOKUP, UNRELATED, LOOKUP))
        self.assertEqual([n.reference for n in self.answers], ["R1", "R1"])
        self.assertFalse(self.pushes)

    def test_reading_a_numbered_new_copy_and_reading_the_old_copy_differ(self):
        for method in ("rule_first", "focus"):
            for track in (True, False):
                for command in (LOOKUP, NORMAL):
                    for when in (0, 10, 20):
                        with self.subTest(method=method, track=track, when=when, command=command):
                            self.play((0, A), (when, COPY, command), track=track, method=method)
                            self.assertIn("R2", self.answers[0].text)
                            self.assertFalse(self.pushes)
                    self.play((0, A, command), (10, COPY), track=track, method=method)
                    self.assertIn("R1", self.answers[0].text)
                    self.assertEqual(1, len(self.pushes))
                    self.assertIn(A[2], self.pushes[0].text)

    def test_authority_has_a_position_and_is_not_a_script_action(self):
        self.play((0, "/停", A, LOOKUP, "/查"))
        events, record = self.saved
        self.assertEqual([3], record["owner_reads"])
        for bad in ([], [True], [3,3], [1], [2], [4], [5], ["3"]):
            data = deepcopy(record)
            data["owner_reads"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify(events, data)
        for flag in (False, 1, None):
            data = deepcopy(record)
            data["allow_once"] = flag
            with self.assertRaises(ValueError):
                verify(events, data)
