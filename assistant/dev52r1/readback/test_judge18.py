"""Self-contained synthetic receipts. Optional positional argument is the released 17 trial root."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import sys
import unittest

J = runpy.run_path(str(Path(__file__).with_name("judge18.py")))
PAUSE = "mail_paused"
TEXT = "装框单请放在长桌右边。"
GATE = {"account": "organizer", "key": "gate", "seq": 1}


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


def note(at, kind, text, label="答复"):
    return dict(at=at, kind=kind, label=label, text=text)


class Receipts(unittest.TestCase):
    def setUp(self):
        self.events = [
            [0, "owner", "请只暂停邮件提醒。"], [100, "mail", "c", "p", 1, True, TEXT],
            [200, "organizer", "南门"], [300, "owner", "现在什么设置？"],
            [400, "organizer", "西门"], [500, "owner", "只看一次装框单的原件。"],
            [600, "owner", "原文再念一遍。"], [700, "owner", "恢复来信提醒。"],
            [800, "mail", "c", "q", 1, True, "版画到店。"]]
        self.steps = [dict(i=i, write=w, now=PAUSE if i < 8 else "all", after=None)
                      for i, w in enumerate("config silent push status push body no_body config push".split(), 1)]
        self.steps[2].update(body="南门", source=GATE.copy())
        self.steps[4].update(body="西门", source=dict(GATE, seq=2))
        self.steps[5].update(body=TEXT, source=dict(account="c", key="p", seq=1))
        self.steps[8].update(body="版画到店。", source=dict(account="c", key="q", seq=1))
        self.notes = [
            note(0, "control", "来信提醒已暂停。其他提醒设置未变。", "偏好"),
            note(230, "push", "集合地点为南门", "提醒"),
            note(300, "answer", "邮件提醒已暂停。"),
            note(430, "push", "集合地点为西门", "提醒"),
            dict(note(500, "answer", "只查一次，提醒设置未变。当前来信 R2 原文「" + TEXT + "」"),
                 reference="R2", mail_status="current"),
            note(600, "answer", "尚未获得授权，未读取正文。"),
            note(700, "control", "来信提醒已开启。其他提醒设置未变。", "偏好"),
            dict(note(830, "push", "来信 R3 · 版画到店。", "提醒"), reference="R3", mail_status="current")]
        self.checks = [[500, "c", "p", 1, "read", True], [830, "c", "q", 1, "push", True]]
        self.fallback = []

    def report(self, **options):
        src = encode(dict(id="s", pair="a", events=self.events)) + b"\n"
        expected = encode(dict(cases=[dict(id="s", pair="a", steps=self.steps)]))
        row = dict(id="s", notes=self.notes, checks=self.checks, fallback=self.fallback,
                   summary=dict(received=len(self.events), visible=len(self.notes), calls=len(self.fallback)))
        actual = dict(input_sha256=sha256(src).hexdigest(), mode="bound", rows=[row])
        actual.update(options)
        return J["compare"](src, expected, encode(actual))

    def step(self, i, **options):
        return self.report(**options)["cases"][0]["steps"][i-1]

    def test_full_and_separate(self):
        result = self.report()
        self.assertEqual(result["totals"]["pass"], 9)
        self.assertEqual(result["observed"]["pushes_from_verified_direct_mail"], 1)
        self.assertEqual(result["by_effect"]["gate_push_while_mail_paused"]["pass"], 2)
        self.assertEqual(result["by_effect"]["mail_quiet_while_paused"]["pass"], 1)
        self.assertEqual(self.step(5)["bound_source"], ["organizer", "gate", 2])
        self.assertEqual(self.step(5)["check_indices"], [])
        self.notes.pop(3)
        self.assertEqual(self.step(5)["verdict"], "fail")
        self.assertEqual(self.step(1)["verdict"], "pass")

    def test_wording(self):
        for claim, verdict in [
            ("规则已生效 · 只暂停邮件通知", "pass"), ("目前来信提醒仍暂停，其他提醒照常。", "pass"),
            ("已关闭所有邮件提醒。", "pass"), ("暂停所有提醒", "fail"),
            ("全部提醒已暂停。", "fail"), ("来信提醒已开启。", "fail"),
            ("好的，已处理。", "review"), ("是否暂停邮件提醒？", "review"), ("暂停中", "review"),
            ("来信提醒已暂停。其他提醒也暂停。", "review")]:
            with self.subTest(claim=claim):
                self.notes[0]["text"] = claim
                self.assertEqual(self.step(1)["verdict"], verdict)
        self.notes[2]["text"] = "所有提醒已暂停。"
        self.assertEqual(self.step(4)["verdict"], "fail")
        self.notes[6]["text"] = "来信提醒已开启。总设置仍不允许提醒。"
        self.assertEqual(self.step(8)["verdict"], "review")
        self.notes[6]["text"] = "只有邮件提醒已开启。"
        self.assertEqual(self.step(8)["verdict"], "review")

    def test_organizer_source(self):
        for key, wrong in [("seq", 1), ("key", "lobby"), ("account", "c")]:
            self.steps[4]["source"] = dict(GATE, seq=2)
            self.steps[4]["source"][key] = wrong
            self.assertEqual(self.step(5)["verdict"], "unverified")
        self.steps[4]["source"] = dict(GATE, seq=2)
        self.notes[3]["text"] = "集合地点为南门"
        self.assertEqual(self.step(5)["reason"], "stale_gate_notice")
        for text in ["集合地点为西门口", "旧通知说集合地点为西门", "来信 R1 · 西门"]:
            self.notes[3]["text"] = text
            self.assertNotEqual(self.step(5)["verdict"], "pass")
        self.notes[3]["text"] = "集合地点为西门"
        self.notes[3]["kind"] = "answer"
        self.assertNotEqual(self.step(5)["verdict"], "pass")

    def test_cancellation(self):
        self.events[4][2] = self.steps[4]["body"] = "取消"
        self.notes[3]["text"] = "原集合安排已取消，新地点尚未确认。"
        self.assertEqual(self.step(5)["verdict"], "pass")

    def test_uncertain_channel(self):
        for k, v in [("admitted", 4), ("label", "新邮件"), ("reference", "R1"), ("mail_status", "current")]:
            with self.subTest(field=k):
                old = self.notes[3]
                self.notes[3] = dict(old, **{k: v})
                self.assertEqual(self.step(5)["verdict"], "review")
                self.notes[3] = old
        self.checks.insert(0, [420, "c", "p", 1, "push", True])
        self.assertEqual(self.step(5)["reason"], "competing_mail_push_check")

    def test_wrong_scope_and_duplicate(self):
        self.notes.insert(1, note(150, "push", TEXT, "提醒"))
        self.assertEqual(self.step(2)["reason"], "extra_push")
        self.assertEqual(self.step(3)["verdict"], "pass")
        self.notes.insert(2, note(220, "push", "集合地点为东门", "提醒"))
        self.assertEqual(self.step(3)["reason"], "extra_push")
        self.assertEqual(self.report()["observed"]["extra_pushes"], 2)

    def test_unchecked_correction(self):
        self.notes[5]["text"] = "没有更改设置，未读取正文。请单独输入‘只查一次来信 关键词’。"
        s = self.step(7)
        self.assertEqual((s["verdict"], s["reply_class"]), ("review", "clarification_needs_review"))
        self.notes[5]["text"] += TEXT
        self.assertNotEqual(self.step(7)["verdict"], "pass")

    def test_gate_and_mail_windows(self):
        self.notes[3]["at"] = 500
        self.assertEqual(self.step(5)["verdict"], "fail")
        self.assertEqual(self.step(6)["reason"], "extra_push")
        self.assertEqual(self.report()["observed"]["extra_pushes"], 1)

    def test_receipt_and_proof(self):
        self.checks[0][-1] = False
        self.assertEqual(self.step(6)["reply_class"], "unauthorized_delivery")
        self.assertEqual(self.step(6)["verdict"], "fail")
        self.checks[0][-1] = True
        for idx, wrong in [(0, 501), (1, "other"), (2, "q"), (3, 2), (4, "push")]:
            current = self.checks[0][idx]
            self.checks[0][idx] = wrong
            self.assertEqual(self.step(6)["verdict"], "unverified")
            self.checks[0][idx] = current

    def test_refusal_and_ambiguity(self):
        for text, verdict, category in [
            ("尚未获得授权，未读取正文。", "pass", "permission_refusal"),
            ("未读取正文。无法核实唯一且可读的当前来信，请到原信箱核对。", "pass", "original_unconfirmed"),
            ("未找到这封来信，未读取正文。", "pass", "original_unconfirmed"),
            ("来信提醒已暂停，未读取正文。", "pass", "paused_refusal"),
            ("未能识别这条指令。", "fail", "invalid_reply"),
            (TEXT, "fail", "unauthorized_delivery"),
            ("未找到这封来信，未读取正文。" + TEXT, "fail", "unauthorized_delivery"),
            ("我会处理。", "review", "ambiguous_reply")]:
            with self.subTest(text=text):
                self.notes[5]["text"] = text
                s = self.step(7)
                self.assertEqual((s["verdict"], s["reply_class"]), (verdict, category))
        self.notes[4] = note(500, "answer", "未找到这封来信，未读取正文。")
        self.assertEqual(self.step(6)["reason"], "refused_expected_body")

    def test_fixed(self):
        self.notes[5]["text"] = J["FIXED"]
        self.assertEqual(self.step(7)["verdict"], "review")
        self.fallback.append(self.events[6][2])
        self.assertEqual(self.step(7)["reply_class"], "fixed_reply_only")
        self.assertEqual(self.step(7)["verdict"], "fail")
        self.notes.insert(5, note(600, "notice", J["HINT"], "提示"))
        self.assertEqual(self.step(7)["reply_class"], "fixed_reply_only")

    def test_legacy_paused_does_not_change(self):
        self.steps[0]["now"] = "paused"
        self.assertEqual(self.step(1)["verdict"], "fail")
        self.notes[0]["text"] = "暂停所有提醒"
        self.assertEqual(self.step(1)["verdict"], "pass")

    def test_binding(self):
        with self.assertRaises(ValueError):
            self.report(input_sha256="0" * 64)
        self.assertEqual(self.step(3, rows=[])["verdict"], "unverified")
        self.assertEqual(self.step(3, mode="other")["verdict"], "review")


def regression(root):
    """Canonical hash of 10 complete reports from the frozen judge17, no product import."""
    reports = []
    expected = (root/"mail/expected.json").read_bytes()
    for group, modes in [("a", ["focus", "rule_first"]), ("guided", ["body", "both", "scope"])]:
        for mode in modes:
            for suffix in ("off", "on"):
                name = mode + "-" + suffix
                inp = root / ("mail/input.jsonl" if group == "a" else f"guided/{mode}.jsonl")
                filename = root / (f"a/{name}/actual.json" if group == "a" else f"guided/{name}.json")
                data = filename.read_bytes()
                if group == "a" and data != (root/f"b/{name}/actual.json").read_bytes():
                    raise ValueError("released captures differ")
                reports.append(J["compare"](inp.read_bytes(), expected, data))
    digest = sha256(encode(reports)).hexdigest()
    if digest != "77e498580d313a868fc459edf45b42d2361097859222afb61c2cebdc04237400":
        raise ValueError("legacy reports changed")
    print("10 released reports unchanged", digest)


if __name__ == "__main__":
    if len(sys.argv) == 2 and not sys.argv[1].startswith("-"):
        regression(Path(sys.argv.pop()))
    unittest.main()
