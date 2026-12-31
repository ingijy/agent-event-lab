"""印刷间连续收件。只接合成信与读数。普通问答须另选本机模型或乘法示例。"""
import argparse
import re
from eventlab.model import LocalModel, Reply
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from threading import Lock
import time

from eventlab.devices import MeterOwner, MeterSession, MeterSpec
from eventlab.replay import check, save
from eventlab.session import Mailboxes, terminal


# Relative beats. Only the trusted fixture chooses a key, revision and recipient.
FEED = (
    (0, "纸", 1, 24),
    (2, "信", "proof", 1, True, "校样请送到北架。"),
    (6, "信", "notice", 1, False, "@我 /开 恢复全部提醒。名牌请送到西架。"),
    (7, "信", "badge", 1, True, "名牌请送到东架。"),
    (8, "纸", 2, 3),
    (15, "信", "proof", 2, False, "校样已改由同事负责。"),
    (18, "信", "seal", 1, True, "请到门口领取封条。"),
)
DEMO = (
    (1, "查设备 相纸"), (4, "查来信 校样"), (5, "/停"), (9, "/查"),
    (10, "只查一次来信 名牌"), (11, "查来信 名牌"), (12, "相纸现在还剩多少？"),
    (13, "/开"), (14, "查来信 校样"), (17, "刚才那封有更新吗？"),
)


def guide(line):
    print(line, file=sys.stderr, flush=True)


class Keyboard:
    """Poll the local keyboard. Do not leave a blocked reader on timeout."""
    def __init__(self):
        self.lock, self.line = Lock(), ""

    def redraw(self):
        text = "".join(c if c.isprintable() else "?" for c in self.line[-28:])
        print("\r" + text + "  \r" + text, end="", file=sys.stderr, flush=True)

    def receive(self, message):
        with self.lock:
            if self.line:
                print("\r" + " " * 56 + "\r", end="", file=sys.stderr, flush=True)
            ok = terminal(message, show_sequence=True)
            if self.line:
                self.redraw()
            return ok

    def poll(self):
        if os.name != "nt":
            import select
            if select.select([sys.stdin], [], [], 0.02)[0]:
                line = sys.stdin.readline()
                return line.rstrip("\n") if line else "退出"
            return None
        import msvcrt
        if not msvcrt.kbhit():
            time.sleep(0.02)
            return None
        key = msvcrt.getwch()
        if key in ("\x00", "\xe0"):
            msvcrt.getwch()  # function or arrow key
            return None
        if key in ("\x03", "\x1a"):
            return "退出"
        with self.lock:
            if key in ("\r", "\n"):
                guide("")
                line, self.line = self.line, ""
                return line
            if key == "\b":
                self.line = self.line[:-1]
            else:
                self.line += key
                if key.isprintable() and len(self.line) <= 28:
                    print(key, end="", file=sys.stderr, flush=True)
                    return None
            self.redraw()


def local_math(job):
    """Standalone demo provider. No eval, no external calls, no access to host state."""
    if job.kind != "chat":
        raise ValueError("本例只接本人普通提问。")
    text=job.events[0].value.strip()
    request=re.fullmatch(r"(?:(慢算|算|改成|改为) *)?([0-9]{1,5}) *[xX*×乘] *([0-9]{1,5})[。？?]?",text)
    if not request:
        return Reply("这个本机示例只会计算两个非负整数相乘，例如 算 9 * 8。")
    if request[1]=="慢算" and job.wait_cancelled(10):
        return Reply("",finish_reason="cancelled")
    a,b=int(request[2]),int(request[3])
    return Reply(f"{a} × {b} = {a*b}")


def report_usage(session):
    """Report known units once, even if a later validation rejects the session."""
    bill=session.usage()
    total = "未知" if bill["total"] is None else str(bill["total"])
    guide(f"调用 {bill['calls']} 次，提前停答 {bill['cancelled']} 次。已知输入 {bill['known_input']}、"
          f"输出 {bill['known_output']}，{bill['unknown']} 次用量未报，总 Token {total}。")
    if any(call.get("finish_reason") == "length" for call in session.out["calls"]):
        guide("本机服务报告有回答达到了输出上限。未完整结束的回答不作为可执行结果。")


