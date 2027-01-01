"""本机试用个人低值预警。只输入虚构内容，退出即结束本次设置。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from queue import Queue
import re

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.ingress import LiveInbox
from eventlab.session import WorkOptions, terminal

RANGE = (6, 60)


class TrialInbox(LiveInbox):
    """模拟时钟。终端只在主线程读键盘，调度线程只在两轮之间交还控制。"""

    def __init__(self):
        super().__init__()
        self.now = 0
        self.finished = Queue()
        self.written = []

    def clock(self):
        return self.now

    def receive(self, note):
        if terminal(note) is not True:
            return False
        self.written.append(note)
        return True

    def pause(self, active, deadline, **options):
        if self.due(self.now):
            return
        if not self.live():
            if deadline is not None:
                self.now = max(self.now, deadline)  # 退出时排空未到期的计时器。
            return
        if deadline is not None and deadline <= self.now:
            return
        # 接收器返回后 SDK 才登记下一句可用的口令。此时才允许下一次提交。
        self.finished.put(self.written)
        self.written = []
        super().pause(active, None, **options)


def commands(notes):
    # say() only returns the actual receipt for this turn on this keyboard.
    menus = [n.choices for n in notes if isinstance(n, WorkOptions) and n.kind == "control"]
    return menus[0] if len(menus) == 1 else ()


def demonstrate(spec, say, sample):
    print("演示由脚本扮演本人。若收到待确认菜单，照抄第一项的完整口令。")
    notes = say(f"我盯{spec.name}，往后只剩20{spec.unit}就提醒我。")
    choices = commands(notes)
    if choices:
        say(choices[0])
    else:
        print("没有收到可照抄的菜单，直接查看实际设置。")
    say("预警 m 查看")
    sample(20)
    print("先恢复到正常水平，撤销后再试同一读数，最后降到原告警线。")
    sample(80)
    say("预警 m 撤销")
    say("预警 m 查看")
    sample(20)
    sample(spec.low)


def interact(spec, say, sample, box):
    print(f"试着说“{spec.name}低于20{spec.unit}就提醒我”，也可以直接用自己的话。")
    print("出现选项后输入 /1 或 /2 选对应项，也可以照抄完整口令。不想选可重新说明。")
    print("输入“预警 m 查看”核对设置，“预警 m 撤销”撤回个人预警。")
    print(f"用“/读数 19”模拟采样，用“{spec.name}现在还剩多少？”查读数。")
    print("“/等45秒”让下一次提交延后，试试旧口令。“退出”结束。")
    choices = ()
    while True:
        try:
            line = input("你 > ").strip()
        except EOFError:
            return
        if line == "退出":
            return
        if not line:
            continue
        if line == "/等45秒":
            box.now += 45_000
            print("模拟时钟已前进 45 秒，下次提交时由助手检查时效。")
        elif line.partition(" ")[0] == "/读数":
            value = line.partition(" ")[2].strip()
            if not re.fullmatch("[0-9]{1,3}", value) or int(value) > spec.maximum:
                print(f"请输入 0 至 {spec.maximum} 的整数，例如 /读数 19。")
                continue
            sample(int(value))
        else:
            if re.fullmatch("/[0-9]+", line):
                if line not in ("/1", "/2") or len(choices) < int(line[-1]):
                    print("未提交。请先查看当前可选项。")
                    continue
                line = choices[int(line[-1]) - 1]
                print(f"提交所选操作 > {line}")
            choices = commands(say(line))
            if choices:
                print("按上面显示的顺序，可选 " + " 或 ".join(f"/{i+1}" for i in range(len(choices))) + "。")


def run(spec, demo, choices):
    if choices:
        print("已开启实验性双项选择。菜单可能不符原意，请核对操作、设备和界限，不合适时无需确认。")
    box = TrialInbox()
    owner = MeterOwner(box)
    app = MeterSession(box, {"m": spec}, warning_ranges={"m": RANGE}, warning_choices=choices,
                       receiver=box.receive, merge_ms=0, on_chat_limit="report")
    port = app.open("m")
    turns = samples = 0

    def finish():
        notes = box.finished.get(timeout=10)
        if notes is None:
            worker.result()
            raise RuntimeError("会话提前结束")
        return notes

    def say(text):
        nonlocal turns
        if demo:
            print(f"模拟本人 > {text}")
        box.now += 1000
        try:
            owner.post(turns + 1, text)
        except ValueError as error:
            if demo:
                raise
            print(f"未提交。{error}")
            return []
        turns += 1
        return [note for note in finish() if note.origin == (owner.key, turns)]

    def sample(value):
        nonlocal samples
        samples += 1
        box.now += 1000
        print(f"模拟设备 > {spec.name}，{spec.field} {value} {spec.unit}")
        port.post(samples, box.clock(), value)
        if not any(note.kind == "push" for note in finish()):
            print("本次采样未收到提醒。")

    print(f"模拟设备 {spec.name}（m） · {spec.field} 0 至 {spec.maximum} {spec.unit}")
    print(f"原告警线为 {spec.low} {spec.unit}，个人预警线可设为 {RANGE[0]} 至 {RANGE[1]} {spec.unit}。")
    print("只用虚构内容。离线运行，未启用模型，退出后设置不保留。")
    print(f"每次提交推进模拟时间 1 秒，打字不计时。读数有效期为 {spec.ttl_ms // 1000} 秒。")
    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(app.run, None, max_calls=0)
        worker.add_done_callback(lambda _: box.finished.put(None))
        try:
            finish()  # 先等设备接入。
            if demo:
                demonstrate(spec, say, sample)
            else:
                interact(spec, say, sample, box)
        finally:
            box.close()
        result = worker.result()
    print(f"终端共收到 {result['alerts']} 条提醒。模型调用 {result['calls']} 次。")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--device", default="纸带盒", help="设备名称")
    parser.add_argument("--field", default="余量", help="读数字段")
    parser.add_argument("--unit", default="米", help="计量单位")
    parser.add_argument("--choices", action="store_true", help="主动试用两种可能解释，菜单有时会误解本人要求")
    parser.add_argument("--demo", action="store_true", help="脚本模拟本人设置、撤销并对比收件")
    args = parser.parse_args()
    for value in (args.device, args.field, args.unit):
        if not 1 <= len(value) <= 80 or value.strip() != value or not value.isprintable():
            parser.error("设备名、读数字段和单位各用 1 至 80 个可见字符，首尾不留空格。")
    run(MeterSpec(args.device, args.field, args.unit, 100, 5, 60_000), args.demo, args.choices or args.demo)


if __name__ == "__main__":
    main()
