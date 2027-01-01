"""Ask for a particular setting without reading a live value or other settings."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue

from eventlab.hub import EventHub, Feed, Watch
from eventlab.model import Reply
from eventlab.topics import FocusOwner, FocusSession


@contextmanager
def subscriptions(*, shown=("front","back","light"), hint=None):
    updates, requests, receipts = [], [], Queue()
    def row(k):
        return dict(version=1, value=51)
    box = EventHub("u", {s: Feed(row, lambda *args: True) for s in ("front","back","light")},
                   public_rules=("front","back","light"),
                   watches={"front":Watch(">", 82, "透光率（%）"),
                            "back":Watch(">=", 91, "透光率（%）"),
                            "light":Watch("<", 3, "照度（lx）")})
    @contextmanager
    def gate(access):
        updates.append(access)
        yield True
    def model(job):
        requests.append(job.messages())
        return Reply(json.dumps(hint),usage=(2,2),finish_reason="stop")
    target = FocusOwner(box)
    scene = FocusSession(box,receiver=lambda n: receipts.put(n) is None,
                         work="suggest" if hint else "local",topic_gate=gate,status_sources=shown,
                         readings=[("front","k","前厅 · 透光率（%）"),
                                   ("back","k","后厅 · 透光率（%）"),
                                   ("light","k","后厅 · 照度（lx）")])
    seq = 0
    def ask(text):
        nonlocal seq
        seq += 1
        target.submit(seq,text)
        return receipts.get(timeout=3)
    with ThreadPoolExecutor(1) as pool:
        run = pool.submit(scene.run, model)
        try:
            for name in ("front","back","light"):
                box.port(name).notify("k")
            yield ask, requests, updates
        finally:
            box.close()
        run.result(4)


class SelectiveSettings(unittest.TestCase):
    def test_object_first_or_action_first_resolves_same_public_target(self):
        for text in ("后厅的透光率，麻烦你报一下最新读数。", "后厅透光率，帮忙查一下。",
                     "帮忙查一下后厅透光率", "后厅透光率，告诉我当前的数值"):
            with self.subTest(text=text), subscriptions() as (ask,calls,grants):
                self.assertIn("51", ask(text).text)
                self.assertEqual([g.source for g in grants], ["back"])
        for text in ("后厅透光率，查一下昨天的", "后厅透光率，别查",
                     "后厅透光率，麻烦查一下邮件", "前厅透光率和后厅透光率，报一下读数"):
            with self.subTest(text=text), subscriptions() as (ask,calls,grants):
                self.assertNotIn("51", ask(text).text)
                self.assertFalse(grants)

    def test_no_new_read_from_earlier_rule_question(self):
        with subscriptions() as (ask,calls,grants):
            ask("透光率什么时候会告警？")
            self.assertNotIn("51", ask("M3").text)
            self.assertFalse(grants)
            self.assertNotIn("51", ask("条件 M333").text)
            self.assertNotIn("照度", ask("条件 M333").text)
            self.assertFalse(grants)

    def test_which_fact(self):
        with subscriptions() as (ask, calls, reads):
            for q in ("后厅透光率的阈值是多少？", "后厅的透光率超过多少才会报警？", "条件 M2"):
                with self.subTest(q=q):
                    note = ask(q)
                    self.assertEqual(note.kind, "notice")
                    self.assertIn(">= 91", note.text)
                    self.assertIn("后厅", note.text)
                    for extra in ("照度", "82", "51"):
                        self.assertNotIn(extra, note.text)
                    self.assertFalse(reads)
            full = ask("监测设置").text
            for item in ("照度", "82", "91"):
                self.assertIn(item, full)
            self.assertFalse(reads)
            self.assertIn("51", ask("查读数 M2").text)
            self.assertEqual(len(reads), 1)
            self.assertFalse(calls)

    def test_choose_a_rule_without_switching_to_a_live_read(self):
        for pick in ("前厅", "M1", "条件 M1"):
            with self.subTest(pick=pick), subscriptions() as (ask, calls, reads):
                choice = ask("透光率的报警条件是什么？")
                self.assertTrue(all(x in choice.text for x in ("前厅","后厅")))
                self.assertFalse(any(x in choice.text for x in ("照度","51","82","91")))
                rule = ask(pick)
                self.assertIn("> 82", rule.text)
                self.assertNotIn("91", rule.text)
                self.assertFalse(reads)
                self.assertFalse(calls)
                ask("后厅")
                self.assertFalse(reads)

    def test_hidden_namesake_does_not_answer_an_incomplete_question(self):
        with subscriptions(shown=("back","light")) as (ask, calls, reads):
            for q in ("透光率的阈值是多少？", "前厅透光率的阈值是多少？", "条件 M1"):
                with self.subTest(q=q):
                    note = ask(q)
                    self.assertFalse(any(x in note.text for x in ("82","91","照度","51","前厅")))
            self.assertFalse(reads)

    def test_an_inferred_purpose_cannot_publish_an_inventory(self):
        with subscriptions(hint={"purpose":"condition"}) as (ask, calls, reads):
            for q in ("看看透光率变过几次", "有人说后厅透光率会触发报警", "别查前厅透光率的阈值是多少",
                      "教我把后厅透光率的阈值调高", "前厅透光率和照度什么时候报警？"):
                with self.subTest(q=q):
                    note = ask(q)
                    self.assertFalse(any(x in note.text for x in ("82","91","51","< 3")))
            self.assertFalse(reads)
