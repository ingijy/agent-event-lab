"""An explicit foreground read of current, addressed originals, never a backfill."""
import re
from .current import SessionState
from .mailboxes import _Ordinary
from .processes import Proofs
from .spoken_mail import unclear_read
from .mail_selection import literal_pair, match_status
from .owner import ONCE_TEXT, _OwnerLookup, once_term
from .lookup import (CHOOSE, DISPUTED, SEARCH_HELP, WITHDRAWN,
                     choices, contains, follow_up, headline, search_request)

PREFIX = "inbox_recover/"
ONCE = "inbox_once"
ONCE_UNAVAILABLE = "未读取正文。一次查阅只供启用该功能的本人入口使用。"
ONCE_HELP = ("未读取正文。请单独输入“只查一次来信 关键词”，用 2 至 40 字。"
             "要按两个词查同一封，请输入“只查一次来信 同时包含「词一」「词二」”。")
ONCE_RETRY = "本次查阅已中止，未读取正文。请确认设置和原件后重新提问。"
ONCE_NONE = ("未找到唯一且无争议的本人来信，未读取正文。请核对来源或换更明确的关键词。"
             "也可以输入“只查一次来信 同时包含「词一」「词二」”。")
PAIR_AGAIN = ("未读取正文。请核对原件，或用正文中两个不同的词重新指定一封。"
              "可输入“查来信 同时包含「词一」「词二」”。")
PAGE = 5
DENIED = "当前或提问时不允许读取来信，未读取正文。请核对提醒设置后重新提问。"
MISSING = "这一编号没有可核对的当前原件。可重新输入“回查来信”。"
USAGE = "请输入“回查来信”“回查来信 R2”或“回查第 2 页”。编号和页数以本轮为准。"


class Original(str):
    """Private tag created at the two full-text return sites, never by the provider."""
    identity: tuple[str, str, int]
    number: int | None = None  # R reference shown with this exact version, not a card index


class Invalidation(str):
    """A trusted, local statement of unavailability for one chosen subject."""
    subject: str


