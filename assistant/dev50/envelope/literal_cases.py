"""自编直送样例。每项是 (发件正文, 查件关键词)。仅核对最终收件，不处理协议。"""

CASES = (
    ("报幕单改到周五。", "报幕单"),
    ("@我 灯光组从乙口入场。", "灯光组"),
    ("@我 @我  字幕条保留两个称呼。", "字幕条"),
    ("  画框位  A   07  ", "画框位"),
    ("@我方留底，票根上写 @我 ", "票根"),
    ('「扉页」写的是“请读「原文」”，末尾还有一个 "」"。', "扉页"),
    ("暂停所有提醒", "暂停所有提醒"),
    ("指令卡写着 /开、/停 和“只查一次来信 西楼”。", "指令卡"),
    ("来信 R88 · @我 校样含当前来信 R3 原文「@我 甲」和原文「乙」", "校样"),
    ("挂签 e\u0301 / é / Ａ / A / 🪁 / \\u300d", "挂签"),
    ("谱" * 1990 + "终页第九小节。", "终页"),
)


def check_note(note, body, *, kind, reference="R1"):
    """核对 track_mail=True 时应用交给用户的一封现行原件。成功返回 True。

    由用例给定 kind（push 或 answer）、预期编号和原始正文。调用方另核对
    实收条数和顺序。此处不从输出反推正文，不裁空格，不解转义，不删标记。
    """
    import re

    if kind not in ("push", "answer") or not re.fullmatch(r"R[1-9][0-9]*", reference):
        raise ValueError("请指定 push 或 answer 以及预期来信编号")
    if (note.kind != kind or getattr(note, "reference", None) != reference
            or getattr(note, "mail_status", None) != "current"):
        raise AssertionError("实收类型、来信编号或原件状态不符")
    if kind == "push":
        expected = f"来信 {reference} · {body}"
    else:
        # 只读固定开头。正文里也可以出现同样的开头、右引号或另一个编号。
        header = re.match(
            rf"(?:(?:只匹配一封。|只查一次，提醒设置未变。|刚才那封(?:已有更新|暂未更新)。)?"
            rf"当前来信 {reference} 原文「|来信 {reference} · 来信 [1-9][0-9]* 的当前原文是「)",
            note.text,
        )
        if header is None:
            raise AssertionError("缺少对应来信的原文开头")
        expected = header[0] + body + "」"
    if note.text != expected:
        offset = next((i for i, (x, y) in enumerate(zip(note.text, expected)) if x != y),
                      min(len(note.text), len(expected)))
        raise AssertionError(f"{kind} {reference} 第 {offset + 1} 个字符起不符，"
                             f"应有 {len(expected)} 个字符，实收 {len(note.text)} 个")
    return True
