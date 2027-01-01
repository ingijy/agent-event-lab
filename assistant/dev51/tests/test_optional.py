"""Offline black-box checks for the optional local meter catalogue."""
from contextlib import contextmanager
import unittest

from eventlab.devices import MeterSession
from eventlab.facts import Feed, Watch
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.meters import MeterSpec


PAPER = {"printer": MeterSpec("纸盒", "余量", "张", 500, 20, 60_000)}


def mailbox():
    return EventHub("甲", {}, mail={"office": lambda k, v, use: (k, v, use) == ("doc", 1, "push")})


def measured():
    return EventHub("甲", {"supply": Feed(lambda key: None, lambda *args: False)},
                    watches={"supply": Watch("<", 2, "装订余量")}, device_watches=("supply",))


@contextmanager
def desk(hub, *args, **options):
    notes = []

    def receive(note):
        notes.append(note)
        return True

    try:
        app = IntegratedSession(hub, *args, receiver=receive, window=10, **options)
        yield app, notes
    finally:
        hub.close()
    app.run(None, max_calls=0)


def receipts(notes, number):
    return [n.text for n in notes if n.origin == ("manual", number) and n.kind != "chat"]


class OptionalMeters(unittest.TestCase):
    def test_source_required_and_plain_meter_session_unchanged(self):
        with self.assertRaises(ValueError):
            EventHub("甲", {})
        hub = mailbox()
        try:
            with self.assertRaises(ValueError):
                MeterSession(hub, {})
            with self.assertRaises(TypeError):
                MeterSession(hub)
        finally:
            hub.close()

    def test_bad_catalogue_or_unbound_options_rejected(self):
        for options in (dict(specs=[]), dict(specs=False), dict(urgent_low=("x",)),
                        dict(warning_ranges={"x": (2, 5)}), dict(warning_gate=lambda *a: True)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                with desk(mailbox(), **options):
                    self.fail("无效登记进入了会话")

    def test_task_only_and_late_revocation(self):
        row = dict(version=1, participants=["甲"], text="请核对新刊第七页。")
        for revoke in (False, True):
            grants = {"read", "push"}
            source = Feed({"proof": row}.get, lambda p, k, v, use: use in grants)
            hub = EventHub("甲", {"press": source})
            with self.subTest(revoke=revoke), desk(hub) as (app, notes):
                app.owner.submit(1, "暂停事项提醒")
                hub.port("press").notify("proof")
                if revoke:
                    grants.clear()
                app.owner.submit(2, "查看待办")
            self.assertEqual([(n.kind, n.origin) for n in notes if row["text"] in n.text],
                             [] if revoke else [("answer", ("manual", 2))])

    def test_mail_only_device_filter_does_not_hide_mail(self):
        hub = mailbox()
        with desk(hub, {}) as (app, notes):
            app.owner.submit(1, "接下来30秒，只提醒设备异常")
            hub.mailbox("office").post("doc", 1, "请你核对刊号。", direct=True)
        self.assertEqual(receipts(notes, 1), ["本机未登记设备，设置未变。"])
        self.assertEqual(sum(n.kind == "push" and "核对刊号" in n.text for n in notes), 1)

    def test_terminal_only_respects_grant(self):
        for allowed in (False, True):
            def check(k, v, uses):
                return allowed and (k, v) == ("pages", 3) and uses == {"push", "read", "status"}
            hub = EventHub("甲", {}, terminals={"binder": ("校样缺页", check)})
            with self.subTest(allowed=allowed), desk(hub, specs=None) as (app, notes):
                hub.terminal("binder").post("pages", 3, 7)
            self.assertEqual([n.kind for n in notes if "校样缺页" in n.text],
                             ["push"] if allowed else [])

    def test_local_controls_and_reads_do_not_claim_devices(self):
        commands = ("本机 恢复设备关注", "关闭设备关注", "只关注设备 纸盒",
                    "预警 printer 查看", "查看设备关注", "查设备 纸盒")
        with desk(mailbox()) as (app, notes):
            with self.assertRaises(ValueError):
                app.open("printer")
            for i, text in enumerate(commands, 1):
                app.owner.submit(i, text)
        for i, text in enumerate(commands, 1):
            with self.subTest(text=text):
                self.assertEqual(receipts(notes, i), ["本机未登记设备，设置未变。" if i <= 4
                                                     else "本机未登记设备。"])

    def test_source_devices_are_distinct_and_quantity_must_be_unique(self):
        targets = [("supply", "paper", "装订余量（张）"), ("supply", "book", "装订余量（册）")]
        with desk(measured(), readings=targets, status_sources=("supply",)) as (app, notes):
            app.owner.submit(1, "本机 关闭设备关注")
            app.owner.submit(2, "关闭设备关注")
            app.owner.submit(3, "测点 恢复设备关注")
            app.owner.submit(4, "暂停装订余量提醒")
        for i, term in enumerate(("未登记设备", "设备提醒已关闭", "设备组已开启", "请指定唯一测点"), 1):
            self.assertIn(term, "".join(receipts(notes, i)))

    def test_existing_meter_and_ambiguous_group(self):
        hub = measured()
        with desk(hub, PAPER) as (app, notes):
            with self.assertRaisesRegex(ValueError, "本机和来源测点均已登记"):
                app.owner.submit(1, "关闭设备关注")
            port = app.open("printer")
            port.post(1, hub.clock(), 35)
            app.owner.submit(1, "查设备 纸盒")
        self.assertIn("纸盒，余量为35张", "".join(receipts(notes, 1)))


if __name__ == "__main__":
    unittest.main()
