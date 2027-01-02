"""Answers can only act on the private preview option just displayed."""
import copy
import unittest

from eventlab import replay
from eventlab.integrated import IntegratedSession
from eventlab.owner import OwnerInput
from eventlab.session import LocalWorkOptions, Session, Source
from test_group_priority import Clock, Hub, parts


OLD = "群聊预览先看「线轴」"
NEW = "群聊预览先看「铝箔」"
ASK = "看群聊预览的时候，让码头仓库的内容更显眼些。"
NAMES = ("码头仓库", "P22", "P220")


def drive(question=ASK, action="choose", *, integrated=False, initial=None,
          names=NAMES, confirm=True):
    box = Hub("local", {}, mail={"m": lambda *_: False}) if integrated else Clock()
    notes = []
    f = Source(box, "group")
    extra = OwnerInput(box, "other")
    turn = 2 if initial else 1

    def receive(m):
        notes.append(m)
        if m.origin != ("manual", turn) or m.kind not in ("control", "notice"):
            return True
        seq = turn + 1
        if confirm and isinstance(m, LocalWorkOptions):
            short, = m.choices
            box.now += 25
            if action == "changed_back":
                extra.post(1, NEW)
                extra.post(2, OLD)
            elif action == "stale":
                box.now += 45_000
            elif action == "queued":
                raise AssertionError("a preloaded answer cannot confirm a new action")
            elif action == "other":
                extra.post(1, short)
            elif action == "paused":
                extra.post(1, "/停")
                extra.post(2, "/开")
            elif action in ("read", "mismatch"):
                post(seq, "/查" if action == "read" else "先看 9988")
                seq += 1
            elif action == "repeat":
                post(seq, short)
                seq += 1
            # New external events are not answers and need not invalidate a preference.
            f.post("sample", 1, "码头仓库的灯架已送达")
            if action != "other":
                post(seq, short)
                seq += 1
        for i in range(11):
            f.post(f"topic{i}", 1, f"普通进度 {i}")
        post(200, "/查")
        box.close()
        return True

    session = (IntegratedSession if integrated else Session)(
        box, receiver=receive, preview_topics=names, on_chat_limit="report",
        capture=not integrated)
    post = session.owner.submit if integrated else OwnerInput(box).post
    if initial:
        post(1, initial)
    post(turn, question)
    if action == "queued":
        post(turn + 1, f"先看 {turn}")
    result = session.run(None, max_calls=0)
    if result["calls"]:
        raise AssertionError("the preview choice used a provider")
    return notes, None if integrated else replay.snapshot(session)


class PreviewOptionTests(unittest.TestCase):
    def test_names_and_quotations_give_a_real_option_with_both_keyboards(self):
        for hub in (False, True):
            for q in (ASK, "群聊预览有“码头仓库”吗？", '群聊预览中先展示"码头仓库"行吗？'):
                with self.subTest(hub=hub, q=q):
                    notes, _ = drive(q, integrated=hub, names=NAMES if q == ASK else ())
                    self.assertIsInstance(notes[0], LocalWorkOptions)
                    self.assertEqual(notes[0].choices, ("先看 1",))
                    self.assertIn("设置未变", notes[0].text)
                    self.assertIn("码头仓库的灯架", parts(notes, "preview")[0])
                    self.assertIn("优先词是「码头仓库」", parts(notes, "answer")[-1])
                    self.assertFalse(parts(notes, "push"))

    def test_a_choice_is_optional_and_can_only_be_used_once(self):
        notes, _ = drive(confirm=False)
        self.assertNotIn("优先词是", parts(notes, "answer")[-1])
        notes, _ = drive(action="repeat")
        self.assertIn("设置未变", parts(notes, "control")[-1])
        self.assertIn("码头仓库的灯架", parts(notes, "preview")[0])
        for hub in (False, True):
            notes, _ = drive("群聊预览我想改回原来的顺序", initial=OLD, integrated=hub)
            self.assertEqual(notes[1].choices, ("取消优先 2",))
            self.assertNotIn("优先词是", parts(notes, "answer")[-1])

    def test_cross_port_wrong_number_late_and_superseded_choices_do_nothing(self):
        for a in ("read", "mismatch", "changed_back", "paused", "stale", "other", "queued"):
            with self.subTest(action=a):
                notes, _ = drive(action=a, initial=OLD)
                self.assertIn("优先词是「线轴」", parts(notes, "answer")[-1])
                self.assertNotIn("码头仓库的灯架", parts(notes, "preview")[0])
                self.assertTrue(any("设置未变" in p for p in parts(notes, "control")))

    def test_malformed_or_ambiguous_values_do_not_select_a_term(self):
        for raw in ("P22-1", "P22.X", "P22/9", "P2200", "P22 和 P220", "“P22", '“「P22」”',
                    '“P22”和“X”', '“P22”和码头仓库'):
            with self.subTest(raw=raw):
                notes, _ = drive("群聊预览里关注" + raw)
                self.assertFalse(any(isinstance(n, LocalWorkOptions) for n in notes))
        notes, _ = drive("群聊预览里P220放前面")
        self.assertIn("优先词是「P220」", parts(notes, "answer")[-1])
        notes, _ = drive("请关注群里关于群聊预览的请求")
        self.assertIn("关注词是「群聊预览」", parts(notes, "answer")[-1])

    def test_bound_catalogue_and_replay(self):
        _, (events, info) = drive()
        other = copy.deepcopy(info)
        other["preview_topics"][0] = "换个主题"
        with self.assertRaises(ValueError):
            replay.verify(events, other)
        for bad in ([1], ["a"], [" K22"], ["P22", "P22"], ["a"]*129,
                    ["群聊预览"], ["A\nB"], ["「主题」"], None, "码头仓库"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Session(Clock(), preview_topics=bad)

    def test_newest_authorized_match_goes_first_with_the_rest_in_order(self):
        for allowed in (False, True):
            with self.subTest(allowed=allowed):
                box = Clock()
                post = OwnerInput(box).post
                post(1, "群聊预览先看「K15」")
                group = Source(box, "group")
                lines = ["门卡已归还", "K15 样片补到", "K15 已接收", "值班灯已关"]
                for i, s in enumerate(lines):
                    group.post(f"m{i}", 1, s)
                box.close()
                notes = []
                app = Session(box, receiver=lambda n: notes.append(n) is None,
                              group_review=lambda key, *_: key != "m2" or allowed)
                app.run(None, max_calls=0)
                preview, = parts(notes, "preview")
                first = lines[2] if allowed else lines[1]
                self.assertLess(preview.index(first), preview.index(lines[0]))
                self.assertLess(preview.index(lines[0]), preview.index(lines[-1]))
                self.assertEqual(preview.count(first), 1)
                self.assertEqual(lines[2] in preview, allowed)
