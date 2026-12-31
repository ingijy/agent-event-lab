"""Finite local workshop. Uses only public synthetic inputs. No model, capture or network by default."""
import argparse
import codecs
import sys
from dataclasses import replace
import re
import time
from concurrent.futures import ThreadPoolExecutor

from .current import SessionState
from .domain import Event, parse_rule
from .mail_settings import delivery_choice, mail_plan
from .owner import DEMO, SHORT, OwnerInput, user_turn
from .feeds import board, noise
from .focus import MailAttention
from .ingress import LiveInbox
from .model import LocalModel, Reply, fake
from .preview import PreviewEngine

QUESTION = "请只输出算式 37 + 16 的结果，不要单位。"



def fixture(burst):
    if burst not in (8, 5000):
        raise ValueError("demo accepts only the public 8 or 5000 message burst")
    return {
        "office": [
            Event(130, "organizer", "gate", 1, "北门"),
            Event(180, "inbox", "urgent", 1, "@我 样机演示提前，请到场"),
            Event(3370, "inbox", "held", 1, "@我 会议结束请收好铭牌"),
        ],
        "user": [
            Event(155, "chat", "q", 1, "现在去哪个门？"),
            Event(190, "chat", "q", 2, "有新消息吗？"),
            Event(1000, "chat", "q", 3, "当前探头温度是多少？"),
            Event(2090, "chat", "q", 4, QUESTION),
            Event(2150, "chat", "q", 5, "我们在哪个门集合？"),
            Event(3300, "control", "prefs", 1, "暂停所有提醒"),
            Event(3450, "chat", "q", 6, "有新消息吗？"),
            Event(3600, "control", "prefs", 2, "恢复全部提醒"),
        ],
        "sensor": [Event(t, "probe", "case", i + 1, "34" if t < 1640 else "28")
                   for i, t in enumerate(range(440, 1641, 40))],
        "group": list(noise(burst, 0)),
    }


def send_lane(channel, lane):
    for event in lane:
        while (remaining := event.at - channel.clock()) > 0:
            time.sleep(remaining / 1000)
        channel.post(event.source, event.key, event.seq, event.value, issued=event.issued)


def send_image(channel, image):
    # The public image is present at the start of the experiment.
    try:
        record = image()
    except RuntimeError as exc:
        # A foreground keyboard reader may still be waiting for input.
        print(f"日历图片未读入，{exc}。本轮不完整。", flush=True)
        raise
    if record.source != "screen" or record.issued != 0:
        raise ValueError("expected the initial calendar fixture")
    return channel.post("screen", record.key, record.seq, record.value, issued=record.issued)


class WorkshopInbox(LiveInbox):
    """A person's choice supersedes canned demo controls, even at the same instant."""
    def __init__(self):
        super().__init__()
        self._manual = False
        self.superseded = 0

    def _superseded(self, offer):
        return self._manual and offer.source == "control" and offer.key == "prefs"

    def post(self, source, key, seq, value, **options):
        if source != "control":
            return super().post(source, key, seq, value, **options)
        personal = ((key == "manual" or options.get("ordered")) and
                    (parse_rule(value) or mail_plan(value) or delivery_choice(value)))
        # A full inbox must never make a demo producer hold a second lock.
        # Condition.wait releases the shared reentrant lock completely. On
        # wake, admission rechecks whether this canned action still applies.
        with self._lock:
            event = super().post(source, key, seq, value, **options)
            if event is None:
                self.superseded += 1
            elif personal:
                self._manual = True
            return event


