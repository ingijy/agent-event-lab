"""Owner, schema, version, job and real receipt boundaries of count alerts."""
import json
import unittest

from eventlab.conditions import Columns
from eventlab.facts import Feed, Watch
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.model import Reply
from eventlab.owner import OwnerInput
from eventlab.work import WorkIntent


class Clock(EventHub):
    now = 0

    def clock(self):
        return self.now


BOOKS = Columns("借阅", "馆藏本数", "预约人数", "本")
FIELDS = dict(version="rev", first="stock", second="demand", participants="staff",
              completed_by="finished", until="until", state="step", requires="parents")
REQUEST = "对照 books 预约的人太多，不够借了就叫我"
DIRECT = "对照 books 馆藏本数小于预约人数时提醒我"
PICK = "采用对照 1 <"
GOOD = '{"condition":"预约人数 > 馆藏本数"}'


class Desk:
    def __init__(self, *, work="local", hook=None, slots=1):
        self.rights = {"read", "push", "invalidate", "status"}
        self.rows, self.notes, self.sources, self.checks = {}, [], {}, []

        def permit(person, key, rev, purpose):
            self.checks.append((person, key, rev, purpose))
            return (person == "u" and self.rows[key]["rev"] == rev and purpose in self.rights)

        feed = Feed(self.rows.get, permit, columns=FIELDS, compare=BOOKS,
                    states=dict(open="open", done="done", gap="unverified", gone="cancelled"))
        self.box = Clock("u", {"books":feed, "desk":Feed(self.sources.get, lambda *a: True)})

        def receive(note):
            self.notes.append(note)
            if hook:
                hook(self, note)
            return True
        self.app = IntegratedSession(self.box, work=work, window=10, slots=slots,
                                     receiver=receive, on_chat_limit="report")

    def drain(self, t):
        assert t >= self.box.now
        self.box.now = t
        while (ev := self.box.pop_due(t)) is not None:
            self.app.arrive(ev)
        self.app.flush(t)

    def say(self, t, n, text, **kw):
        self.box.now = t
        self.app.owner.submit(n, text, **kw)
        self.drain(t)

    def model(self, job, t=10, reply=GOOD, reason="stop"):
        self.box.now = t
        self.app.finish(job, job.ready, t, Reply(reply, usage=(63,9), finish_reason=reason))

    def post(self, t, rev, a, b, *, key="order", group=False, **kw):
        self.box.now = t
        row = dict(rev=rev, staff=["u"], stock=a, demand=b, finished=[], until=None,
                   step="open", parents=[], text="私有备忘", instruction="采用对照 1 <")
        row.update(kw)
        self.rows[key] = row
        port = self.box.port("books")
        got, = port.refresh([key]) if group else port.notify(key)
        self.drain(t)
        return got

    @property
    def pushes(self):
        return [n for n in self.notes if n.kind == "push"]

    @property
    def symbol(self):
        return self.box._preference("books").symbol


