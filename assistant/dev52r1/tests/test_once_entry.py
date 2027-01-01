"""暂停期间的一次查阅。只查公开收件和回放结果，不检查内部授权标记。"""
import unittest

from eventlab import replay
from eventlab.domain import Event
from eventlab.runtime import ReplayInput
from eventlab.session import LiveInbox, OwnerInput, Session, Source


ASK = "只查一次来信 蓝柜"
BODY = "@我 蓝柜已移到乙仓，取件码 QV731"


class OnceEntryTests(unittest.TestCase):
    def receive(self, note):
        self.notes.append(note)
        return True

    def check_delivery(self, session, *, granted=False, external=False):
        result = session.run(model=None, max_calls=0)
        self.assertEqual(result["received"], 3)
        self.assertEqual(result["calls"], 0)
        self.assertEqual(result["alerts"], 0)
        self.assertTrue(any(n.kind == "control" and n.admitted == 1 for n in self.notes))
        exposed = [n for n in self.notes if "乙仓" in n.line() or "QV731" in n.line()]
        if granted:
            self.assertEqual(len(exposed), 1)
            self.assertEqual((exposed[0].kind, exposed[0].admitted), ("answer", 3))
            self.assertIn(BODY, exposed[0].text)
        else:
            self.assertEqual(exposed, [])
            if external:
                self.assertFalse(any(n.kind in ("chat", "answer") for n in self.notes))
            else:
                # 接受本地拒读或普通只读答复，不能只回显问题。
                self.assertTrue(any(n.admitted == 3 and n.kind in ("answer", "notice")
                                    for n in self.notes))
        return result

    def live(self, route, *, query=ASK, granted=False, verify=False, **options):
        box = LiveInbox()
        self.notes = []
        app = Session(box, receiver=self.receive, capture=True, **options)
        owner, mail = OwnerInput(box), Source(box, "inbox")
        if route == "raw":
            box.post("control", "manual", 11, "暂停所有提醒")
        else:
            owner.post(11, "/停")
        mail.post("parcel", 1, BODY)
        if route == "owner":
            owner.post(12, query)
        elif route == "mail":
            mail.post("manual", 12, query)
        else:
            box.post("chat", "manual", 12, query, ordered=route == "ordered")
        box.close()
        result = self.check_delivery(app, granted=granted, external=route == "mail")
        if verify:
            before = list(self.notes)
            self.assertEqual(replay.verify(*replay.snapshot(app)), result)
            self.assertEqual(self.notes, before)

    def test_default_and_explicit_off(self):
        self.live("owner")
        self.live("owner", allow_once=False)

    def test_owner_allowed_and_reproducible(self):
        for track in (False, True):
            with self.subTest(track_mail=track):
                self.live("owner", allow_once=True, track_mail=track, granted=True, verify=True)

    def test_spoken_once_needs_owner_and_a_single_explicit_action(self):
        for query in ("只这一次，帮我查含蓝柜那封来信的原文，别改提醒。",
                      "麻烦只查一次写着“蓝柜”的邮件原文。",
                      "只查一次蓝柜那封来信的原文，提醒照旧。"):
            with self.subTest(query=query):
                self.live("owner", query=query, allow_once=True, granted=True, verify=True)
                self.live("owner", query=query, allow_once=False)
                self.live("ordered", query=query, allow_once=True, verify=True)
                self.live("mail", query=query, allow_once=True)

    def test_plain_lookup_still_paused(self):
        self.live("owner", query="查来信 蓝柜", allow_once=True)

    def test_raw_and_ordered_chat_do_not_inherit_authority(self):
        self.live("raw", allow_once=True)
        self.live("ordered", allow_once=True, verify=True)

    def test_mail_same_key_sequence_and_words(self):
        self.live("mail", allow_once=True)

    def test_handwritten_script_cannot_grant_access(self):
        stream = ReplayInput([Event(0, "control", "manual", 11, "暂停所有提醒"),
                              Event(0, "inbox", "parcel", 1, BODY),
                              Event(0, "chat", "manual", 12, ASK)])
        self.notes = []
        try:
            app = Session(stream, receiver=self.receive, allow_once=True)
        except ValueError:  # 也允许在构造时明确拒绝为脚本启用一次查阅。
            self.assertEqual(self.notes, [])
            return
        self.check_delivery(app)
