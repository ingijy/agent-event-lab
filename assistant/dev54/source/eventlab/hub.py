"""Project current facts onto one person's live Session without per-source routers."""
from collections import defaultdict
from collections.abc import Mapping
from concurrent.futures import Future
from dataclasses import dataclass, replace
from hashlib import sha256
from threading import RLock, get_ident
from types import MappingProxyType

from .assignments import Assignment, AssignmentInbox
from .conditions import OPS, _Subscription, _parts
from .facts import Feed, Watch, _ms
from .mailboxes import Mailboxes, _DeviceAlert, _name, _WatchAlert


@dataclass(frozen=True)
class Result:
    """Intake evidence, not a receipt. An unresolved input needs host attention."""
    source: str
    key: str
    status: str
    issue: str = ""


@dataclass(frozen=True)
class _Decision:
    # A new revision of an action or prerequisite supersedes prior evidence.
    # Within a watched level episode only the predicate, not a sample, is shown.
    basis: tuple
    state: str
    text: str
    read: bool
    push: bool
    invalidate: bool
    urgent: bool
    issue: str = ""
    copy_only: bool = False


class _Unavailable(ValueError):
    pass


class _Reschedule(Exception):
    pass


class Port:
    """Bind each producer to just one source. Both entries pull the same truth."""
    def __init__(self, hub, name):
        self._hub, self._name = hub, name

    def notify(self, key, *, timeout=1.0):
        return self.refresh([key], timeout=timeout)

    def refresh(self, keys, *, timeout=1.0):
        if isinstance(keys, (str, bytes)):
            raise ValueError("请给出件号序列")
        ids = {}
        for key in keys:
            ids[self._name, _name(key)] = None
            if len(ids)>self._hub.limit:
                raise OverflowError("单批记录超过本次会话上限")
        return self._hub._refresh(tuple(ids), timeout)


