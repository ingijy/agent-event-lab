"""Draft only from a recognised device, a measured amount and a compatible action."""
import unittest

from eventlab.choices import describe_choices
from eventlab.devices import MeterSpec
import test_confirmed_choice as driving


SPECS = {"tray":MeterSpec("甲纸仓", "余纸", "张", 200, 10, 6000)}


class Grounding(unittest.TestCase):
    def test_a_verb_is_not_a_second_measurement(self):
        words = "甲纸仓的提醒请帮我调整一下，以后不到37张才喊我补纸。"
        plain = words.replace("一下", "")
        for text in (words, plain):
            with self.subTest(text=text):
                aim = describe_choices(text,SPECS)
                self.assertEqual([(x.action,x.alias,x.limit) for x in aim.requests],[("set","tray",36)])
                self.assertEqual([text[a:b] for a,b in aim.amount_spans],["37张"])
                self.assertEqual(aim.number,37)

    def test_classifiers_must_not_eat_measurements_or_extra_constraints(self):
        for text in ("甲纸仓的提醒请帮我调整一张，以后不到37张才喊我补纸。",
                     "甲纸仓帮我改一下两次，低于37张才通知我补纸。",
                     "甲纸仓帮我改一下，低于37张才通知我补纸，一次就够。",
                     "转述甲纸仓帮我改一下，低于37张就通知我。",
                     "甲纸仓帮我改一下，低于37张才通知我补纸，不能低于28张。",
                     "甲纸仓的提醒改成37张，超过41张时也要提醒。",
                     "甲纸仓给我设一个，低于37张时提醒我，只有本周。",
                     "甲纸仓提醒请改一下，低于零点七张就通知我。"):
            with self.subTest(text=text):
                self.assertEqual(describe_choices(text, SPECS).requests,())
        specs = dict(SPECS, bell=MeterSpec("乙木鱼","余次","下",100,5,6000))
        self.assertFalse(describe_choices("甲纸仓的提醒请改一下，不到37张叫我补纸。", specs).requests)
        self.assertFalse(describe_choices("乙木鱼的提醒请改一下，不到37下叫我。", specs).requests)

    def test_the_missing_value_of_a_lookup_is_not_an_edit(self):
        text = "请帮我查一下，甲纸仓个人提醒设在多少张？"
        self.assertEqual([(r.action,r.alias) for r in describe_choices(text,SPECS).requests],
                         [("show","tray")])
        for text in ("甲纸仓个人提醒设在多少张，帮我改成35张。",
                     "甲纸仓个人提醒设在多少张，帮我关掉。",
                     "帮我查一下甲纸仓改成37张的提醒。",
                     "甲纸仓预警设置是多少张，调整一下。"):
            with self.subTest(text=text):
                self.assertFalse(describe_choices(text,SPECS).requests)

    def test_menu_needs_an_explicit_owner_selection_at_both_entrances(self):
        first = "库存台提醒帮我调整一下，以后备料不到37箱才提醒我去补。"
        for integrated in (True,False):
            for mode in ("", "aba", "during", "other", "silent", "deny"):
                with self.subTest(route=integrated, mode=mode):
                    t = driving.ConfirmedWarnings()
                    notes, limit, checks=t.check_path(first=first,integrated=integrated,mode=mode,delay=10)
                    self.assertIn("库存台（store）降至 36 箱或以下",notes[0].text)
                    self.assertEqual(limit,36 if mode=="" else None)
                    if mode=="":
                        self.assertEqual(checks[0],(110,"store","set",36))

if __name__ == "__main__":
    unittest.main()
