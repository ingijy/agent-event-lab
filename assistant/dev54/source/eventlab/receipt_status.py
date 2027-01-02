"""Optional, purpose-checked details for a single outgoing R receipt.

A Watch receipt names a continuous incident. Only a local hand-off may
carry a sample; samples never participate in the incident identity.
"""
from contextlib import contextmanager, nullcontext

from .hub import _Unavailable


def _detail(box, ref, row, purpose, now):
    if row.requires or now < row.start or row.until is not None and now >= row.until:
        return ""
    if row.participants is not None and box.person not in row.participants:
        return ""
    watch = box.watches.get(ref[0])
    if watch is None:
        if purpose == "invalidate" and row.participants is not None:
            if row.state == "cancelled":
                return "来源确认该事项已撤销。请勿再按旧要求处理。"
            if row.state == "done":
                return "来源确认该事项已完成。无需再按旧要求处理。"
        return ""
    # Expiry, reassignment, removal, missing data or a closed stream do not
    # establish a return to normal. Only fresh evidence on the other side does.
    if row.value is None or row.state != "open" or row.finished or box.person in row.completed_by:
        return ""
    if watch.active(row.value):
        return "" if purpose == "invalidate" else f"当前读数 {row.value}。"
    if purpose == "invalidate":
        if ref[0] not in box.public_rules:
            return f"已解除。当前读数 {row.value}，不再满足告警条件。"
        return f"已解除。当前读数 {row.value}，不再满足“{watch.describe()}”。"
    return ""


def _resolve(app, ref, event, purpose, want_detail):
    box = app.source
    with box._state_lock:
        try:
            if not app._permitted(event.key, event.seq, purpose):
                return None
            row = box._live(ref)
            detail = _detail(box, ref, row, purpose, box.clock()) if want_detail else ""
            rights = {purpose}
            if detail:
                extra = {"read", "status"}
                if purpose != "read":
                    extra.add("push")
                try:
                    granted = all(box._permit(ref, row, grant) for grant in sorted(extra - rights))
                except _Unavailable:
                    granted = False
                if granted:
                    rights.update(extra)
                    if ref[0] in box.watches and (target := app.readings.display_target(ref)):
                        detail += f"测点 {target}。"
                else:
                    detail = ""
            return row, frozenset(rights), detail
        except _Unavailable:
            return None


@contextmanager
def checked_status(app, event, purpose, access_type):
    """Yield one checked addition, an ordinary receipt, or None to decline.

    The host may decline an enhanced disclosure but still approve the original
    purpose. Resolve the original receipt again, with no gate or hub lock held.
    """
    box = app.source
    with box._lock:
        ref = box._origins.get(event.key)
    if not ref or ref[0] not in app.status_sources:
        yield ""
        return
    for enhanced in (True, False):
        evidence = _resolve(app, ref, event, purpose, enhanced)
        if not evidence:
            break
        row, purposes, detail = evidence
        access = access_type(box.person, *ref, row.version, purposes)
        gate = app._topic_gate(access) if app._topic_gate is not None else nullcontext(True)
        writing = False
        with gate as ok:
            now, pending = box.read_boundary()
            if any(e.source == "control" or (e.source == "inbox" and e.key == event.key) for e in pending):
                break
            valid = row.until is None or now < row.until
            if ok is True and (valid or purpose == "invalidate" and not detail):
                writing = True
                yield detail
                return
        if writing:
            raise RuntimeError("状态核验不能吞掉接收器错误")
        if not detail:
            break
    app.status_declined += 1
    yield None