class EventHub(AssignmentInbox):
    """A finite, single-principal inbox, directly usable by Session and MeterSession.

    Register feeds at construction. Hosts update trusted snapshots first, then
    call port.notify or port.refresh. Pass only a bound Port to each producer.
    There is no background service. Closing ends future deadline processing.
    Only watches named by the host in device_watches participate in the
    device-only scope. Numeric data and display captions cannot opt in.
    Captions are public names. Comparisons and bounds are private by default.
    Only the host may publish a fixed rule to this principal for the lifetime
    of the hub, including in push-only notifications, via public_rules.

    status_links is an optional list of trusted (task feed, status feed)
    pairs. Only a named prerequisite of an authorized task can cause a first
    lookup without a prior upstream notify. Expose version, state and optional
    validity bounds only. Each use samples the local snapshot and checks
    status permission again. A lookup does not register another task or
    admit a fact for other callers. Notify changes and revocations as usual.
    """
    # Projected Assignments can have identical placeholders despite a new
    # prerequisite. Compare only against the authenticated source facts.
    _complete_assignments = False

    def __init__(self, person, feeds, *, lead_ms=0, watches=None, device_watches=(),
                 public_rules=(), status_links=(), **options):
        self.feeds = MappingProxyType({_name(k):v for k,v in feeds.items()})
        self.watches = MappingProxyType(dict(watches or {}))
        if not all(type(v) is Feed for v in self.feeds.values()):
            raise ValueError("每个来源须有事实映射和独立授权")
        if not self.watches.keys() <= self.feeds.keys() or any(type(w) is not Watch for w in self.watches.values()):
            raise ValueError("数值关注只适用于已绑定来源")
        self.comparisons = MappingProxyType({name: feed.compare for name, feed in self.feeds.items()
                                            if feed.compare is not None})
        if self.comparisons.keys() & self.watches.keys():
            raise ValueError("对照和固定阈值须使用不同来源。")
        self._status_links = self._links(status_links)
        self._subscriptions = {name: _Subscription() for name in self.comparisons}
        self._observed_generation = {}
        if (type(public_rules) not in (set, frozenset, tuple, list)
                or any(type(k) is not str for k in public_rules)):
            raise TypeError("请逐项指定允许在本窗口公开条件的监测来源")
        self._public_rules = frozenset(public_rules)
        if not self._public_rules.issubset(self.watches):
            raise ValueError("只可公开已绑定的监测条件")
        if isinstance(device_watches, (str, bytes)):
            raise TypeError("请提供已绑定设备的代号集合")
        self.device_watches = frozenset(device_watches)
        if not self.device_watches.issubset(self.watches):
            raise ValueError("设备提醒须来自已登记的数值关注")
        self.lead_ms = _ms(lead_ms)
        self._state_lock, self._writer = RLock(), RLock()
        self._ticking = None
        self._head, self._committed, self._decisions, self._scheduled = {}, {}, {}, {}
        self._conflict, self._unavailable = set(), {}
        self._dependent = defaultdict(set)
        self._serial = 0
        self._access_since, self._receipt_start = {}, {}
        self._sleeping = None
        parents = {name: self._resolver(name) for name in self.feeds}
        super().__init__(person, parents, **options)
        for name in self.feeds:
            if name not in self.watches and name not in self.comparisons:
                self.tasks(name)._read_current = self._resolver(name, for_read=True)

    def _links(self, links):
        if type(links) not in (list, tuple, set, frozenset):
            raise TypeError("请由宿主指定来源对")
        allowed = set()
        for pair in links:
            if type(pair) not in (tuple, list) or len(pair) != 2:
                raise ValueError("须同时指定事项来源和状态来源")
            name, upstream = map(_name, pair)
            if (name == upstream or name not in self.feeds or upstream not in self.feeds
                    or name in self.watches or name in self.comparisons or upstream in self.watches):
                raise ValueError("须关联已登记的不同事项和状态来源")
            fields = self.feeds[upstream].columns.keys()
            if not {"version", "state"} <= fields <= {"version", "state", "start", "until"}:
                raise ValueError("关联来源须只映射版本、状态和可选的有效期")
            allowed.add((name, upstream))
        return frozenset(allowed)

    @property
    def public_rules(self):
        return self._public_rules

    def _urgent_type(self, account):
        if account in self.device_watches:
            return _DeviceAlert
        if account in self.watches or account in self.comparisons:
            return _WatchAlert
        return super()._urgent_type(account)

    def allow_comparison(self, name, enabled):
        """Host control. Revocation clears the rule and expires pending proposals."""
        if name not in self.comparisons or type(enabled) is not bool:
            raise ValueError("请指定已绑定的对照来源及是否允许对照。")
        with self._state_lock:
            old = self._subscriptions[name]
            if old.enabled != enabled:
                self._subscriptions[name] = _Subscription(old.generation + 1, enabled,
                                                          authority=old.authority + 1)

    def _post_work(self, offer, timeout):
        # Stamp before capacity waits. A host grant can be revoked and then
        # restored while the request waits for admission or consumption.
        if self.comparisons:
            action, name, _ = _parts(offer.value)
            if action in ("对照", "停用对照", "查看对照"):
                prior = self._preference(name)
                if prior is not None and prior.enabled:
                    offer = replace(offer, authority=prior.authority)
        return super()._post_work(offer, timeout)

    def _preference(self, name):
        with self._state_lock:
            return self._subscriptions.get(name)

    def _subscribe(self, name, before, symbol):
        with self._state_lock:
            old = self._subscriptions.get(name)
            if (old != before or old is None or not old.enabled
                    or symbol is not None and symbol not in OPS):
                return False
            if old.symbol != symbol:
                self._subscriptions[name] = replace(old, generation=old.generation + 1, symbol=symbol)
            return True

    def port(self, name):
        if _name(name) not in self.feeds:
            raise ValueError("未知来源")
        return Port(self, name)

    def issues(self):
        """For a trusted host. No source body, identity or exception text."""
        with self._state_lock:
            issues = [Result(*ref, "unresolved", why) for ref,why in self._unavailable.items()]
            issues.extend(Result(*ref, "unresolved", view.issue)
                          for ref,(view,_) in self._decisions.items()
                          if view.issue and ref not in self._unavailable)
            return tuple(issues)

    def _sample(self, ref, rows=None):
        try:
            feed = self.feeds[ref[0]]
            return feed.read(ref[1]) if rows is None else feed._decode(rows[ref[1]])
        except Exception:
            raise _Unavailable("missing_or_invalid") from None

    def _validate(self, ref, value):
        old = self._head.get(ref)
        if old is not None:
            if value.version < old.version:
                raise _Unavailable("rollback")
            if value.version == old.version and (value != old or ref in self._conflict):
                self._conflict.add(ref)
                raise _Unavailable("conflict")
        if old is None or value.version > old.version:
            if old is None and len(self._head) >= self.limit:
                raise _Unavailable("capacity")
            last = self._committed.get(ref)
            # Feed.unverified explicitly reports a loss of reliable facts.
            # A complete Assignment's temporary omission carries no such
            # evidence. Never derive this boundary from an unseen body.
            if (last is None or ref in self._conflict or value.version != last.version + 1
                    or value.state == "unverified" or value.requires or value.participants is None
                    or value.value is not None):
                self._receipt_start[ref] = value.version
            self._head[ref] = value
            self._conflict.discard(ref)
        return value

    def _live(self, ref, sample=None):
        accepted = self._committed.get(ref)
        if accepted is None or self._validate(ref, sample or self._sample(ref)) != accepted:
            raise _Unavailable("unconfirmed")
        return accepted

    def _permit(self, ref, row, purpose):
        try:
            return self.feeds[ref[0]].permit(self.person, ref[1], row.version, purpose) is True
        except Exception:
            raise _Unavailable("unverified_access") from None

    def _decide(self, ref, now, *, sample=None, invalidations=None):
        row = self._live(ref, sample)

        def can_invalidate():
            if invalidations is None:
                return self._permit(ref, row, "invalidate")
            return (ref, row.version) in invalidations

        watch = self.watches.get(ref[0])
        rule = self._subscriptions.get(ref[0])
        if row.state == "unverified":
            # Only the explicit mapping in Feed can admit this source state.
            # No read, no new task, no evidence that a previous one is done.
            return _Decision((row.version,), "unverified", "", False, False,
                             can_invalidate(), False, "source_unverified"), None
        if row.participants is None and watch is None and row.state == "open":
            # A column map containing just version and state is evidence for
            # other records. It makes no personal claim by itself.
            fields = self.feeds[ref[0]].columns
            evidence_only = "state" in fields and fields.keys() <= {"version", "state"}
            too_early = now < row.start
            current = not too_early and (row.until is None or now < row.until)
            uncertain = current and not evidence_only
            readable = uncertain and self._permit(ref,row,"read")
            view = _Decision((row.version,), "unresolved" if uncertain else "cancelled",
                             "", readable, False, can_invalidate(), False,
                             "unknown_audience" if uncertain else "")
            return view, row.start if too_early else row.until if current else None
        mine = row.participants is None or self.person in row.participants
        complete = row.finished or self.person in row.completed_by
        copied = not mine and watch is None and self.person in row.copies
        active = (mine or copied) and row.state == "open" and not complete
        next_times = []
        if active and row.until is not None:
            active = now < row.until
            if active:next_times.append(row.until)
        waiting = active and now < row.start
        if waiting:next_times.append(row.start)
        deps, blocked = [], ""
        if active and not waiting:
            authorized = False
            for parent in sorted(row.requires):
                if parent == ref:
                    raise _Unavailable("self_reference")
                try:
                    # A declared link allows a first lookup, not an implicit
                    # notification. In particular, another feed naming the same
                    # parent must not inherit this link. Once explicitly admitted,
                    # a newer value still requires its own notification.
                    lookup = (parent not in self._committed and parent not in self._unavailable
                              and (ref[0], parent[0]) in self._status_links)
                    if lookup:
                        if not authorized:
                            authorized = (self._permit(ref, row, "read") or
                                          (not copied and self._permit(ref, row, "push")))
                        if not authorized:
                            raise _Unavailable("unconfirmed")
                        # Remember even a denied or unverified newer version
                        # as a high-water mark. It cannot grant status, and an
                        # older packet must not resurrect a completed step.
                        before = self._validate(parent, self._sample(parent))
                    else:
                        before = self._live(parent)
                    if not self._permit(parent, before, "status") or before.state == "unverified":
                        raise _Unavailable("prerequisite_unverified")
                except _Unavailable as error:
                    # Losing a prerequisite is not proof of cancellation. Retire
                    # only a prior projection. A new subject remains host-only.
                    previous = self._decisions.get(ref)
                    if not previous or previous[0].state not in ("active", "unverified"):
                        raise
                    # The child still has to approve a body-free invalidation.
                    # Do not include any parent revision or hidden status here.
                    return _Decision((row.version,), "unverified", "", False, False,
                                     can_invalidate(), False,
                                     str(error)), row.until
                deps.append((parent,before.version))
                # A terminal decision with a validity interval is usable only
                # inside it. Wake the child even when the parent is already done.
                if before.state == "cancelled":
                    blocked = "prerequisite_cancelled"
                elif before.until is not None:
                    if now >= before.until:
                        blocked = "prerequisite_expired"
                    else:
                        next_times.append(before.until)
                if not before.finished or now < before.start:
                    waiting = True
                    if now < before.start:next_times.append(before.start)
        if blocked:
            # The prerequisite is definitively invalid. Retire a prior action
            # without publishing either body. This is not a completed child.
            return _Decision((row.version,tuple(deps)), "cancelled", "", False, False,
                             can_invalidate(), False, blocked), row.until
        urgent = False
        text = row.text
        if active and not waiting:
            if rule is not None:
                active = urgent = rule.applies(self._observed_generation.get(ref), row.counts)
                # Only the public rule is durable. Multiple samples can satisfy
                # one alert. Never attach a stale sample or a row body.
                if active:
                    pair = self.comparisons[ref[0]]
                    text = f"{pair.title}符合对照条件，{pair.expression(rule.symbol)}。"
            elif watch is not None:
                if row.value is None:
                    raise _Unavailable("missing_measurement")
                active = watch.active(row.value)
                urgent = active
                text = (watch.describe() if ref[0] in self.public_rules
                        else f"{watch.caption}已达到告警条件")
            elif not text.strip():
                raise _Unavailable("missing_content")
            elif not copied and row.due is not None:
                alert = row.due - self.lead_ms
                urgent = now >= alert
                if not urgent:next_times.append(alert)
        # A future or blocked copy is not the owner's waiting work. A
        # deadline never promotes its audience to an assignee.
        # Scheduled observations keep their timer, not a personal waiting count.
        if (copied or watch is not None or rule is not None) and waiting:
            active = False
        readable = active and now >= row.start and self._permit(ref,row,"read")
        push = active and not copied and not waiting and self._permit(ref,row,"push")
        invalidate = can_invalidate()
        if not active:
            status = "done" if complete else "cancelled"
        else:
            status = "waiting" if waiting else "active"
        basis = (None if watch else row.version, tuple(deps))
        if rule is not None:
            basis = (rule.generation, tuple(deps))
        result = _Decision(basis, status, text if status=="active" and (readable or push) else "",
                           readable, push, invalidate, urgent, copy_only=copied and readable)
        return result, min(next_times, default=None)

    def _resolver(self, name, *, for_read=False, rows=None, invalidations=None):
        def current(key):
            ref = name,key
            with self._state_lock:
                stored = self._decisions.get(ref)
                if stored is None or ref in self._unavailable:
                    return None
            # Never wait for an unrelated producer's primary observation.
            # Freeze the row, not grants. A new decision during the sample
            # supersedes this check even if the visible value changed back.
            try:
                sample = self._sample(ref, rows)
            except _Unavailable:
                return None
            with self._state_lock:
                if stored is not self._decisions.get(ref) or ref in self._unavailable:
                    return None
                try:
                    live,_ = self._decide(ref, self.clock(), sample=sample,
                                          invalidations=invalidations)
                except _Unavailable:
                    return None
                expected, item = stored
                if live == expected:
                    return item
                # Only a voluntary read may ignore differences in other grants.
                # Compare the full decision and keep the admitted revision intact.
                if for_read and live.read and expected.read and live.state == "active":
                    if live == replace(expected, push=live.push, invalidate=live.invalidate):
                        return item
                return None
        return current

    def _retire_reader(self, handles, bound):
        """One pass over one source. No grant, lock or cache survives the pass."""
        if (len(handles) < 2 or len(handles) > 8 or type(self)._check is not Mailboxes._check
                or bound != self._check):
            return None
        with self._lock:
            refs = {k: self._origins.get(k) for k in handles}
        if None in refs.values():
            return None
        names = {account for account, _ in refs.values()}
        if len(names) != 1:
            return None
        name, = names
        feed = self.feeds.get(name)
        if feed is None or (feed.get_many is None and feed.check_invalidations is None):
            return None
        source = self.tasks(name)
        if self._accounts[name] != source._permitted:
            return None
        keys = tuple(key for _, key in refs.values())
        if feed.check_invalidations is not None:
            # Bind grants to committed business versions before entering any
            # source callback. Unaccepted values are never permission keys.
            with self._state_lock:
                requests = tuple((k, self._committed[name, k].version) for k in keys
                                 if (name, k) in self._committed and (name, k) not in self._unavailable)
        if feed.get_many is not None:
            try:
                data = feed.get_many(keys)
                rows = {k: data[k] for k in keys if k in data} if isinstance(data, Mapping) else {}
            except Exception:
                rows = {}
        else:
            rows = {}
            for k in keys:
                try:
                    rows[k] = feed.get(k)
                except Exception:
                    continue
        # Both the initial and final pass get independent answers. Keep
        # dependency reads, status checks, disputes and the last boundary.
        invalidations = None
        if feed.check_invalidations is not None:
            grants = feed._invalidations(self.person, requests)
            invalidations = frozenset(((name, k), version) for k, version in grants)
        current = self._resolver(name, rows=rows, invalidations=invalidations)

        def check(handle, seq, purpose):
            if purpose != "retire" or handle not in refs:
                return False
            return source._permitted(refs[handle][1], seq, purpose, retiring=current)
        return check

    def _accept(self, ref, sample):
        row = self._validate(ref, sample)
        old = self._committed.get(ref)
        if old is not None:
            for parent in old.requires - row.requires:
                self._dependent[parent].discard(ref)
                if not self._dependent[parent]:del self._dependent[parent]
        if ref[0] in self.comparisons and (old is None or row.version != old.version):
            # Bind at the first acceptance of this business version. A later
            # re-notification, permission change or timer cannot opt it in.
            self._observed_generation[ref] = self._subscriptions[ref[0]].generation
        self._committed[ref] = row
        for parent in row.requires:
            self._dependent[parent].add(ref)

    def _project(self, ref, sample=None):
        view, due = self._decide(ref, self.clock(), sample=sample)
        self._scheduled.pop(ref,None)
        if due is not None:
            self._scheduled[ref] = due
        old = self._decisions.get(ref)
        if old is None or view != old[0] or ref in self._unavailable:
            self._serial += 1
            # No unreadable body is materialized in the public inbox.
            direct = view.state == "active" and (view.read or view.push)
            state, text, invalidate = view.state, view.text, view.invalidate
            mine = (direct and not view.copy_only) or state in ("waiting", "unresolved")
            if state == "active" and not direct:
                # Losing both grants is not evidence that work was cancelled.
                # Keep ownership without copying a private body into the inbox.
                people = self._committed[ref].participants
                mine = people is None or self.person in people
                if mine:
                    text = "当前无可投递任务"
                    # The last sample may itself never have been displayed.
                    # For a complete task keep the *live* invalidation grant:
                    # continuing() compares against the actual receipt. For
                    # projections do not infer a withdrawal from access alone.
                    if (old is not None and old[0].basis == view.basis
                            and not self._complete_task(ref)):
                        invalidate = False
                else:
                    state = "cancelled"
            item = Assignment(self._serial, self.person if mine else None, state, text,
                              read=view.read, push=view.push, invalidate=invalidate,
                              urgent=view.urgent, copies=(self.person,) if view.copy_only else ())
            # Access can change repeatedly without advancing the work itself.
            # Use the source revision and prerequisite versions, never text.
            # A deadline crossing, reassignment, wait or loss of evidence ends
            # continuity. Never transfer this fact to another feed or a watch.
            if (old and ref[0] not in self.watches and ref[0] not in self.comparisons
                    and old[0].basis == view.basis
                    and old[0].urgent == view.urgent and old[1].state == item.state == "active"
                    and old[1].assignee == item.assignee == self.person):
                self._access_since.setdefault(ref, self.tasks(ref[0])._state(old[1])[0])
            else:
                self._access_since.pop(ref, None)
            self._decisions[ref] = view, item
        self._unavailable.pop(ref,None)

    def _complete_task(self, ref):
        row = self._committed[ref]
        return (ref[0] not in self.watches and ref[0] not in self.comparisons
                and not row.requires and row.participants is not None and row.value is None)

    def _instruction(self, ref, decision):
        """An equality witness for complete work, not a cache of permissions.

        Only use a host's explicit task record. Prerequisites, observations
        and inferred audiences retain their separate version checks. Never
        hash a redacted Assignment or the text shown in a prior message.
        """
        row = self._committed[ref]
        if not self._complete_task(ref):
            return None
        if (decision.state != "active" or decision.copy_only or
                self.person not in row.participants):
            return b""
        parts = (self._receipt_start[ref], row.state, row.text, sorted(row.participants),
                 sorted(row.completed_by), sorted(row.copies), row.start, row.due,
                 row.until, decision.urgent)
        return sha256(repr(parts).encode("utf8")).digest()

    def _letter(self, account, key, seq, value, **options):
        ref = account, key
        with self._state_lock:
            # Plain mail and terminal events pass through the same inbox.
            # Only registered, materialized task facts have this metadata.
            if ref in self._decisions:
                decision, item = self._decisions[ref]
                if self.tasks(account)._state(item)[0] == seq:
                    token = self._instruction(ref, decision)
                    if token is not None:
                        options["obligation"] = token
                    elif ref in self._access_since:
                        options["access_since"] = self._access_since[ref]
        # Never hold the state lock while waiting for queue capacity.
        return super()._letter(account, key, seq, value, **options)

    def _refresh(self, refs, timeout, *, tick=False):
        # Serialize producers, not the consumer. No state lock crosses an
        # admission that can block on a full queue.
        with self._writer:
            # Pre-materialize only the versioned input facts of this batch.
            # No result, access decision or parent evidence is cached. The
            # admission and every subsequent use have their own fresh sample.
            samples, rejected = {}, {}
            if not tick:
                for ref in refs:
                    try:
                        samples[ref] = self._sample(ref)
                    except _Unavailable as problem:
                        rejected[ref] = str(problem)
            with self._state_lock:
                affected = dict.fromkeys(refs)
                for ref in refs:
                    if not tick:
                        try:
                            if ref in samples:
                                self._accept(ref, samples[ref])
                        except _Unavailable as problem:
                            rejected[ref]=str(problem)
                        affected.update(dict.fromkeys(sorted(self._dependent.get(ref,()))))
                for ref in affected:
                    if ref not in rejected:
                        try:
                            self._project(ref, samples.get(ref))
                        except _Unavailable as problem:
                            rejected[ref]=str(problem)
                    if ref in rejected:
                        self._scheduled.pop(ref,None)
                        if ref in self._head or len(self._unavailable)<self.limit:
                            self._unavailable[ref]=rejected[ref]
                # A source can shorten a validity window without changing
                # the displayed incident or posting any event. Wake a waiter
                # that has already selected a later deadline, including in
                # the gap before it begins waiting on the admission queue.
                if self._sleeping is not None:
                    until, signal = self._sleeping
                    if any(ref in self._scheduled and (until is None or self._scheduled[ref] < until)
                           for ref in affected):
                        self._sleeping = None
                        signal.set_result(None)
            results = []
            for ref in affected:
                if ref in rejected:
                    results.append(Result(*ref,"unresolved",rejected[ref]))
                    continue
                try:
                    sync = self.tasks(ref[0]).notify(ref[1], timeout=timeout)
                    issue = self._decisions[ref][0].issue
                    if issue:
                        results.append(Result(*ref,"unresolved",issue))
                    else:
                        results.append(Result(*ref,sync.result))
                except ValueError:
                    # Authority or clock changed between projection and admission.
                    # Never post stale text. Preserve a reason for the caller.
                    with self._state_lock:
                        self._unavailable[ref]="changed_before_admission"
                    results.append(Result(*ref,"unresolved","changed_before_admission"))
            return tuple(results)

    def deadline(self):
        with self._state_lock:
            return min(self._scheduled.values(), default=None)

    def advance(self, *, timeout=1.0):
        """For hosts that already drive a clock. No polling is necessary."""
        now = self.clock()
        with self._state_lock:
            refs = tuple(k for k,at in self._scheduled.items() if at<=now)
        return self._refresh(refs, timeout, tick=True) if refs else ()

    def _admit(self, offer, timeout, **options):
        if self._ticking != get_ident():
            return super()._admit(offer, timeout, **options)
        # This is the consumer. Capacity may have changed after checking the
        # source. Do not wait for ourselves or report a rejected external input.
        with self._lock:
            if self._closed or len(self._items) >= self.capacity - self.reserve:
                raise _Reschedule()
            return super()._admit(offer, 0, **options)

    def pause(self, active, deadline):
        # Wake at the next business boundary without an extra thread. Process
        # one due item, then give the consumer a chance to drain new input.
        with self._lock:
            closed = self._closed
        if closed:
            return super().pause(active, deadline)
        with self._state_lock:
            when = self.deadline()
            if when is None or when > self.clock():
                if when is not None:
                    deadline = when if deadline is None else min(deadline, when)
                sleeper = self._sleeping = (deadline, Future())
            else:
                sleeper = None
        if sleeper is not None:
            try:
                return super().pause(active, deadline, schedule_changed=sleeper[1])
            finally:
                with self._state_lock:
                    if self._sleeping is sleeper:
                        self._sleeping = None
        if not self._writer.acquire(blocking=False):
            return
        try:
            with self._state_lock:
                ref = next((k for k,at in self._scheduled.items() if at<=self.clock()), None)
            if ref is None:
                return
            self._ticking = get_ident()
            try:
                self._refresh((ref,), 0, tick=True)
            except _Reschedule:
                with self._state_lock:
                    self._scheduled[ref] = when
        finally:
            self._ticking = None
            self._writer.release()
