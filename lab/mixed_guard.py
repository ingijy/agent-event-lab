"""A local veto on an existing explicit-work proposal for one of two known roles."""
import re

REFERENCE = "地点、来源或抄送"
REPORT = "完结回报或致谢"

# @ = recipient under review, # = peer. Only open text slots are captured.
# Never infer a recipient from mention order or from a possessive alone.
_SHORT = r"([\u4e00-\u9fff]{1,8})"
_ACTOR = rf"(?:(?:请|麻烦|辛苦)?#|(?:请|麻烦|辛苦){_SHORT})"
_AT = r"(?:那儿|那里|那边|手里|处)"
_PLACE = r"(?:办公室|值班室|工作间|库房|工位|柜台|工作台|桌上|窗口)"
# 找某人拿笔填表 can ask that person to fill it in. After 找 require a
# complete material name, not an arbitrary phrase ending in 表 or 文件.
_MATERIAL = (
    r"(?:清单|记录|文件|资料|名册|图纸|样品|样本|钥匙|凭证|合同|回执|箱子|"
    r"(?:报错|故障|屏幕|页面|现场|操作)?截图)"
)
_ITEM = rf"([\u4e00-\u9fff]{{0,6}})(?:{_MATERIAL}|证|表|单|票|卡|图|书)"
_COLLECT = r"(?:取|拿|领)(?:一下|一份|一把|一张)?"
_FOR_USE = r"(?:，(?:今天|明天|上午|下午|今晚|开会|彩排|演出|上课|排练)(?:就)?要用)?"
# For the person who collected it, a trailing action such as 快填表
# must not be mistaken for part of the retrieved item's name.
_RETURNED = (
    r"(?:拿|领|取)回了(?:[前昨当今上本去][天夜晚日周次年月班场]的)?"
    rf"(?:原始|新版|旧版|纸质|电子)?{_MATERIAL}"
)
_ORIGIN = re.compile(
    rf"{_ACTOR}(?:去|到|从)@{_AT}{_COLLECT}{_ITEM}{_FOR_USE}"
    rf"|{_ACTOR}找@{_COLLECT}{_MATERIAL}{_FOR_USE}"
    rf"|#(?:已(?:经)?)?从@{_AT}{_RETURNED}"
    rf"|{_ACTOR}在@的{_PLACE}(?:门外|门口|旁边|内|外)?(?:贴|挂|放|取|领){_SHORT}"
    rf"|{_ACTOR}(?:把|将){_SHORT}(?:送|放|搬)到@的{_PLACE}"
    rf"|{_ACTOR}(?:把|将)@(?:发|提供|转来|提交|寄来)的{_SHORT}(?:转给|转发给|交给|递给){_SHORT}"
    rf"|{_ACTOR}([\u4e00-\u9fff]{{1,20}})，(?:同时)?抄送@"
)

# A report of past work and a thank-you can mention both people. Neither
# “都” nor “感谢” alone is sufficient. The whole statement must end here.
_BOTH = r"(?:@(?:和|与)#|#(?:和|与)@)"
_DONE = (
    r"(?:核对|确认|检查|登记|签收|验收|回复|看|回|填|签|交|读|查)过"
    r"(?:邮件|消息|回执|表格|文件|清单|材料|资料|字|名)?了"
)
_RESULT = r"(?:验收|归档|完工|结束|收齐|完成|修好|修复|恢复|送达|到账|解决|交付|办妥|签收|签到|确认)了?"
_FINISHED = re.compile(
    rf"{_BOTH}(?:都|均)(?:(?:已(?:经)?)?{_DONE}|已(?:经)?{_RESULT})"
    rf"|@(?:已(?:经)?)?从#{_AT}{_RETURNED}"
    rf"|{_SHORT}已(?:经)?{_RESULT}，(?:谢谢|多谢|感谢)(?:{_BOTH}|@)(?:提醒|支持|帮忙|配合)?"
)
# Open slots must not hide joint work, another step, a condition or a request.
_UNCLEAR = re.compile(
    r"[你您我他她咱俩都也各并和与再先还仍要得需应须该没未不别等待让叫替帮请吗呢]"
    r"|一起|双方|两人|两位|全员|大家|协助|配合|转告|通知|如果|假如|继续|赶紧|麻烦|务必"
    r"|是否|能否|可否|何时|哪位|如何"
)


def mixed_reason(role: str, text: str, peer: str) -> str | None:
    """Leave non-matches untouched. Only full titles and one short message are available."""
    if not role or not peer or len(text) > 128 or role in peer or peer in role:
        return None
    if not all(re.fullmatch(r"[\u4e00-\u9fff]{2,16}", s) for s in (role, peer)):
        return None
    body = text.strip().removesuffix("。").replace(",", "，")
    if not re.fullmatch(r"[\u4e00-\u9fff，]+", body) or body.count(role) != 1 or body.count(peer) > 1:
        return None
    sentence = body.replace(role, "@").replace(peer, "#")
    for pattern, reason in ((_ORIGIN, REFERENCE), (_FINISHED, REPORT)):
        match = pattern.fullmatch(sentence)
        if match and not any(_UNCLEAR.search(slot) for slot in match.groups("")):
            return reason
    return None
