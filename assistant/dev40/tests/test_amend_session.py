"""Real owner turns after a delivered answer."""
import unittest

from test_catalogue_conversation import running


class AfterDelivery(unittest.TestCase):
    def test_partial_question_can_offer_the_missing_field_but_cannot_select_it(self):
        with running() as (ask, _, _, checks):
            for first in ("东台在哪种状态下会提醒我？", "东台什么情况下会预警？"):
                menu = ask(first)
                self.assertNotIn("69", menu)
                self.assertIn("入场人数", menu)
                self.assertIn("腕带余量", menu)
                rule = ask("我指的是入场人数。")
                self.assertIn(">= 69", rule)
                self.assertNotIn("46", rule)
            self.assertFalse(checks)

    def test_unbound_settings_and_prose_cannot_select_a_target(self):
        with running() as (ask, _, _, checks):
            scope = ask("普通通知在哪种状态下会提醒我？")
            self.assertIn("所有提醒", scope)
            self.assertNotIn("入场人数", scope)
            self.assertNotIn(">= 69", ask("我指的是入场人数。"))
            for first in ("他说东台在哪种状态下会提醒我？", "别查东台在哪种状态下会提醒我？"):
                ask(first)
                self.assertNotIn(">= 69", ask("我指的是入场人数。"))
            self.assertFalse(checks)

    def test_correction_reads_new_revision_once_then_closes(self):
        with running() as (ask, update, _, checks):
            self.assertIn("最近上报 27。", ask("M1"))
            update("y", 61)
            self.assertIn("最近上报 61。", ask("我说错了，东台的。"))
            self.assertEqual(checks, [("x", 1), ("y", 2)])
            again = ask("我说错了，西台的。")
            self.assertNotRegex(r"(?:当前读数|最近上报)\s*[0-9]", again)
            self.assertEqual(checks, [("x", 1), ("y", 2)])

    def test_wrong_unit_clarifies_and_consumes_the_answer(self):
        with running() as (ask, _, _, checks):
            self.assertIn("告警条件", ask("条件 M1"))
            denied = ask("问错了，我想知道现在有多少条。")
            self.assertIn("未读取", denied)
            self.assertNotRegex(r"(?:当前读数|最近上报)\s*[0-9]", denied)
            self.assertNotRegex(r"(?:当前读数|最近上报)\s*[0-9]", ask("问错了，我想知道现在有多少人。"))
            self.assertFalse(checks)

    def test_purpose_change_and_fresh_revocation(self):
        for revoke in (False, True):
            with self.subTest(revoke=revoke), running() as (ask, _, rights, checks):
                self.assertIn("告警条件", ask("条件 M1"))
                if revoke:
                    rights.remove("x")
                reply = ask("问错了，我想知道现在有多少人。")
                self.assertEqual("最近上报 27。" in reply, not revoke)
                self.assertEqual(checks, [] if revoke else [("x", 1)])

    def test_other_port_or_control_consumes_the_answer(self):
        for mode in ("port", "control", "new_turn"):
            with self.subTest(mode=mode), running() as (ask, _, _, checks):
                self.assertIn("最近上报 27。", ask("M1"))
                if mode == "port":
                    self.assertNotRegex(r"(?:当前读数|最近上报)\s*[0-9]", ask("改为东台", 1))
                elif mode == "control":
                    ask("/停")
                    ask("/开")
                else:
                    ask("监测设置")
                self.assertNotRegex(r"(?:当前读数|最近上报)\s*[0-9]", ask("改为东台"))
                self.assertEqual(checks, [("x", 1)])
