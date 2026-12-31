"""用同一封虚构来信，分别改动一个字或一个标点。无模型。"""
from eventlab.owner import user_turn
from eventlab.session import Mailboxes, OwnerInput, Session


def run(question, preflight):
    answers = []

    def receive(note):
        if note.kind == "answer":
            answers.append(note.text)
        return True

    box = Mailboxes({"shop": lambda k, v, p: (k, v, p) == ("roll", 1, "read")},
                    explicit_recipients=True)
    session = Session(box, receiver=receive, allow_once=True, track_mail=True)
    me = OwnerInput(box)
    me.post(1, "/停")
    box.mailbox("shop").post("roll", 1, "底片在 A3 窗口自取。", direct=True)
    kind, value = user_turn(question)
    if preflight and kind == "chat" and not session.read_kind(value):
        print("宿主未投递", question)
    else:
        me.post(2, question)
    me.post(3, "/查")
    box.close()
    try:
        result = session.run(max_calls=0)
    except RuntimeError as error:
        if str(error) != "local model call budget exceeded" or preflight:
            raise
        print("会话中断", error)
        return
    assert not result["calls"] and "已暂停" in answers[-1]
    print(question, "→", answers)
    return answers[:-1]


basic = "只这一次，请帮我看“底片”那封来信的原文。"
variant = basic.replace("看", "看下")
short = "只查一次来信 底片"
found = run(basic, True)
plain = run(short, True)
punctuation = run(short + "。", True)
slower = run(variant, True)
direct = run(variant, False)
longer = run(basic.replace("看", "看一下"), True)
limited = run(short + "，仅看标题。", True)
combined = run(short + "。然后恢复全部提醒。", True)
consult = run("请问能否" + short + "？", True)
assert len(found) == 1 and "底片在 A3 窗口自取。" in found[0]
assert found == plain == punctuation == slower == direct == longer
assert consult == []
assert all(len(answer) == 1 and "未读取正文" in answer[0] and "A3" not in answer[0]
           for answer in (limited, combined))
print("同一封原文六次读对。限制只看标题、混合恢复和询问能否查件都没有读出，仍暂停。")
