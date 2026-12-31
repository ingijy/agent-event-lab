"""Authenticated consumer, synthetic source and actual recipient. No external service."""
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue

from eventlab.hub import EventHub, Feed, Watch
from eventlab.model import Reply
from eventlab.topics import FocusOwner, FocusSession


@contextmanager
def window(*, provider=None):
    rows = {"lotx": dict(version=1, value=37), "loty": dict(version=1, value=64)}
    box = EventHub("me", {"line": Feed(rows.get, lambda *a: True)},
                   watches={"line": Watch(">", 90, "覆盖率（%）")}, public_rules=("line",))
    requests, grants, seen = [], [], Queue()

    @contextmanager
    def gate(access):
        grants.append(access)
        yield True

    def infer(job):
        requests.append(job.messages())
        return Reply(json.dumps(provider), usage=(1, 2), finish_reason="stop")

    def receive(note):
        seen.put(note)
        return True

    owner = FocusOwner(box)
    app = FocusSession(box, work="suggest" if provider else "local", receiver=receive,
                       topic_gate=gate, status_sources=("line",),
                       readings=[("line", "lotx", "东段 · 覆盖率（%）"), ("line", "loty", "西段 · 覆盖率（%）")])
    seq = 0

    def say(text):
        nonlocal seq
        seq += 1
        owner.submit(seq, text)
        return seen.get(timeout=3)

    with ThreadPoolExecutor(1) as pool:
        run = pool.submit(app.run, infer)
        try:
            for key in rows:
                box.port("line").notify(key)
            yield say, requests, grants, rows, app
        finally:
            box.close()
        run.result(4)


class QueryTest(unittest.TestCase):
    def test_current_object_roles_both_orders(self):
        with window() as (say, calls, grants, *_):
            for sentence, value in (("覆盖率，西段现在是多少？", 64),
                                    ("麻烦你把东段的覆盖率报一下", 37),
                                    ("看一下西段，覆盖率呢？", 64)):
                with self.subTest(sentence=sentence):
                    message = say(sentence)
                    self.assertEqual(message.kind, "answer")
                    self.assertIn(str(value), message.text)
            self.assertEqual(len(grants), 3)
            self.assertFalse(calls)

    def test_site_cannot_prove_metric(self):
        from eventlab.reading_intent import reading_request
        self.assertIsNone(reading_request("X5现在多少箱？", ("X5 · 上限（箱）",)).number)

    def test_one_turn_clarification_is_local_and_expires(self):
        with window() as (say, calls, grants, rows, app):
            choice = say("覆盖率现在有多少？")
            self.assertIn("西段", choice.text)
            self.assertIn("东段", choice.text)
            self.assertFalse(grants)
            self.assertIn("64", say("西段").text)
            self.assertEqual(len(grants), 1)
            say("东段")
            self.assertEqual(len(grants), 1)
            say("覆盖率多少？")
            say("监测设置")
            say("东段")
            self.assertEqual(len(grants), 1)
            say("覆盖率多少？")
            rows["lotx"] = dict(version=2, value=56)
            self.assertNotIn("37", say("东段").text)
            self.assertFalse(calls)

    def test_never_use_just_a_predicate(self):
        with window(provider={"intent":"clear_topics", "term":""}) as (say, calls, grants, *_):
            reply = say("帮我清空排队的图纸")
            self.assertNotIn("清空关注", reply.text)
            self.assertFalse(grants)

    def test_no_read_for_wrong_purpose(self):
        with window() as (say, calls, grants, *_):
            for sentence in ("东段的覆盖率上周是多少", "不要查东段覆盖率", "东段覆盖率通知里写了多少",
                             "东段覆盖率大于多少才会报警？", "能查覆盖率的历史吗",
                             "覆盖率，西段和东段合在一起是多少？", "东段覆盖率多少？再停一下",
                             "甲说东段覆盖率多少", "西段，覆盖率有没有提高", "把东段覆盖率调一下"):
                with self.subTest(sentence=sentence):
                    self.assertNotEqual(say(sentence).kind, "answer")
                    self.assertFalse(grants)
            self.assertFalse(calls)

    def test_provider_sees_no_extra_context_and_conveys_no_read_authority(self):
        for reply in ({"purpose":"current"}, {"purpose":"current", "number":1},
                      {"intent":"clear_topics","term":""}, {"purpose":"history"}):
            with self.subTest(reply=reply), window(provider=reply) as (say, calls, grants, *_):
                note = say("能说说覆盖率的变化吗")
                self.assertEqual(note.kind, "notice")
                self.assertNotIn("清空关注", note.text)
                self.assertFalse(grants)
                self.assertEqual(len(calls), 1)
                self.assertFalse(any(x in str(calls) for x in ("lotx", "loty", "西段", "东段", "64", "37")))
                if reply.get("purpose") == "history":
                    self.assertIn("过去", note.text)
                self.assertIn("37", say("M1").text)
                self.assertEqual(len(calls), 1)
