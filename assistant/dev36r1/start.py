"""Python 3.10+ 离线试用。运行 python -I -B -X utf8 start.py，默认播放演示。"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

VERSION = "0.4.0.dev36"
LIST_SHA = "d80fa6f1ecd3fac6a871d883f1a7cc562654877c7d93cb3ccbe268b9cd92d3b1"
WHEEL_SHA = "47a77ed6b924f3f6680f71f147917fea4e0ff9bfb4e04ace39a2e948215d162a"
ROOT = Path(__file__).resolve().parent
WHEEL = ROOT / f"agent_event_lab-{VERSION}-py3-none-any.whl"
ENV = ROOT / ".eventlab-dev36"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
READY = ENV / "eventlab-wheel.sha256"
RUNTIME = ENV / "eventlab-runtime.json"
CFG = ENV / "pyvenv.cfg"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def regular(path):
    return path.resolve() == path and path.is_file()


def files():
    """只核对交付清单内的文件。不会安装或修改环境。"""
    def unique(pairs):
        saved = dict(pairs)
        if len(saved) != len(pairs):
            sys.exit("校验清单有重复路径。")
        return saved

    path = ROOT / "SHA256.json"
    if not regular(path):
        sys.exit("缺少本目录的 SHA256.json。请核对原始交付文件。")
    try:
        saved = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        sys.exit("请检查 SHA256.json 的格式。")
    required = {WHEEL.name, "start.py", "验安装.py", "check_all.py", "README.md"}
    if (not isinstance(saved, dict) or not required.issubset(saved)
            or len({k.casefold() for k in saved}) != len(saved)
            or sha256("\n".join(sorted(saved)).encode("utf8")).hexdigest() != LIST_SHA
            or saved[WHEEL.name] != WHEEL_SHA):
        sys.exit("文件清单不完整或安装包版本不符。请重新核对本包。")
    for name, value in saved.items():
        if (not name or not name.isprintable() or "\\" in name or ":" in name
                or any(p in ("", ".", "..") for p in name.split("/"))
                or not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
                or not regular(ROOT / name) or digest(ROOT / name) != value):
            sys.exit(f"清单核对失败，请检查 {name!r}。样例修改请在副本中操作。")
    print(f"清单内的 {len(saved)} 个原文件内容一致。新增文件与本机环境不在清单内。", flush=True)


def run(python, *args):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PIP_")}
    env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1")
    subprocess.run([str(python), "-I", "-B", "-X", "utf8", *map(str, args)],
                   cwd=ROOT, env=env, check=True)


def runtime_info():
    info = dict(directory=sha256(os.fsencode(os.path.normcase(str(ENV)))).hexdigest(),
                python=list(sys.version_info[:2]), venv_cfg=digest(CFG), launcher=digest(PYTHON))
    return json.dumps(info, sort_keys=True)


def check_runtime():
    run(PYTHON, "-c", """from pathlib import Path
import sys
if (sys.version_info[:2] != tuple(map(int, sys.argv[2:4]))
    or Path(sys.prefix).resolve() != Path(sys.argv[1]).resolve()
    or sys.base_prefix == sys.prefix):
    sys.exit("解释器版本或环境目录不匹配，请在全新解压目录试用。")
