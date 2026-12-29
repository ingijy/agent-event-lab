"""A host can repeat a structured public label without changing its meaning."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

import test_catalogue_conversation as base


QUESTION = "入场人数是多少人？"


@contextmanager
def running(*, duplicate_line=False, **kwargs):
    """Change only the public Watch caption. Keep readings, keys and rights fixed."""
    if not duplicate_line:
        with base.running(**kwargs) as fixture:
            yield fixture
        return
    original = base.Watch
    sites = iter(("西台", "东台", "东台"))

    def full_line(op, bound, metric):
        return original(op, bound, next(sites) + " · " + metric)

    with patch.object(base, "Watch", full_line), base.running(**kwargs) as fixture:
        yield fixture


class ReadingReply(unittest.TestCase):
    def test_one_variable_at_a_time(self):
        # Name and wrapped name are controls on the split catalogue. Plain 2
        # is a reply only when visible position and stable M id agree.
        for duplicate in (False, True):
            for reply in ("东台", "我指的是东台那边的。", "2"):
                for bulk in (False, True):
                    with self.subTest(duplicate=duplicate, reply=reply, bulk=bulk), running(
                        duplicate_line=duplicate, bulk=bulk
                    ) as (ask, update, _, checks):
                        menu = ask(QUESTION)
                        self.assertIn("西台", menu)
                        self.assertIn("东台", menu)
                        self.assertNotIn("腕带", menu)
                        self.assertFalse(checks)
                        update("y", 61)
                        answer = ask(reply)
                        self.assertIn("M2", answer)
                        self.assertIn("最近上报 61。", answer)
                        self.assertNotIn("46", answer)
                        self.assertEqual(checks, [("y", 2)])
                        ask(reply)
                        self.assertEqual(checks, [("y", 2)])

    def test_standalone_number_is_a_separate_control(self):
        with running(duplicate_line=True) as (ask, _, _, checks):
            ask("2")
            self.assertFalse(checks)
            self.assertIn("最近上报 46。", ask("M2"))
            self.assertEqual(checks, [("y", 1)])

    def test_public_condition_keeps_its_purpose(self):
        with running(duplicate_line=True) as (ask, _, _, checks):
            ask("入场人数的提醒条件是什么？")
            rule = ask("东台那边的。")
            self.assertIn(">= 69", rule)
            self.assertNotIn("最近上报", rule)
            self.assertFalse(checks)

    def test_untrusted_or_incomplete_evidence_never_becomes_a_live_read(self):
        for first in ("昨天的入场人数是多少人？", "翻译一下入场人数是多少人？",
                      "入场人数是多少条？", "入场人数是多少人？顺便把提醒关了。"):
            for duplicate in (False, True):
                for reply in ("东台", "2"):
                    with self.subTest(first=first, duplicate=duplicate, reply=reply), running(
                        duplicate_line=duplicate
                    ) as (ask, _, _, checks):
                        ask(first)
                        ask(reply)
                        self.assertFalse(checks)

    def test_no_rebinding_no_out_of_menu_or_cross_turn_pick(self):
        for mode in ("revoked", "hidden", "other_port", "control", "new_turn", "outside"):
            with self.subTest(mode=mode), running(
                duplicate_line=True, shown=("y", "z") if mode == "hidden" else ("x", "y", "z")
            ) as (ask, _, rights, checks):
                ask(QUESTION)
                if mode == "revoked":
                    rights.remove("y")
                elif mode == "other_port":
                    ask("东台", 1)
                elif mode == "control":
                    ask("/停")
                    ask("/开")
                elif mode == "new_turn":
                    ask("监测设置")
                ask("3" if mode == "outside" else "东台")
                self.assertFalse(checks)
