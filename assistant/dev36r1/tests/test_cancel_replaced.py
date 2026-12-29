"""Local cancellation must be linked to an ordinary question that the owner retired."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event as Signal
from unittest.mock import patch
import unittest

from eventlab.domain import Event
from eventlab.ingress import LiveInbox
from eventlab.model import ClientStop, LocalModel, Reply, Job
from eventlab.owner import OwnerInput
from eventlab.questions import QuestionJob, mentions
from eventlab.session import Session


def event(seq=1):
    return Event(0, "chat", "operator", seq, "请写一份清单")


def frame(text=None, end=False, bill=None):
    result = {"choices": []}
    if text is not None:
        result["choices"].append({"index": 0, "delta": {"content": text},
                                  "finish_reason": "stop" if end else None})
    if bill:
        a,b=bill
        result["usage"]=dict(prompt_tokens=a,completion_tokens=b,total_tokens=a+b)
    return ("data: "+json.dumps(result)+"\n").encode()


class Stream:
    status = 200
    def __init__(self, parts):
        self.parts=parts
        self.closed=False
    def close(self):
        self.closed=True
    def __iter__(self):
        return iter(self.parts)


class LocalCancellation(unittest.TestCase):
    def query(self, job, parts, opt=True, **options):
        with patch("eventlab.model.http.client.HTTPConnection")as make:
            client=make.return_value
            client.getresponse.return_value=Stream(parts)
            try:
                return LocalModel("private",cancel_replaced=opt)(job,**options)
            finally:
                client.close.assert_called_once()
                self.assertTrue(client.getresponse.return_value.closed)
                sent=json.loads(client.request.call_args.args[2])
                self.assertEqual(sent["messages"],job.messages())
                self.assertNotIn("cancel_replaced",sent)

    def test_disabled_by_default_and_always_report_final_usage(self):
        job=QuestionJob("chat",0,(event(),))
        job._stop.set()
        frames=[frame("示例"),frame("完成",True,(8,2)),b"data: [DONE]\n"]
        self.assertFalse(LocalModel("name").cancel_replaced)
        self.assertEqual(self.query(job,frames,False).usage,(8,2))
        with self.assertRaises(ClientStop):
            self.query(job,frames)
        self.assertEqual(self.query(job,frames[1:]).usage,(8,2))
        with self.assertRaises(ValueError):
            LocalModel("name",cancel_replaced=1)

    def test_partial_or_unrelated_requests_can_keep_their_own_policy(self):
        job=QuestionJob("chat",0,(event(),))
        frames=[frame("内容"),frame("",True,(8,2)),b"data: [DONE]\n"]
        self.assertEqual(self.query(job,frames).text,"内容")
        with self.assertRaises(ClientStop):
            self.query(job,frames,interrupt=lambda:True)
        ordinary=Job("chat",0,(event(),))
        self.assertEqual(self.query(ordinary,frames).usage,(8,2))

    def test_known_bill_takes_priority_over_a_late_cancel(self):
        job=QuestionJob("chat",0,(event(),))
        frames=[frame("示例",bill=(17,4)),frame("结束",True),b"data: [DONE]\n"]
        result=self.query(job,frames,on_content=lambda _:job._stop.set())
        self.assertEqual((result.text,result.usage),("示例结束",(17,4)))

    def test_cancel_while_reading_first_stream(self):
        b=LiveInbox()
        o=OwnerInput(b)
        got=[]
        stop=Signal()
        opened=Signal()
        def receive(n):
            got.append(n)
            if n.kind=="notice"and "作废"in n.text:
                stop.set()
            return True
        session=Session(b,receiver=receive)
        def delayed():
            opened.set()
            self.assertTrue(stop.wait(2))
            yield frame("旧的")
            self.fail("revoked stream was drained")
        def provider(job):
            if job.events[0].seq==1:
                return self.query(job,delayed())
            return Reply("新答复",usage=(11,3),finish_reason="stop")
        with ThreadPoolExecutor(1)as pool:
            task=pool.submit(session.run,provider,max_calls=2)
            try:
                o.post(1,"请拟稿")
                self.assertTrue(opened.wait(2))
                o.revise(2,1,"重新拟稿")
            finally:
                b.close()
            stats=task.result(5)
        self.assertEqual([n.answer_to for n in got if n.kind=="answer"],[2])
        self.assertEqual(stats["superseded"],1)
        self.assertEqual(session.usage(),dict(calls=2,cancelled=1,unknown=1,known_input=11,known_output=3,total=None))

    def test_known_and_missing_usage_do_not_get_confused(self):
        b=LiveInbox()
        s=Session(b,receiver=lambda n: True)
        self.assertEqual(s.usage()["total"],0)
        o=OwnerInput(b)
        o.post(1,"甲")
        o.post(2,"乙")
        b.close()
        s.run(lambda job:Reply("答复",usage=(12,2),finish_reason="stop"))
        self.assertEqual(s.usage()["total"],28)
        self.assertNotIn("甲",str(s.usage()))


class OwnerTargets(unittest.TestCase):
    def ask(self,*qs):
        got=[]
        sent=[]
        b=LiveInbox()
        app=Session(b,receiver=lambda n:got.append(n)or True)
        owner=OwnerInput(b)
        for i,question in enumerate(qs,1):
            owner.post(i,question)
        b.close()
        def provider(job):
            sent.append(job.events[0].seq)
            return Reply("已答",finish_reason="stop")
        result=app.run(provider)
        return sent,got,result

    def test_codes_and_titles_are_whole_identifiers(self):
        for text,name in [("订货单 D409 的清单","D409"),("【航路】介绍天气","航路"),
                          ("航路，介绍天气","航路"),("航路有 32 个节点","航路")]:
            self.assertTrue(mentions(text,name),text)
        for text,name in [("X19 和 Y12 哪个快","X19"),("【航路东】介绍天气","航路"),
                          ("题干出现“ X19 ”","X19"),("航路图，核对说明","航路"),
                          ("资料中写道航路关闭","航路"),("X198 的任务","X19")]:
            self.assertFalse(mentions(text,name),text)

    def test_weak_reference_asks_and_explicit_choice_operates(self):
        for title in ["东二楼", "二楼图", "转述“二楼”"]:
            sent,got,result=self.ask(title+"，看仓库。","撤回刚才二楼的问题。")
            self.assertEqual(sent,[1])
            self.assertEqual(result.get("superseded",0),0)
            self.assertTrue(any(n.kind=="notice"and"/撤 "in n.text for n in got))
        sent,got,result=self.ask("南峰，拟一个名字。","南峰，拟一个颜色。",
                "取消刚才关于南峰的提问。","撤回提问 2。")
        self.assertEqual(sent,[1])
        self.assertEqual(result.get("superseded",0),1)
        self.assertEqual([n.answer_to for n in got if n.kind=="answer"],[1])

    def test_explicit_number_is_a_label_not_an_ordinal(self):
        sent,got,result=self.ask("/查","继续起草开场白","取消提问 1。")
        self.assertEqual(sent,[2])
        self.assertFalse(result.get("superseded"))
        self.assertTrue(any(n.kind=="notice" and "/撤 "in n.text for n in got))
        sent,_,_=self.ask("/查","再写一个例子","撤销提问2")
        self.assertEqual(sent,[])

    def test_text_containing_command_is_not_a_change(self):
        for line in ["如果撤回提问 1 会怎样？","文档写着“撤销提问 1”，请翻译。",
                     "撤销提问 1 是什么意思？","我没有要求取消提问 1。"]:
            sent,_,result=self.ask("讨论流程",line)
            self.assertEqual(sent,[1,2],line)
            self.assertFalse(result.get("superseded"))

    def test_missing_item_never_falls_back_to_new_request(self):
        sent,got,_=self.ask("西岸，设计草图","请取消东岸那道题。")
        self.assertEqual(sent,[1])
        self.assertTrue(any(n.kind=="notice"and"未撤回"in n.text for n in got))

    def test_local_operation_cannot_hide_inside_a_new_ordinary_question(self):
        for body in ["只查一次来信 档案", "查来信 合同", "/开", "撤回提问 3",
                     "换成只查一次来信 档案"]:
            for change in ("更正提问 1，改成"+body, "/改 1 换成 "+body):
                with self.subTest(change=change):
                    sent,got,result=self.ask("西岸，设计草图",change)
                    self.assertEqual(sent,[1])
                    self.assertFalse(result.get("superseded"))
                    self.assertTrue(any(n.kind=="notice" and "/撤 "in n.text for n in got))

    def test_control_is_not_a_replacement(self):
        sent,got,_=self.ask("西岸，设计草图","更正提问 1，改成暂停邮件提醒。")
        self.assertEqual(sent,[1])
        self.assertFalse(any(n.kind=="control" for n in got))


if __name__=="__main__":
    unittest.main()