class Conditions(unittest.TestCase):
    def test_entire_expression(self):
        self.assertEqual(BOOKS.exact(" 预约人数 >= 馆藏本数。"), "<=")
        self.assertEqual(BOOKS.exact("预约人数不等于馆藏本数时提醒我"), "!=")
        self.assertEqual(BOOKS.exact("馆藏本数 = 预约人数"), "==")
        for text in ("馆藏本数 < 预约人数吗？", "馆藏本数 > 预约人数，仅今天", "预约人数 < 预约人数",
                     "听说馆藏本数不等于预约人数", "馆藏本数=预约人数=10"):
            self.assertIsNone(BOOKS.exact(text))

    def test_bindings(self):
        for name in ("", " 甲", "甲==乙", "甲\n乙", "乙"):
            with self.assertRaises(ValueError):
                Columns("示例", name, "乙", "个")
        for changes in ({"second":"stock"}, {"copies":"copy"}, {"value":"meter"}):
            with self.assertRaises(ValueError):
                Feed(dict.get, lambda *a: True, columns={**FIELDS,**changes}, compare=BOOKS)
        with self.assertRaises(ValueError):
            Feed(dict.get, lambda *a: True, compare=BOOKS)
        with self.assertRaises(ValueError):
            feed = Feed(dict.get, lambda *a: True, columns=FIELDS, compare=BOOKS)
            EventHub("u", {"books":feed}, watches={"books":Watch("<",0,"个")})

    def test_all_relations_and_both_ports(self):
        for op, bits in (("<","100"),("<=","110"),("==","010"),("!=","101"),(">=","011"),(">","001")):
            for group in (False, True):
                with self.subTest(op=op, grouped=group):
                    d = Desk()
                    d.say(1,1,"对照 books 馆藏本数 "+op+" 预约人数")
                    self.assertEqual(d.symbol,op)
                    for i in range(3):
                        d.post(20+30*i,1,i,1,key=f"row{i}",group=group)
                        d.drain(35+30*i)
                        self.assertEqual(len(d.pushes),bits[:i+1].count("1"))
                    self.assertTrue(all("私有" not in n.text for n in d.notes))
                    self.assertFalse(d.app.out["calls"])

    def test_open_close_reopen_same_subject(self):
        d = Desk()
        d.say(1,1,DIRECT)
        for i,val in enumerate((2,1,0,2,1),1):
            d.post(30*i,i,val,2)
            d.drain(30*i+12)
        self.assertEqual([n.label for n in d.pushes],["提醒","更正","提醒"])
        self.assertIn("R1",d.pushes[1].text)
        self.assertIn("R2",d.pushes[2].text)

    def test_every_record_is_still_authorized(self):
        d = Desk()
        d.say(1,1,DIRECT)
        for i,kw in enumerate((dict(staff=["x"]),dict(finished=["u"]),dict(until=5),
                               dict(step="gone"),dict(step="done"),dict(step="gap")),1):
            d.post(30*i,i,1,2,**kw)
            d.drain(30*i+20)
        self.assertFalse(d.pushes)
        d.rights.discard("push")
        d.post(240,7,1,3)
        d.drain(270)
        self.assertFalse(d.pushes)
        d.rights.add("push")
        d.post(300,8,1,3)
        d.rights.discard("push")
        d.drain(320)
        self.assertFalse(d.pushes)
        self.assertTrue(any(x[-1]=="push" for x in d.checks))

    def test_untrusted_or_invalid_counts_never_trigger(self):
        d = Desk()
        d.post(1,1,1,2)
        d.drain(15)
        self.assertIsNone(d.symbol)
        d.say(16,1,DIRECT)
        for i,x in enumerate((True, -1, 0.5, "1", 2**63, None)):
            self.assertEqual(d.post(30+20*i,2,x,2).status, "unresolved")
        self.assertEqual(d.post(170,2,1,2,staff=None).status, "unresolved")
        d.drain(190)
        self.assertFalse(d.pushes)

    def test_future_only_no_aba_revival(self):
        d = Desk()
        d.post(1,1,0,1)
        d.say(2,1,DIRECT)
        d.post(3,1,0,1)
        d.drain(20)
        self.assertFalse(d.pushes)
        d.post(21,2,0,1)
        d.say(22,2,"停用对照 books")
        d.say(23,3,DIRECT)
        d.drain(40)
        self.assertFalse(d.pushes)
        d.post(41,2,0,1)
        d.drain(60)
        self.assertFalse(d.pushes)
        d.post(61,3,1,2)
        d.drain(90)
        self.assertEqual(len(d.pushes),1)

    def test_equal_difference_is_not_same_fact(self):
        d = Desk()
        d.say(1,1,DIRECT)
        d.post(2,1,1,2)
        changed = d.post(3,1,2,3)
        self.assertEqual(changed.issue,"conflict")
        self.assertEqual(d.post(4,1,1,2).issue,"conflict")
        d.drain(20)
        self.assertFalse(d.pushes)
        d.post(21,2,1,2)
        d.drain(40)
        self.assertEqual(len(d.pushes),1)

    def test_prerequisite_and_expiry(self):
        d = Desk()
        d.say(1,1,DIRECT)
        d.sources["prior"] = dict(version=1, state="open", participants=["x"], text="private")
        d.box.port("desk").notify("prior")
        d.post(10,1,0,1,parents=[["desk","prior"]], until=100)
        d.drain(30)
        self.assertFalse(d.pushes)
        d.sources["prior"].update(version=2, state="done")
        d.box.port("desk").notify("prior")
        d.drain(40)
        d.drain(60)
        self.assertEqual(len(d.pushes),1)
        d.box.now=100
        d.box.advance()
        d.drain(100)
        d.drain(120)
        self.assertEqual([n.label for n in d.pushes],["提醒","更正"])