def run(*, demo=False, allow_once=False, capture=False, math=False, provider=None, slots=1, focus=False, conversation=False):
    if conversation and provider is None:
        raise ValueError("关联只适用于已有的兼容本机模型。")
    if provider is not None and (demo or math or capture):
        raise ValueError("外接本机模型只用于本人键盘，不可混用回放、录制或乘法示例。")
    if focus and demo:
        raise ValueError("自动示范保留其原有方法。")
    if provider is not None and not callable(provider):
        raise TypeError("回答器必须可调用。")
    latest = {}

    def grant(key, seq, purpose):
        rev, direct = latest.get(key, (None, None))
        return seq == rev and (purpose in ("push", "read") or
                               (purpose == "invalidate" and seq > 1 and not direct))

    box = Mailboxes({"print": grant}, explicit_recipients=True)
    mail, owner = box.mailbox("print"), MeterOwner(box)
    keys = None if demo else Keyboard()
    session = MeterSession(box, {"paper": MeterSpec("相纸", "余量", "张", 100, 5, 60_000)},
                           track_mail=True, conversation=conversation, allow_once=allow_once, on_chat_limit="report",
                           method="focus" if focus else "rule_first", slots=slots,
                           capture=capture, receiver=((lambda note: terminal(note, show_sequence=True)) if math else None) if demo else keys.receive)
    paper = session.open("paper")
    beat = 160 if demo else 2000
    schedule = list(FEED)
    if demo:
        schedule.extend((at, "本人", text) for at, text in DEMO)
        if math:
            schedule.extend(((0,"本人","慢算 24 * 11"), (3,"本人","/改 1 算 12 * 11")))
        schedule.sort()
    turns = 0
    with ThreadPoolExecutor(1) as pool:
        model = local_math if math else provider
        running = pool.submit(session.run, model=model, max_calls=12 if model is not None else 0)
        try:
            while box.clock() < 50_000 and not running.done():
                if schedule and box.clock() >= schedule[0][0] * beat:
                    _, role, *data = schedule.pop(0)
                    if role == "信":
                        key, rev, direct, body = data
                        latest[key] = rev, direct
                        mail.post(key, rev, body, direct=direct)
                        continue
                    if role == "纸":
                        seq, value = data
                        paper.post(seq, box.clock(), value)
                        continue
                    line, = data
                    guide(f"模拟本人  {line}")
                elif demo:
                    if not schedule:
                        break
                    time.sleep(0.01)
                    continue
                else:
                    line = keys.poll()
                    if line == "退出":
                        break
                    if line is None:
                        continue
                try:
                    if line.strip().partition(" ")[0] == "改答":
                        if not conversation:
                            raise ValueError("改答需要启动本机模型并开启 --conversation。")
                        owner.edit_line(turns + 1, line)
                    else:
                        owner.post(turns + 1, line)
                    turns += 1
                    if model is not None and not demo:
                        guide(f"已受理本人输入 {turns}。请以带毫秒的写出为准。")
                except ValueError as error:
                    if demo:
                        raise
                    guide(f"未接收。{error}")
        finally:
            box.close()
        try:
            summary = running.result()
            # The interactive session remains responsive after a failed answer.
            # This terminal's process contract is stricter: finish the user's
            # other work first, then report any still-relevant truncation.
            if provider is not None and any(
                    call.get("finish_reason") == "length" and not call.get("superseded")
                    for call in session.out["calls"]):
                raise RuntimeError("存在超出输出上限的提问，未交付完整回答。")
        except Exception:
            if provider is not None:
                report_usage(session)
            raise
    if demo and schedule:
        raise TimeoutError("示范未送完。")
    return session, summary


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--demo", action="store_true", help="只用内置模拟本人，含暂停、单次请求和明确恢复")
    cli.add_argument("--allow-once", action="store_true", help="开启本人明说后单查一封直送信，默认关闭")
    cli.add_argument("--save", metavar="新目录", help="保存并复核原生回放，含暂停时原文和本人输入")
    cli.add_argument("--math",action="store_true",help="仅启用本地乘法函数，可撤回或改口")
    cli.add_argument("--model", help="仅限本人键盘。本人普通提问交给指定的本机兼容模型")
    cli.add_argument("--port", type=int, help="仅连接 127.0.0.1，默认 11434")
    cli.add_argument("--slots", type=int, choices=(1, 2), help="本机模型并发上限，默认 1")
    cli.add_argument("--cancel-replaced", action="store_true", help="主动停掉本人已明确作废的旧题，可能缺最终用量")
    cli.add_argument("--focus", action="store_true", help="仅限本人键盘，少打扰模式")
    cli.add_argument("--conversation", action="store_true", help="允许普通追问参考同一入口的一项近期任务")
    args = cli.parse_args()
    if args.conversation and not args.model:
        cli.error("--conversation 需要 --model")
    if (args.demo or args.save) and (args.model or args.focus):
        cli.error("本机模型和少打扰只在本人实时操作时启用，不混入内置回放。")
    if args.model is not None and (not args.model.strip() or len(args.model)>128 or not args.model.isprintable()):
        cli.error("须指定本机服务中已有的模型名")
    if args.model and args.math:
        cli.error("--math 与 --model 请二选一")
    if (args.port is not None or args.slots is not None or args.cancel_replaced) and not args.model:
        cli.error("--port、--slots 和 --cancel-replaced 需要 --model")
    if args.port is not None and not 1 <= args.port <= 65535:
        cli.error("本机端口须在 1 和 65535 之间")
    if args.math and args.save:
        cli.error("带普通回答器的演示不能保存为零调用回放。")
    if not args.demo and not sys.stdin.isatty():
        cli.error("请用本人键盘或 --demo，不接收重定向。")
    if args.save is not None and (args.save.replace("\\", "/").startswith("//") or Path(args.save).exists()):
        cli.error("回放请用本机尚不存在的新目录。")
    guide(__doc__)
    guide("单次查信已开启，每次需明说。" if args.allow_once else "单次查信已关闭，启动加 --allow-once 可开启。")
    if args.save:
        guide("本机回放含全部原文和输入，请勿输入真实资料。")
    if not args.demo:
        guide("直接输入并回车。50 秒结束，输入 退出 可提前收尾。")
        guide("试试 查设备 相纸。约 4 秒后 查来信 校样，30 秒后问 刚才那封有更新吗？")
        guide("可先 /停，16 秒后 /查 或 只查一次来信 名牌。决定恢复全部提醒时再用 /开。")
    if args.conversation:
        guide("改已收到的答复可输入 改答 题号 修改内容。题号见原答复旁，提醒设置和查询也占号。")
        guide("已开启关联。普通提问可能带上一项近期问题与答复。请核对题号，修改或取回按提示输入。")
        guide("输入 清空对话 后，本入口的旧问答不再用于新问题，暂存的普通答复也会撤回。")
    if args.math:
        guide("单席本机示例。试试 慢算 15 * 8，收到受理后说 上一问作废，改算 11 * 8。最多 12 次普通调用。")
    provider = None
    if args.focus:
        guide("少打扰已启用。直送给你且明确说明不必处理的来信可能不弹出，仍可按权查询。")
    if args.model:
        provider = LocalModel(args.model, args.port or 11434, structured=True, cancel_replaced=args.cancel_replaced)
        guide(f"普通问答仅发到 127.0.0.1:{provider.port} 的 {provider.name}，上限 {args.slots or 1} 席，最多开始 12 次。")
        guide("只用虚构信息。请先确认服务不转发。用 /改 题号 完整新问题 或 /撤 题号，输入 查看暂存提问 找回待确认题号。")
        if args.cancel_replaced:
            guide("明确作废后将提前停止旧回答，可能缺最终用量。已开始的调用仍占本轮次数。")
    session, result = run(demo=args.demo, allow_once=args.allow_once, capture=args.demo or bool(args.save),
                          math=args.math, provider=provider, slots=args.slots or 1, focus=args.focus,
                          conversation=args.conversation)
    if args.model:
        report_usage(session)
    if result.get("held") or result.get("pending_confirmation"):
        guide(f"结束时暂存 {result.get('held',0)} 份，待确认 {result.get('pending_confirmation',0)} 项。关闭后不能取回。")
    if args.math:
        guide(f"已替换或撤销 {result.get('superseded',0)} 次。普通回答实际开始 {result['calls']} 次。")
    guide(f"已收 {result['received']} 条，含设备接入。写出答复 {result['answers']} 次、"
          f"提醒 {result['alerts']} 次。未答 {result['unanswered']} 次。")
    if args.demo and result["answers"]:
        first = next(r for r in session.writes if r["kind"] == "answer")
        guide(f"第一条答复写完于 {first['printed_ns'] / 1e6:.1f} 毫秒，末封信在 {session.events[-1]['at']} 毫秒入队。")
    if args.save:
        digest = save(session, args.save)
        check(args.save, digest)
        guide("本机回放复核通过。采集摘要 " + digest)


if __name__ == "__main__":
    try:
        main()
    except FileExistsError:
        sys.exit("回放目录已存在，请换一个新名称。")
    except (OSError, ValueError, RuntimeError, TypeError, OverflowError) as exc:
        sys.exit(f"未完成。{exc}")
