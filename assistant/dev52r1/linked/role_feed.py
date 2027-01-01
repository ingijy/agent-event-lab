"""把工单和独立值班簿接到 dev51。宿主绑定唯一、已授权的本地查询入口。

每件工单和每个 (组织, 岗位) 分别保持单调版本。改回也升版，旧信号只带键。
任一方或用途授权变化后，宿主对受影响的工单调用 port.notify(key)。
本例串行更新，调用方负责快照一致性、版本拒退、到期通知和最终写入同步。
"""
from dataclasses import dataclass

from eventlab.facts import Feed


@dataclass(frozen=True)
class Job:
    revision: int
    post: tuple[str, str]   # 已核组织和岗位，不从正文推断
    text: str
    done: bool = False


@dataclass(frozen=True)
class Duty:
    revision: int
    holder: str | None     # None 只表示值班簿明确发出本版暂不可核实的通知


def make_feed(get_job, lookup, grant):
    """lookup 仅查受信值班簿。无记录或无权查时返回 None，不合成撤销。"""
    def current(key):
        job = get_job(key)
        if (not isinstance(job, Job) or type(job.post) is not tuple or len(job.post) != 2
                or any(type(v) is not str or not v.strip() for v in job.post)
                or type(job.done) is not bool):
            return None
        duty = lookup(job.post)
        if not isinstance(duty, Duty):
            return None
        # 同一件的两个独立版本各占 31 位。工单改换岗位时须提升工单版。
        if not all(type(n) is int and 0 < n < 2**31 for n in (job.revision, duty.revision)):
            return None
        version = (job.revision << 31) | duty.revision
        if duty.holder is None:
            return dict(version=version, state="unverified", participants=(), text="")
        if type(duty.holder) is not str:
            return None
        return dict(version=version, state="done" if job.done else "open",
                    participants=(duty.holder,), text=job.text)

    def permit(who, key, version, purpose):
        row = current(key)
        if row is None or row["version"] != version:
            return False
        # 原经办人可单独获准收无正文更正。名单本身不给人阅读或推送权。
        if purpose != "invalidate" and (purpose not in ("read", "push")
                                        or who not in row["participants"]):
            return False
        return grant(who, key, version, purpose) is True

    return Feed(current, permit, states={s: s for s in ("open", "done", "unverified")})