def play(lanes, image, model, engine=None, *, factory=None, max_calls=12, during=None, after=None):
    """Run an optional foreground reader alongside the finite input lanes.

    Reader EOF closes just that lane. Allow every other producer to finish and
    drain accepted work before returning, including anything posted on exit.
    """
    if (factory is None) == (engine is None):
        raise ValueError("provide exactly one foreground engine or factory")
    with ThreadPoolExecutor(max_workers=len(lanes) + 2) as pool:
        channel = WorkshopInbox() if during is not None else LiveInbox()
        if factory is not None:
            engine = factory(channel)
        runtime = pool.submit(channel.run, model, engine, max_calls=max_calls)
        try:
            producers = [pool.submit(send_image, channel, image)] if image is not None else []
            producers.extend(pool.submit(send_lane, channel, lane) for lane in lanes.values())
            if during is not None and not runtime.done():
                during(channel)
            for task in producers:
                task.result()
            if after is not None and not runtime.done():
                after(channel)
        finally:
            channel.close()
        result = runtime.result()
        if during is not None:
            result["superseded_demo_controls"] = channel.superseded
        return result


def simulated_image():
    time.sleep(.36)
    return board()


def stub(job):
    # This is deliberately incapable of answering the open-language task.
    time.sleep(.25)
    if job.kind == "chat":
        return Reply("当前使用离线替身，普通问题没有经过语言模型。")
    return fake(job, 250)


def display_line(text):
    """Keep output to one line without silently changing identifiers or codes."""
    if text.isprintable():
        return text
    visible = "".join("\\\\" if c == "\\" else c if c.isprintable() else ascii(c)[1:-1]
                      for c in text)
    return "含换行或不可见字符，已转义显示 · " + visible


class Console(PreviewEngine):
    def __init__(self, method="hybrid", slots=1, window=400):
        # Keep the same bounded hold and before-write validity checks.
        self.attention = (MailAttention(enabled=method == "focus")
                          if method in ("focus", "rule_first") else None)
        super().__init__("rule_first" if self.attention else method, slots, window)
        self.out["method"] = method
        self.state = SessionState(global_revision=self.state.global_revision)

    def arrive(self, event):
        super().arrive(event)
        if self.attention and event.source == "control" and not self.state.mail_allowed:
            self.attention.mute()
        if (self.attention and event.source == "inbox"
                and self.state.latest.get(("inbox", event.key)) is event
                and event.key not in self.state.cards):
            # Silence drops any pending cards, not already confirmed deliveries.
            self.attention.observe(event)

    def route_card(self, event, card):
        if self.attention and event.source == "inbox" and self.attention.quiet(event):
            # Preserve voluntary reads. The prior card cannot escape through the timer.
            self.log(event.at, "quiet", "保留可查原件，不主动打断")
            return True
        return super().route_card(event, card)

    def publish(self, card, at, route):
        if card.key == "case":
            card = replace(card, text=self.state.probe_alert(at))
        prior = len(self.out["notifications"])
        selected = self.attention is not None and self.attention.enabled
        super().publish(card, at, "focus" if selected else route)
        if (self.attention and card.category == "inbox" and not card.key.startswith("group/")
                and len(self.out["notifications"]) > prior):
            self.attention.written(card.key)

    def format_reply(self, job, reply):
        if job.kind == "chat" and isinstance(reply.text, str):
            # A tool-free chat can quote or translate a setting, but cannot change it.
            if (re.search(r"提醒|静音|勿扰|暂停|恢复|关闭通知", job.events[0].value)
                    or re.search(r"提醒|静音|勿扰|已(?:经)?(?:暂停|恢复|关闭通知|停用)", reply.text)):
                status = self.state.settings()
                text = (f"普通对话未更改设置。实际状态为「{status}」"
                        f"如要调整，可单独输入“暂停所有提醒”或“恢复全部提醒”。对话内容为「{reply.text}」")
                reply = replace(reply, text=text)
        return reply

    def finish(self, job, start, end, reply):
        return super().finish(job, start, end, self.format_reply(job, reply))

    def read_kind(self, question):
        return self.state.intent(question)

    def affects_read(self, intent, event):
        if intent == "settings" or intent.startswith("settings_"):
            return event.source == "control"
        if intent.startswith("inbox_"):
            return event.source in ("control", "inbox")
        return super().affects_read(intent, event)

    def timer(self):
        # State.apply/flush checks expiration whenever a new event or result
        # arrives. A sleeping preference alone has nothing to print on exit.
        if self.flush_at is None and self.digest_at is None and self.probe_due is None:
            return None
        return super().timer()

    def log(self, at, kind, text):
        super().log(at, kind, text)
        if kind == "control" and text.startswith("规则已生效"):
            # Tell the recipient the scope that took effect. Do not repeat
            # personal reasons in a notification or present them as a rule.
            reason, _, request = text.partition(" · ")
            rule = parse_rule(request)
            if rule:
                text = reason + " · " + rule[0]
        # Input traces can contain muted, declined or superseded text.
        tags = {"push": "提醒", "answer": "答复", "preview": "预览", "control": "偏好",
                "failure": "失败", "invalid": "无效", "chat": "提问"}
        if kind == "screen" and text.startswith("跨来源旧记录") and "gate" in self.state.allowed:
            self.emit(at, "screen", "日历", "截图解码完成，来源较早，保留较新的公告。")
        if kind in tags:
            clean = "".join(c if c.isprintable() else " " for c in text)
            self.emit(at, kind, tags[kind], clean)

    def emit(self, at, kind, label, text):
        print(f"{at:6} ms  {label}  {text}", flush=True)


