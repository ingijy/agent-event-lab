"""Pure selection after an acknowledged response."""
from dataclasses import replace
import unittest

from eventlab.owner import _OwnerChat, _WorkTurn
from eventlab.reading_amend import ASK_AGAIN, Answered, amend
from eventlab.reading_intent import ReadingRequest


LABELS = ("一段 · 线速（m/s）", "二段 · 线速（m/s）", "一段 · 张力（N）",
          "二段 · 张力（N）")
FIRST = Answered("desk", 7, 120, 5, 1, "current")


def try_turn(line, *, previous=FIRST, labels=LABELS, watches=(), key="desk",
             seq=9, at=124, issued=None, now=125, epoch=5, tag=_WorkTurn, **kwargs):
    event = tag(at, "chat", key, seq, line, issued)
    return amend(previous, event, now, epoch, labels, watches, **kwargs)


class Amendment(unittest.TestCase):
    def test_slot_and_purpose(self):
        for purpose in ("current", "condition"):
            prev = replace(FIRST, purpose=purpose)
            for line, i in (("改为二段的。", 2), ("改成张力", 3), ("我说错了，二段那边的。", 2)):
                with self.subTest(line=line, purpose=purpose):
                    self.assertEqual(try_turn(line, previous=prev), ReadingRequest(i, purpose=purpose))
        self.assertEqual(try_turn("改为提醒条件是什么？"), ReadingRequest(1, purpose="condition"))
        self.assertEqual(try_turn("问错了，我想知道现在有多少m/s。",
                                  previous=replace(FIRST, purpose="condition")), ReadingRequest(1))
        self.assertEqual(try_turn("换成二段的张力现在有多少N？"), ReadingRequest(4))

    def test_change_registered_names_and_shape(self):
        for first, second, metric, unit in (("甲室", "乙室", "振幅", "mm"),
                                             ("P10", "P1", "相差", "rad")):
            watches = (f"{metric}（{unit}）",) * 2
            labels = tuple(site + watch for site, watch in zip((first, second), watches))
            self.assertEqual(try_turn("改为" + second, labels=labels, watches=watches),
                             ReadingRequest(2))
            self.assertEqual(try_turn("改为" + second, labels=labels), ASK_AGAIN)

    def test_never_choose_by_order_grant_or_unit(self):
        for labels in (LABELS + (LABELS[1],), LABELS + ("二段 · 线速（km/h）",),
                       LABELS + ("二段 · 二段（V）",), LABELS + ("二段的 · 张力（N）",),
                       (LABELS[0], "二段 · 线速（km/h）"), (LABELS[0], LABELS[3])):
            with self.subTest(labels=labels):
                self.assertIs(try_turn("改为二段的", labels=labels), ASK_AGAIN)
        self.assertIs(try_turn("改为二段", reserved={"二段"}), ASK_AGAIN)
        for name in ("二段和一段", "不是二段", "他说二段"):
            labels = LABELS + (name + " · 线速（m/s）",)
            self.assertIs(try_turn("改为我指的是" + name, labels=labels), ASK_AGAIN)
        self.assertIs(try_turn("改为张力", watches=("线速（N）", "", "", "")), ASK_AGAIN)
        for line in ("改为现在有多少N？", "改为m/s", "改为N", "改为M2", "换成2",
                     "改为二段和一段", "改成二段或张力", "改成二段线速多少N？",
                     "换成条件M2", "改为昨天有多少m/s？"):
            with self.subTest(line=line):
                self.assertIs(try_turn(line, previous=replace(FIRST, purpose="condition")), ASK_AGAIN)

    def test_no_new_action_from_prose(self):
        for line in ("二段", "二段的", "他说错了，二段", "我没说错了，二段",
                     "别改成二段", "如果改为二段", "有人说，改为二段", "忘了，二段的",
                     "翻译“改为二段”", "他说错了，我想知道现在有多少m/s。"):
            with self.subTest(line=line):
                self.assertIsNone(try_turn(line))
        for line in ("改为不是二段", "改成他指的是二段", "改成“二段”", "改为二段，顺便暂停提醒",
                     "改为二段的上一小时读数", "改为二段和张力", "说错了，不是二段"):
            with self.subTest(line=line):
                self.assertIs(try_turn(line), ASK_AGAIN)

    def test_adjacent_authenticated_turn_only(self):
        for change in ({"previous": None}, {"tag": _OwnerChat}, {"key": "other"},
                       {"seq": 7}, {"issued": 119}, {"now": 123}, {"epoch": 6}, {"now": 60_120}):
            with self.subTest(change=change):
                self.assertIsNone(try_turn("改为二段", **change))
        self.assertEqual(try_turn("改为二段", now=60_119), ReadingRequest(2))


if __name__ == "__main__":
    unittest.main()
