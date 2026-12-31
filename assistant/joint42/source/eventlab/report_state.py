"""Classify ordinary status updates only, with an abstention path.

Completion is not contagious. A finished clause does not discharge a second
clause, a handoff, a different recipient or an already delivered assignment.
No business vocabulary or trusted source metadata is inferred from text.
"""
import re

_SPLIT = re.compile(r"[，,。；;！!]+")
# A completed verb, unlike a bare change-of-state 了, is evidence of closure.
_RESULT = re.compile(r"(?:完[毕成]?|办结|妥当?|结束|齐|好|结清|签收|归档|收尾|解决)(?:了|啦)?$")
_PERFECT = re.compile(r"已经?[^，。]{1,14}$|刚(?:才|刚).{1,12}了$")
_ASIDE = re.compile(
    r"(?:谢谢|多谢|感谢)(?:[您你]|大家)?(?:之前|一直|的)?(?:帮助|帮忙|配合|协助|支持|惦记|关心)?|"
    r"(?:[您你]|大家)?辛苦(?:[您你]|大家)?(?:了|啦)?|麻烦[您你]了|"
    r"(?:仅供|仅作|只供)(?:参考|知悉|存档)|[您你]?(?:无需|不用|不必|无须)再?"
    r"(?:回复|答复|跟进|参与|处理|操作)|[您你]放心(?:吧|了)?")
# A handoff back to the reader, an unresolved dependency or a change beats
# an apparent completion. A question or quoted text never authorizes silence.
_OPEN = re.compile(
    r"请|务必|记得|劳驾|麻烦|拜托|(?:轮到|等|差|由|给|需|交[由给]?|看|归|该|靠)[你您]|"
    r"(?<![替帮])[你您]|需要|仍|尚|待|剩|缺|等着|最后|到时|随时|马上|新[增到]|提醒|"
    r"[未没不]|无效|[若如但]|只能|只剩|[?？:：]|后|之前|现在|明[天早晚]|今晚|条件|要是|再|"
    r"将要|准备|可能|估计|希望|应该|[拟想]|赶快|尽快|必须|确认一下|当心|失败|异常|"
    r"变更|改[到成期派为]|取消|撤[回销]|作废|过期|截止|紧急|警[报告]|风险")
# A transfer away from the recipient or a completed filing can corroborate
# a report. A bare "something happened" cannot.
_FILED = re.compile(r"(?:(?:交|退|送|收|寄|发)(?:回|还|给我|给我们|回去|出去)|[留存归]档)$")


def report_only(text: str) -> bool:
    """Only a wholly explained, corroborated retrospective can be quiet."""
    if (not 0 < len(text) <= 256 or not text.isprintable()
            or re.search(r"""["'“”「」‘’？?]""", text)):
        return False
    clauses = [s.strip() for s in _SPLIT.split(text.rstrip("。!！"))]
    if not 2 <= len(clauses) <= 6:
        return False
    # Require independent evidence. A bare 了 can denote a new problem.
    # It is only supporting context for a completed, acknowledged item.
    completed = past = courteous = 0
    for clause in clauses:
        if not clause or len(clause) > 48:
            return False
        if _ASIDE.fullmatch(clause):
            courteous += 1
            continue
        if _OPEN.search(clause):
            return False
        result = _RESULT.search(clause)
        aspect = _PERFECT.search(clause)
        filed = _FILED.search(clause.removesuffix("了"))
        if not result and not filed:
            return False
        completed += bool(result)
        past += bool(aspect)
    return bool(courteous and past and completed and len(clauses) - courteous >= 2)
