"""本机试用。直接启动逐行输入，或加 --demo 看完整示范。"""
import argparse
import sys

from eventlab.conditions import Columns
from eventlab.hub import EventHub, Feed
from eventlab.integrated import IntegratedSession


class DemoHub(EventHub):
    now = 0

    def clock(self):
        return self.now


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""在新会话中逐行输入，也可从标准输入传入同样的文本
  人没到齐就提醒我
  <
  9 12
  12 12
  停用
  退出

换一个行业试试
  python try_counts.py --title 烘焙 --first 已出炉 --second 预订量 --unit 个""")
    parser.add_argument("--title", default="合唱排练", help="业务名称")
    parser.add_argument("--first", default="到场人数", help="第一列")
    parser.add_argument("--second", default="编排人数", help="第二列")
    parser.add_argument("--unit", default="人", help="两列共用的单位")
    parser.add_argument("--demo", action="store_true", help="回放一次设置、改口和停用后退出")
    args = parser.parse_args()
    try:
        pair = Columns(args.title, args.first, args.second, args.unit)
    except ValueError as exc:
        parser.error(str(exc))

    rows = {}
    deliveries = 0
    shown = {}

    def permit(person, key, rev, purpose):
        return (person == "u" and key in rows and rows[key]["rev"] == rev
                and purpose in {"read", "push", "invalidate"})

    def receive(note):
        nonlocal deliveries
        print(f"【{note.label}】{note.text}", flush=True)
        if note.label == "核对提醒条件":
            print("也可在下一句只输入左侧符号，按屏幕上两列的顺序选择。", flush=True)
            for choice in note.choices:
                op = choice.split()[-1]
                print(f"  {op:<4} {pair.expression(op)}", flush=True)
                shown[op] = choice
        deliveries += 1
        return True

    feed = Feed(rows.get, permit, compare=pair,
                columns=dict(version="rev", participants="staff", first="a", second="b"))
    hub = DemoHub("u", {"live": feed})
    port = hub.port("live")
    app = IntegratedSession(hub, receiver=receive, work="local", window=10)

    def drain(t):
        hub.now = t
        while (event := hub.pop_due(t)) is not None:
            app.arrive(event)
        app.flush(t)

    print(f"""两列提醒  ·  {pair.title}（live）  ·  {pair.first}  {pair.second}（{pair.unit}）
直接输入 {pair.first}小于{pair.second}时提醒我 可以立即设置。
其他说法如“不够时叫我”，请按屏幕再选一次。也可输入 对照 查看选项。
本地不调用模型。想改口就重新说一遍，等你选择时仍用原条件。
输入 9 12 表示{pair.first}为 9、{pair.second}为 12。每次更新同一条记录。
输入 查看 核对条件，停用 关闭提醒，退出 结束本次试用。
仅本次有效。每行操作推进 1 秒模拟时间，等你打字时不计时。""", flush=True)
    demo = ("不够时告诉我", "<", "9 12", "10 12", "12 12",
            f"{pair.second}小于{pair.first}时提醒我", "9 12", "13 12", "12 12", "停用", "14 12")
    interactive = not args.demo and sys.stdin.isatty()
    lines = iter(demo) if args.demo else sys.stdin
    seq = rev = tick = 0
    try:
        while True:
            if interactive:
                print("你 > ", end="", flush=True)
            raw = next(lines, None)
            if raw is None or raw.strip() == "退出":
                break
            line = raw.strip()
            if not line:
                continue
            if not interactive:
                print("你 >", line, flush=True)
            tick += 1000
            hub.now = tick
            before = deliveries
            parts = line.split()
            if parts[0] == "数据" or all(s.lstrip("+-").replace(".", "", 1).isdecimal() for s in parts):
                if parts[0] == "数据":
                    parts = parts[1:]
                if len(parts) != 2 or any(not s.isdecimal() or len(s) > 19 or int(s) >= 2**63 for s in parts):
                    print("请按列顺序输入两个非负整数，最大为 9223372036854775807，例如 9 12。", flush=True)
                    continue
                a, b = map(int, parts)
                rev += 1
                rows["item"] = dict(rev=rev, staff=["u"], a=a, b=b)
                result, = port.notify("item")
                print(f"  第 {rev} 版  {pair.first} {a}  {pair.second} {b}", flush=True)
                if result.status == "unresolved":
                    print("  来源未核实", result.issue, flush=True)
            else:
                if len(line) > 240:
                    print("请把要求缩短到 240 字以内。未提交。", flush=True)
                    continue
                if line in shown:
                    # Use only a command supplied by an already rendered SDK menu.
                    command = shown[line]
                    print(f"  提交 {command}", flush=True)
                elif line in ("查看", "停用"):
                    command = line + "对照 live"
                elif line in ("查看对照 live", "停用对照 live") or line.startswith("采用对照 "):
                    command = line
                else:
                    request = line.removeprefix("对照 live ").strip()
                    command = "对照 live" if line in ("对照", "对照 live") else "对照 live " + request
                shown.clear()
                seq += 1
                app.owner.submit(seq, command)
            drain(tick)
            drain(tick + 20)
            if deliveries == before:
                print("  本行没有新收件。", flush=True)
    except KeyboardInterrupt:
        print()
    finally:
        hub.close()


if __name__ == "__main__":
    main()
