"""Local, deterministic, text-only walkthrough of the opt-in attention workflow."""
import argparse
import sys

from .attention import ACTION, ALLOW, DETAIL, MORE, QUERY, QUIET, AttentionEngine, MarkedMail, display_line
from .domain import Event, asks_for_messages

HELP = """在本机模拟两个角色。每行代表一步，不联网，不调用模型，不保存会话。
仅输入虚构内容。终端可能保留屏幕历史。加急属性由模拟收件端指定。
  来信 a @我 核对表格      群聊 b @我 请确认     加急来信 c @我 车辆已到
  撤回来信 a               撤回群聊 b            使用同一来源和编号可改写
  查看列表                 查看更早 5            查看原文 1
  标为已读 1               标为已处理 1          有新消息吗？
  允许加急来信打断         直接提及只入列表
  暂停所有提醒             恢复全部提醒          帮助    退出
从首页按末尾提示继续查看，输入“查看列表”可刷新首页。用页码“查看列表 2”可能跳项。
操作前请确认版本号。暂停会清空可见列表。"""
SCRIPT = (
    "来信 a @我 已经核对，不用处理。", "加急来信 b @我 值班室来电。",
    "查看列表", "标为已读 1", ALLOW, "加急来信 b @我 来电改到明早。",
    "标为已处理 2", "查看列表", "标为已处理 3", "撤回来信 a", "查看列表",
)
SOURCES = {"来信": "inbox", "加急来信": "inbox", "群聊": "group",
           "撤回来信": "inbox", "撤回群聊": "group"}


def parse(line, step):
    if line in (ALLOW, QUIET, "暂停所有提醒", "恢复全部提醒") or ACTION.fullmatch(line):
        return Event(step, "control", "prefs", step, line)
    if QUERY.fullmatch(line) or DETAIL.fullmatch(line) or MORE.fullmatch(line) or asks_for_messages(line):
        return Event(step, "chat", "q", step, line)
    cmd, _, rest = line.partition(" ")
    key, _, body = rest.partition(" ")
    if cmd not in SOURCES:
        raise ValueError
    if cmd.startswith("撤回"):
        if key != rest:
            raise ValueError
        body = "撤回"
    elif not body.startswith("@我 ") or not body[3:].strip():
        raise ValueError
    cls = MarkedMail if cmd == "加急来信" else Event
    return cls(step, SOURCES[cmd], key, step, body)


def walk(lines):
    engine = AttentionEngine(cursor_hints=True)
    for step, raw in enumerate(lines, 1):
        line = raw.strip()
        if line == "退出":
            break
        if not line or line == "帮助":
            if line:
                print(HELP)
            continue
        if step > 10000:
            print("已到本次体验上限。")
            break
        try:
            event = parse(line, step)
        except ValueError:
            print("未接收。编号请用小写英文、数字、下划线或短横线。输入“帮助”查看格式。")
            continue
        prev = len(engine.out["notifications"])
        engine.arrive(event)
        engine.flush(step)
        if engine.reads:
            engine.commit_reads(engine.prepare_reads(step), step, step)
            print(engine.out["chats"][-1]["answer"])
        if event.source == "control":
            print(engine.out["actions"][-1]["message"] if ACTION.fullmatch(line) or line in (ALLOW, QUIET)
                  else "已设置：" + line)
        if len(engine.out["notifications"]) > prev:
            item = engine.out["notifications"][-1]
            print("主动提醒  " + display_line(*engine.active[item["key"]]))
        elif event.source in ("inbox", "group"):
            print("模拟输入已接收，本步无主动提醒。")
    print("共入列", len(engine.out["listed"]), "个版本，主动提醒", len(engine.out["notifications"]),
          "次，当前可查看", len(engine.active), "项。")
    return engine


def walkthrough():
    for line in SCRIPT:
        print("\n>", line)
        yield line


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--interactive", action="store_true", help="从空列表开始，逐行输入")
    args = p.parse_args()
    print(HELP)
    if not args.interactive:
        print("\n以下逐步显示合成输入和结果。亲自试用请加 --interactive。")
    walk(sys.stdin if args.interactive else walkthrough())


if __name__ == "__main__":
    main()
