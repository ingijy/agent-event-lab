"""Owner corrections exercise the whole receive path with no network or model service."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from eventlab.ingress import LiveInbox
from eventlab.model import Reply
from eventlab.session import OwnerInput, Session
from eventlab.questions import Questions, parse_edit
from types import SimpleNamespace


class RevisionTurnTests(unittest.TestCase):
    def deliver(self, *lines, after=0):
        notes, requests = [], []
        box = LiveInbox()
        endpoint = OwnerInput(box)
        for i, line in enumerate(lines[:after] if after else lines, 1):
            endpoint.post(i, line)
        if not after:
            box.close()
        def receive(note):
            notes.append(note)
            if after and note.admitted == after and note.label == "待确认":
                self.assertIn("确认提问", note.text)
                for number, text in enumerate(lines[after:], after+1):
                    endpoint.post(number, text)
                box.close()
            return True
        def answer(job):
            e, = job.events
            requests.append((e.seq, e.value))
            return Reply("答复 " + str(e.seq), finish_reason="stop")
        app = Session(box, receiver=receive)
        if after:
            with ThreadPoolExecutor(1) as runner:
                task = runner.submit(app.run, answer)
                try:
                    result = task.result(3)
                finally:
                    box.close()
        else:
            result = app.run(answer)
        self.assertEqual(len(notes), result["visible"])
        return requests, notes, result.get("superseded", 0)

    def test_complete_replacement_without_changing_explicit_command(self):
        req, notes, retired = self.deliver("慢算 5 x 7", "上一问作废，改算 8 x 7")
        self.assertEqual(retired, 1)
        self.assertEqual(req, [(2, "算 8 x 7")])
        self.assertEqual([n.answer_to for n in notes if getattr(n,"answer_to",None)], [2])
        self.assertEqual(parse_edit("/改 1 改算 8 x 7").replacement, "改算 8 x 7")

    def test_another_verb_and_disallowed_payloads(self):
        self.assertEqual(self.deliver("帮我拟提纲", "上一题作废，改写三句介绍。")[0], [(2,"写三句介绍")])
        for ending in ["改查来信 海报", "改查设备 帆布", "改为 /停", "改成撤回提问 1",
                       "改为 如果能得到批准就翻译", "改为恢复邮件提醒", "改为改成 /开"]:
            req, notes, retired = self.deliver("慢算 2 * 2", "上一题作废，"+ending)
            self.assertEqual((len(req), retired), (1, 0), ending)
            self.assertTrue(any(n.label=="待确认" for n in notes), ending)

    def test_changed_quantity_is_corroboration_not_a_global_search(self):
        q = "请帮我算露营节预算，7 组每组 5 盏灯。"
        fix = "撤回刚才露营节的计算，改为 3 组每组 5 盏灯。"
        req, _, retired = self.deliver("别忘了写提纲", q, fix)
        self.assertEqual((retired,[k for k,_ in req]),(1,[1,3]))
        for old, change in [
                ("抄录原文“"+q+"”", fix), (q.replace("露营节","晨光露营节"),fix),
                (q, fix.replace("组每组","台每台")), (q, fix.replace("5 盏灯","6 个帐篷")),
                (q, "撤销刚才露营节的计算。"), (q, fix.replace("3 组每组", "7 组每组")),
                ("【露营节西区】"+q,fix), (q,fix.replace("计算","请求"))]:
            self.assertEqual(self.deliver(old,change)[2],0,(old,change))
        self.assertEqual(self.deliver(q,q.replace("预算","物料"),fix)[2],0)

    def test_clarification_is_one_owner_turn_and_scoped_to_displayed_choices(self):
        same = ("【石桥】整理提纲","石桥，准备讲稿","取消刚才石桥的问题。")
        req, notes, retired = self.deliver(*same,"确认提问 2",after=3)
        self.assertEqual((retired,[i for i,_ in req]),(1,[1]))
        self.assertTrue(any(n.label=="待确认" and "确认提问" in n.text for n in notes))
        self.assertTrue(any(n.label=="更正" and "提问 2" in n.text for n in notes))
        self.assertEqual(self.deliver(*same, "/查","确认提问 2",after=3)[2],0)
        self.assertEqual(self.deliver("保留的其他事",*same,"确认提问 1",after=4)[2],0)
        self.assertEqual(self.deliver(*same,"确认提问 8","确认提问 2",after=3)[2],0)
        self.assertEqual(self.deliver(*same,"“确认提问 2”这句话怎么翻译？",after=3)[2],0)
        self.assertEqual(self.deliver(*same,"确认提问 2","确认提问 1",after=3)[2],1)

    def test_confirmation_of_replacement_reuses_only_the_proposed_question(self):
        original=("海浪，解释形成原因。","海浪，拟一段前言。")
        req, _, retired = self.deliver(*original,"撤销刚才海浪的提问，改为解释引力。","确认提问 1",after=3)
        self.assertEqual(retired,1)
        self.assertEqual(req,[(2,original[1]),(4,"改为解释引力")])
        req, _, retired = self.deliver(*original,"撤销刚才海浪的提问，改为查来信 旧档。","确认提问 1")
        self.assertEqual((len(req),retired),(2,0))

    def test_no_selection_across_streams_or_past_the_deadline(self):
        def item(key, seq, text, at):
            return SimpleNamespace(key=key,seq=seq,at=at,value=text,source="chat")
        for owner, now, expected in [("abc",60002,None),("xyz",3,None),("abc",4,1)]:
            q=Questions()
            for n in (1,2):
                event=item("abc",n,"电车，拟介绍。",n)
                q.admit(event)
                q.remember(event)
            e=item("abc",3,"撤回刚才电车的问题。",2)
            q.admit(e)
            edit=parse_edit(e.value)
            self.assertIsNone(q.resolve(e,edit))
            q.offer(e,edit)
            pick=item(owner,4,"确认提问 1",now)
            q.admit(pick)
            self.assertEqual(q.resolve(pick,parse_edit(pick.value)),expected)
