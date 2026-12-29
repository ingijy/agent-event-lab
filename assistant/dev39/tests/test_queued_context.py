"""No real model, no sleeps. Requests, callbacks and receipts are the observations."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
import unittest

from eventlab.session import LiveInbox, OwnerInput, QuestionNotice, Session
from eventlab.model import Reply


def decision(kind, text="草稿"):
    return Reply(json.dumps(dict(action=kind, text=text), ensure_ascii=False),
                 usage=(9, 2), finish_reason="stop")


def pages(n):
    box = LiveInbox()
    a, b = OwnerInput(box, "desk"), OwnerInput(box, "other")
    for number in range(1, n+1):
        a.post(number, f"请拟第{number}份贺卡。")
    a.post(n+1, "撤回吧。")
    b.post(1, "查看暂存提问")
    a.post(n+2, "查看暂存提问")
    panels, lifted, answers = [], [], []
    next_seq = n + 3

    def receive(note):
        nonlocal next_seq
        if note.kind == "answer":
            answers.append(note.answer_to)
        if note.label in ("待确认", "暂存提问"):
            panels.append(dict(owner=note.owner_key, text=note.text, targets=note.targets, choices=note.choices))
        if note.label == "暂存提问" and note.owner_key == "desk":
            # Follow only the displayed IDs, even if earlier pages have already been released.
            for target in note.targets:
                a.post(next_seq, f"保留提问 {target}")
                next_seq += 1
                lifted.append(target)
            if note.choices:
                a.post(next_seq, note.choices[0])
                next_seq += 1
            else:
                box.close()
        return True

    app = Session(box, receiver=receive)
    with ThreadPoolExecutor(1) as worker:
        future = worker.submit(app.run, lambda job: Reply("成品", usage=(4, 1)), max_calls=n)
        try:
            summary = future.result(5)
        finally:
            box.close()
    return dict(panels=panels, lifted=lifted, seen=answers, usage=app.usage(), held=summary.get("held", 0))


class Scope(unittest.TestCase):
    def test_no_reference_reassignment_across_ports_or_to_an_older_question(self):
        box, delivered, prompts = LiveInbox(), [], {}
        a, b = OwnerInput(box, "north"), OwnerInput(box, "south")
        a.post(1, "冬季市集题字。")
        a.post(2, "春季巡游题字。")
        a.post(3, "春季巡游另写一句。")
        b.post(2, "南馆花窗展。")
        b.post(3, "另外拟一条展签。")
        a.cancel(4, 2)
        box.close()

        def answer(job):
            e = job.events[0]
            prompts[e.key, e.seq] = [m["content"] for m in job.messages()[1:]]
            return decision("NEW") if getattr(job, "intent_only", False) else Reply("原稿")

        def receive(note):
            if note.kind == "answer":
                delivered.append((note.owner_key, note.answer_to))
            return True

        Session(box, receiver=receive, conversation=True).run(answer, max_calls=4)
        self.assertEqual(prompts["north", 3], ["春季巡游另写一句。"])
        self.assertEqual(prompts["south", 3][0], "南馆花窗展。")
        self.assertCountEqual(delivered, [("north", 1), ("north", 3), ("south", 2), ("south", 3)])

    def test_only_advertised_numbers_and_own_port(self):
        for n in (5, 9):
            row = pages(n)
            self.assertEqual(row["held"], 0)
            self.assertEqual((row["usage"]["calls"], row["usage"]["total"]), (n, 5*n))
            expected = list(range(1, n+1))
            self.assertEqual(sorted(row["lifted"]), expected)
            self.assertEqual(sorted(row["seen"]), expected)
            hint, other, *panels = row["panels"]
            self.assertEqual((hint["owner"], hint["choices"]), ("desk", ("查看暂存提问",)))
            self.assertEqual((other["owner"], other["targets"], other["choices"]), ("other", (), ()))
            self.assertTrue(all(p["owner"] == "desk" and len(p["targets"]) <= 4 for p in panels))

    def test_prior_text_and_receipt_removed_before_dispatch(self):
        for action in ("NEW", "EDIT", "ASK"):
            box, prompts, notes = LiveInbox(), [], []
            owner = OwnerInput(box)
            owner.post(1, "替团体 R72 编一份说明。")
            def answer(job):
                if job.events[0].seq == 1:
                    return Reply("待核图号 P49", usage=(3, 1))
                prompts.append((job.reference, job.question, job.received, job.messages()))
                return decision(action, "新标题")

            def receive(note):
                notes.append(note)
                if note.kind == "answer" and note.answer_to == 1:
                    owner.post(2, "另想一个文章标题。" if action == "NEW" else "把它改成两行。")
                    owner.cancel(3, 1)
                    box.close()
                return True

            app = Session(box, receiver=receive, conversation=True)
            result = app.run(answer, max_calls=2)
            self.assertEqual(len(prompts), 1)
            ref, question, prior, messages = prompts[0]
            self.assertEqual((ref, question, prior), (None, "", ""))
            self.assertEqual([m["role"] for m in messages], ["system", "user"])
            self.assertNotIn("R72", str(messages))
            self.assertNotIn("P49", str(messages))
            self.assertEqual(result["answers"], 1 + (action == "NEW"))
            self.assertEqual(result["pending_confirmation"], int(action != "NEW"))
            self.assertEqual(app.usage()["total"], 15)

    def test_explicit_edit_and_clear_never_become_independent(self):
        for mode in ("bound", "selected", "clear"):
            box, seen, calls = LiveInbox(), [], []
            owner = OwnerInput(box)
            owner.post(1, "起草一份说明。")

            def provider(job):
                n = job.events[0].seq
                calls.append(n)
                return Reply("首稿") if n == 1 else decision("ASK")

            def receive(note):
                if note.kind == "answer":
                    seen.append(note.answer_to)
                    if mode == "bound":
                        owner.edit_answer(2, 1, "缩成一行。")
                        owner.cancel(3, 1)
                    else:
                        owner.post(2, "改短。")
                        if mode == "clear":
                            owner.post(3, "清空对话")
                        else:
                            return True
                    box.close()
                elif mode == "selected" and isinstance(note, QuestionNotice) and note.label == "待确认":
                    owner.post(3, "接着改 2 1")
                    owner.cancel(4, 1)
                    box.close()
                return True

            Session(box, receiver=receive, conversation=True).run(provider, max_calls=2)
            self.assertEqual(calls, [1, 2] if mode == "selected" else [1])
            self.assertEqual(seen, [1])

    def test_started_context_remains_revoked_even_when_model_says_new(self):
        box, entered, release, revoked = LiveInbox(), Event(), Event(), Event()
        owner, seen = OwnerInput(box), []
        owner.post(1, "写一张带 Q73 的卡片。")

        def provider(job):
            if job.events[0].seq == 1:
                return Reply("旧稿 Q73", usage=(3, 1))
            self.assertIn("旧稿 Q73", str(job.messages()))
            entered.set()
            self.assertTrue(release.wait(5))
            return decision("NEW", "新稿 Q73")

        def receive(note):
            if note.kind == "answer":
                seen.append(note.answer_to)
                if note.answer_to == 1:
                    owner.post(2, "再写一张。")
            if note.label == "更正":
                revoked.set()
            return True

        app = Session(box, receiver=receive, conversation=True)
        with ThreadPoolExecutor(1) as worker:
            future = worker.submit(app.run, provider, max_calls=2)
            try:
                self.assertTrue(entered.wait(4))
                owner.cancel(3, 1)
                self.assertTrue(revoked.wait(4))
            finally:
                box.close()
                release.set()
            result = future.result(5)
        self.assertEqual((seen, result["superseded"], app.usage()["total"]), ([1], 2, 15))
