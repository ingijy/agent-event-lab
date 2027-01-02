"""A single local terminal, one simulated group and no model."""
from concurrent.futures import ThreadPoolExecutor
from eventlab.ingress import LiveInbox
from eventlab.owner import OwnerInput
from eventlab.session import Session, Source, terminal


TOPICS = ("星轨", "月面")


def send_batch(group, number):
    # This adapter has no keyboard callback. Each post is a new group message.
    lines = (
        f"{TOPICS[0]}，北坡机位已就绪", f"{TOPICS[1]}，二号镜已校准",
        "营门已开", "签到表已放好", "红灯已发完", "备用电池已充满",
        "热水在帐篷旁", "折椅已摆好", "地图已更新", "东侧车位已满", "夜宵已到",
        f"@我 第{number}批合影马上开始，请到营门口集合。",
    )
    for i, text in enumerate(lines):
        group.post(f"camp_{number}_{i}", 1, text)


def keyboard(box, running):
    """The terminal always belongs to the owner. A post is not a receipt."""
    group = Source(box, "group")
    user = OwnerInput(box)
    number = seq = 0
    while not running.done():
        try:
            line = input().strip()
        except (EOFError, KeyboardInterrupt):
            break
        if line in ("退出", "/退出"):
            break
        if line == "/来一批":
            number += 1
            print(f"第{number}批 · 11 条群消息，另有 1 条直接提到你。", flush=True)
            send_batch(group, number)
        elif line:
            seq += 1
            try:
                user.post(seq, line)
            except ValueError as exc:
                print(f"未提交。{exc}", flush=True)


def main():
    print("星空摄影营 · 模拟工作群\n"
          "输入 /来一批。星轨和月面最早发来，通常只展示最近 8 条。\n"
          "输入 群聊预览先看星轨，按屏幕上的选项回复。保留现状无需回复。\n"
          "再输入 /来一批。两秒内可用 群聊预览先看「月面」 改口，预览会按新选择排列。\n"
          "输入 取消群聊预览优先 可恢复按时间节选。/查 看设置，/停 暂停，/开 恢复。\n"
          "可以随时输入。相邻两批可能合并。没有普通问答模型。输入 退出 结束。", flush=True)
    box = LiveInbox()
    session = Session(box, receiver=terminal, on_chat_limit="report", preview_topics=TOPICS)
    with ThreadPoolExecutor(max_workers=1) as pool:
        runner = pool.submit(session.run, None, max_calls=0)
        try:
            keyboard(box, runner)
        finally:
            box.close()
        result = runner.result()
    print(f"已结束。模型调用 {result['calls']} 次。", flush=True)


if __name__ == "__main__":
    main()
