"""Small single-stream control. Full snapshots, reliable synchronous local writes."""
def run(steps, write):
    rows, visible, pending = {}, {}, {}
    stopped = set()  # No old numbers survive an acknowledged withdrawal.
    paused, sequence = False, 0

    def deliver(i, message):
        if write(i, message) is not True:
            raise RuntimeError("No write confirmation")

    def reconcile(i, key):
        nonlocal sequence
        row = rows[key]
        previous = visible.get(key)
        if row["to"] == "me":
            if previous and previous[1] == row["text"]:
                return
            sequence += 1
            number = "R" + str(sequence)
            old = previous[0] if previous and row["invalidate"] else None
            change = f"替代 {old}。" if old else ""
            deliver(i, dict(kind="push", reference=number, mail_status="current",
                            previous=old, text=f"{number} · {change}{row['text']}"))
            visible[key] = number, row["text"]
            stopped.discard(key)
        elif previous and row["invalidate"]:
            number, _ = previous
            deliver(i, dict(kind="push", reference=number, mail_status="unavailable",
                            previous=None, text=f"{number} 已失效，请勿再按原指示处理。"))
            del visible[key]
            stopped.add(key)

    for i, row in enumerate(steps):
        if row["op"] == "set":
            key = row["source"], row["key"]
            rows[key] = row
            if paused:
                if key in visible or key in stopped:
                    pending[key] = None
            else:
                reconcile(i, key)
        elif row["op"] in ("pause", "resume"):
            paused = row["op"] == "pause"
            deliver(i, dict(kind="notice", label="事项设置", text="事项提醒已暂停。" if paused
                            else "全部事项提醒已开启。", owner_key="manual", input_seq=i+1))
            if not paused:
                for key in pending:
                    reconcile(i, key)
                pending.clear()
        else:
            raise ValueError("Unknown operation")
