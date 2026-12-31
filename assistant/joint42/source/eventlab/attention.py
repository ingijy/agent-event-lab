"""Opt-in attention experiment. A local list receipt is not a push, a read or a completed task."""
from dataclasses import dataclass
from itertools import islice
import re

from .domain import Event, excerpt
from .ingress import LiveInbox
from .lifecycle import LifecycleLedger
from .preview import PreviewEngine

ALLOW = "允许加急来信打断"
QUIET = "直接提及只入列表"
ACTION = re.compile(r"标为(已读|已处理) ([1-9][0-9]{0,8})")
QUERY = re.compile(r"查看列表(?: ([1-9][0-9]{0,8}))?")
DETAIL = re.compile(r"查看原文 ([1-9][0-9]{0,8})")
MORE = re.compile(r"查看更早 ([1-9][0-9]{0,8})")
PAGE = 4


def display_line(ref, rev, card, *, full=False):
    # One item per line even when the payload contains text resembling another receipt.
    body = "".join(c if c.isprintable() else " " for c in card.text)
    label = "群聊 " + card.key[6:] if card.key.startswith("group/") else "来信 " + card.key
    status = "已读" if rev.read_at is not None else "未标读"
    quote = f"「{body}」" if full else excerpt(body)
    return f"版本 {ref}（{status}）{label}  {quote}"


@dataclass(frozen=True)
class MarkedMail(Event):
    """Constructed only by a trusted adapter, never by parsing a message body."""
    marked: bool = True

    def __post_init__(self):
        super().__post_init__()
        if self.source != "inbox" or self.marked is not True:
            raise ValueError("a trusted mark applies only to mail")


class MailInbox(LiveInbox):
    def post_marked(self, key, seq, value, *, issued=None, timeout=1.0):
        return self._admit(MarkedMail(self.clock(), "inbox", key, seq, value, issued), timeout)


