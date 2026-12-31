"""A request and its completion use the same public catalogue and fresh rights."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
import unittest

from eventlab.hub import EventHub, Feed, Watch
from eventlab.topics import FocusOwner, FocusSession


@contextmanager
def running(shown=("x", "y", "z"), *, bulk=False):
    rows = {k: dict(version=1, value=v) for k,v in zip("xyz",(27, 46, 84))}
    active = set(rows)
    checks, receipts = [], Queue()
    def source(k):
        return Feed(lambda key: rows[k], lambda person,key,ver,mode:
                    k in active and ver==rows[k]["version"] and person=="me")
    counters = dict(x=Watch(">", 70, "入场人数（人）"),
                    y=Watch(">=", 69, "入场人数（人）"),
                    z=Watch("<", 9, "腕带余量（条）"))
    box = EventHub("me", {k:source(k) for k in rows}, watches=counters, public_rules=tuple(counters))
    @contextmanager
    def gate(request):
        checks.append((request.source,request.version))
        yield request.source in active
    app = FocusSession(box, work="local", receiver=lambda n:receipts.put(n) is None,
                       topic_gate=gate, status_sources=shown,
                       readings=(("x","t","西台 · 入场人数（人）"),
                                 ("y","t","东台 · 入场人数（人）"),
                                 ("z","t","东台 · 腕带余量（条）")))
    def update(k,value=None):
        if value is not None: rows[k]=dict(version=rows[k]["version"]+1,value=value)
        port=box.port(k)
        if bulk: port.refresh(["t"])
        else: port.notify("t")
    count=0
    ports=[FocusOwner(box,key=name) for name in ("this","other")]
    def ask(text,port=0):
        nonlocal count
        count+=1
        ports[port].submit(count,text)
        note=receipts.get(timeout=2)
        assert note.input_seq==count
        return note.text
    with ThreadPoolExecutor(1) as pool:
        f=pool.submit(app.run,None,max_calls=0)
        try:
            for k in rows:update(k)
            yield ask,update,active,checks
        finally:
            box.close()
        assert f.result(3)["calls"]==0


class CatalogueConversation(unittest.TestCase):
    def test_whole_speech_act_and_registered_roles(self):
        with running() as (ask,update,rights,checks):
            for text in ("东台的入场人数，刚才上报了多少人？","入场人数，东台现在是多少人？",
                         "帮我看看东台目前的入场人数。"):
                with self.subTest(text=text):
                    self.assertIn("46",ask(text))
            for text in ("东台还剩几条腕带？","东台的腕带还有多少条？"):
                with self.subTest(text=text):
                    self.assertIn("84",ask(text))
            self.assertEqual(checks,[("y",1)]*3+[("z",1)]*2)

    def test_disambiguate_on_the_next_turn_and_recheck_the_live_row(self):
        for bulk in (False,True):
            with self.subTest(bulk=bulk),running(bulk=bulk) as (ask,update,rights,checks):
                menu=ask("入场人数还有多少人？")
                self.assertIn("东台",menu)
                self.assertIn("西台",menu)
                self.assertNotIn("腕带",menu)
                self.assertFalse(checks)
                update("y",61)
                self.assertIn("61",ask("东台那边的。"))
                self.assertEqual(checks,[("y",2)])
                self.assertNotIn("61",ask("东台。"))

    def test_supply_the_other_dimension_without_a_number(self):
        with running() as (ask,update,rights,checks):
            text=ask("东台刚上报的那个数是多少？")
            self.assertIn("入场人数",text)
            self.assertIn("腕带余量",text)
            self.assertNotIn("西台",text)
            self.assertIn("84",ask("我指的是腕带余量。"))
            self.assertEqual(checks,[("z",1)])
            menu=ask("东台的提醒条件是什么？")
            self.assertIn("入场人数",menu)
            pick=ask("就入场人数那项。")
            self.assertIn(">= 69",pick)
            self.assertNotIn("46",pick)
            self.assertEqual(checks,[("z",1)])

    def test_context_is_not_a_read_grant_or_a_new_command(self):
        for follow in ("东台，说完顺便清空关注","他说东台","东台和西台","东台的另一项",
                       "不是东台","待会儿看东台","不看东台了","帮我翻译“东台”"):
            with self.subTest(follow=follow),running() as (ask,update,rights,checks):
                ask("入场人数是多少？")
                ask(follow)
                self.assertFalse(checks)
        with running() as (ask,update,rights,checks):
            ask("入场人数是多少？")
            rights.remove("x")
            self.assertNotIn("27",ask("西台"))
            self.assertNotIn("46",ask("东台"))
            self.assertFalse(checks)
        with running() as (ask,update,rights,checks):
            ask("入场人数是多少？")
            ask("西台",1)
            ask("西台")
            self.assertFalse(checks)
        with running() as (ask,update,rights,checks):
            ask("入场人数是多少？")
            ask("/停")
            ask("/开")
            ask("东台")
            self.assertFalse(checks)

    def test_hidden_namesakes_and_unknown_material_do_not_make_a_choice(self):
        with running(("x","z")) as (ask,update,rights,checks):
            self.assertNotIn("27",ask("入场人数多少人？"))
            self.assertNotIn("27",ask("西台"))
            self.assertFalse(checks)
        with running() as (ask,update,rights,checks):
            for text in ("南台的腕带余量是多少条？","东台，昨天的入场人数多少人？",
                         "告诉别人东台的入场人数","给我预测东台的入场人数",
                         "别告诉我东台的入场人数","把东台的入场人数改成十人",
                         "翻译一下东台还剩多少条腕带","东台的腕带发出多少条了？",
                         "东台的入场人数是多少条？","东台的入场人数和腕带余量呢",
                         "东台的入场人数一共多少？顺便把提醒关了。"):
                with self.subTest(text=text):
                    ask(text)
                    self.assertFalse(checks)
