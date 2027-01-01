"""All inputs synthetic. On an installed SDK run python -I -B -X utf8 test_offered_actions.py."""
from concurrent.futures import ThreadPoolExecutor
import json
import unittest

from eventlab import replay
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.session import Session, WorkOptions

ASK = "能不能帮我理理头绪"
TEACH = "记住问法 1 查看待办"
BODY = "试印件送红架"


class Desk(AssignmentInbox):
    now = 17

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if not self.live() and not active and deadline is not None:
            # Drain only future alert timers after all owner turns are finished.
            if deadline <= self.now:
                raise AssertionError("timer did not advance")
            self.now = deadline
            return
        super().pause(active, deadline)


class Confirm(unittest.TestCase):
    def exercise(self, name, app, notes, provider=None):
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(app.run, provider, max_calls=0 if provider is None else 4)
            try:
                result = task.result(4)
            finally:
                app.source.close()
        if app.capture:
            self.assertEqual(result, replay.verify(*replay.snapshot(app)))
        return result

    def shortcut(self, case):
        rows = {"s": Assignment(1, "me", "active", BODY, read=True, push=False, invalidate=True)}
        box = Desk("me", {"yard": rows.get})
        u = OwnerInput(box)
        notes = []
        suggested = case.startswith("suggest")
        done = False

        def choose():
            nonlocal done
            done = True
            if case == "direct":
                u.work(2, "查看待办")
            elif case == "setting":
                u.work(2, "暂停事项提醒")
                u.work(3, "查看事项设置")
            elif case == "generic":
                u.work(2, "确认 1")
            else:
                actor = OwnerInput(box, "other") if case == "wrong_port" else u
                actor.work(2, TEACH)
                if case == "restore":
                    return
                u.work(3, "查看常用问法")
                if not suggested:
                    u.work(4, ASK)
            box.close()

        def receive(note):
            notes.append(note)
            if not done and note.kind == "notice":
                choose()
            elif case == "restore" and note.kind == "answer":
                u.post(3, "/停")
                u.post(4, "/开")
                u.work(5, ASK)
                box.close()
            return True

        def classify(job):
            kind = "silence_everything" if case == "suggest_different_menu" else "list_my_current_actions"
            return Reply(json.dumps(dict(intent=kind)), usage=(1,1), finish_reason="stop")

        app = Session(box, receiver=receive, work="suggest" if suggested else "local",
                      track_mail=True, capture=not suggested, on_chat_limit="report")
        box.tasks("yard").notify("s")
        u.work(1, ASK)
        if case in ("early", "direct", "setting", "suggest_early", "generic"):
            choose()
        self.exercise(case, app, notes, classify if suggested else None)
        self.assertTrue(all(n.at == 17 for n in notes if n.kind != "push"))
        reads = [n for n in notes if n.kind == "answer" and BODY in n.text]
        expected = {"after": 2, "direct": 1, "suggest_after": 1, "restore": 1}.get(case, 0)
        self.assertEqual(len(reads), expected)
        self.assertEqual(app.work.mode, "paused" if case == "setting" else "all")
        if case == "restore":
            self.assertIsInstance(notes[-1], WorkOptions)
        elif case not in ("direct", "setting", "generic"):
            self.assertEqual(any("相同问法会查看" in n.text for n in notes), expected > 0)
        if case in ("suggest_after", "after", "early"):
            self.assertTrue(any(isinstance(n, WorkOptions) and TEACH in n.choices for n in notes))

    def test_read(self):
        for case in ("early", "after", "wrong_port", "direct", "setting", "generic", "restore",
                     "suggest_early", "suggest_different_menu", "suggest_after"):
            with self.subTest(case=case):
                self.shortcut(case)

    def revision(self, kind, after):
        box = LiveInbox()
        box.clock = lambda: 17
        u = OwnerInput(box)
        notes = []
        done = False

        def confirm():
            nonlocal done
            done = True
            u.post(4, "确认提问 1")
            box.close()

        def receive(note):
            notes.append(note)
            if not done and note.label == "待确认" and "确认提问" in note.text:
                confirm()
            return True

        app = Session(box, receiver=receive)
        u.post(1, "海浪，解释形成原因。")
        u.post(2, "海浪，拟一段前言。")
        u.post(3, {"cancel":"撤销刚才海浪的提问。", "replace":"撤销刚才海浪的提问，改为解释引力。",
                   "interrupt":"撤回吧"}[kind])
        if not after:
            confirm()
        result = self.exercise(kind + ("_after" if after else "_early"), app, notes,
                               lambda job: Reply("已完成", usage=(1,1), finish_reason="stop"))
        self.assertTrue(any(n.label == "待确认" and "确认提问" in n.text for n in notes))
        self.assertEqual(result.get("superseded", 0), int(after))
        self.assertEqual(any("提问 1 已作废" in n.text for n in notes), after)
        if not after and kind != "replace":
            self.assertEqual(result["held"], 2)
            self.assertIn("暂存", notes[-1].text)
        answers = [n.answer_to for n in notes if n.kind == "answer"]
        self.assertEqual(answers, ([2,4] if after else [1,2]) if kind == "replace"
                         else ([2] if after else []))

    def test_revision(self):
        for kind in ("cancel", "replace", "interrupt"):
            for after in (False, True):
                with self.subTest(kind=kind, after=after):
                    self.revision(kind, after)


if __name__ == "__main__":
    unittest.main()
