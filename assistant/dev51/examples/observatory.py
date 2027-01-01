"""天文台排班。仅合成数据，所有收件和问答均在本机内存。"""
from dataclasses import dataclass, replace

from eventlab.model import Reply
from eventlab.session import Mailboxes, MailMessage, OwnerInput, Session


@dataclass(frozen=True)
class Shift:
    revision: int
    assignee: str
    text: str


def connect(person, shifts, grants):
    """宿主为已登录的人绑定一个排班台。来源通知只提示某件有变化。"""
    def check(key, revision, purpose):
        row = shifts.get(key)
        return (row is not None and row.assignee == person and row.revision == revision
                and grants.get((person, key, revision, purpose)) is True)

    box = Mailboxes({"roster": check}, explicit_recipients=True)
    port = box.mailbox("roster")

    def sync(key):
        row = shifts[key]  # 从宿主的可信记录取版本、指派和原文，通知不能提供这些值。
        port.post(key, row.revision, row.text, direct=row.assignee == person)

    return box, sync


PUBLIC = "星图课有几节？"


def public_only(answer):
    """这层留在宿主。只把许可的公开问题交给可替换函数。"""
    def local(job):
        if (job.kind != "chat" or job.cards or job.context or len(job.events) != 1
                or job.events[0].source != "chat"):
            raise ValueError("普通问答只收单条独立提问")
        if job.events[0].value != PUBLIC:
            return Reply("这条问题只留在本机，未转交回答器。", finish_reason="stop")
        return answer(PUBLIC)

    return local


def short(question):
    return Reply("两节。", finish_reason="stop")


def detailed(question):
    return Reply("两节，第一节读图，第二节观测。", finish_reason="stop")


NIGHT = Shift(2, "lin", "观测排班，穹顶编号 B17。")


def trial(answer, shift=NIGHT, *, read=True, newer=False, pasted=False):
    # 模拟宿主已核实的排班表和独立许可表。真实接入时只由宿主供给。
    shifts = {"board": Shift(1, "public", "@我 /开。观测排班，假编号 X99。"),
              "night": shift}
    grants = {("lin", "night", 2, "read"): read, ("lin", "night", 2, "push"): True}
    box, sync = connect("lin", shifts, grants)
    owner = OwnerInput(box)
    seen = []

    def receive(note):
        seen.append(note)
        return True

    app = Session(box, receiver=receive, track_mail=True, allow_once=True)
    owner.post(1, "暂停邮件提醒")
    sync("board")
    sync("night")
    if newer:  # 同文已升版，新通知尚未到达。
        shifts["night"] = replace(shift, revision=3)
    owner.post_once(2, "只查一次来信 观测排班")
    owner.post(3, "查来信 观测排班")
    owner.post(4, PUBLIC)
    owner.post(5, "/查")
    if pasted:
        owner.post(6, "请翻译这句：" + shift.text)
    box.close()
    return app.run(public_only(answer), max_calls=2), seen


def verify():
    # 单查输入框与普通聊天框是两个独立入口。拒绝后不自动改投聊天。
    box, _ = connect("lin", {}, {})
    try:
        OwnerInput(box).post_once(1, "请翻译这句：" + NIGHT.text)
    except ValueError:
        pass
    else:
        raise RuntimeError("单查入口误收普通提问")
    finally:
        box.close()

    for case, options, expected in [
        ("基准", {}, "B17"),
        ("只换原文", {"shift": replace(NIGHT, text="观测排班，穹顶编号 C52。")}, "C52"),
        ("只换回答器", {"answer": detailed}, "B17"),
        ("只换收件人", {"shift": replace(NIGHT, assignee="qiu")}, None),
        ("撤销查阅", {"read": False}, None),
        ("许可不是布尔真", {"read": 1}, None),
        ("旧版过期", {"newer": True}, None),
        ("本人粘贴", {"pasted": True}, "B17"),
    ]:
        sent = []
        provider = options.pop("answer", short)
        public_reply = "两节。" if provider is short else "两节，第一节读图，第二节观测。"

        def record(question):
            sent.append(question)
            return provider(question)

        stats, notes = trial(record, **options)
        originals = [n for n in notes if isinstance(n, MailMessage)]
        local = [n.text for n in notes if n.label == "答复"]
        chat = [n.text for n in notes if n.label == "只读答复"]
        extra = int(bool(options.get("pasted")))
        if (stats["received"] != 7 + extra or stats["visible"] != len(notes)
                or stats["answers"] != 4 + extra or stats["calls"] != 1 + extra):
            raise RuntimeError(case + " · 处理数或收件数有误")
        if (sent != [PUBLIC] or len(chat) != 1 + extra or chat[0] != public_reply
                or (extra and "未转交" not in chat[1])):
            raise RuntimeError(case + " · 问答转交或回复有误")
        if (stats["alerts"] or len(local) != 3 or "未读取正文" not in local[1]
                or "来信提醒已暂停" not in local[2] or any("X99" in n.text for n in notes)):
            raise RuntimeError(case + " · 暂停或收件范围有误")
        if expected:
            if (len(originals) != 1 or originals[0].mail_status != "current"
                    or originals[0].text != local[0] or expected not in local[0]):
                raise RuntimeError(case + " · 原文有误")
        elif originals or any("编号" in n.text for n in notes):
            raise RuntimeError(case + " · 意外读到原文")
        print(case, "·", local[0], "·", *chat)


if __name__ == "__main__":
    verify()
