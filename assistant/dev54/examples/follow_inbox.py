"""在前台持续接收本机合成来信。仅把标准输入交给本人，程序不验证身份。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
from threading import Event, Lock

from eventlab.replay import check, save
from eventlab.session import LiveInbox, OwnerInput, Session, Source

InboxFile = runpy.run_path(str(Path(__file__).with_name("inbox_file.py")))["InboxFile"]


def follow(path, output=None, *, allow_once=False):
    if output is not None:
        if (str(output).replace("\\", "/").startswith("//") or output.exists()
                or output.absolute() != output.resolve() or not output.parent.is_dir()):
            raise ValueError("请在已有本机目录下指定一个尚不存在的记录目录")
        print("本次会保存合成输入，包括静音正文。仅支持 60 秒以内且无需调用替身的回放。")
    reader = InboxFile(path)
    port = LiveInbox(max_events=1024)
    owner = OwnerInput(port)
    inbox = Source(port, "inbox")
    app = Session(port, capture=output is not None, track_mail=True, allow_once=allow_once)
    finished = Event()
    turn = Lock()
    received = 0

    def admit(rows):
        nonlocal received
        for row in rows:
            if inbox.post(*row) is None:
                raise RuntimeError("来信未获接收")
            received += 1

    def incoming():
        # One ordered writer for file offsets. Never treat a line as owner input.
        try:
            while not finished.wait(0.08):
                with turn:
                    if not finished.is_set():
                        admit(reader.poll())
        except Exception:
            finished.set()
            port.close()
            print("来源读取已停止，请按回车查看错误。本轮不会记为完成。", flush=True)
            raise

    def consume():
        try:
            return app.run(max_calls=16)
        except Exception:
            finished.set()
            print("收件已停止，请按回车查看错误。本轮不会记为完成。", flush=True)
            raise

    print("本轮只读一个本机合成信箱，最多 512 封，含本人操作共 1024 条。")
    print("本人可输入 /停、/开、/查、查来信 关键词。以偏好回执为准。普通对话用离线替身。")
    if allow_once:
        print("已启用一次查阅。能写入标准输入的程序也能代你查信。仅限本人仍有阅信权的可信终端。")
        print("暂停时可单独输入“只查一次来信 关键词”。只显示唯一匹配的一封原文，不改提醒设置和恢复时间。")
    print("输入“退出”后最后读取一次文件，已接收的提醒仍会发出。只用虚构数据。")
    with ThreadPoolExecutor(max_workers=2) as work:
        result = work.submit(consume)
        source = None
        seq = refused = 0
        try:
            with turn:
                admit(reader.poll())
            source = work.submit(incoming)
            print("已接入。请只在文件末尾追加完整的 UTF-8 行。", flush=True)
            while not finished.is_set():
                try:
                    line = input()
                except EOFError:
                    break
                if line.strip() == "退出" or finished.is_set():
                    break
                if not line.strip():
                    continue
                # Admit complete mail before the owner's lookup or setting change.
                # A producer racing this snapshot belongs to the next observation.
                with turn:
                    if finished.is_set():
                        break
                    admit(reader.poll())
                    seq += 1
                    try:
                        owner.post(seq, line)
                    except ValueError:
                        refused += 1
                        print("未接收这次本人输入，请检查格式。来源只能从文件追加。", flush=True)
        finally:
            finished.set()
            try:
                if source is not None:
                    source.result()
                    if not result.done():
                        admit(reader.finish())
            finally:
                port.close()
        stats = result.result()
    if stats["received"] != received + seq - refused:
        raise RuntimeError("写入总数和受理总数不一致")
    if output is not None:
        key = save(app, output)
        if check(output, expected=key) != (stats, key):
            raise RuntimeError("采集与回放不一致")
        print("本机合成回放已核对，摘要", key)
    conflicts = stats.get("conflicts")
    if conflicts is None:
        status = "未取得来源版本冲突次数。如查不到原文，请向来源核实。"
    else:
        status = f"本轮来源版本冲突 {conflicts} 次。"
        if conflicts:
            status += "同一版本出现不同正文。如仍查不到原文，请向来源核实并请其用更高版本重发。"
    print(f"收完 {received} 条来源输入。本人输入已接收 {seq-refused} 条，因格式拒绝 {refused} 条。"
          f"{status}提醒和更正共 {stats['alerts']} 次，答复 {stats['answers']} 次，替身调用 {stats['calls']} 次。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("inbox", help="已存在的本机 UTF-8 合成来信文件")
    parser.add_argument("--save", type=Path, help="另存全部合成输入和逐行收件证据")
    parser.add_argument("--allow-once", action="store_true",
                        help="允许本人在暂停时单次查阅一封原文。仅在仍有阅信权且标准输入可信时启用")
    args = parser.parse_args()
    try:
        follow(args.inbox, args.save, allow_once=args.allow_once)
    except (RuntimeError, ValueError, OSError, OverflowError) as exc:
        raise SystemExit(f"本轮未完整交付。{exc}") from None