class AttentionEngine(PreviewEngine):
    """Only direct mentions change route. Everything else follows the preview experiment."""
    def __init__(self, *, slots=1, cursor_hints=False):
        super().__init__(slots=slots)
        self.cursor_hints = cursor_hints
        self.ledger = LifecycleLedger()
        self.active = {}
        self.by_ref = {}
        self.listing = []
        self.grants = {}
        self.allow_marked = False
        self.permission_epoch = 0
        self.out.update(listed=[], actions=[])

    def route_card(self, event, card):
        if card.category != "inbox":
            return False
        rev = self.ledger.candidate(card.key, card.text, event.at)
        ref = len(self.by_ref) + 1
        self.by_ref[ref] = rev
        self.active.pop(card.key, None)  # Maintain revision order without sorting on each read.
        self.active[card.key] = (ref, rev, card)
        if isinstance(event, MarkedMail) and self.allow_marked:
            self.grants[ref] = self.permission_epoch
        self.listing.append((ref, rev, card))
        return True

    def reconcile(self, at, key):
        entry = self.active.get(key)
        if entry is not None and not self.state.current(entry[2]):
            self.ledger.withdraw(entry[1].id, at, "no_longer_eligible")
            self.active.pop(key)

    def sweep(self, at):
        for key in list(self.active):
            self.reconcile(at, key)

    def acknowledge(self, at, text, *, ok=True):
        self.out["actions"].append(dict(at=at, message=text, ok=ok))
        self.log(at, "receipt", text)

    def command(self, event, match):
        at = event.at
        key = event.source, event.key
        last = self.state.latest.get(key)
        if last is not None and last.seq >= event.seq:
            return self.acknowledge(at, "旧控制消息未生效。", ok=False)
        self.state.latest[key] = event
        if match is None:
            self.allow_marked = event.value == ALLOW
            if not self.allow_marked:
                self.permission_epoch += 1
            return self.acknowledge(at, "已设置：" + event.value)
        ref = int(match[2])
        rev = self.by_ref.get(ref)
        if rev is None or rev.delivered_at is None:
            return self.acknowledge(at, "该版本尚未进入本次列表。", ok=False)
        if match[1] == "已读":
            self.ledger.mark_read(rev.id, at)
        else:
            if not rev.is_current() or rev.withdrawn_at is not None:
                return self.acknowledge(at, "旧版本已失效，当前版本未被处理。", ok=False)
            self.ledger.mark_handled(rev.id, at)
            self.active.pop(rev.item, None)
        self.acknowledge(at, f"仅版本 {ref} 已标为{match[1]}。")

    def arrive(self, event):
        at = event.at
        if self.state.expiry is not None and self.state.expiry <= at:
            self.state.expire(at)
            self.sweep(at)
        if event.addressed:
            channel = event.source, event.key
            previous = self.state.latest.get(channel)
            if previous and event.seq > previous.seq and previous.addressed and event.same_payload(previous):
                # State.cards is cleared by a pause. Keep the source watermark even then.
                self.state.latest[channel] = event
                if event.source == "inbox" and not isinstance(event, MarkedMail):
                    entry = self.active.get(event.key)
                    if entry:
                        self.grants.pop(entry[0], None)
                self.log(at, event.source, "传输序号已更新，正文未变")
                return
        if event.source == "control":
            action = ACTION.fullmatch(event.value)
            if event.value in (ALLOW, QUIET) or action:
                return self.command(event, action)
        if event.source == "chat" and (query := QUERY.fullmatch(event.value)):
            self.reads.append((event, "page/" + (query[1] or "1")))
            return
        if event.source == "chat" and (detail := DETAIL.fullmatch(event.value)):
            self.reads.append((event, "detail/" + detail[1]))
            return
        if event.source == "chat" and (more := MORE.fullmatch(event.value)):
            self.reads.append((event, "older/" + more[1]))
            return
        super().arrive(event)
        if event.source == "control":
            self.sweep(at)
        if event.source in ("group", "inbox"):
            self.reconcile(at, "group/" + event.key if event.source == "group" else event.key)

    def flush(self, at):
        expires = self.state.expiry is not None and self.state.expiry <= at
        super().flush(at)
        if expires:
            self.sweep(at)
        for ref, rev, card in self.listing:
            if not self.state.current(card):
                continue
            self.ledger.ready(rev.id, at)
            self.ledger.deliver(rev.id, at)
            self.out["listed"].append(dict(ref=ref, at=at, key=card.key))
            if self.allow_marked and self.grants.get(ref) == self.permission_epoch:
                self.publish(card, at, "explicit_mark")
                self.out["notifications"][-1]["ref"] = ref
        self.listing.clear()
        self.grants.clear()

    def page(self, number):
        total = len(self.active)
        if not total:
            return "当前列表为空。只收录授权范围内的直接提及。"
        pages = (total + PAGE - 1) // PAGE
        if number > pages:
            return f"当前只有 {pages} 页。"
        rows = [f"列表共 {total} 项，第 {number}/{pages} 页。"]
        for ref, rev, card in islice(reversed(self.active.values()), (number-1)*PAGE, number*PAGE):
            rows.append(display_line(ref, rev, card))
        if number < pages:
            if self.cursor_hints:
                rows.append(f"继续查看可输入“查看更早 {ref}”。新内容请回首页。")
            else:
                rows.append(f"继续查看可输入“查看列表 {number+1}”。")
        return "\n".join(rows)

    def older(self, ref):
        # A withdrawn anchor still defines an exclusive bound. Only active revisions render.
        anchor = self.by_ref.get(ref)
        if anchor is None or anchor.delivered_at is None:
            return "此版本尚未在本会话入列。"
        entries = (entry for entry in reversed(self.active.values()) if entry[0] < ref)
        items = list(islice(entries, PAGE + 1))
        if not items:
            return "没有更早的有效版本。新内容请回首页。"
        rows = ["更早的有效版本，新内容请回首页。"]
        rows.extend(display_line(*entry) for entry in items[:PAGE])
        if len(items) > PAGE:
            rows.append(f"继续查看可输入“查看更早 {items[PAGE-1][0]}”。")
        return "\n".join(rows)

    def detail(self, ref):
        rev = self.by_ref.get(ref)
        entry = self.active.get(rev.item) if rev else None
        if not entry or entry[0] != ref or rev.delivered_at is None:
            return "此版本已不在当前列表中。"
        return display_line(*entry, full=True)

    def prepare_reads(self, at):
        def answer(event, intent):
            if intent == "mentions":
                return self.page(1)
            if intent.startswith("page/"):
                return self.page(int(intent[5:]))
            if intent.startswith("detail/"):
                return self.detail(int(intent[7:]))
            if intent.startswith("older/"):
                return self.older(int(intent[6:]))
            return self.state.read(intent, event.value, at)

        return [answer(e, intent) for e, intent in self.reads]
