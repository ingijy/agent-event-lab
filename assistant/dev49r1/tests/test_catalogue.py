"""A new catalogue changes behaviour without embedding source names in the parser."""
import unittest

from eventlab.reading_intent import ReadingRequest, reading_request, reading_hint


class Grounding(unittest.TestCase):
    def test_swap_inventory_and_unit_scope(self):
        for head, name, unit in (("南库","张力","N"), ("一层","总流速","m/s"), ("B线","色差","ΔE")):
            target = f"{head}{name}"
            catalog = (f"{head}功率（W）",f"{head} · {name}（{unit}）")
            for text in (f"请帮忙读一下{target}",f"能把{target}的数值告诉我吗？",
                         f"我想知道{target}现在是多少", f"{name}有多少{unit}？",
                         f"报一下{target}",f"目前{head}的{name}是几{unit}呀？"):
                with self.subTest(text=text):
                    self.assertEqual(reading_request(text,catalog),ReadingRequest(2))
                    self.assertEqual(reading_request(text,catalog[::-1]),ReadingRequest(1))
            extended = catalog + (f"旁路{name}（{unit}）",)
            self.assertEqual(reading_request(f"{name}多少？",extended),ReadingRequest(None,(2,3)))

    def test_minimum_authority(self):
        catalog = ("填充机流速（L/min）","备用泵流速（L/min）","储罐余量（L）")
        for text in ("教我怎么查填充机流速","别查填充机流速", "查填充机流速，再把泵打开",
                     "告诉我填充机流速的平均值", "填充机流速每晚多少", "他说“填充机流速是多少”",
                     "填充机流速报警值有多少","填充机流速是多少赫兹", "泵", "当前",
                     "读一下『备用泵流速』", "开启备用泵流速监测", "如果填充机流速为零呢"):
            with self.subTest(text=text):
                r = reading_request(text,catalog)
                self.assertTrue(not r or r.number is None,r)
        self.assertEqual(reading_hint("两路流速哪个更快？",catalog), (1,2))
        self.assertEqual(reading_hint("能给一下储罐的数据么",catalog), (3,))
        self.assertFalse(reading_hint("请先不要打断我",catalog))
        self.assertEqual(reading_request("现在读数呢",catalog),ReadingRequest(None,(1,2,3)))
        self.assertIsNone(reading_request("S2多少？", ("S20（kg）",)))
        self.assertIsNone(reading_request("S2多少？", ("GS2（kg）",)))

    def test_short_suffix_without_an_exact_match(self):
        for name in ("甲组电量（%）","昨日峰值（W）","曲线P3（G）"):
            self.assertNotEqual(reading_request("量？",(name,)),ReadingRequest(1))
        self.assertEqual(reading_request("电量百分之几？",("甲组电量（%）",)),ReadingRequest(None,(1,)))
        self.assertEqual(reading_request("电量百分之几？",("甲组 · 电量（%）",)),ReadingRequest(1))
        for label in ("不合格率", "未回收率", "非正常占比", "西楼 · 不合格率"):
            full = label.split("·")[-1].strip()
            self.assertEqual(reading_request(full[1:]+"是多少？",(label+"（%）",)),
                             ReadingRequest(None,(1,)))
        self.assertEqual(reading_request("电量百分之几？",("甲组电量（%）","乙组电量（%）")),
                         ReadingRequest(None,(1,2)))
        self.assertEqual(reading_request("A1 电量多少？",("A1电量（%）","A11电量（%）")),
                         ReadingRequest(1))

    def test_provider_may_suggest_but_never_read_or_operate(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from queue import Queue
        from eventlab.hub import EventHub, Feed, Watch
        from eventlab.model import Reply
        from eventlab.topics import FocusOwner, FocusSession

        for suggestion in ("measure_now", "measure_policy", "measure_other"):
            with self.subTest(action=suggestion):
                actual, prompts, seen = [], [], Queue()
                rows = {"privateid": dict(version=1,value=147)}
                hub = EventHub("me",{"bin":Feed(rows.get,lambda *args:True)},
                               watches={"bin":Watch(">",300,"西房计数（个）")})

                @contextmanager
                def gate(access):
                    actual.append(access)
                    yield True

                def accept(n):
                    seen.put(n)
                    return True

                def model(job):
                    prompts.append(job.messages())
                    return Reply('{"intent":"'+suggestion+'","term":""}',usage=(1,2),finish_reason="stop")

                user = FocusOwner(hub)
                app = FocusSession(hub,work="suggest",receiver=accept,topic_gate=gate,
                                   status_sources=("bin",),readings=[("bin","privateid","西房计数（个）")])
                with ThreadPoolExecutor(1) as pool:
                    done = pool.submit(app.run,model,max_calls=3)
                    try:
                        hub.port("bin").notify("privateid")
                        user.submit(1,"我只想了解大概情况")
                        first = seen.get(timeout=3)
                        self.assertEqual(first.kind,"notice")
                        self.assertNotIn("147",first.text)
                        self.assertEqual(len(prompts),1)
                        self.assertNotIn("privateid",str(prompts))
                        self.assertNotIn("西房",str(prompts))
                        self.assertNotIn("147",str(prompts))
                        self.assertFalse(actual)
                        user.submit(2,"M1")
                        answer = seen.get(timeout=3)
                        self.assertEqual(answer.kind,"answer")
                        self.assertIn("147",answer.text)
                        self.assertEqual(actual[0].purposes,{"read","status"})
                    finally:
                        hub.close()
                    self.assertEqual(done.result(timeout=4)["calls"],1)