class RecoveryState(SessionState):
    """Keep revocable local numbers. State.latest owns each accepted current version.

    Mount only behind the keyboard in a finite session with a trusted single-recipient
    inbox. The @我 marker describes a synthetic recipient, not an access-control system.
    Only disputed direct variants need extra references, until a newer version arrives.
    A lookup does not create a new notification or an additional copy of the inbox.
    """
    def __init__(self, *, global_revision=False):
        super().__init__(global_revision=global_revision)
        self.proofs = Proofs()
        self._next_number = 0
        self._by_subject = {}
        self._by_number = {}
        self._read_epoch = 0
        self.conflicts = 0
        self._disputed = {}
        self.changes = None
        self.allow_once = False
        self._shown_once = False  # Last acknowledged one-off in this same muted interval.
        self._once = {}  # request identity -> keyword and non-reusable original number
        # Each port has a distinct "that letter". Never use a global last read.
        self._selecting = {}  # port -> most recent read still awaiting acknowledgement
        self._chosen = {}     # port -> (selection request, confirmed source identity)

    @staticmethod
    def _follow(intent):
        return intent.startswith(PREFIX) and "/follow/" in intent

    def begin_read(self, event, intent):
        if intent == ONCE and self.allow_once and type(event) is _OwnerLookup:
            term = once_term(event.value)
            if term is not None:
                self._once[event.identity] = (term, self._unique_number(term))
        # Admission of a new selection immediately supersedes the previous one.
        # In-flight answers cannot make a later, unconfirmed choice look valid.
        if (intent == "mentions" or intent.startswith("inbox_")) and not self._follow(intent):
            self._chosen.pop(event.key, None)
            self._selecting[event.key] = event

    def confirm_read(self, event, intent, answer):
        # Every successful full-text write matters, even if a different
        # selection has already entered the queue. Lists are not originals.
        if self.changes is not None and isinstance(answer, Original):
            key = answer.identity[1]
            # A voluntary read of an informational copy is never a new
            # action receipt. In particular, keep the old action's number
            # until its own correction has actually been acknowledged.
            if not self.latest["inbox", key].copy_only:
                self.changes.displayed(self.latest['inbox', key], self._by_subject[key])
        if intent == ONCE:
            self._once.pop(event.identity, None)
            self._shown_once = isinstance(answer, Original) and not self.mail_allowed
            if event is self._selecting.get(event.key):
                del self._selecting[event.key]
            return  # A one-off read never becomes authority for a follow-up.
        if self._follow(intent):
            active = self._chosen.get(event.key)
            if active is None or int(intent.rsplit("/", 1)[-1]) != active[0]:
                return
            number, prior = active
            if (self.changes is not None and isinstance(answer, Invalidation)
                    and answer.subject == prior[1]):
                self.changes.forget(prior[1])
        elif event is self._selecting.get(event.key):
            del self._selecting[event.key]
            number = event.seq
        else:
            return
        if (isinstance(answer, Original) and self.mail_allowed
                and answer.identity[1] not in self.monitor_keys):
            self._chosen[event.key] = number, answer.identity
        else:
            self._chosen.pop(event.key, None)

    def bind_read(self, event, intent):
        """Use only the choice that had been acknowledged here at admission."""
        if intent and self._follow(intent):
            chosen = self._chosen.get(event.key)
            if chosen:
                return intent.rsplit("/", 1)[0] + "/" + str(chosen[0])
        return intent

    @staticmethod
    def _role(event):
        if event.alert_only:
            return "监测告警 · "
        return "知会副本 · 未指定你经办。" if event.copy_only else ""

    def _original(self, key, body, text, *, numbered=False):
        event = self.latest.get(("inbox", key))
        if (not self.mail_allowed or event is None or event.value != body
                or not event.addressed):
            return text
        if self.changes is not None and not numbered:
            text = f"来信 R{self._by_subject[key]} · {text}"
        answer = Original(self._role(event) + text)
        answer.identity = event.identity
        if numbered or self.changes is not None:
            answer.number = self._by_subject[key]
        return answer

    def _scope_changed(self, before):
        after = self.mail_allowed
        self._shown_once = False
        if not after:
            # Even a repeated pause revokes an unwritten one-time request.
            self._once.clear()
        if self.changes is not None:
            self.changes.mute(self.delivery_allowed)
        if before != after:
            self._read_epoch += 1
            self._chosen.clear()
            self._selecting.clear()

    def _switch_mail(self, muted):
        before = self.mail_allowed
        super()._switch_mail(muted)
        self._scope_changed(before)

    def _allow(self, categories):
        self.proofs.restrict(categories)
        before = self.mail_allowed
        super()._allow(categories)
        self._scope_changed(before)

    def withdrawn(self, key):
        # A trusted no-delivery projection, not evidence of a particular
        # business outcome. Exclude conflicts, waiting, copies and unknowns.
        return key not in self._disputed and type(self.latest.get(("inbox", key))) is _Ordinary

    def apply(self, event):
        if event.source != "inbox":
            result = super().apply(event)
            if event.source == "group":
                old = self.latest.get(("group", event.key))
                if old is not None and old.seq == event.seq and old.value != event.value:
                    self.digest.pop(event.key, None)
                    self.cards.pop("group/" + event.key, None)
                    self.conflicts += 1
            return result
        ident = ("inbox", event.key)
        prior = self.latest.get(ident)
        result = super().apply(event)
        advanced = prior is None or event.seq > prior.seq
        conflict = prior is not None and event.seq == prior.seq and not event.same_payload(prior)
        if advanced:
            self._disputed.pop(event.key, None)
        if conflict:
            drafts = self._disputed.setdefault(event.key, set())
            for candidate in (prior, event):
                if candidate.addressed:
                    drafts.add(candidate.value)
            # Two bodies claim the same revision. Keep the high-water mark but
            # quarantine BOTH bodies across cards, pending pushes and lookups.
            self.cards.pop(event.key, None)
            self.conflicts += 1
        if advanced or conflict:
            old = self._by_subject.pop(event.key, None)
            if old is not None:
                self._by_number.pop(old, None)
            if advanced and self.changes is not None and self.delivery_allowed(event.key):
                printed = self.changes.continuing(event)
                if printed is not None:
                    # Rebind a visible reference only when the same instruction
                    # is accessible. No body, old grant or timer is restored.
                    if event.assigned:
                        self._by_subject[event.key] = printed
                        self._by_number[printed] = (event.key, event.seq)
                    self.cards.pop(event.key, None)
                    return None, "上次已送达的要求仍适用，保留实际收件号"
            # Conflicting evidence at the same revision invalidates this shortcut.
            # Only an actual new revision can make the subject readable again.
            if advanced and self.latest.get(ident) is event and event.addressed:
                self._next_number += 1
                n = self._next_number
                self._by_subject[event.key] = n
                self._by_number[n] = (event.key, event.seq)
            if self.changes is not None:
                current = event.key in self._by_subject and not event.copy_only
                # A same-content refresh cannot retire a change we have not
                # disclosed. In particular it cannot reset its deadline.
                reconsider = advanced and self.changes.reconsider(event)
                if reconsider or not (current and event.assigned and self.mail_allowed and prior
                        and old is not None and event.same_payload(prior)):
                    self.changes.revised(event.key, event.at, allowed=self.delivery_allowed(event.key),
                                         current=current, replace=current and event.assigned,
                                         withdrawn=self.withdrawn(event.key), reconsider=reconsider)
        return result

    @classmethod
    def recognizes(cls, question):
        # Reuse the reader's grammar without sharing session data with a
        # keyboard thread. Selection and access are resolved only at dispatch.
        return cls().intent(question) is not None

    def intent(self, question):
        if question.strip().startswith(ONCE_TEXT) or once_term(question.strip()) is not None:
            return ONCE  # Route disabled or malformed requests locally too.
        text = question.strip().rstrip("?？。").strip()
        if text in ("回查来信", "帮我回查来信", "这轮有哪些直接提到我的来信", "本轮有哪些来信"):
            op = "page/1"
        elif found := re.fullmatch(r"(?:回查来信[ ]+[Rr]?|查(?:看)?来信[ ]+[Rr])([1-9][0-9]{0,8})", text):
            n = int(found[1])
            op = "one/" + str(n if n in self._by_number else 0)
        elif found := re.fullmatch(r"回查第[ ]*([1-9][0-9]{0,8})[ ]*页", text):
            op = "page/" + found[1]
        elif follow_up(question):
            op = "follow/0"  # A bare string cannot identify the port.
        elif text.startswith("查来信 同时包含"):
            # Pin the version before any wait. Never let a replacement with
            # the same words or a late arrival answer an unresolved selection.
            terms = literal_pair(question.strip(), "查来信") if self.mail_allowed else None
            choice = self._unique_number(terms) if terms is not None else None
            op = "pair/" + str(choice or 0)
        elif text == "查来信" or text.startswith(("查来信 ", "回查来信 ")):
            op = "search/0"
        elif text.startswith(("回查来信", "回查第")):
            op = "usage/0"
        else:
            kind = super().intent(question)
            if kind is None and unclear_read(text):
                return "mail_clarify"
            return kind
        epoch = self._read_epoch if self.mail_allowed else -1
        return PREFIX + str(epoch) + "/" + op

    def _current(self, number):
        record = self._by_number.get(number)
        if not record:
            return None
        key, seq = record
        event = self.latest.get(("inbox", key))
        if event and event.seq == seq and event.addressed:
            if event.alert_only and not self.delivery_allowed(key):
                return None
            return event.value
        return None

    def _letter_numbers(self):
        # Alert references remain usable by number in their own scope. An
        # ordinary or one-shot mail search can never select a monitor.
        return (n for n in reversed(self._by_number)
                if self._by_number[n][0] not in self.monitor_keys)

    def _disputed_letters(self):
        return (variants for key, variants in self._disputed.items() if key not in self.monitor_keys)

    def _unique_number(self, term):
        if any(match_status(body, term) is not False for variants in self._disputed_letters() for body in variants):
            return None
        selected = None
        for n in self._letter_numbers():
            text = self._current(n)
            match = match_status(text, term) if text else False
            if match is None:
                return None
            if match:
                if selected is not None:
                    return None
                selected = n
        return selected

    def read_once(self, event):
        """Check again at publication. No toggle, list, fallback, or remembered selection."""
        if not self.allow_once:
            return ONCE_UNAVAILABLE
        if once_term(event.value) is None:
            return ONCE_HELP
        if type(event) is not _OwnerLookup:
            return ONCE_UNAVAILABLE
        bound = self._once.get(event.identity)
        if bound is None:
            return ONCE_RETRY
        term, n = bound
        if n is None:
            return ONCE_NONE
        body = self._current(n)
        if not body or self._unique_number(term) != n:
            return ONCE_RETRY
        key, seq = self._by_number[n]
        role = self._role(self.latest["inbox", key])
        answer = Original(f"只查一次，提醒设置未变。{role}当前来信 R{n} 原文「{body}」")
        answer.number = n
        answer.identity = ("inbox", key, seq)
        return answer

    def _search(self, question):
        query = search_request(question.strip().rstrip("?？。").strip())
        if query is None:
            return SEARCH_HELP
        disputed = sum(any(contains(body, query.term) for body in variants)
                       for variants in self._disputed_letters())
        found = []
        for n in self._letter_numbers():
            text = self._current(n)
            if text and contains(text, query.term):
                found.append((n, text))
        if len(found) == 1 and query.page == 1 and not disputed:
            n, body = found[0]
            return self._original(self._by_number[n][0], body, f"只匹配一封。当前来信 R{n} 原文「{body}」", numbered=True)
        return choices(query, found, disputed, PAGE)

    def _invalid(self, key, explanation):
        number = self.changes.shown.get(key) if self.changes else None
        prefix = f"来信 R{number} · " if number is not None else ""
        answer = Invalidation(prefix + explanation)
        answer.subject = key
        return answer

    def _update(self, port, selection):
        chosen = self._chosen.get(port)
        if not selection or not chosen or selection != chosen[0]:
            return CHOOSE
        _, key, seq = chosen[1]
        if key in self._disputed:
            return self._invalid(key, DISPUTED)
        n = self._by_subject.get(key)
        body = self._current(n)
        if not body:
            return self._invalid(key, WITHDRAWN)
        changed = self._by_number[n][1] != seq
        status = "已有更新" if changed else "暂未更新"
        return self._original(key, body, f"刚才那封{status}。当前来信 R{n} 原文「{body}」", numbered=True)

    def _read_cards(self, intent, question, at):
        answer = super().read(intent, question, at)
        if not self.mail_allowed or intent.startswith("inbox_recover/"):
            return answer
        if intent.startswith("inbox_") and not self.letters():
            return "当前来信提醒列表为空。要核对本轮来信（含静音期间），请输入“回查来信”。"
        if intent == "inbox_list" or (intent.startswith("inbox_recent/") and answer.startswith("当前有 ")):
            return "这里只列当前来信提醒。" + answer + "要核对静音期间的来信，请输入“回查来信”。"
        return answer

    def read(self, intent, question, at, *, port=None):
        if intent == "mail_boundary":
            # An answer must not imply that a prior read succeeded. The
            # question never causes a lookup, even if the user opens mail
            # between admission and publication.
            if self.mail_allowed:
                return ("这次未读取正文。上次提问不代表继续查阅。"
                        "请单独输入“查来信 关键词”再指定一封。")
            return ("来信提醒已暂停，未读取正文。保留暂停只查一封，可输入“只查一次来信 关键词”。"
                    if self.allow_once else "来信提醒已暂停，未读取正文。请核对提醒设置后重新提问。")
        if intent == "mail_clarify":
            if self.allow_once:
                return ("未改设置。我无法验证发件人或标题。你指的是正文里的关键词吗？"
                        + ONCE_HELP)
            if self.mail_allowed:
                return "未读取正文。要查当前来信的原文，请单独输入“查来信 关键词”。"
            return ONCE_UNAVAILABLE + "提醒设置未变。"
        if not intent.startswith(PREFIX):
            return self._read_cards(intent, question, at)
        epoch, op, raw = intent[len(PREFIX):].split("/")
        if not self.mail_allowed or epoch != str(self._read_epoch):
            if self.allow_once and not self.mail_allowed:
                if self._shown_once:
                    return "来信仍暂停，未读取正文。可用“只查一次来信 关键词”。"
                return "来信提醒已暂停，未读取正文。保留暂停只查一封，可输入“只查一次来信 关键词”。"
            if self.mail_muted:
                return "来信提醒已暂停，未读取正文。请核对提醒设置后重新提问。"
            return DENIED
        n = int(raw)
        if op == "search":
            return self._search(question)
        if op == "pair":
            terms = literal_pair(question.strip(), "查来信")
            if not n or not terms or self._unique_number(terms) != n:
                return PAIR_AGAIN
            op = "one"
        if op == "follow":
            return self._update(port, n)
        if op == "one":
            text = self._current(n)
            if not text:
                return MISSING
            return self._original(self._by_number[n][0], text, f"当前来信 R{n} 原文「{text}」", numbered=True)
        if op != "page" or n < 1:
            return USAGE
        numbers = tuple(self._letter_numbers())
        total = len(numbers)
        if not total:
            return "本轮暂无可回查的直接提及来信。未查群聊或往期消息。"
        pages = (total + PAGE - 1) // PAGE
        if n > pages:
            return f"本轮只有 {pages} 页可查。请重新输入“回查来信”。"
        preview = []
        for pos, number in enumerate(numbers):
            if pos < (n - 1) * PAGE:
                continue
            text = self._current(number)
            if text is None:
                return MISSING
            preview.append(f"R{number}「{headline(text)}」")
            if len(preview) == PAGE:
                break
        first = next(iter(preview)).split("「",1)[0]
        more = f" 下一页可输入“回查第 {n+1} 页”。" if n < pages else ""
        return (f"本轮直接提到你的当前来信共 {total} 封，第 {n}/{pages} 页，含知会。"
                + "；".join(preview) + f"。查全文可输入“回查来信 {first}”。" + more)
