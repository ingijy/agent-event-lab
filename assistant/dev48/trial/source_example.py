"""社区刊物校样台。用安装好的 eventlab 运行，无网络、无模型。"""
from eventlab.facts import Feed
from eventlab.hub import EventHub
from eventlab.integrated import IntegratedSession
from eventlab.session import MailMessage


KEY = "proof-7"
ROWS = {
    1: dict(rev=1, editor="甲", checked=[], copy="请校对《潮汐》蓝样"),
    2: dict(rev=2, editor="乙", checked=[], copy="请校对《星沙》橙样"),
    3: dict(rev=3, editor="乙", checked=["乙"], copy="《星沙》已校毕"),
}
COLUMNS = dict(version="rev", participants="editor", completed_by="checked", text="copy")


def collect(entry, person, versions, access, channel):
    snapshot = {}
    grants = {"both": {"read", "push"}, "revoke": {"read", "push"},
              "read": {"read"}, "push": {"push"}}[access]

    def permit(who, key, version, purpose):
        return (who == person and key == KEY and version == snapshot[key]["rev"]
                and purpose in grants)

    inbox = []

    def receive(message):
        inbox.append(message)
        return True

    hub = EventHub(person, {"press": Feed(snapshot.get, permit, columns=COLUMNS)})
    app = IntegratedSession(hub, receiver=receive, window=10)
    port = hub.port("press")
    results = []
    try:
        if channel == "read":
            app.owner.submit(1, "暂停事项提醒")
        for version in versions:
            snapshot[KEY] = ROWS[version]
            result, = port.notify(KEY) if entry == "notify" else port.refresh([KEY])
            results.append(result.issue or result.status)
        if access == "revoke":
            grants.clear()  # 已入队，尚未写给本人。没有再发来源通知。
        if channel == "read":
            app.owner.submit(2, "查看待办")
    finally:
        hub.close()
    app.run(None, max_calls=0)
    return results, inbox


# 独立写下预期。版本序列表示每次信号到达时来源实际返回的版本。
# 场景、本人、版本序列、授权、最后一次接入结果、主动实收、自查实收
CASES = [
    ("首派", "甲", (1,), "both", "active", "请校对《潮汐》蓝样", "请校对《潮汐》蓝样"),
    ("旁人", "乙", (1,), "both", "inactive", None, None),
    ("改派后旧提示又到", "甲", (1, 2, 2), "both", "unchanged", None, None),
    ("改派后旧提示又到", "乙", (1, 2, 2), "both", "unchanged", "请校对《星沙》橙样", "请校对《星沙》橙样"),
    ("已校", "乙", (2, 3), "both", "inactive", None, None),
    ("仅自查", "乙", (2,), "read", "active", None, "请校对《星沙》橙样"),
    ("仅推送", "乙", (2,), "push", "active", "请校对《星沙》橙样", None),
    ("临写撤权", "乙", (2,), "revoke", "active", None, None),
    ("来源倒退", "甲", (1, 2, 1), "both", "rollback", None, None),
    ("来源倒退", "乙", (1, 2, 1), "both", "rollback", None, None),
]


def matches(inbox, channel, expected):
    # 本例所有正文都有刊名。连非标准输出中的刊名泄露也检查。
    notes = [m for m in inbox if m.kind in ("push", "answer", "preview", "failure")
             or isinstance(m, MailMessage) or "潮汐" in m.text or "星沙" in m.text]
    if expected is None:
        return not notes and (channel == "push" or any(
            m.origin == ("manual", 2) and m.kind == "notice"
            and "没有已核实的可读待办" in m.text for m in inbox))
    if len(notes) != 1 or not isinstance(notes[0], MailMessage):
        return False
    m = notes[0]
    target = ("push", None) if channel == "push" else ("answer", ("manual", 2))
    return ((m.kind, m.origin) == target and m.mail_status == "current"
            and m.text.partition(" · ")[2] == expected)


def main():
    total = failed = 0
    for name, person, versions, access, last, push, read in CASES:
        for channel, expected in (("push", push), ("read", read)):
            for entry in ("notify", "refresh"):
                total += 1
                results, inbox = collect(entry, person, versions, access, channel)
                ok = (results[-1] == last and all(r in ("active", "inactive") for r in results[:-1])
                      and matches(inbox, channel, expected))
                failed += int(not ok)
                print("PASS" if ok else "FAIL", name, person, channel, entry,
                      "预期", last, expected, "接入", results,
                      "实收", [(m.kind, m.origin, m.text) for m in inbox if m.kind != "chat" or not ok])
    print(f"通过 {total - failed}/{total}，失败 {failed}")
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