class Proposals(unittest.TestCase):
    def test_only_public_names_then_owner_decides(self):
        d = Desk(work="suggest")
        d.post(0,1,503,718)
        d.say(1,1,REQUEST)
        job = d.app.take(1)
        self.assertIsInstance(job, WorkIntent)
        body = json.dumps(job.messages(),ensure_ascii=False)
        for x in ("u私有","私有备忘","503","718","采用对照","books"):
            self.assertNotIn(x,body)
        self.assertEqual(len(job.response_schema()["properties"]["condition"]["enum"]),13)
        d.model(job)
        self.assertIsNone(d.symbol)
        self.assertIn(PICK,d.notes[-1].choices)
        self.assertIn("相等不响",d.notes[-1].text)
        d.say(15,2,PICK)
        d.say(16,3,"查看对照 books")
        self.assertIn("馆藏本数", d.notes[-1].text)
        self.assertEqual(d.symbol,"<")
        d.say(17,4,"停用对照 books")
        d.say(18,5,PICK)
        self.assertIsNone(d.symbol)

    def test_disagree_without_repeating(self):
        d=Desk(work="suggest")
        d.say(1,1,REQUEST)
        d.model(d.app.take(1))
        d.say(15,2,"采用对照 1 <=")
        self.assertEqual(d.symbol,"<=")
        self.assertIn("相等也响", d.notes[-1].text)

    def test_skip_corrupt_truncated_or_other_effect(self):
        for answer,reason in [('{"condition":"SKIP"}',"stop"), (GOOD,"length"),
                ('{"condition":"停用对照 books"}',"stop"), (GOOD[:-1]+',"more":"X"}',"stop"),
                ('{"condition":"SKIP","condition":"预约人数 > 馆藏本数"}',"stop"), ("<","stop")]:
            with self.subTest(answer=answer,reason=reason):
                d = Desk(work="suggest")
                d.say(1,1,REQUEST)
                d.model(d.app.take(1),reply=answer,reason=reason)
                d.say(15,2,PICK)
                self.assertIsNone(d.symbol)
                self.assertEqual(len(d.app.out["calls"]),1)

    def test_incomplete_or_timed_out_provider_does_not_abort_reporting_session(self):
        def timeout(job):
            raise TimeoutError("simulated timeout")

        for model in (lambda job: Reply("{",usage=(22,1),finish_reason="length"), timeout):
            d=Desk(work="suggest")
            d.app.owner.submit(1,REQUEST)
            d.box.close()
            result=d.app.run(model,max_calls=1)
            self.assertEqual(result["calls"],1)
            self.assertEqual(result["unanswered"],1)
            self.assertIsNone(d.symbol)
            self.assertEqual(d.app.usage()["total"],None if model is timeout else 23)
            self.assertNotIn("采用对照",d.notes[-1].text)

    def test_while_showing_no_approval(self):
        def hook(d,n):
            if n.label=="核对提醒条件":
                d.box.now = 12
                d.app.owner.submit(2, PICK)
                d.box.now = 14
        d = Desk(work="suggest",hook=hook)
        d.say(1,1,REQUEST)
        d.model(d.app.take(1))
        d.drain(20)
        self.assertIsNone(d.symbol)

    def test_grant_is_bound_before_queue_and_separate_from_user_changes(self):
        for during in (False,True):
            d=Desk()
            d.box.now=1
            if during:
                d.box.allow_comparison("books",False)
            d.app.owner.submit(1,DIRECT)
            d.box.allow_comparison("books",False)
            d.box.allow_comparison("books",True)
            d.drain(5)
            d.post(10,1,0,1)
            d.drain(25)
            self.assertIsNone(d.symbol)
            self.assertFalse(d.pushes)
            d.box.now=30
            d.app.owner.work(2,DIRECT)
            d.app.owner.submit(3,"停用对照 books")
            d.drain(31)
            self.assertIsNone(d.symbol)
            self.assertEqual([n.label for n in d.notes[-2:]],["对照设置","对照设置"])
            d.say(35,4,DIRECT)
            d.post(40,2,0,1)
            d.drain(55)
            self.assertEqual(len(d.pushes),1)

    def test_no_menu_when_next_millisecond_is_already_too_late(self):
        d=Desk(work="suggest")
        d.say(1,1,REQUEST)
        d.model(d.app.take(1),t=60000)
        self.assertFalse(d.app.work._menu)
        self.assertFalse(any(n.label=="核对提醒条件" for n in d.notes))

    def test_expired_or_wrong_owner_never_applies(self):
        for kind in ("early","simultaneous","late","queued","other","window","skipped","disable"):
            with self.subTest(kind=kind):
                d=Desk()
                d.say(1,1,REQUEST)
                self.assertIn(PICK,d.notes[-1].choices)
                if kind in ("early","simultaneous"):
                    d.say(10,2,PICK,issued=int(kind=="simultaneous"))
                elif kind=="late":
                    d.say(60001,2,PICK)
                elif kind=="queued":
                    d.box.now=2
                    d.app.owner.submit(2,PICK)
                    d.drain(60001)
                elif kind=="other":
                    d.say(3,2,"查看对照 books")
                    d.say(5,3,PICK)
                elif kind=="window":
                    d.box.now=4
                    OwnerInput(d.box,"alt").work(2,PICK)
                    d.drain(4)
                elif kind=="skipped":
                    d.say(3,3,PICK)
                else:
                    d.box.allow_comparison("books",False)
                    d.box.allow_comparison("books",True)
                    d.say(5,2,PICK)
                self.assertIsNone(d.symbol)

    def test_during_model_superseded_job_is_counted(self):
        for kind in ("turn","grant","other","queued"):
            d=Desk(work="suggest")
            d.say(1,1,REQUEST)
            job=d.app.take(1)
            if kind=="turn":
                d.say(2,2,"停用对照 books")
            elif kind=="grant":
                d.box.allow_comparison("books",False)
                d.box.allow_comparison("books",True)
            elif kind=="other":
                d.say(3,2,"问 二乘三是多少")
            else:
                d.box.now=3
                d.app.owner.submit(2,PICK)
            d.model(job)
            d.drain(12)
            self.assertIsNone(d.symbol)
            self.assertFalse(any(n.label=="核对提醒条件" for n in d.notes))
            self.assertTrue(d.app.out["calls"][-1].get("superseded"))

    def test_regular_question_and_body_have_no_effect(self):
        d=Desk()
        d.say(1,1,"问 "+DIRECT)
        d.sources["foreign"]=dict(version=1,participants=["u"],text=DIRECT)
        d.box.port("desk").notify("foreign")
        d.drain(20)
        self.assertIsNone(d.symbol)
        self.assertFalse(any(n.label=="核对提醒条件" for n in d.notes))
