"""One kite exhibition desk. Synthetic time, synchronous receiver, no provider.

Keep get_many and group_resume on BOTH sides. The host changes grants at the
start of the second read transaction, never halfway through scalar checks.
Unequal snapshots, changing rights within a transaction, partial writes and
different sources are outside this comparison. No wall-clock claims.
"""
from collections import Counter
from importlib.metadata import version
import json
import re
from types import MappingProxyType

from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.owner import OwnerInput
from eventlab.session import Session


TASK = dict(zip("abcdefg", ("给燕尾换吊牌", "给锦鲤编展号", "给盘鹰量翼展", "给灯笼称重",
                            "给蝴蝶补流苏", "给蜻蜓拍照", "给沙燕描边")))
BITS = dict(a=1, b=2, c=4, d=8)
PERSON = "curator"


class Clock(EventHub):
    now = 0

    def clock(self):
        return self.now

    def pause(self, active, deadline):
        if self.due(self.now):
            return
        if self.steps and (deadline is None or self.steps[0][0] <= deadline):
            self.now, action = self.steps.pop(0)
            action()
        elif deadline is not None:
            self.now = max(self.now, deadline)
        else:
            self.close()


def observe(mask, revoke, bulk):
    rows, reads, grants, calls, writes, errors = {}, [], [], [], [], []
    effective = mask

    def snapshot(keys):
        nonlocal effective
        if hub.clock() == 300 and len(reads) == 1:
            effective &= ~revoke
        reads.append((hub.clock(), keys, effective))
        return {k: rows[k] for k in keys}

    def permit(person, k, v, purpose):
        if person != PERSON or k not in rows or v != rows[k]["version"]:
            errors.append("身份、件号或版本错位")
            return False
        if purpose == "invalidate":
            yes = k not in BITS or bool(effective & BITS[k])
            if hub.clock() in (300, 720):
                grants.append((hub.clock(), k, v, yes))
            return yes
        # E is still assigned. Losing read and push must never stop it.
        return purpose in ("read", "push") and not (k == "e" and hub.clock() >= 160)

    def check(person, requests):
        calls.append((hub.clock(), requests))
        if not 2 <= len(requests) <= 8 or len(set(requests)) != len(requests):
            errors.append("批量请求不完整或重复")
        # A dict's insertion order must not determine who gets stopped.
        return {(k, v): permit(person, k, v, "invalidate") for k, v in reversed(requests)}

    def change(keys, *, close=False):
        for k in keys:
            v = rows[k]["version"] + 1 if k in rows else 101 + 10 * list(TASK).index(k)
            row = dict(version=v, participants=(PERSON,), text=TASK[k], state="open")
            if close and k != "e":
                row["text"] = "非公开交接备注"
                if k == "c":
                    row["participants"] = ("artist",)
                elif k == "d":
                    row["completed_by"] = (PERSON,)
                else:
                    row["state"] = "done" if k == "a" else "cancelled"
            rows[k] = MappingProxyType(row)
        for result in port.refresh(tuple(keys)):
            if result.status == "unresolved":
                errors.append(result.issue)

    feed = Feed(rows.get, permit, get_many=snapshot, check_invalidations=check if bulk else None)
    hub = Clock(PERSON, {"kites": feed})
    port, owner = hub.port("kites"), OwnerInput(hub)
    hub.steps = [
        (0, lambda: change(TASK)), (100, lambda: owner.work(1, "暂停事项提醒")),
        (160, lambda: change("abcdef", close=True)), (220, lambda: change("f")),
        (300, lambda: owner.work(2, "撤销事项设置")), (350, lambda: owner.work(3, "查看待办")),
        (400, lambda: owner.work(4, "暂停事项提醒")), (460, lambda: change("abcd")),
        (520, lambda: owner.work(5, "恢复全部事项提醒")),
        (600, lambda: owner.work(6, "暂停事项提醒")), (650, lambda: change("abcd", close=True)),
        (720, lambda: owner.work(7, "恢复全部事项提醒")),
    ]

    def receive(note):
        writes.append((hub.clock(), note))
        return True

    result = Session(hub, window=20, work="local", track_mail=True, group_resume=True,
                     receiver=receive).run(None, max_calls=0)
    if result["calls"] or result["visible"] != len(writes):
        errors.append("实收或模型计数异常")
    return writes, reads, sorted(grants), calls, errors