def _utf8_stream():
    stream = sys.stdin
    try:
        return not stream.isatty() and codecs.lookup(stream.encoding).name == "utf-8"
    except (AttributeError, LookupError, OSError, TypeError, ValueError):
        return False


ONCE_NOTICE = ("已启用一次查阅。标准输入只交给本人。暂停时可单独输入“只查一次来信 关键词”。"
               "在已收到的当前直送本人来信中只查唯一一封。下一问仍按原设置。")


def console_input(channel, *, demo=True):
    print("可以立即输入「现在去哪个门？」「先别给我发任何提醒了」「恢复全部提醒」。")
    print("单独一行输入 /停、/开、/查 可暂停、全开或查设置。等看到偏好回执后再判断。")
    print("说“解除临时暂停”可提前回到原定范围。/开 会改为长期全开。")
    if demo:
        print("交互演示只由你调整设置。已静音的来信不会自动补发。")
    print("查证可输入「现在的提醒设置是什么？」「上一封来信的原文是什么？」「查看来信」。")
    print("普通查件用「查来信 关键词」。看过原文后可问「刚才那封有更新吗？」。")
    if demo:
        print("试试「关注群里关于展台的请求」「群聊 请确认展台物料」「取消群聊关注」。")
        print("也可输入「来信 @我 请核实材料」「公告 西门」。")
        print("输入「退出」后收完本轮。")
    else:
        print("来源只读启动时载入的文件内容。之后追加的行不会进入本轮。键盘只接收偏好和提问。")
        print("输入「退出」只结束键盘输入。已载入的消息仍会按计划送达。如需先静音，请输入 /停 并等偏好回执。")
    print("只使用虚构信息。终端及启用的本机模型可能留有历史。", flush=True)
    owner = OwnerInput(channel) if isinstance(channel, LiveInbox) else None
    seq = 10
    first = True
    while True:
        try:
            raw = input()
        except EOFError:
            return
        # Windows pipes may prefix the first physical line with a UTF-8 BOM.
        # Keep pasted or embedded marks from silently changing a command.
        heading, first = first, False
        if "\ufeff" in raw:
            if heading and raw.startswith("\ufeff") and _utf8_stream():
                raw = raw[1:]
            if "\ufeff" in raw or not raw.strip():
                print("这一行含有异常编码标记或没有正文，未接收。请重新输入。", flush=True)
                continue
        if not raw.isprintable():
            print("这一行含不可见字符，未接收。请重新输入。", flush=True)
            continue
        text = raw.strip()
        if text == "退出":
            return
        if not text:
            continue
        seq += 1
        cmd, sep, value = text.partition(" ")
        try:
            if sep and cmd in DEMO:
                if not demo:
                    print("未注入。请从指定来源文件提供信号。", flush=True)
                    continue
                source, key = DEMO[cmd]
                if source in ("inbox", "group"):
                    key += str(seq)
                channel.post(source, key, seq, value)
            elif owner is not None:
                owner.post(seq, raw)
                continue
            else:
                source, value = user_turn(raw)
                channel.post(source, "manual", seq, value)
            if demo and source in {"inbox", "organizer", "group"}:
                print("已送入一条模拟" + cmd + "。是否提醒取决于当前设置和任务内容。", flush=True)
        except (ValueError, TimeoutError):
            if text.startswith("/") and text not in SHORT:
                print("短命令未识别。只支持 /停、/开、/查。", flush=True)
            else:
                print("这条没有接收，请检查格式或稍后再试。公告限东门、南门、西门、北门、取消。", flush=True)
        except (RuntimeError, OverflowError):
            print("会话已结束或达到试用上限。")
            return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    traffic = parser.add_mutually_exclusive_group()
    traffic.add_argument("--burst", type=int, choices=(8, 5000), help="演示群消息数量，默认 8 条")
    traffic.add_argument("--feed", nargs=2, action="append", metavar=("SOURCE", "JSONL"),
                         help="启动时一次读入合成数据，之后不跟随追加。每个来源一个文件，可重复指定不同来源")
    traffic.add_argument("--replay", metavar="JSONL",
                         help="仅限可信的本机回放，文件会同时提供信号、偏好和提问。按同刻行序播放")
    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("--windows-ocr", action="store_true", help="用 Windows 实际识别随包样图，不读取桌面")
    parser.add_argument("--slots", type=int, choices=(1, 2), default=1, help="最多同时运行的模型请求数")
    parser.add_argument("--allow-once", action="store_true", help="只用于可信本人交互，允许明确要求时单次查一封")
    parser.add_argument("--track-mail", action="store_true", help="仅限同一可信收件箱按稳定键和来源版本更正旧信")
    parser.add_argument("--method", choices=("hybrid", "rule_first", "focus"), default="rule_first",
                        help="默认 rule_first 按规则提醒，hybrid 用模型复核，focus 试验减少明确无须行动的来信打扰")
    parser.add_argument("--model", help="已在本机提供的兼容模型名。省略时使用离线替身")
    parser.add_argument("--port", type=int, help="仅连接 127.0.0.1 上的端口，默认 11434")
    parser.add_argument("--cancel-replaced", action="store_true",
                        help="明确作废后提前关闭那一题的本机模型流，可能缺最终用量")
    args = parser.parse_args()
    if args.port is not None and (not args.model or not 1 <= args.port <= 65535):
        parser.error("自定义端口需要本机模型名和 1 至 65535 之间的端口")
    if args.model is not None and not args.model.strip():
        parser.error("请提供非空的本机模型名")
    if args.allow_once and (not args.interactive or args.method == "hybrid"):
        parser.error("一次查阅只在 --interactive 的 rule_first 或 focus 中启用，勿把外部文字当本人输入")
    if args.track_mail and args.method == "hybrid":
        parser.error("来信编号与失效更正仅支持 rule_first 或 focus")
    if args.feed and args.windows_ocr:
        parser.error("自备文件模式不附加内置日历图")
    if args.replay is not None and (args.interactive or args.windows_ocr):
        parser.error("可信回放不混入键盘或日历图。交互请使用 --feed 或内置演示")
    if args.cancel_replaced:
        if not args.model or not args.interactive or args.method == "hybrid":
            parser.error("--cancel-replaced 需要 --interactive、--model 和 rule_first 或 focus")
        print("已启用提前停答。被撤回或替换的问题可能缺最终用量，另一个问题仍会继续。")
    if args.model:
        options = {"cancel_replaced": True} if args.cancel_replaced else {}
        runtime = LocalModel(args.model, args.port or 11434, structured=True, **options)
    else:
        runtime = stub
    from .session import Session, check_script, load_script
    if args.replay is not None:
        try:
            events = load_script(args.replay)
        except ValueError as exc:
            parser.error(str(exc))
        print("本轮只按文件回放，偏好和提问也来自文件。事件数", len(events))
    elif args.feed:
        from .sources import load_lanes
        try:
            lanes = load_lanes(args.feed, max_at_ms=60_000)
            for lane in lanes.values():
                check_script(lane)
        except ValueError as exc:
            parser.error(str(exc))
        image = None
        print("本轮只播放启动时已载入的自备来源，来源数", len(lanes), "事件数", sum(map(len, lanes.values())))
    else:
        lanes, image = fixture(args.burst or 8), simulated_image
        if args.interactive:
            # Never mix a real user's choices with the demo's scripted turns.
            lanes.pop("user")
        if args.windows_ocr:
            from .windows_board import read_board
            image = read_board
            print("合成消息与探头，Windows 本机识别随包日历图片。不会读取屏幕。")
        else:
            print("合成消息与探头，缓存图片文字模拟 360 ms 识别。")
        print("新公告计划在 130 ms 到达，旧日历稍后才完成识别。")
    print("模型并发上限", args.slots, "处理方式", args.method)
    if args.model:
        print("使用指定的本机服务。普通提问与送审事件将发到 127.0.0.1。仅使用虚构信息。")
    else:
        print("离线体验，模型为 250 ms 替身。")
    print("模型忙时仍可查集合地点、最近温度或直接提及。")
    def keyboard(channel):
        console_input(channel, demo=not args.feed)
    def create(source):
        if args.method == "hybrid":
            return Console(method=args.method, slots=args.slots)
        return Session(source, args.method, slots=args.slots, track_mail=args.track_mail,
                       allow_once=args.allow_once)
    if args.method == "hybrid":
        print("旧实验 hybrid 会送审事件，不含主动取消更正或回查功能。")
    elif args.interactive:
        print("查看来信只列当前提醒。恢复后可用“回查来信”查看本轮仍有效的直接来信。")
        if args.allow_once:
            print(ONCE_NOTICE)
    try:
        if args.replay is not None:
            from .runtime import ReplayInput, dispatch
            stream = ReplayInput(events)
            run = dispatch(stream, runtime, create(stream), max_calls=200)
            run["ingress"] = dict(accepted=stream.index, rejected=0, complete=stream.index == len(events))
        else:
            run = play(lanes, image, runtime, factory=create, max_calls=200,
                       during=keyboard if args.interactive else None)
    except (RuntimeError, OSError) as exc:
        raise SystemExit(f"本轮未完整交付，{exc}") from None
    print("接收", run["ingress"]["accepted"], "拒收", run["ingress"]["rejected"],
          "提醒", len(run["notifications"]), "本机模型调用" if args.model else "模型替身调用", len(run["calls"]))
    if run.get("conflicts") or run.get("retried_personal") or run.get("unrecognized"):
        print("冲突",run["conflicts"],"重复或过时的本人请求",run["retried_personal"],"未识别的设置",run["unrecognized"])
    if run.get("superseded_demo_controls"):
        print("保留了你的选择，跳过的预设偏好数", run["superseded_demo_controls"])
    if args.model:
        bills = [row["usage"] for row in run["calls"]]
        print("已知 Token", sum(sum(b) for b in bills if b is not None), "用量未知", bills.count(None))
    if run["invalid"] or not run["ingress"]["complete"]:
        raise SystemExit("本轮未完整交付，请检查接收计数和模型服务。")
    print("体验已结束。程序未保存对话文件。")


if __name__ == "__main__":
    main()
