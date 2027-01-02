"""Small, explicit local reads for the interactive session. No model or external actions."""
import re

from .domain import RULES, State, describe_scope, needs_duration, parse_rule, read_intent
from .lookup import headline
from .mail_settings import mail_guidance, scope_question, settings_intent
from .read_queries import classify
from .scope_request import needs_detail, unclear_scope


class SessionState(State):
    """Only current, directly addressed inbox cards may be quoted, never historical text."""
    def __init__(self, *, global_revision=False):
        super().__init__(global_revision)
        self._recent_letter = None
        self.preview_topic = ""
        # A restricted source must never pin or widen the user's global choice.
        self.mail_muted = False
        self.mail_expiry = None
        self._mail_baseline = False
        self._mail_holder = None
        # Keys are source-bound inbox handles. Retain the accepted delivery
        # class through an unaddressed withdrawal so its correction follows it.
        self.monitor_keys = {}  # handle -> explicitly registered device

    @property
    def mail_allowed(self):
        return "inbox" in self.allowed and not self.mail_muted

    def delivery_allowed(self, key, category="inbox"):
        """The transport is shared. Only the bound origin selects a push scope."""
        if category != "inbox" or key.startswith("group/"):
            return super().delivery_allowed(key, category)
        if key not in self.monitor_keys:
            return self.mail_allowed
        return self.monitor_allowed(device=self.monitor_keys[key])

    def monitor_allowed(self, *, device):
        """Shared by monitors and owner-initiated reads of those same sources."""
        return "case" in self.allowed if device else self.allowed == RULES["恢复全部提醒"]

    @property
    def read_deadline(self):
        return min((t for t in (self.expiry, self.mail_expiry) if t is not None), default=None)

    def _set(self, event, text, category, *, subject=None):
        # Group mentions share the "inbox" category, but have their own source.
        if event.source == "inbox":
            if event.alert_only:
                self.monitor_keys[event.key] = event.device_alert
            elif event.addressed:
                self.monitor_keys.pop(event.key, None)
        return super()._set(event, text, category, subject=subject)

    def _switch_mail(self, muted):
        self.mail_muted = muted
        if muted:
            self.cards = {key: card for key, card in self.cards.items()
                          if self.delivery_allowed(key, card.category)}

    def other_alerts_covered(self, at):
        """Both readings of 'keep the others' must agree at the time of effect.

        A temporarily widened scope cannot promise continued coverage.
        Do not touch any other preference to satisfy this precondition.
        """
        self.expire(at)
        return (self.allowed == RULES["恢复全部提醒"] and self.expiry is None)

    def release_mail(self, at, owner):
        """Resolve a scoped permission against the state at admission.

        An owner releasing a fresh pause cannot also clear an older
        persistent pause hidden under a timed one.
        """
        self.expire(at)
        if not self.mail_muted:
            return self.mail_status() + "当前没有单独暂停的来信提醒。设置未变。"
        if ("inbox" not in self.allowed or owner is None or owner != self._mail_holder
                or self.mail_expiry is not None and self._mail_baseline):
            return (self.mail_status() + "设置未变。我无法仅解除本次暂停。"
                    "要单独打开来信，请在原窗口明确说“恢复邮件提醒”。")
        self._mail_baseline = False
        self.mail_expiry = self._mail_holder = None
        self._switch_mail(False)
        return self.mail_status() + "只提醒后续来信。其他提醒设置未变。"

    def change_mail(self, at, setting, *, owner=None):
        self.expire(at)
        self._mail_holder = owner if setting.pause else None
        if setting.milliseconds is not None:
            self.mail_expiry = at + setting.milliseconds
        else:
            self._mail_baseline = setting.pause
            self.mail_expiry = None
        self._switch_mail(setting.pause)
        return self.mail_status() + "其他提醒设置未变。"

    def expire(self, at):
        super().expire(at)
        if self.mail_expiry is not None and at >= self.mail_expiry:
            self.mail_expiry = self._mail_holder = None
            self._switch_mail(self._mail_baseline)

    def mail_status(self):
        if self.mail_muted:
            text = "来信提醒已暂停。"
        elif self.mail_allowed:
            return "来信提醒已开启。"
        else:
            text = "已允许来信提醒，但总设置仍不允许。"
        if self.mail_expiry is not None:
            effect = "仍单独暂停来信" if self._mail_baseline else "来信按总设置执行"
            text += f"本轮第 {self.mail_expiry} 毫秒到期，之后{effect}。"
        if "inbox" not in self.allowed:
            text += "总设置为" + describe_scope(self.allowed) + "。"
        return text

    def apply(self, event):
        card, reason = super().apply(event)
        if (event.source == "control" and reason == "规则已生效"
                and self.mail_muted and parse_rule(event.value) == ("恢复全部提醒", None)):
            # Only an explicit, permanent all-on command clears the source override.
            self._mail_baseline, self.mail_expiry = False, None
            self._mail_holder = None
            self._switch_mail(False)
        if event.source == "inbox" and self.latest.get(("inbox", event.key)) is event:
            if event.addressed and not event.alert_only:
                # If this one is withdrawn, don't silently substitute a different older item.
                self._recent_letter = event.key
        return card, reason

    def _mention(self, card):
        return super()._mention(card) and card.key not in self.monitor_keys

    def letters(self):
        return [c for c in self.cards.values() if self._mention(c) and not c.key.startswith("group/")]

    def intent(self, question):
        text = question.strip()
        question_type = needs_detail(text)
        if question_type:
            return question_type
        if scope_question(text):
            return "settings"
        if intent := settings_intent(text):
            return intent
        if needs_duration(text):
            return "settings_duration"
        if text.rstrip("。？！?!") in ("恢复", "照常", "恢复提醒", "恢复照常", "按原来设置", "照常提醒"):
            return "settings_help"
        if text in ("查看来信", "有哪些来信？", "有哪些来信?"):
            return "inbox_list"
        requested = re.fullmatch(r"查看来信[ ]+([1-9][0-9]{0,8})", text)
        if requested:
            return "inbox_item/" + requested[1]
        kind = read_intent(text) or classify(text)
        if kind == "inbox":
            cards = self.letters()
            if len(cards) > 1:
                return "inbox_list"
            if cards and cards[0].key == self._recent_letter:
                return "inbox_recent/" + str(cards[0].generation)
            return "inbox_unknown"
        if kind is None and unclear_scope(text):
            return "settings_unclear"
        return kind

    def settings(self):
        if not self.allowed:
            current = "已暂停所有提醒。"
        elif self.mail_muted and self.allowed == RULES["恢复全部提醒"]:
            current = "总设置已开启。"
        elif self.allowed == RULES["恢复全部提醒"]:
            current = "目前没有暂停，所有提醒类别已开启。"
        else:
            label = describe_scope(self.allowed)
            current = "当前没有全部暂停，" + label + "。"
        if self.expiry is not None:
            current += (f"临时设置到本轮第 {self.expiry} 毫秒结束。"
                        f"到期后，{describe_scope(self.persistent)}。")
        if self.mail_muted:
            current += self.mail_status()
        if self.watch:
            current += f"群聊关注词是「{self.watch}」，仍受当前提醒范围限制。"
        if self.preview_topic:
            current += f"群聊预览优先词是「{self.preview_topic}」，不增加推送。"
        return current

    def probe_alert(self, at):
        history = "样品箱曾连续三次测得 32 ℃ 或更高"
        if not self.fresh_sample(at):
            return history
        sample = self.latest["probe", "case"]
        value = float(sample.value)
        change = "，已低于 32 ℃" if value < 32 else ""
        return (f"{history}。最近读数为 {value} ℃（{sample.issued} ms）{change}。"
                "告警尚未解除，降至 29 ℃ 或以下时解除。")

    def _original(self, key, body, text):
        """Hook for sessions tracking exact, successfully delivered single-item reads."""
        return text

    def read(self, intent, question, at):
        if intent == "probe" and self.hot:
            text = self.probe_alert(at)
            return text if self.fresh_sample(at) else text + "。探头数据已过期，当前温度未知。"
        if intent == "settings_separate":
            return "未改设置，也未读取正文。请把查一封信和改提醒分开提出。" + self.settings()
        if intent == "settings_repeat":
            return "未改设置。目前只能调整本次会话，不能重复定时。请单独指定本次时长。" + self.settings()
        if intent == "settings_duration":
            return ("未改设置。请加上明确时长，例如在要求前加“接下来2分钟”。" + self.settings())
        if intent == "settings_mail_state":
            return self.mail_status() + "本次只查设置，未改动。来信不能替你发出操作指令。"
        if intent == "settings_mail_help":
            return "这句话没有改设置。" + self.mail_status() + mail_guidance(question)
        if intent == "settings_mail":
            if not self.mail_allowed:
                return "当前设置不允许普通查信，未读取正文。" + self.settings()
            return ("当前设置允许核对直接发给你的信。是否可读还要问来源，"
                    "本次只查设置，未读取正文。")
        if intent == "settings_unclear":
            return "未改设置。若要立即调整，请单独说明现在的要求。" + self.settings()
        if intent == "settings_help":
            hint = ("如要按原定范围提前恢复，请单独说“解除临时暂停”。"
                    if self.expiry is not None and not self.allowed else "")
            return "未改设置。" + self.settings() + hint + "如要长期打开全部提醒，请输入 /开。"
        if intent == "settings":
            return self.settings()
        if intent == "place" and self.place and self.place.value == "取消" and self.conflict_at is None:
            return "原集合安排已取消，新地点尚未确认。"
        if not intent.startswith("inbox_"):
            return super().read(intent, question, at)
        if not self.mail_allowed:
            return "当前设置不含来信提醒，未读取正文。你可以问“现在的提醒设置是什么？”"
        cards = self.letters()
        if not cards:
            return "当前没有可查的直接提及来信。未搜索群聊、已撤回的消息或历史邮件。"
        if intent == "inbox_unknown":
            return "刚才那封来信无法确认。输入“查看来信”可核对当前有效的直接提及。"
        # At write time a second distinct letter can already be visible.
        # Only an explicit number resolves that ambiguity. Never rebind an
        # implicit question if the original version has disappeared.
        if intent.startswith("inbox_recent/") and len(cards) > 1:
            original = int(intent.split("/", 1)[1])
            if any(c.generation == original for c in cards):
                intent = "inbox_list"
        if intent == "inbox_list":
            latest = sorted(cards, key=lambda card: -card.generation)[:5]
            preview = "；".join(f"{c.generation}「{headline(c.text)}」"
                                for c in latest)
            return (f"当前有 {len(cards)} 封直接提及你的来信。最近 {len(latest)} 封为{preview}。"
                    f"请输入“查看来信 {latest[0].generation}”这样的编号查询原文。")
        number = int(intent.split("/", 1)[1])
        for card in cards:
            if card.generation == number:
                return self._original(card.key, card.text, f"来信 {number} 的当前原文是「{card.text}」")
        return "那一版来信已变更、已撤回或不在当前范围。输入“查看来信”可重新选择。"
