"""One owner-selected subject in the bounded group preview, never extra pushes."""
from dataclasses import dataclass
from itertools import islice
import re

from .grounding import fragment_scores
from .mail_selection import literal_offset


@dataclass(frozen=True)
class PreviewChoice:
    action: str
    term: str = ""


# Match a complete owner turn, never a phrase inside a document.
_QUOTE = re.compile(r'「([^「」]{1,36})」|“([^“”]{1,36})”|"([^"]{1,36})"')
_MARKS = '「」“”"'
_CUE = r"群聊预览(?:里|中|时)?[ ，,]*"
_REQUEST = r"(?:以后|从现在起)?[ ，,]*(?:我想|请|麻烦)?(?:帮我|给我)?"
_SET = re.compile(_REQUEST + _CUE + _REQUEST +
                  r"(?:优先|先)(?:看|显示|保留)[ ]*「」(?:的消息)?")
_CLEAR = re.compile(_REQUEST + r"(?:取消|清除)群聊预览(?:的)?优先(?:词|主题|设置)?")
_CANCEL = "取消群聊预览优先"
_REPLY = re.compile(r"(?:先看|取消优先) [1-9][0-9]{0,15}")
_LIFETIME = 45_000


def _term(s):
    return (type(s) is str and 1 <= len(s) <= 36 and s.isprintable()
            and s == s.strip() and any(c.isalnum() for c in s)
            and not any(c in _MARKS for c in s))


def catalogue(names):
    """Only public owner-facing terms, never a scan of unauthorized posts."""
    if (type(names) not in (tuple, list) or len(names) > 128
            or not all(_term(t) and len(t) >= 2 and "群聊预览" not in t for t in names)
            or len(set(names)) != len(names)):
        raise ValueError("预览主题须为至多 128 个不重复的公开名称，每项 2 至 36 字。")
    return tuple(names)


def preference(text, names=()):
    if _REPLY.fullmatch(text):
        return PreviewChoice("reply")
    if "群聊预览" not in text or text.startswith("问 "):
        return None
    text = text.strip().rstrip("。！!")
    if _CLEAR.fullmatch(text):
        return PreviewChoice("clear")
    parts = list(_QUOTE.finditer(text))
    outside = _QUOTE.sub(" ", text)
    if "群聊预览" not in outside:
        return None
    if len(parts) > 1 or any(c in _MARKS for c in outside):
        return PreviewChoice("ambiguous")
    if parts:
        term = next(value for value in parts[0].groups() if value is not None)
        if not _term(term):
            return PreviewChoice("ambiguous")
        if _SET.fullmatch(_QUOTE.sub("「」", text)):
            return PreviewChoice("set", term)
    else:
        term = ""
    # Public names help form options. They cannot turn prose into a command.
    candidates = {term} if term else set()
    rest = outside.replace("群聊预览", " ")
    for title in names:
        if title in rest and literal_offset(rest, title) >= 0:
            candidates.add(title)
            if len(candidates) > 1:
                return PreviewChoice("ambiguous")
    return PreviewChoice("clarify", next(iter(candidates), ""))


def mention(text, names):
    """Return a public clarification for a free work turn. Never set or clear.

    No automatic preference from an exact name, even when only one action is
    available. A partial code never identifies a subject. A partial Chinese
    phrase can justify showing the full public name for confirmation.
    """
    if not names or len(text) > 160:
        return None
    exact = [term for term in names if literal_offset(text, term) >= 0]
    if not exact:
        scores = fragment_scores(text, names)
        exact = [t for t, score in zip(names, scores)
                 if score and not any(c.isascii() and c.isalnum() for c in t)]
    if not exact:
        return None
    return PreviewChoice("mention", exact[0] if len(exact) == 1 else "")


def apply_choice(state, choice):
    assert choice.action in {"clear", "set"}
    term = choice.term
    if state.preview_topic != term:
        state.group_revision += 1
        state.preview_topic = term
    if not term:
        return "已清除群聊预览优先词。其他提醒设置未变。"
    scope = "" if "digest" in state.allowed else "群聊预览目前仍暂停。"
    return (f"群聊预览会为含「{term}」的近期节选优先留一处。"
            f"只在本机选取，不额外推送。{scope}输入 {_CANCEL} 可清除。")


@dataclass(frozen=True)
class PreviewOption:
    owner: str
    turn: int
    start: int
    epoch: int
    command: str
    choice: PreviewChoice

    def accepts(self, event, previous, now, epoch):
        return (self.owner == event.key and self.turn == previous and event.seq > self.turn
                and event.value == self.command and self.epoch == epoch
                and self.start <= event.issued <= event.at <= now < self.start + _LIFETIME)