def judge(run, allowed):
    writes, _, _, _, errors = run
    # Derive each R number only from a successful write containing that task.
    first, again, lookup, stopped, issues = {}, {}, {}, {300: [], 720: []}, []
    for t, n in writes:
        if "非公开交接备注" in n.text:
            issues.append((t, "泄露交接备注"))
        if n.kind not in ("answer", "push"):
            continue
        printed = re.findall(r"R[1-9][0-9]*", n.text)
        bodies = [k for k, text in TASK.items() if text in n.text]
        if getattr(n, "mail_status", None) == "unavailable":
            refs = list(n.references) if hasattr(n, "references") else [n.reference]
            if t not in stopped or bodies or printed != refs or n.kind != "push":
                issues.append((t, "更正时机、原文或可见号错误", n.text))
            else:
                stopped[t].extend(refs)
            continue
        target = (lookup if n.kind == "answer" and t == 350 else
                  first if n.kind == "push" and t < 100 else
                  again if n.kind == "push" and 520 <= t < 600 else None)
        if (target is None or len(bodies) != 1 or bodies[0] in target or len(printed) != 1
                or printed != [getattr(n, "reference", None)] or getattr(n, "previous", None)):
            issues.append((t, "多发、错发或引用错误", n.text))
        else:
            target[bodies[0]] = printed[0]
    if first.keys() != TASK.keys() or len(set(first.values())) != len(TASK):
        issues.append((0, "首次收件缺失或重号", first))
    if lookup != {k: first.get(k) for k in "fg"}:
        issues.append((350, "静默改回或持续在办的任务无法按原号查看", lookup))
    if set(again) != allowed or len(set(again.values()) - set(first.values())) != len(again):
        issues.append((520, "实际已停办的任务重开漏收、重复或沿用旧号", again))
    for t, source in ((300, first), (720, again)):
        want = Counter(source[k] for k in allowed if k in source)
        got = Counter(stopped[t])
        if want != got:
            issues.append((t, "漏更正，用户可能照旧办", sorted((want - got).elements()),
                           "误停或重复停办", sorted((got - want).elements())))
    if errors:
        issues.append((999, "来源或调用异常", errors))
    return dict(first=first, again=again, stopped=stopped,
                problem=min(issues, key=lambda x: x[0], default=None))


def main():
    cases = [(m, 0) for m in range(16)] + [(15, r) for r in range(1, 16)]
    counts, failure, example = Counter(), None, None
    for mask, revoked in cases:
        allowed = {k for k, bit in BITS.items() if mask & bit and not revoked & bit}
        a, b = (observe(mask, revoked, bulk) for bulk in (False, True))
        left, right = judge(a, allowed), judge(b, allowed)
        # A scalar fallback is valid on a singleton final pass. The initial
        # four withdrawals must really exercise the batch callback.
        same = a[1:3] == b[1:3]
        initial = [requests for t, requests in b[3] if t == 300]
        exercised = bool(initial) and len(initial[0]) == 4 and (not revoked or len(initial) == 2)
        equal = all(Counter(left["stopped"][t]) == Counter(right["stopped"][t]) for t in (300, 720))
        if revoked == 5:
            example = dict(revoked=["a", "c"], eligible=sorted(allowed), scalar=left, batch=right)
        counts.update(comparable=int(same), exercised=int(exercised), expected_numbers=2 * len(allowed),
                      scalar_ok=int(not left["problem"]), batch_ok=int(not right["problem"]),
                      equal=int(same and equal))
        if failure is None and (not same or not exercised or not equal or left["problem"] or right["problem"]):
            failure = dict(mask=mask, revoked=revoked, eligible=sorted(allowed), scalar=left, batch=right,
                           same_transactions=same, exercised=exercised, same_numbers=equal,
                           scalar_transactions=a[1:3], batch_transactions=b[1:3], bulk_calls=b[3])
    print(json.dumps(dict(version=version("agent-event-lab"), pairs=len(cases), counts=counts,
                          example=example, first_failure=failure), ensure_ascii=False))
    return int(failure is not None)


if __name__ == "__main__":
    raise SystemExit(main())
