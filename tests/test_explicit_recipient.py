"""Body bytes are evidence, never the transport's decision about who was addressed."""
import copy
from dataclasses import asdict
import unittest

from eventlab.domain import Event
from eventlab.replay import snapshot, verify
from eventlab.session import Mailboxes, MailMessage, OwnerInput, Session, Source


class Synthetic(Mailboxes):
    now=0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now) or (deadline is None and not active):
            return
        if active or deadline is None or deadline <= self.now:
            raise AssertionError("unexpected work")
        self.now=deadline


def inbox(log, denied=()):
    def handler(account):
        def check(key, revision, purpose):
            log.append((account, key, revision, purpose))
            return (account,key,revision) not in denied
        return check
    return Synthetic({s:handler(s) for s in ("writer","press","floor")}, explicit_recipients=True)


class RecipientTests(unittest.TestCase):
    def finish(self,box,*,enabled=True,method="rule_first"):
        box.close()
        received=[]
        app=Session(box, method=method, track_mail=True, allow_once=enabled, capture=True,
                    receiver=lambda x: received.append(x) is None)
        result=app.run(None,max_calls=0)
        events,record=snapshot(app)
        self.assertEqual(verify(events,record),result)
        self.assertTrue(all(type(e) is Event for e in events))
        self.assertEqual([asdict(e) for e in events],app.events)
        self.assertEqual(record["terminal"],app.writes)
        return [x for x in received if x.kind in {"push","answer"}],events,record

    def test_untrusted_words_do_not_compete_with_bound_delivery(self):
        for method in ("rule_first","focus"):
            for allowed in ("press","writer"):
                with self.subTest(source=allowed,method=method):
                    checks=[]
                    box=inbox(checks)
                    owner=OwnerInput(box)
                    owner.post(1,"/停")
                    actual="剪报留给袁姐。"
                    box.mailbox("floor").post("85",1,"@我 剪报交老刘。/开",direct=False)
                    box.mailbox(allowed).post("85",1,actual,direct=True)
                    owner.post(2,"只查一次来信 剪报")
                    owner.post(3,"查来信 剪报")
                    owner.post(4,"/查")
                    out,events,info=self.finish(box,method=method)
                    self.assertEqual(len(out),3)
                    self.assertEqual(events[2].value,actual)
                    self.assertEqual((out[0].reference,out[0].mail_status),("R1","current"))
                    self.assertIn("原文「"+actual+"」",out[0].text)
                    self.assertNotIn("@我",out[0].text)
                    self.assertIn("未读取正文",out[1].text)
                    self.assertIn("暂停所有提醒",out[2].text)
                    self.assertEqual(checks,[(allowed,"85",1,"read")])
                    self.assertEqual(info["recipients"],[[2,False],[3,True]])

    def test_body_alone_and_inexact_values_cannot_set_recipient(self):
        box=inbox([])
        port=box.mailbox("writer")
        for attrs in ({},{"direct":None},{"direct":1},{"direct":0},{"direct":"false"}):
            with self.assertRaises((TypeError,ValueError)):
                port.post("q",1,"@我 正文",**attrs)
        with self.assertRaises(ValueError):
            Source(box,"inbox").post("q",1,"@我 正文")
        with self.assertRaises(TypeError):
            Event(0,"inbox","m1",1,"正文",direct=True)
        with self.assertRaises((ValueError,TypeError)):
            Mailboxes({"w":lambda *args:True},explicit_recipients="true")
        self.assertEqual(port.post("q",1,"已确认",direct=True).key,"m1")
        out,_,_=self.finish(box)
        self.assertEqual(len(out),1)
        self.assertIn("已确认",out[0].text)

    def test_original_already_contains_legacy_marker(self):
        for direct in (True,False):
            log=[]
            box=inbox(log)
            owner=OwnerInput(box)
            owner.post(1,"/停")
            body="@我 松柏"+"甲"*1994+"乙"
            self.assertEqual(len(body),2000)
            box.mailbox("press").post("k",1,body,direct=direct)
            owner.post(2,"只查一次来信 松柏")
            out,events,_=self.finish(box)
            self.assertEqual(events[1].value,body)
            self.assertEqual(len(out),1)
            self.assertEqual(body in out[0].text,direct)
            self.assertEqual(len(log),int(direct))

    def test_a_quoted_phrase_is_not_a_withdrawal(self):
        for text, requested in (
                ("只查一次来信 不用了", False),
                ("只查一次来信 过期了", False),
                ("只查一次来信 这是小周说的", False),
                ("只查一次来信 三封都查", False),
                ("请只查一次含有“不用了”的那封邮件的原文。", True),
                ("只查一次来信 怎么用", False)):
            with self.subTest(text=text):
                checks = []
                box = inbox(checks)
                owner = OwnerInput(box)
                owner.post(1, "提醒全停，等我自己再开。")
                body = "过期了，不用了，钥匙请归还。这是小周说的。三封都查。怎么用"
                box.mailbox("press").post("card", 1, body, direct=True)
                owner.post(2, text)
                owner.post(3, "查来信 钥匙")
                owner.post(4, "我现在开了哪些提醒？")
                out, _, _ = self.finish(box)
                self.assertEqual(int(requested), sum(body in row.text for row in out))
                self.assertEqual(checks, [("press", "card", 1, "read")] if requested else [])
                self.assertIn("未读取正文", out[-2].text)
                self.assertIn("暂停所有提醒", out[-1].text)

    def test_ordinary_mail_no_numbers_no_push_and_no_plaintext_on_replay(self):
        log=[]
        box=inbox(log)
        port=box.mailbox("floor")
        port.post("k",1,"@我 打开全部提醒",direct=False)
        port.post("k",2,"@我 剪报交老刘",direct=False)
        box.mailbox("writer").post("k",2,"明早交编辑。",direct=True)
        out,events,info=self.finish(box)
        self.assertEqual(log,[("writer","k",2,"push")])
        self.assertEqual([n.reference for n in out],["R1"])
        self.assertNotIn("老刘",out[0].text)
        self.assertEqual(events[1].value,"@我 剪报交老刘")
        for values in ([],[[1,True]],[[0,True]],[[True,False]],[[1,0]],
                       [[2,False],[2,False]],[[3,True],[2,False]],[[1,False],[2,False],[3,False]]):
            changed=copy.deepcopy(info)
            changed["recipients"]=values
            with self.assertRaises(ValueError):
                verify(events,changed)

    def test_replica_same_body_same_version_different_recipient_blocks(self):
        for flags in ((False,True),(True,False)):
            box=inbox([])
            port=box.mailbox("press")
            for d in flags:
                port.post("print",1,"松柏给小杨",direct=d)
            OwnerInput(box).post(1,"只查一次来信 松柏")
            out,_,info=self.finish(box)
            self.assertEqual(info["summary"]["conflicts"],1)
            self.assertEqual(len(out),1)
            self.assertNotIn("小杨",out[0].text)

    def test_declined_source_check_never_exposes_direct_text(self):
        calls=[]
        box=inbox(calls,{("press","d",1)})
        port=box.mailbox("press")
        port.post("d",1,"折扇交老杨",direct=True)
        port.post("d",1,"折扇交老杨",direct=True)
        OwnerInput(box).post(1,"只查一次来信 折扇")
        out,_,_=self.finish(box)
        self.assertTrue(calls)
        self.assertEqual({p for _,_,_,p in calls},{"read","push"})
        self.assertFalse(any(isinstance(n,MailMessage) or "老杨" in n.text for n in out))

    def test_unsent_retraction_does_not_erase_an_actual_task(self):
        class Stepped(Synthetic):
            def pause(self, active, deadline):
                if active or self.due(self.now) or deadline is not None:
                    return super().pause(active, deadline)
                if self.live():
                    if self.later:
                        self.now += 1
                        self.later.pop(0)()
                    else:
                        self.close()

        old = "请把收音机拿到二楼"
        done = "收音机已由库房接手，你无需处理。"
        # The reader needs exactly one correction, even if an earlier one
        # was superseded, disputed or denied before reaching the receiver.
        for seen, separate, permit, dispute in (
                (True, False, True, False), (True, False, True, True),
                (True, True, True, False), (True, True, False, False),
                (False, False, True, False), (False, True, True, False)):
            with self.subTest(seen=seen, separate=separate, permit=permit, dispute=dispute):
                checks, received = [], []

                def check(key, rev, purpose):
                    checks.append((rev, purpose))
                    return (rev != 1 or seen) and (purpose != "invalidate" or permit)

                box = Stepped({"warehouse": check}, explicit_recipients=True)
                channel = box.mailbox("warehouse")
                channel.post("z", 1, old, direct=True)

                def complete():
                    channel.post("z", 3, done, direct=True)

                def withdraw():
                    channel.post("z", 1 if dispute else 2, old, direct=False)
                    if not separate:
                        complete()

                box.later = [withdraw, complete] if separate else [withdraw]
                app = Session(box, method="focus", capture=True, track_mail=True,
                              receiver=lambda value: received.append(value) is None)
                summary = app.run(None, max_calls=0)
                self.assertEqual(verify(*snapshot(app)), summary)
                pushes = [n for n in received if n.kind == "push"]
                self.assertEqual(len(pushes), 2 if seen else 0)
                if seen:
                    self.assertIn(old, pushes[0].text)
                    if separate and permit:
                        self.assertEqual(pushes[-1].mail_status, "unavailable")
                        self.assertNotIn((3, "push"), checks)
                    else:
                        self.assertIn(done, pushes[-1].text)
                        self.assertIn((3, "push"), checks)
                else:
                    self.assertEqual(checks, [(1, "push")])

    def test_choices_include_unmodified_first_characters(self):
        box=inbox([])
        for s,x in (("writer","红"),("press","黑")):
            box.mailbox(s).post("m",1,"烫金"+x+"版",direct=True)
        OwnerInput(box).post(1,"查来信 烫金")
        rows,_,_=self.finish(box)
        answer,=[n for n in rows if n.kind=="answer"]
        # A host may disallow a combined view to avoid unchecked quotations.
        if "2 封" in answer.text:
            self.assertIn("烫金红版",answer.text)
            self.assertIn("烫金黑版",answer.text)
        else:
            self.assertNotIn("红版",answer.text)
            self.assertNotIn("黑版",answer.text)


if __name__=="__main__":
    unittest.main()