def handle(app, event, choice):
    state = app.state
    state.expire(event.at)
    previous = app._preview_options.pop(event.key, None)
    if choice.action == "reply":
        now, _ = app._input.read_boundary()
        if not previous or not previous.accepts(event, app._ordinary.previous, now, state.digest_epoch):
            app.log(now, "control", "设置未变。请按刚收到的预览选项回复，或重新说明。")
            return
        choice = previous.choice
    if choice.action in {"clear", "set"}:
        # No delayed confirmation may cross a later explicit edit, even A → B → A.
        app._preview_options.clear()
        app.log(event.at, "control", apply_choice(state, choice))
        if state.preview_topic and app._group_review is not None:
            app._group_review.redirect(app, event.at)
        return
    current = state.preview_topic
    prefix = (f"当前优先「{current}」。" if current else "当前按时间节选。")
    prefix = "设置未变。" + prefix
    if choice.action == "mention":
        if not choice.term:
            app.emit(event.at, "notice", "核对主题", prefix + "提到了不止一个可能的主题。"
                    "若想改群聊预览，请指明一个主题。普通问题可单独提问。")
            return
        if current == choice.term:
            app.emit(event.at, "notice", "核对主题", prefix + "未读取消息。若要恢复时间顺序，可输入 " + _CANCEL + "。")
            return
        prefix += "看到了可能相关的公开主题，不确定你是否要改群聊预览。"
    if choice.action == "ambiguous":
        app.log(event.at, "control", prefix + "请只指定一个主题，例如 群聊预览先看「主题」。")
        return
    if choice.term and choice.term != current:
        effect = PreviewChoice("set", choice.term)
        command = f"先看 {app.admitted}"
        describe = f"让群聊预览优先保留「{choice.term}」一条，不增发提醒"
    elif current:
        effect = PreviewChoice("clear")
        command = f"取消优先 {app.admitted}"
        describe = f"取消「{current}」的优先位置，恢复按时间节选"
    else:
        app.log(event.at, "control", prefix + "你想优先看什么？例如 群聊预览先看「主题」。")
        return
    now, pending = app._input.read_boundary()
    if any(e.key == event.key and e.source in ("chat", "control") for e in pending):
        app.log(now, "control", prefix + "已有下一句，本次不再等你选择。")
        return
    option = PreviewOption(event.key, event.seq, now, state.digest_epoch, command, effect)
    app._preview_options[event.key] = option
    app.offer_work(now, event.seq, prefix + "保留现状不用回复。若想" + describe
                   + "，请在 45 秒内用下一句确认。", (command,), label="群聊预览")


def topic_window(app, at, items, term):
    from .domain import excerpt
    from .group_review import GroupPick

    def matches(e):
        # Inspect the real identifier boundary, not a token cut at character 160.
        if term not in e.value[:160]:
            return False
        start = literal_offset(e.value, term)
        return 0 <= start and start + len(term) <= 160

    # Keep the normal eight, plus at most eight older candidates for one
    # reserved position. A denied match cannot occupy that position.
    by_age = reversed(items.values())
    recent = tuple(islice(by_age, 8))[::-1]
    extra = tuple(islice((e for e in by_age if matches(e)), 8))[::-1]
    review = getattr(app, "_group_review", None)
    eligible = extra + recent
    if review is not None:
        task = GroupPick("digest", at, eligible, count=len(eligible),
                         epoch=app.state.digest_epoch, revision=app.state.group_revision)
        at, eligible, _ = review._current(app, task, "preview")
    chosen = next((e for e in reversed(eligible) if matches(e)), None)
    visible = tuple(e for e in recent if e in eligible)
    if chosen is not None:
        # Always put the newest permitted match first, once. Do not
        # pretend that the rest of the list happened after this match.
        visible = (chosen,) + tuple(e for e in visible if e is not chosen)[-7:]
    if not visible:
        return
    position = 1 if chosen is not None else None
    label = f"第 1 条为含「{term}」的最新节选。其余" if position else ""
    omitted = len(items) - len(visible) if review is None else None
    bound = f"另有 {omitted} 条未展示。" if omitted else ""
    text = (f"群聊预览。{label}按原顺序节选，未判断待办。{bound}"
            + "；".join(excerpt(e.value) for e in visible))
    app.log(at, "preview", text)
    app.out["digests"].append(dict(at=at, size=len(visible), text=text, route="topic",
                                   omitted=omitted, matched=position, suggested=None,
                                   substituted=False))
    return True
