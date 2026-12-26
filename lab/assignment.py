"""Optional local check for two known roles subscribed to explicit unfinished work."""
import re

DONE = "本人已完成，另派同事"
HANDOFF = "本人只收材料"

# @ is the proposed recipient and # the other registered role. A completion
# must be followed by a separate, explicitly addressed request to the peer.
# Verbs are bounded on both sides. 点完道具快来集合了 contains another
# request, so don't consume everything from 完 up to the final 了.
_VERB = (
    r"(?:清点|核对|整理|检查|登记|打包|打印|修改|归档|确认|更新|更换|调整|校对"
    r"|[点核验收备装查印抄搬洗拍分排修量交发改换写贴划补调看])"
)
_NOUN = r"([\u4e00-\u9fff]{1,8})"
_COMPLETE = (
    rf"@(?:已经|已)?(?:{_VERB}完([\u4e00-\u9fff]{{1,2}})|把{_NOUN}{_VERB}[完好齐妥])了"
)
_DISCREPANCY = _NOUN + r"(?:还|又)?[多少缺漏错]了(?:个|一|两)([\u4e00-\u9fff]{1,3})"
_REQUEST = (
    rf"(?:(?:请|麻烦|辛苦)#|#(?:请|赶紧|尽快|马上|记得|按{_NOUN}重新))"
    + _VERB + r"([\u4e00-\u9fff]{0,10})吧?"
)
_NEXT = re.compile(rf"{_COMPLETE}，(?:{_DISCREPANCY}，)?{_REQUEST}")
# Only open slots are captured. Don't infer who should do another,
# conditional or joint step from text inside them.
_AMBIGUOUS = re.compile(
    r"[你您我咱他她俩都也各同并和与再先另仍要得需应须该没未不别等让叫替帮把请吗呢快就]"
    r"|一起|双方|两人|两位|全员|大家|参与|协助|配合|转告|通知|前者|如果|假如|继续|赶紧|麻烦"
)

# Match the *whole* object. A suffix such as 草图 also occurs in 绘制草图,
# where the recipient might be the one who must draw it.
_MATERIAL = (
    r"(?:(?:[点座工车摊库机床]位|路线|线路|平面|地形|楼层|区域|草|底)图"
    r"|(?:排班|时刻|报价|日程|库存|考勤)表"
    r"|清单|名册|原件|样品|钥匙|底片|门票|票据|合同|样本)"
)
_TRANSFER = re.compile(
    rf"(?:请|麻烦|辛苦)?#(?:把|将)(?:[这那一][张份本把套件])?{_MATERIAL}"
    r"(?:交给|转交给|递给|送给|发给)@"
    r"(?:，(?:今天|明天|上午|下午|今晚|明早|稍后|一会儿)(?:就)?(?:要|需要|得)用)?"
)


def scope_reason(role: str, text: str, peer: str | None = None) -> str | None:
    """Return a reason to withhold this proposal only. No trusted peer means no change."""
    if not peer or len(text) > 128 or role in peer or peer in role:
        return None
    body = text.strip().removesuffix("。").replace(",", "，")
    if not re.fullmatch(r"[\u4e00-\u9fff，]+", body):
        return None
    for name in (role, peer):
        if not re.fullmatch(r"[\u4e00-\u9fff]{2,16}", name) or body.count(name) != 1:
            return None
    sentence = body.replace(role, "@").replace(peer, "#")
    if _TRANSFER.fullmatch(sentence):
        return HANDOFF
    match = _NEXT.fullmatch(sentence)
    if match and not any(_AMBIGUOUS.search(part) for part in match.groups("")):
        return DONE
    return None
