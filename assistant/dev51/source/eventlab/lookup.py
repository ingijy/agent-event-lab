"""Explicit local reads in one person's finite inbox. No discovery of other recipients."""
from dataclasses import dataclass
import re

from .mail_selection import literal_offset


FOLLOW_UP = frozenset({
    "刚才那封有更新吗", "刚才那封来信有更新吗", "刚才那封更新了吗", "刚才那封来信更新了吗",
    "刚才那封的最新原文是什么", "更新的原文是什么", "继续查刚才那封",
})
CHOOSE = "还没有确认要追问哪一封。请先用“查来信 关键词”找到原件，或按当前 R 编号查看一封。"
DISPUTED = "这封来信的同一版本有冲突，请核对来源。未引用有争议的正文。"
WITHDRAWN = "刚才那封已撤回或不再直接提到你。此前原文已失效。"
SEARCH_HELP = "请用“查来信 关键词”，例如“查来信 封面”。关键词须为 2 至 40 个字，查编号请用“回查来信 R2”。"


@dataclass(frozen=True)
class Search:
    term: str
    page: int


# An explicitly selected single letter. No discovery by matching a different
# subject or reading the most recent arrival. A reference alone is insufficient.
_RECENT = r"(?:刚刚|刚才|刚)"
_READ = r"(?:查(?:看|阅|过|到|出来)?|回查|点开|打开|看(?:过|到)?|读(?:过|到)?|选(?:中|过)?)"
_ITEM = r"[那这]一?(?:封(?:来信|私信|邮件|信件|信|原件)?|条(?:来信|私信|邮件)|份(?:来信|邮件))"
_SELECTED = (rf"(?:(?:我|你)?{_RECENT}(?:我|你)?(?:帮我|为我|给我)?{_READ}(?:了|过)?的?{_ITEM}"
             rf"|(?:我|你)?{_RECENT}{_READ}的(?:来信|私信|邮件|信件|原件))")
_LETTER = r"(?:刚才|刚刚)的?[这那]一?封(?:来信|私信|邮件|信件|信)?"
_NOW = r"(?:现在|目前|当前|后来|最新)?"
_CHANGE = r"(?:新(?:的)?(?:内容|进展|版本|情况)|更新|变化|变动|改动|更改|修改|新消息|后续)"
_UPDATE = (rf"(?:(?:还|又)?(?:(?:有没有|有什么|有哪些|有啥|有无|是否有){_CHANGE}了?(?:吗|么)?"
           rf"|有{_CHANGE}了?(?:吗|么|没|没有))"
           r"|(?:又|已经)?(?:更新|修改|改动|变|改|撤回|撤销|变更|更改)了(?:吗|没|没有|什么|哪些|啥)"
           r"|(?:有|改|变|更新)(?:了|成|成了)?(?:什么|啥|哪些|哪里|哪儿|几点)(?:样|地方|内容|变化)?了?"
           r"|(?:情况|状态|进展|内容|后续)?(?:怎么样|怎样|如何|是什么情况)(?:了)?"
           r"|(?:还是原样|还在|还有效|还算数|还没变)(?:吗|么))")
_ORIGINAL = (r"(?:的|里|里面|中)?(?:最新|现在|目前|当前|更新后|改后)?的?"
             r"(?:(?:原文|原话|内容|全文|正文|新版本|新版|新稿)(?:是什么|是啥|呢|怎么写的|写了什么|是什么样的)"
             r"|(?:具体)?(?:是?怎么(?:写|说|讲)的|写了什么|说了什么|说的是什么|要我做什么)"
             r"|(?:现在)?(?:改成|变成)(?:什么|啥|什么样)了?)")
_QUESTION = re.compile(
    rf"(?:(?:请问|帮我看(?:看|下|一下)|请帮我查一下)[，, ]*)?"
    rf"(?:(?:{_SELECTED}|{_LETTER})[，, ]*{_NOW}{_UPDATE}"
    rf"|{_SELECTED}[，, ]*{_NOW}{_ORIGINAL}|{_LETTER}的(?:最新|更新后)的?{_ORIGINAL})(?:呢|啊)?"
)
_REREAD = re.compile(
    rf"(?:请你?|麻烦你?)?(?:再|继续)?(?:帮我|给我)?(?:再)?(?:查|看|读|念|核对)(?:一[遍下]|看|查)?"
    rf"(?:{_SELECTED}|{_LETTER})(?:的?(?:最新|现在|当前|更新后)的?(?:原文|正文|内容|版本|全文))?吧?"
    rf"|(?:请|麻烦)?(?:再)?把{_SELECTED}(?:的?(?:最新|当前|现在|更新后)?的?(?:原文|正文|内容|版本|全文|新稿))?"
    r"(?:再)?(?:读|念|显示|列)(?:一遍|出来)?(?:给我听?|给我看)?吧?"
)


