"""Local veto for *already proposed* deliveries of explicitly assigned, unfinished work.

None preserves the proposal. Do not use for changes, announcements or open calls.
Only a single short statement and the recipient's own role are available here.
"""
import re


# @ is the sole mention of this role. Reject literal @ and other unsupported
# characters before substitution. Each pattern must cover the WHOLE message.
_PENDING = r"(?:方案|规则|计划|会上)?(?:还|仍|尚)?(?:没(?:有)?|未)(?:定|确定|通过|批准)"
_PROPOSAL = (
    r"(?:(?:群里|会上)?(?:有人|大家|我)?(?:建议|提议)[^，“”请]*@[^，“”请]*"
    r"|“[^，“”]*@[^，“”]*”(?:还|仍)?只是(?:提议|建议|草案))"
)
_HYPOTHESIS = (
    r"(?:如果|要是|假设|假如|万一)[^，@]+，"
    r"(?:@(?:可能|也许|或许|大概)[^，]+|(?:可能|也许|或许|大概)[^，]*@[^，]*)，"
    r"(?:目前|现在)?(?:只是(?:设想|假设|随口一说)|没有(?:这个|这项)?计划)"
)
# A preceding report is allowed only in a narrow context. Never cross a
# following clause: it might assign work even without repeating the role.
_WAIVER = (
    r"(?:[^，]+(?:设想|想法|计划|提议|方案)，)?"
    r"@(?:目前|现在|眼下|今天|这次|暂时)?(?:也)?(?:不用|无需|不必)(?:再)?"
    r"(?:到场|值班|参会|出勤|跟拍|下单|备货|送货|签收)"
)
_FINISHED = (
    r"(?:(?:原本|原来|之前|上次|昨天)[^，]+，)?"
    r"@已(?:经)?(?:代[交领收签发付填办]|[^，不没未要该得需快能]{1,2}(?:完|好|妥|齐))了"
)


def exclusion_reason(role: str, text: str) -> str | None:
    """Explain a possible exclusion for this role alone, or leave it unchanged."""
    if len(text) > 128 or not re.fullmatch(r"[\u4e00-\u9fff]{2,16}", role):
        return None
    body = text.strip().removesuffix("。").replace(",", "，")
    if body.count(role) != 1 or not re.fullmatch(r"[\u4e00-\u9fff，“”]+", body):
        return None
    sentence = body.replace(role, "@")
    if re.search(r"但是|不过|仍需|照常|务必|立即|赶紧|先|改为|更正|是否|[吗呢吧]", sentence):
        return None
    if re.fullmatch(_PROPOSAL + "，" + _PENDING, sentence):
        # A rejected proposal to cancel a duty can leave that duty in force.
        if not re.search(r"不|取消|撤销|免|暂停", sentence.split("，")[0]):
            return "提议未生效"
        return None
    if "“" in sentence or "”" in sentence:
        return None
    if re.fullmatch(_HYPOTHESIS, sentence):
        return "假设尚未成立"
    if re.fullmatch(_WAIVER, sentence) and not re.search(r"请|麻烦|记得|辛苦", sentence):
        return "明确免办"
    if re.fullmatch(_FINISHED, sentence):
        return "本人已完成"
    return None
