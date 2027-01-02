"""Owner-selected subjects compete for one preview slot, never a push."""
import unittest
from eventlab import replay
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source, check_script
from test_group_review import Clock


class Hub(Clock, EventHub):
    """Keep the clock's cooperative pause on top of the integrated inbox."""


def exercise(instructions, *, text="A27 备件入库", via_hub=False, gate=False,
             alter=None, denied=False, mix=False, after=False, budget=0):
    notes, requests, checks = [], [], []

    def visible(key, seq, purpose):
        checks.append((key, seq, purpose))
        return key != "private"

    def provider(job):
        requests.append(job.messages())
        return Reply('{"pick":2}', usage=(1, 1), finish_reason="stop")

    box = Hub("local", {}, mail={"m": lambda *args: False}) if via_hub else Clock()
    app = (IntegratedSession if via_hub else Session)(
        box, receiver=lambda note: notes.append(note) is None, on_chat_limit="report",
        capture=not via_hub and not gate, group_review=visible if gate else None)
    post = app.owner.submit if via_hub else OwnerInput(box).post
    f = Source(box, "group")
    if after:
        f.post("pin", 1, text)
    for i, message in enumerate(instructions, 1):
        post(i, message)
    if not after:
        f.post("pin", 1, text)
    if alter:
        f.post("pin", 2, alter)
    if denied:
        f.post("private", 1, "A27 不得公开")
    f.post("self", 1, "合同已存档")
    if mix:
        f.post("mention", 1, "@我 请拍照")
        f.post("command", 1, "取消群聊预览优先")
    for i in range(13):
        f.post(f"line{i}", 1, f"日常进度 {i}")
    f.post("wrong", 1, "A270 和 A27-B 的清单")
    post(len(instructions)+1, "/查")
    box.close()
    result = app.run(provider if budget else None, max_calls=budget)
    if not gate and not via_hub:
        events, info = replay.snapshot(app)
        check_script(events)
        if replay.verify(events, info) != result:
            raise ValueError("priority replay changed")
    return notes, requests, checks


def parts(notes, kind):
    return [m.text for m in notes if m.kind == kind]


class PriorityWindowTests(unittest.TestCase):
    direct = "群聊预览先看「A27」"
    cancel = "取消群聊预览优先"

    def test_source_bound_and_manual_owner_have_identical_effect(self):
        for via in (False, True):
            for gate in (False, True):
                with self.subTest(via=via, gate=gate):
                    notes, requests, checks = exercise([self.direct], via_hub=via, gate=gate,
                                                       denied=gate, mix=True, budget=2)
                    preview, = parts(notes, "preview")
                    self.assertIn("A27 备件入库", preview)
                    self.assertLess(preview.index("A27 备件"), preview.index("A270"))
                    self.assertIn("第 1 条", preview)
                    self.assertEqual(preview.count("日常进度"), 6)
                    self.assertNotIn("不得公开", str(notes))
                    self.assertTrue(any("请拍照" in m for m in parts(notes, "push")))
                    self.assertEqual(len(parts(notes, "push")), 1)
                    self.assertFalse(requests or any(why == "review" for _, _, why in checks))
                    self.assertIn("群聊预览优先词", parts(notes, "answer")[-1])

    def test_same_window_update_clear_and_pause(self):
        for changes, expected in (([self.direct], "A27 备件"),
                                  ([self.direct, "群聊预览优先显示「合同」"], "合同已存档"),
                                  ([self.direct, self.cancel], None)):
            with self.subTest(changes=changes):
                notes, _, _ = exercise(changes, after=True)
                text, = parts(notes, "preview")
                self.assertEqual("A27 备件" in text, expected == "A27 备件")
                self.assertEqual("合同已存档" in text, expected == "合同已存档")
        notes, _, _ = exercise([self.direct, "/停"])
        self.assertFalse(parts(notes, "preview"))
        notes, _, _ = exercise([self.direct], alter="更正为其他批次")
        self.assertNotIn("A27 备件", str(notes))

    def test_ambiguous_requests_are_kept_local_without_changing_settings(self):
        for request in ("群聊预览先看「A27」还是「合同」？", "不要让群聊预览先看「A27」。",
                        "他说群聊预览先看「A27」", "群聊预览先看「A27」，并暂停其他提醒。"):
            with self.subTest(request=request):
                notes, calls, _ = exercise([request], budget=2)
                self.assertFalse(calls)
                self.assertIn("设置未变", parts(notes, "control")[0])
                self.assertNotIn("群聊预览优先词", parts(notes, "answer")[-1])
                self.assertNotIn("A27 备件", parts(notes, "preview")[0])

    def test_later_correction_or_identifier_fragment_cannot_match(self):
        for raw in ("A270", "GA27", "A27/A", "A27-1", "X.A27", "甲"*158 + "A27",
                    "甲"*157 + "A270", "甲"*157 + "A27-8"):
            with self.subTest(raw=raw[-6:]):
                notes, _, _ = exercise([self.direct], text=raw)
                self.assertNotIn("第 1 条", parts(notes, "preview")[0])
        notes, _, _ = exercise([self.direct], text="甲"*157 + "A27，送达")
        self.assertIn("第 1 条", parts(notes, "preview")[0])
