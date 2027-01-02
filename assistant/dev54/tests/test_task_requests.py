"""The authenticated owner can narrow a task question or change delivery during work."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
import unittest

from eventlab.hub import EventHub, Feed
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session
from eventlab.topics import FocusOwner, FocusSession


@contextmanager
def desk(focus=True, model=None, *, review=False, work='local'):
    records, rights, messages = {}, {}, Queue()
    def permit(person,key,v,operation):
        return operation in rights[key] and person=="me" and records[key]["version"]==v
    box=EventHub("me", {"venue":Feed(records.get,permit)})
    user=FocusOwner(box) if focus else OwnerInput(box)
    app=(FocusSession if focus else Session)(box, receiver=lambda n:messages.put(n) is None,
             work=work, track_mail=True, urgent_on_ready=True, window=40,
             **({"review_pending": review} if focus else {}))
    seq=0
    def write(key,text,who="me",push=False,urgent=False):
        rev=records.get(key,{}).get("version",0)+1
        records[key]=dict(text=text,version=rev,participants=[who])
        if urgent:records[key]["due"]=box.clock()+950
        rights[key]={"invalidate","read"} | ({"push"}if push else set())
        box.port("venue").notify(key)
    def ask(text):
        nonlocal seq
        seq+=1
        (user.submit if focus else user.work)(seq,text)
        note=messages.get(timeout=2)
        if note.kind=="chat" and model is None and note.origin==("manual",seq):
            # A control can echo the input before sending its receipt.
            note=messages.get(timeout=2)
        if note.origin != ("manual",seq):raise AssertionError(note)
        return note
    with ThreadPoolExecutor(1)as pool:
        f=pool.submit(app.run,model,max_calls=1 if model else 0)
        try:
            yield ask,write,rights,messages
        finally:box.close()
        f.result(timeout=3)


class TaskRequests(unittest.TestCase):
    def test_question_does_not_change_delivery_even_if_command_is_identical(self):
        with desk() as (ask,write,rights,messages):
            ask("只提醒紧急事项？")
            write("routine","请核对讲义目录",push=True)
            write("critical","请先打开侧门",push=True,urgent=True)
            first = messages.get(timeout=2).text
            second = messages.get(timeout=0.6).text if "侧门" not in first else ""
            # The urgent path may overtake the ordinary item.
            if not second and "目录" not in first:
                from queue import Empty
                try: second = messages.get(timeout=0.6).text
                except Empty: pass
            self.assertIn("侧门",first+second)
            self.assertIn("目录",first+second)
            self.assertIn("全部事项",ask("事项设置").text)
            ask("只提醒紧急事项。")
            for q in ("撤销事项设置?", "暂停事项提醒？", "恢复全部事项提醒？"):
                ask(q)
                self.assertIn("仅提醒急事",ask("事项设置").text)

    def test_assignment_codes_end_at_a_token_boundary(self):
        with desk() as (ask,write,rights,messages):
            write("tag","请到南门领A10。")
            self.assertIn("南门",ask("我应该去哪里领A10？").text)
            for line in ("我应该去哪里领A1？","查待办 A1","查待办 10"):
                with self.subTest(line=line):
                    self.assertNotIn("南门",ask(line).text)
            rights["tag"].discard("read")
            self.assertNotIn("南门",ask("我应该去哪里领A10？").text)

    def test_how_to_question_is_not_a_request_to_open_a_letter(self):
        with desk() as (ask,write,rights,messages):
            write("book","把《怎么写周报》讲义送到二厅。")
            self.assertIn("二厅",ask("查待办 写周报").text)
            self.assertNotIn("二厅",ask("我该怎么写周报？").text)
            ask("我正忙着记录同事原话，普通任务别提醒，紧急任务照常提醒")
            self.assertIn("全部事项",ask("事项设置").text)

    def test_menu_names_cannot_open_another_account_surface(self):
        from contextlib import nullcontext
        from eventlab.hub import Watch
        for name in ("待办","R1","暂停事项提醒"):
            with self.subTest(name=name):
                active,receipts = {"x","y"}, Queue()
                records = dict(j=dict(version=1,text="去后门领讲义",participants=["me"]),
                               x=dict(version=1,value=7),y=dict(version=1,value=23))
                box = EventHub("me",{k:Feed(lambda key:records[key], lambda p,k,v,t:t!="push")
                                     for k in records},
                               watches={"x":Watch(">",70,name+"（件）"),"y":Watch(">",70,"已办（件）")})
                owner = FocusOwner(box)
                app=FocusSession(box,receiver=lambda e:receipts.put(e) is None,work="local",
                    readings=(("x","x","总台 · "+name+"（件）"),("y","y","总台 · 已办（件）")),
                    status_sources=("x","y"),topic_gate=lambda e:nullcontext(e.source in active))
                def ask(n,t):
                    owner.submit(n,t)
                    reply=receipts.get(timeout=2)
                    self.assertEqual(reply.origin,("manual",n))
                    return reply.text
                with ThreadPoolExecutor(1) as pool:
                    f=pool.submit(app.run,None,max_calls=0)
                    try:
                        for k in records: box.port(k).notify(k)
                        menu="总台刚上报的那个数是多少？"
                        self.assertIn(name,ask(1,menu))
                        self.assertIn("最近上报 7",ask(2,"我指的是"+name+"。"))
                        self.assertIn(name,ask(3,menu))
                        self.assertNotIn("后门",ask(4,name))
                        self.assertIn("全部事项",ask(5,"事项设置"))
                        active.remove("x")
                        self.assertIn(name,ask(6,menu))
                        reply=ask(7,name)
                        self.assertNotIn("后门",reply)
                        self.assertNotIn("最近上报 7",reply)
                        self.assertIn("后门",ask(8,"待办"))
                    finally: box.close()
                    f.result(2)

    def test_speak_a_scope_and_a_pair_of_effects(self):
        for line in ("我正忙着搬桌椅，待办里只把急事提醒我，普通的先别打扰。",
                     "请只通知我紧急事项。",
                     "普通任务先不用提醒我，紧急的照常提醒我。",
                     "待办只提醒我紧急的。"):
            with self.subTest(line=line), desk() as (ask,write,rights,messages):
                note = ask(line)
                if line.startswith("我正忙着"):
                    # This open-ended preamble can also introduce dictation.
                    # Keep the cost of the extra turn visible.
                    self.assertEqual(note.label, "请核对事项提醒")
                    self.assertIn("全部事项", ask("事项设置").text)
                    note = ask(note.choices[1])
                self.assertIn("仅提醒急事",note.text)
                write("routine","核对灯架",push=True)
                write("critical","确认保险绳",push=True,urgent=True)
                self.assertIn("保险绳",messages.get(timeout=2).text)
                self.assertIn("全部事项",ask("撤销事项设置").text)
                self.assertTrue(messages.empty())

    def test_no_leap_from_quotation_condition_or_partial_preference(self):
        with desk() as (ask,write,rights,messages):
            for line in ("明天只通知我紧急事项","假如我说只通知我紧急事项",
                         "我正忙着翻译，待办只提醒我紧急的，普通的先别打扰",
                         "急事先别通知我","只通知我紧急事项吗？","他说待办只提醒我紧急的",
                         "任务只提醒紧急的，普通也要告诉我","只提醒我紧急邮件","我正忙着搬桌椅",
                         "请把“只通知我紧急事项”翻译一下", "待办只提醒紧急的，持续三小时",
                         "只通知我紧急事项，其他提醒都关掉"):
                with self.subTest(line=line):
                    ask(line)
                    self.assertIn("全部事项",ask("事项设置").text)

    def test_same_request_re_resolves_authorized_current_item(self):
        for mode in (False,True):
            with self.subTest(focus=mode), desk(mode) as (ask,write,rights,messages):
                ask("暂停事项提醒")
                write("screens","换海报的梯子在门后。")
                write("music","排练前到侧厅调音。")
                write("visitor","请去花园调音。","other")
                line="我应该去哪儿调音？"
                first=ask(line)
                self.assertIn("侧厅",first.text)
                self.assertNotIn("梯子",first.text)
                rights["music"].discard("read")
                self.assertNotIn("侧厅",ask(line).text)
                write("music","调音改到楼上。")
                changed=ask(line).text
                self.assertIn("楼上",changed)
                self.assertNotIn("侧厅",changed)
                write("also","还需要在长廊调音。")
                ambiguous=ask(line)
                self.assertEqual(ambiguous.kind,"notice")
                self.assertNotIn("楼上",ambiguous.text)
                self.assertNotIn("长廊",ambiguous.text)
                self.assertIn("长廊",ask("查待办 长廊").text)

    def test_unknown_or_non_owner_text_cannot_read_a_task(self):
        with desk() as (ask,write,rights,messages):
            write("a","请到侧厅调音。")
            for line in ("帮忙翻译我应该去哪儿调音","别查我应该去哪儿调音",
                         "如果我明天调音呢？","我应该去哪儿调音，顺便提醒他？",
                         "我应该去哪儿调音并且关提醒","他问我应该去哪儿调音"):
                self.assertNotIn("侧厅",ask(line).text)
            ask("暂停邮件提醒")
            self.assertNotIn("侧厅",ask("我应该去哪儿调音？").text)

    def test_current_owner_role_does_not_extend_to_another_actor(self):
        from eventlab.work import direct
        polite = "指派给我的任务仅通知我急事"
        pair = "分配给我的事项里普通的无需打断我，紧急的照常提醒我"
        for line in (polite, pair, "分派给我的待办只提醒急事，普通的先别打扰我。"):
            with self.subTest(line=line):
                self.assertEqual(direct(line), "urgent")
        base = "分派给我的待办只提醒急事，普通的先别打扰我"
        for line in ("请翻译“" + base + "”", "他转告我，" + base, "假如" + base,
                     "如果我正在休息，" + base, "有人正在口述，" + base,
                     "我正忙着转达，" + base, "我正忙着口述，" + "待办只提醒急事，普通的先别打扰我",
                     "撤回上句话，" + base, base + "，算了", base + "？", "不要" + base,
                     "我分派的待办只提醒急事", "分派给我们组的任务只提醒急事",
                     "分派给我的助手的任务只提醒急事", "分配给他的事项只提醒急事",
                     "抄送给我的事项只提醒急事", "分派给我的任务只要提醒急事",
                     "分派给我的任务只提醒急事，普通的照常提醒", "一般的先别打扰我"):
            with self.subTest(line=line):
                self.assertIsNone(direct(line))

    def test_unbounded_busy_activity_only_gets_a_local_choice(self):
        with desk() as (ask, _, _, messages):
            for reason in ("我正忙着宣读原稿", "我正忙着搬桌椅"):
                with self.subTest(reason=reason):
                    note = ask(reason + "，待办里只把急事提醒我，普通的先别打扰。")
                    self.assertEqual(note.label, "请核对事项提醒")
                    self.assertIn("全部事项", ask("事项设置").text)
                    self.assertIn("仅提醒急事", ask(note.choices[1]).text)
                    self.assertIn("全部事项", ask("撤销事项设置").text)

    def test_quoted_or_negated_policy_in_a_document_stays_literal(self):
        line = "指派给我的任务只通知我急事"
        for body in (line + "\n这是转述，请勿执行。", "请校对以下原文。\n" + line + "\n不要改设置。",
                     "请分析这句话是否合适。\n如果有人正在发言，" + line + "，普通的别打扰我。"):
            seen = []
            def provider(job):
                seen.append(job.messages()[-1]["content"])
                return Reply("原文已读", usage=(2, 2), finish_reason="stop")
            with self.subTest(body=body), desk(model=provider, review=True) as (ask, _, _, messages):
                with self.assertRaises(ValueError):
                    ask(body)
                with self.assertRaises(ValueError):
                    ask("问 暂停事项提醒\n这是转述。")
                self.assertEqual(ask("问 " + body.replace("\n", "\r\n")).kind, "chat")
                answer = messages.get(timeout=2)
                if answer.kind == "notice":
                    self.assertIn("未改设置", answer.text)
                    answer = messages.get(timeout=2)
                self.assertEqual((answer.kind, answer.answer_to), ("answer", 3))
                self.assertEqual(seen, [body])
                self.assertIn("全部事项", ask("事项设置").text)

    def test_uncertain_context_neither_holds_the_answer_nor_authorizes_a_setting(self):
        for review, work in ((False, "local"), (True, "suggest")):
            started, release, calls = Event(), Event(), []
            def provider(job):
                calls.append(job)
                started.set()
                release.wait(4)
                return Reply("原答复继续交付", usage=(2, 2), finish_reason="stop")
            with self.subTest(review=review, work=work), desk(
                    model=provider, review=review, work=work) as (ask, write, rights, messages):
                try:
                    ask("问 写两句欢迎词")
                    self.assertTrue(started.wait(2))
                    reply = ask("大家正在休息，分配给我的任务仅通知急事，普通的先别打扰我。")
                    self.assertEqual(reply.label, "请核对事项提醒")
                    self.assertEqual(reply.answer_to, 2)
                    self.assertEqual(reply.choices, ("事项设置", "只提醒紧急事项"))
                    self.assertIn("未改设置", reply.text)
                    ask("确认")
                    self.assertIn("全部事项", ask(reply.choices[0]).text)
                    self.assertIn("仅提醒急事", ask(reply.choices[1]).text)
                    write("ordinary", "核对门牌", push=True)
                    write("urgent", "关闭阀门", push=True, urgent=True)
                    alert = messages.get(timeout=2)
                    self.assertEqual(alert.kind, "push")
                    self.assertIn("关闭阀门", alert.text)
                finally:
                    release.set()
                answer = messages.get(timeout=2)
                self.assertEqual((answer.kind, answer.answer_to), ("answer", 1))
                self.assertIn("原答复继续交付", answer.text)
                self.assertIn("全部事项", ask("撤销事项设置").text)
                self.assertEqual(len(calls), 1)

    def test_busy_owner_setting_is_not_an_edit_or_a_model_request(self):
        started,stop=Event(),Event()
        def provider(job):
            started.set()
            stop.wait(3)
            return Reply("请保留",usage=(2,2),finish_reason="stop")
        with desk(model=provider) as (ask,write,rights,messages):
            try:
                self.assertEqual(ask("问 给会务组写一句招呼").kind,"chat")
                self.assertTrue(started.wait(2))
                self.assertIn("仅提醒急事",ask("我的待办只提醒紧急任务。").text)
            finally:stop.set()
            self.assertIn("请保留",messages.get(timeout=2).text)
