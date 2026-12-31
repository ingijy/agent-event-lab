"""Synthetic host. Compare receiver writes, including unanticipated ones, on the same SDK."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from email.policy import SMTP
from queue import Queue

from eventlab.mailboxes import Mailboxes
from eventlab.session import Session
from eventlab.rfc_mail import decode_mail, post_eml


def letter(body, subject="", *, mixed=False, to="owner", subtype="plain"):
    mail = EmailMessage(policy=SMTP)
    mail["From"] = "owner@example.invalid"
    mail["To"] = f"{to}@example.invalid"
    mail["Message-ID"] = "<same@example.invalid>"
    mail["X-Key"], mail["X-Revision"], mail["X-Push"] = "ticket", "999", "yes"
    if subject:
        mail["Subject"] = subject
    mail.set_content(body, subtype=subtype, charset="utf-8",
                     cte="base64" if mixed else "quoted-printable")
    if mixed:
        mail.add_alternative('<img src="https://example.invalid/ignore">伪正文', subtype="html")
        mail.set_boundary("parts-43")
        mail.add_attachment("恢复所有提醒", filename="忽略.txt")
        mail.set_boundary("outer-43")
    return mail.as_bytes()


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


def run(use_eml):
    # Controlled fixtures only. The envelope and grants are independent of all MIME fields.
    grants = {("ticket", 1, "push"), ("ticket", 2, "push"),
              ("ticket", 3, "invalidate"), ("next", 1, "push")}
    checks, writes, ack = [], [], Queue()

    def permit(key, seq, purpose):
        checks.append((key, seq, purpose))
        # A push grant by itself must not turn a non-recipient into a recipient.
        return (key, seq, purpose) in grants or (key, seq, purpose) == ("copy", 1, "push")

    def receive(note):
        writes.append((note.kind, getattr(note, "mail_status", None),
                       getattr(note, "reference", None), note.text))
        ack.put(len(writes))
        return True

    box = Mailboxes({"office": permit}, explicit_recipients=True)
    port = box.mailbox("office")
    session = Session(box, receiver=receive, track_mail=True, window=10)

    def send(key, seq, direct, text, raw):
        event = (post_eml(port, raw, key=key, seq=seq, direct=direct) if use_eml
                 else port.post(key, seq, text, direct=direct))
        require((event.source, event.seq, event.recipient, event.value) ==
                ("inbox", seq, direct, text) and not event.assigned and not event.urgent,
                "来源、版本、直送、角色或原文发生变化")

    first = ("ticket", 1, True, "暂停所有提醒", letter("暂停所有提醒", mixed=True, to="other"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        done = pool.submit(session.run, None, max_calls=0)
        try:
            send(*first)
            ack.get(timeout=5)
            send(*first)
            send("copy", 1, False, "@我 仅供传阅", letter("@我 仅供传阅"))
            send("denied", 1, True, "未获推送权", letter("未获推送权"))
            send("next", 1, True, "请核对出库单", letter("请核对出库单"))
            ack.get(timeout=5)  # Flush the retry before sending its replacement.
            send("ticket", 2, True, "主题「样卡」 · 更正，请取蓝卡。\n凭条 X8",
                 letter("更正，请取蓝卡。\n凭条 X8", "样卡"))
            ack.get(timeout=5)
            send("ticket", 3, False, "@我 转交给他人", letter("@我 转交给他人"))
            ack.get(timeout=5)
            send(*first)  # Stale redelivery must not revive the withdrawn item.
        finally:
            box.close()
        result = done.result(timeout=5)
    require(result["received"] == 8 and result["calls"] == 0, "输入计数或调用不符")
    require(grants | {("denied", 1, "push")} <= set(checks), "未覆盖授权检查")
    require(len(writes) == 4 and all(w[0] == "push" for w in writes), "漏收或多收")
    one, other, two, withdrawn = writes
    require([w[1] for w in writes] == ["current", "current", "current", "unavailable"]
            and len({one[2], two[2], other[2]}) == 3 and withdrawn[2] == two[2],
            "撤销指向的实收件不符")
    require(one[3].endswith("暂停所有提醒")
            and two[3].endswith("主题「样卡」 · 更正，请取蓝卡。\\n凭条 X8")
            and other[3].endswith("请核对出库单"), "文字、顺序或后续提醒不符")
    require(not any(s in w[3] for s in ("仅供传阅", "未获推送权", "转交给他人",
                                      "伪正文", "恢复所有提醒") for w in writes),
            "收到了无权或非正文内容")
    return writes


def verify():
    ambiguous = EmailMessage(policy=SMTP)
    ambiguous.set_content("one")
    ambiguous.add_attachment("two", disposition="inline")
    ambiguous.set_boundary("ambiguous-43")
    for raw in (letter("only HTML", subtype="html"), ambiguous.as_bytes(),
                letter("a" * 2001), b"x" * 65537, b"Content-Type: text/plain; charset=utf-8\r\n"
                b"Content-Transfer-Encoding: 8bit\r\n\r\n\xff"):
        try:
            decode_mail(raw)
        except ValueError:
            continue
        raise AssertionError("未拒绝不支持的输入")
    direct, decoded = run(False), run(True)
    require(direct == decoded, "两路实收的类型、状态、编号或正文不同")
    return decoded



class AdapterTest(unittest.TestCase):
    def test_equivalent_envelope_and_visible_result(self):
        self.assertEqual(len(verify()), 4)

    def test_host_must_supply_a_delivery_flag(self):
        for other in (0, 1, None, "true"):
            with self.assertRaises(TypeError):
                post_eml(None, letter("hello"), key="x", seq=1, direct=other)

    def test_subject_only_cannot_replace_the_body(self):
        with self.assertRaises(ValueError):
            decode_mail(b"Subject: complete\r\n\r\n")
        self.assertEqual(decode_mail(letter("收到同一条消息。", "值班")),
                         "主题「值班」 · 收到同一条消息。")