def follow_up(question):
    text = question.strip().rstrip("?？。").strip()
    if text in FOLLOW_UP:
        return True
    if len(text) > 80 or not text.isprintable():
        return False
    if _QUESTION.fullmatch(text) or _REREAD.fullmatch(text):
        return True
    return question.rstrip().endswith(("?", "？")) and bool(_QUESTION.fullmatch(text + "吗"))


def search_request(text):
    """An entire explicit command, never a quoted request inside another task."""
    match = re.fullmatch(r"(?:回?查来信) +(.+?)(?: +第([1-9][0-9]{0,4})页)?", text)
    if not match:
        return None
    term = match[1]
    # This introduces a structured selector. Lost quote marks must not
    # silently turn both terms and the operator into one different word.
    if term.startswith("同时包含"):
        return None
    # A request for help about the command should not look up an unrelated
    # original containing those very words. Use a longer term for such mail.
    if re.fullmatch(r"(?:帮助|用法|说明|(?:该|要|应该)?(?:怎么|怎样|如何)(?:用|使用|操作|查|查找|搜索|输入|查询)(?:呢|啊)?)", term):
        return None
    # Do not turn a mistyped old shortcut such as R01 or R-2 into a search
    # for another message. Explicit 查来信 can still search those terms.
    if text.startswith("回查") and re.fullmatch(r"[RrＲｒ]? *[+-]? *[0-9０-９]+", term):
        return None
    if not (2 <= len(term) <= 40 and term[0].isalnum() and term[-1].isalnum()
            and all(c.isalnum() or c in " ._-" for c in term)):
        return None
    return Search(term, int(match[2] or 1))


def contains(body, term):
    """Only for already selected direct originals. Skip the legacy routing prefix."""
    return literal_offset(body.removeprefix("@我 "), term) >= 0

def fragment(text):
    """Quote payload separators, including literal escapes, inside previews only."""
    return "".join("\\\\" if c == "\\" else f"\\u{ord(c):04x}" if c in "「」；…" else c
                   for c in text)


def headline(text):
    return fragment(text[:32]) + ("…" if len(text) > 32 else "")


def excerpt(body, term):
    """Show the matching context on a choice page, even after a long shared prefix."""
    start = 3 if body.startswith("@我 ") else 0
    index = literal_offset(body[start:], term)
    if index < 0:
        raise ValueError("预览须对应完整的查询词")
    pos = start + index
    left = max(start, pos - 12)
    right = min(len(body), pos + len(term) + 12)
    return ("…" if left > start else "") + fragment(body[left:right]) + ("…" if right < len(body) else "")


def choices(query, found, disputed, page_size):
    """List candidates without claiming that a preview is an acknowledged original."""
    caution = f"另有 {disputed} 封相关来信存在版本冲突，请核对来源。" if disputed else ""
    if not found:
        if disputed:
            return f"有 {disputed} 封相关来信存在版本冲突，无法确认原文。请核对来源。"
        return "在本轮可查的直接来信正文中未找到这段文字。未查群聊、撤回内容或历史记录。"
    pages = (len(found) + page_size - 1) // page_size
    if query.page > pages:
        return f"当前匹配 {len(found)} 封，共 {pages} 页。请从第 1 页重新查。" + caution
    start = (query.page - 1) * page_size
    page = found[start:start + page_size]
    items = "；".join(f"R{n}「{excerpt(body, query.term)}」" for n, body in page)
    more = f" 下一页可输入“查来信 {query.term} 第{query.page + 1}页”。" if query.page < pages else ""
    return (f"当前匹配 {len(found)} 封，第 {query.page}/{pages} 页。{items}。{caution}"
            f"请按编号选择一封，例如“回查来信 R{page[0][0]}”。" + more)