print("本包环境 Python", sys.version.split()[0], flush=True)
""", ENV, sys.version_info.major, sys.version_info.minor)


def prepare():
    if sys.version_info < (3, 10):
        sys.exit("请使用 Python 3.10 或更新版本。")
    if list(ROOT.glob("*.whl")) != [WHEEL] or digest(WHEEL) != WHEEL_SHA:
        sys.exit(f"请确认目录中只有随包的 {WHEEL.name}。")
    try:
        ENV.mkdir()
    except FileExistsError:
        if (ENV.resolve() != ENV or not all(map(regular, (READY, RUNTIME, CFG, PYTHON)))
                or READY.read_text(encoding="ascii").strip() != WHEEL_SHA
                or RUNTIME.read_text(encoding="ascii").strip() != runtime_info()):
            sys.exit(f"已有的 {ENV.name} 无法确认为本包环境。原目录已保留，请在新解压目录试用。")
        check_runtime()
        print("复用本包隔离环境，重新核对安装内容。", flush=True)
        return

    print(f"首次运行，正在本目录创建 {ENV.name} 并离线安装 {VERSION}。", flush=True)
    run(sys.executable, "-m", "venv", "--copies", ENV)
    check_runtime()
    run(PYTHON, "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input",
        "--no-cache-dir", "install", "--no-index", "--no-deps", "--no-compile", WHEEL)
    with RUNTIME.open("x", encoding="ascii") as marker:
        marker.write(runtime_info() + "\n")
    with READY.open("x", encoding="ascii") as marker:
        marker.write(WHEEL_SHA + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--jobs", action="store_true", help="自动收取自带校验任务的真实退出码，过程中可以插话")
    action.add_argument("--work", action="store_true", help="用个人事项视图处理合成数据。键盘输入本人操作")
    parser.add_argument("--data", help="和 --work 一起使用，自备本机合成 JSON 文件")
    parser.add_argument("--route", choices=("notify","refresh"), help="--work 提交件号或批量刷新")
    action.add_argument("--measure", action="store_true", help="离线复算当版模型账单与收件，需要随包原始安装件和源码")
    action.add_argument("--verify", action="store_true", help="核对清单、安装及随包检查，不播放演示")
    action.add_argument("--files", action="store_true", help="仅检查随包文件，不安装")
    action.add_argument("--shift", action="store_true", help="开放日印刷间，实跑验页，同时收邮件、群聊、读数和日历图。可加 --allow-once")
    action.add_argument("--shift-live", action="store_true", help="印刷间持续来信，自己用键盘说话，50 秒自动结束")
    action.add_argument("--new-shift", nargs=2, metavar=("本人合成的输入文件","本机新目录"),
                        help="更换整班合成消息。含模拟本人指令，会保存全部原文和实收。可加 --allow-once")
    action.add_argument("--check-shift", nargs=2, metavar=("本机结果目录","另存摘要"), help="核对自己换的班次和回放")
    action.add_argument("--compare", action="store_true", help="比较逐条、合批与本地策略的逻辑调度。只用固定投票")
    action.add_argument("--observatory", action="store_true", help="天文台换源、换回答器、核对收件和授权")
    action.add_argument("--bookings", action="store_true", help="琴房交接。对照单条通知与批量刷新，核对改派后是否收回旧原文")
    action.add_argument("--letters", action="store_true", help="彩排来信示范。暂停、只查这一次、再问和恢复")
    action.add_argument("--letters-live", action="store_true", help="自己输入普通信、直送和本人对话，输入退出结束")
    action.add_argument("--shop", action="store_true", help="试印室合成信和设备。可加 --allow-once，再和关闭时对照")
    action.add_argument("--stream", action="store_true", help="不停收信与读数，脚本模拟本人插话。可加 --allow-once")
    action.add_argument("--stream-live", action="store_true", help="在连续输入时自己打字，使用本人键盘")
    action.add_argument("--day", action="store_true", help="六场已知消息逐步复算，保留需复读的答复")
    action.add_argument("--roles", action="store_true", help="比较两种提醒策略对改派、解除和抄送的实收")
    action.add_argument("--busy", action="store_true", help="一至两个回答器都在忙，边收探头消息边查一封信")
    action.add_argument("--update", action="store_true", help="冲印店改派，比较是否允许撤回上一条提醒")
    action.add_argument("--lab", action="store_true", help="检查仪器室两封同名信，更换其中一处工位")
    action.add_argument("--replay", metavar="NAME", help="按原受理顺序复核一场随包回放，如 letter、1 或 once-on")
    action.add_argument("--interactive", action="store_true", help="与演示同时交互，输入“退出”结束")
    action.add_argument("--once", action="store_true", help="演示开会时查一封，原定时间恢复，全程用合成消息")
    action.add_argument("--early", action="store_true", help="提前散会，比较恢复平时的范围和全部打开")
    action.add_argument("--libraries", action="store_true", help="两家图书馆共用相同件号，分别查询与更正")
    action.add_argument("--dispatch", action="store_true", help="派车台改口，核实后只查一次，再试来源离线")
    action.add_argument("--dispatch-live", action="store_true", help="自己改单与同步，按新正文中的词查，输入退出结束")
    action.add_argument("--mail", action="store_true", help="复核并重放两场同名面签的来信")
    action.add_argument("--office", action="store_true", help="合成验收演示，撤回上午场")
    action.add_argument("--office-pm", action="store_true", help="只改撤回场次，观察更正编号")
    action.add_argument("--follow-inbox", metavar="FILE", help="读取另一个程序在本地追加的虚构来信")
    parser.add_argument("--allow-once", action="store_true",
                        help="仅给可信本人终端。与 --jobs、--work、--shift、--shift-live、--new-shift、--letters-live、--shop、--stream、--stream-live、--interactive、--dispatch-live 或 --follow-inbox 合用，允许只查一封")
    parser.add_argument("--windows-ocr", action="store_true", help="本机识别随包合成图，可与 --interactive 合用")
    parser.add_argument("--math", action="store_true", help="仅与 --stream 或 --stream-live 合用，引入可改口的本地乘法示范")
    parser.add_argument("--model", help="--stream-live 的普通提问或 --work 的事项建议交给指定的本机兼容模型")
    parser.add_argument("--port", type=int, help="仅连接 127.0.0.1，默认 11434")
    parser.add_argument("--slots", type=int, choices=(1, 2), help="本机模型并发上限，默认 1")
    parser.add_argument("--cancel-replaced", action="store_true", help="主动停掉本人已明确作废的旧题，可能缺最终用量")
    parser.add_argument("--focus", action="store_true", help="仅限 --stream-live，少打扰模式")
    parser.add_argument("--rerun",action="store_true",help="配合 --jobs，将三次检查解释为同一任务的连续结果")
    parser.add_argument("--review-pending", action="store_true", help="与 --work --model 合用。一题待答时先暂存紧接的不明确插话所涉及的旧答")
    parser.add_argument("--conversation", action="store_true", help="与 --model 合用。普通追问可参考本轮一项近期任务。输入 改答 题号 新要求 可指定已收到的答复")
    args = parser.parse_args()
    if args.review_pending and not (args.work and args.model):
        parser.error("--review-pending 需要 --work 和 --model")
    if args.conversation and not args.model:
        parser.error("--conversation 需要 --model")
    if args.rerun and not args.jobs:
        parser.error("--rerun 需要 --jobs")
    if args.model is not None and not (args.stream_live or args.work):
        parser.error("--model 需要 --stream-live 或 --work")
    if (args.focus or args.cancel_replaced) and not args.stream_live:
        parser.error("--focus 与 --cancel-replaced 需要 --stream-live")
    if (args.data is not None or args.route) and not args.work:
        parser.error("--data 和 --route 需要 --work")
    if args.data is not None and (not args.data or (Path.cwd().resolve()!=ROOT and not os.path.isabs(args.data))):
        parser.error("请进入解压目录，或使用本机完整合成文件路径")
    if args.model is not None and (not args.model.strip() or len(args.model)>128 or not args.model.isprintable()):
        parser.error("须指定本机服务中已有的模型名")
    if args.model and args.math:
        parser.error("--math 与 --model 请二选一")
    if (args.port is not None or args.slots is not None or args.cancel_replaced) and not args.model:
        parser.error("--port、--slots 和 --cancel-replaced 需要 --model")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("本机端口须在 1 和 65535 之间")
    if args.math and not (args.stream or args.stream_live):
        parser.error("--math 需要 --stream 或 --stream-live")
    shift = args.shift or args.shift_live or args.new_shift is not None
    if args.allow_once and not (args.jobs or args.work or shift or args.interactive or args.letters_live or args.shop or args.stream or args.stream_live or args.dispatch_live or args.follow_inbox is not None):
        parser.error("--allow-once 需要 --jobs、--work、--shift、--shift-live、--new-shift、--shop、--stream、--stream-live、--letters-live、--interactive、--dispatch-live 或 --follow-inbox")
    if args.windows_ocr and (args.jobs or args.work or shift or args.check_shift or args.compare or args.bookings or args.observatory or args.shop or args.stream or args.stream_live or args.day or args.roles or args.busy or args.update or args.letters or args.letters_live or args.lab or args.replay is not None or args.early or args.libraries or args.dispatch or args.dispatch_live or args.once or args.verify or args.measure or args.files or args.mail or args.office
                             or args.office_pm or args.follow_inbox is not None):
        parser.error("--windows-ocr 仅用于默认或交互演示")
    if args.new_shift or args.check_shift:
        paths = args.new_shift or args.check_shift[:1]
        if not all(paths) or (Path.cwd().resolve() != ROOT and any(not os.path.isabs(x) for x in paths)):
            parser.error("请先进入解压目录，或用完整本机路径")
    if args.follow_inbox is not None and not args.follow_inbox:
        parser.error("请提供本机合成文件的路径")
    recordings = {
        "poster-blue-on": "738abd8ee842f2a5617f46cb8b046a4d3fd37d4899748e4a8f00935b37a07204",
        "poster-red-on": "de8b9ae5e8696622548c9be730fa3a2201859d5c37b1fe139d3ba004879032b7",
        "poster-ordinary-on": "d01ab83a2035c4d57c2ce5e448c575c6062d15fab3acb31a18a1c2e2ded7bf1f",
        "poster-blue-off": "126b38f9798222b9275dcf9e7b43ba93799212e288483fa44edf9724e3943bf3",
        "poster-red-off": "6eeb643c3d3f48b1263df12cd0e083a66c86402ed8ea2750c4c2c1683235c3ae",
        "poster-ordinary-off": "5e4a40ea856c319810f9462cb7e36b4d2bb00a4cd7d6dc1e32519e0a66d14e2a",
        "1": "db9e1f5874db96ea87d316e3ba9a9acd1a921b1cc1d6772100cfac75a641683b",
        "2": "595701252389c8d0085d07898ab118956510bcf5bcbced6f590e9a8725dc5278",
        "3": "90c71a1a380e58e7cebfe0add2f793a3a7a321efb8206db9bc0549f7087b2d50",
        "desk": "d0606bf4616e92d51db27d2ec77dd2d10075c5515532a4733a53c7f7b250d5a5",
        "letter": "e84046603d7637e0331d6d107df662aba0b109c5ea766bb017de0b18f13aa65e",
        "live": "7ab72cc3b2ab9555433d0fd09fb485254b824c6972b05cd6232bc6bf09badb61",
        "meeting-am": "9325a79968528c1b7dbd7658ad625c0355f8b4248392247bca40599a909cdf6d",
        "meeting-pm": "7d76a1b95083577806171821f03d0e783bee26c4552c260f9eb23c112deb9d24",
        "once-off": "e9bf5f3244292b9892d8e34939a477292fda3c183159117562af1624c1b133e9",
        "once-on": "8c1f7f47c67aef4b1e1e1503790fc8761e91a6bb285a47dcd7f4dcc9ab4dcefb",
        "print-off": "94a0eabffa22d06a0b3af681e6a92bf8afe971595b0503d35b3e67efa5d5dd38",
        "print-on": "7c97d4a2f158fbd8f7b8567b1570e345c8ce4891b316d05f66fdda2cf1e6f6c2",
        "return/early": "2bbbaa3125320f126377051f8cddce867adbf26bd64d2f16661e08f6e3be0258",
        "return/open": "0df9887577ced4940eff2b09916e3318c4e62af743f01b9c56e7cf0e5bab20fa",
        "routed/early": "adfbf5760c9dd62e16ac67f56ff2418c308fbd19efdb8fa27846ddf444de51a3",
        "routed/open": "2fcbf651bc1f18f1fdbcbd0d3d76f11877273a134aa28661bae4e402c548be7d",
        "shift-off": "3f2b54dc6c70fa90452bbc34c757fa46bf9090b5d0c96e9d8c12f19ad96fa006",
        "shift-on": "e973b357a94f492789cbbdb1ecfcc936b4736e67d9e7d4efa935586246709e68",
        "stream-off": "2fb342c2105b40d5184d00e20c9f285b0febc89945105085a130b019ec3bcd73",
        "stream-on": "5fca5ed4d73227340ab2d30fef4ef6866392519c00317428948e280fa9a1a94d",
    }
    if args.replay is not None and args.replay not in recordings:
        parser.error("可回放的名称有 " + "、".join(recordings))
    files()
    if args.files:
        return
    if args.measure:
        subprocess.run([sys.executable,"-I","-B","-S","-X","utf8",str(ROOT/"measurements/verify.py"),
                        str(WHEEL),str(ROOT/"measurements/ledger.json"),
                        "4c501f0bca06b5a0dce20ec11dfbb0476f13508f40c5bb59146b4f87897677a3","--source",str(ROOT/"source/eventlab")],
                       cwd=ROOT,check=True)
        for offline in ("words.py", "check.py", "questions.py"):
            subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8",
                            str(ROOT / "measurements" / offline)], cwd=ROOT, check=True)
        return
    prepare()
    run(PYTHON, ROOT / "验安装.py")
    if args.verify:
        run(PYTHON, ROOT / "check_all.py")
        return
    if args.jobs:
        flags = ["--allow-once"] if args.allow_once else []
        if args.rerun:
            flags.append("--rerun")
        return run(PYTHON, ROOT/"framework/local_jobs.py", *flags)
    if args.work:
        flags=["--allow-once"] if args.allow_once else []
        if args.data:flags.append("--data="+args.data)
        if args.route:flags.append("--route="+args.route)
        if args.model:
            flags.extend(("--model="+args.model, "--port="+str(args.port or 11434), "--slots="+str(args.slots or 1)))
        if args.review_pending:flags.append("--review-pending")
        if args.conversation:flags.append("--conversation")
        return run(PYTHON,ROOT/"framework/desk.py",*flags)
    if args.new_shift:
        flags = ["--allow-once"] if args.allow_once else []
        return run(PYTHON, ROOT / "swap_shift.py", "--run", *args.new_shift, *flags)
    if args.check_shift:
        return run(PYTHON, ROOT / "swap_shift.py", "--verify", *args.check_shift)
    if args.shift or args.shift_live:
        flags = ["--allow-once"] if args.allow_once else []
        return run(PYTHON, ROOT / "shift.py", "--shift" if args.shift else "--shift-live", *flags)
    if args.compare:
        return run(PYTHON, ROOT / "compare/compare18.py")
    if args.bookings:
        return run(PYTHON, ROOT / "examples/bookings.py")
    if args.observatory:
        return run(PYTHON, ROOT / "examples/observatory.py")
    if args.day:
        return run(PYTHON, ROOT / "readback/day.py")
    if args.roles:
        return run(PYTHON, ROOT / "change/receipt_checks.py")
    if args.shop or args.stream or args.stream_live:
        flags = ["--shop"] if args.shop else ["--demo"] if args.stream else []
        if args.math:
            flags.append("--math")
        if args.conversation:
            flags.append("--conversation")
        if args.focus:
            flags.append("--focus")
        if args.model:
            flags.extend(("--model="+args.model, "--port="+str(args.port or 11434), "--slots="+str(args.slots or 1)))
            if args.cancel_replaced:
                flags.append("--cancel-replaced")
        if args.allow_once:
            flags.append("--allow-once")
        return run(PYTHON, ROOT / ("letter/mail_desk.py" if args.shop else "letter/live_print.py"), *flags)
    if args.letters or args.letters_live:
        flags = ["--demo"] if args.letters else (["--allow-once"] if args.allow_once else [])
        return run(PYTHON, ROOT / "letter/mail_desk.py", *flags)
    if args.busy:
        run(PYTHON, ROOT / "busy/busy_inbox.py")
        return run(PYTHON, ROOT / "busy/busy_meters.py")
    if args.update:
        return run(PYTHON, ROOT / "update/counter.py")
    if args.lab:
        return run(PYTHON, ROOT / "lab/try_lab.py")
    if args.replay is not None:
        name = args.replay
        directory = ROOT / "runs" / ("letters" if name=="letter" else name)
        run(PYTHON, "-m", "eventlab.replay", directory, "--digest", recordings[name])
        print("以下为安装库的原始写出。派车示例在应用层另有正文排版。")
        for i, row in enumerate(json.loads((directory / "observed.json").read_bytes())["terminal"], 1):
            print(f"{i:>3}  {row['at']:>5} ms  {row['label']}  {row['text']}")
        return
    if args.early:
        return run(PYTHON, ROOT / "examples/early.py")
    if args.libraries:
        return run(PYTHON, ROOT / "libraries/libraries.py")
    if args.dispatch or args.dispatch_live:
        flags = ["--interactive"] if args.dispatch_live else []
        if args.allow_once:
            flags.append("--allow-once")
        return run(PYTHON, ROOT / "envelope/desk.py", *flags)
    if args.once:
        return run(PYTHON, ROOT / "examples/meeting.py")
    if args.mail:
        return run(PYTHON, ROOT / "examples/read_changes.py")
    if args.office or args.office_pm:
        return run(PYTHON, ROOT / "examples/office.py", "--cancel",
                   "15:00" if args.office_pm else "09:00")
    if args.follow_inbox is not None:
        # Preserve the raw path, including any invalid trailing separators.
        if Path.cwd().resolve() != ROOT and not os.path.isabs(args.follow_inbox):
            sys.exit("使用相对路径时请先进入解压目录，或提供本机完整路径。")
        flags = ["--allow-once"] if args.allow_once else []
        return run(PYTHON, ROOT / "examples/follow_inbox.py", args.follow_inbox, *flags)
    options = []
    if args.interactive:
        print("请仅用虚构信息。终端可能保留历史，输入“退出”结束。", flush=True)
        options.append("--interactive")
        if args.allow_once:
            print("标准输入含管道都按本人处理。不要把外部消息送进本人入口。只查会话已收到的版本。", flush=True)
            options.append("--allow-once")
    if args.windows_ocr:
        options.append("--windows-ocr")
    run(PYTHON, "-m", "eventlab.demo", *options)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"上一步退出码为 {error.returncode}。请查看上方提示。若首次安装中断，可在新解压目录重试。")
    except (OSError, UnicodeError) as error:
        sys.exit(f"未能完成离线试用，请核对本地文件和目录。{error}")
