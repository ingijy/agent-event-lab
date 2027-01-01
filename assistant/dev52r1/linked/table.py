"""单人、串行、全授权。两源独立升版，旧投及同版重投不改变快照。"""


def run(steps, write):
    """逐步接收完整快照。仅同步写入成功后，才把新号记为本人实收。"""
    roster, jobs, by_post, visible = {}, {}, {}, {}
    count = 0

    def send(i, ref, status, text, previous=None):
        message = dict(kind="push", reference=ref, mail_status=status,
                       text=text, previous=previous)
        if write(i, message) is not True:
            raise RuntimeError(f"第 {i} 步收件未获确认")

    for i, row in enumerate(steps):
        post = row["scope"], row["role"]
        version = row["version"]
        if row["type"] == "roster":
            if post in roster and version <= roster[post][0]:
                continue
            roster[post] = version, row["holder"]
            affected = by_post.get(post, ())
        elif row["type"] == "job":
            key = row["id"]
            prior = jobs.get(key)
            if prior and version <= prior[0]:
                continue
            if prior and prior[2] and (prior[1] != post or not row["open"]):
                del by_post[prior[1]][key]
            jobs[key] = version, post, row["open"], row["text"]
            if row["open"]:
                by_post.setdefault(post, {})[key] = None  # 按进入本岗位的顺序处理
            affected = (key,)
        else:
            raise ValueError("未知快照类型")

        for key in affected:
            _, target, active, body = jobs[key]
            old = visible.get(key)
            if not active or target not in roster or roster[target][1] != "me":
                if old:
                    send(i, old[0], "unavailable", f"事项 {old[0]} 的旧提醒已失效，请勿继续按原提醒处理。")
                    del visible[key]
            elif not old or old[1:] != (target, body):
                ref = f"R{count + 1}"
                previous = old[0] if old else None
                change = f"替代 {previous}，请勿再按旧要求处理。" if old else ""
                send(i, ref, "current", f"事项 {ref} · {change}{body}", previous)
                count += 1
                visible[key] = ref, target, body
