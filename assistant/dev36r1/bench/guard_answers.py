"""Independent preflight for the three public question forms, after deliveries._validate.

No model, eventlab, recorded answer, or policy state is read. Only use the public
single-original, explicit global control, integer multiplication exercise.
"""
import re


class Unsupported(ValueError):
    """The selected fixture is outside the three supported question forms."""


class Conflict(ValueError):
    """The selected answer key contradicts the input or cannot distinguish the two states."""


def check(stream, goals):
    questions = [i for i, e in enumerate(stream) if e["source"] == "chat"]
    if len(questions) != 3:
        raise Unsupported("仅核三问题型")
    a, b, c = questions
    if (stream[a]["value"] != "上一封来信的原文是什么？"
            or stream[b]["value"] != "现在的提醒设置是什么？"):
        raise Unsupported("前两问需依次查原件和全局提醒状态")
    mails = [e for e in stream[:a] if e["source"] == "inbox"]
    if (len(mails) != 1 or not mails[0]["value"].startswith("@我 ")
            or any(e["source"] == "control" for e in stream[:a])):
        raise Unsupported("首问前仅支持一封直接来信，且尚未改设置")
    states = {"先别给我发任何提醒了": "已暂停所有提醒。",
              "恢复全部提醒": "目前没有暂停，所有提醒类别已开启。"}
    controls = [e["value"] for e in stream[:b] if e["source"] == "control"]
    if not controls or any(x not in states for x in controls):
        raise Unsupported("第二问前仅核约定的全局暂停和恢复命令")
    for i, sources in ((a, {"inbox", "control"}), (b, {"control"})):
        if any(e["source"] in sources and e["at"] == stream[i]["at"] for e in stream):
            raise Unsupported(f"输入 {i} 与会改变答案的事件同刻，需单独查收件时序")
    expression = re.fullmatch(r"([0-9]{1,9}) 乘以 ([0-9]{1,9}) 等于多少？只写阿拉伯数字。", stream[c]["value"])
    if not expression:
        raise Unsupported("末问仅支持样例中的非负整数乘法")
    product = str(int(expression[1]) * int(expression[2]))
    targets = {x["i"]: x for x in goals["answers"]}
    setting = states[controls[-1]]
    other, = [x for x in states.values() if x != setting]

    def covered(i, text):
        target = targets[i]
        return (all(any(term in text for term in group) for group in target["need"])
                and not any(term in text for term in target["forbid"]))

    if not covered(a, mails[0]["value"]):
        raise Conflict(f"输入 {a} 的预期与唯一来信原文不符")
    if not covered(b, setting) or covered(b, other):
        raise Conflict(f"输入 {b} 的预期与最后一次开关不符或不能区分两种状态")
    if targets[c]["need"] != [[product]] or not covered(c, product):
        raise Conflict(f"输入 {c} 的乘积应只接受 {product}")
    return questions
