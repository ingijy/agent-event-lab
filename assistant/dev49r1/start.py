"""Python 3.10+ 离线试用。运行 python -I -B -X utf8 start.py，默认播放演示。"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys

VERSION = "0.4.0.dev49"
LIST_SHA = "e5e0899a9b5bb01b68ad9eb76715e9024b4dbd794eed58fbcfa2e97c0b43d774"
WHEEL_SHA = "317e038e1ce4c10d4f9c56a136508b8ae4b6f71a7cbc8fb1db6ecc72190dc604"
ROOT = Path(__file__).resolve().parent
WHEEL = ROOT / f"agent_event_lab-{VERSION}-py3-none-any.whl"
ENV = ROOT / ".eventlab-dev49"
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
    action.add_argument("--trial", dest="daily", action="store_const", const=("trial/desk.py", "--demo"),
                        help="自动演示导览台并核对收件，含一次合成查阅，全程离线")
    action.add_argument("--desk", dest="daily", action="store_const", const=("trial/desk.py", "--type"),
                        help="离线使用导览台本人键盘。只输入合成内容，输入“退出”结束")
    action.add_argument("--new-source", dest="daily", action="store_const", const=("trial/one_source.py",),
                        help="离线接入一个合成来源，展示订阅后的到件")
    action.add_argument("--pressure-plan", dest="daily", action="store_const", const=("pressure/run_pressure.py", "--check"),
                        help="仅核对压力测试的合成计划，不运行实测")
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
    if args.windows_ocr and (args.daily or args.jobs or args.work or shift or args.check_shift or args.compare or args.bookings or args.observatory or args.shop or args.stream or args.stream_live or args.day or args.roles or args.busy or args.update or args.letters or args.letters_live or args.lab or args.replay is not None or args.early or args.libraries or args.dispatch or args.dispatch_live or args.once or args.verify or args.measure or args.files or args.mail or args.office
                             or args.office_pm or args.follow_inbox is not None):
        parser.error("--windows-ocr 仅用于默认或交互演示")
    if args.new_shift or args.check_shift:
        paths = args.new_shift or args.check_shift[:1]
        if not all(paths) or (Path.cwd().resolve() != ROOT and any(not os.path.isabs(x) for x in paths)):
            parser.error("请先进入解压目录，或用完整本机路径")
    if args.follow_inbox is not None and not args.follow_inbox:
        parser.error("请提供本机合成文件的路径")
    recordings = {
        "poster-blue-on": "d0c4a4b66c65a42b45a73a11232ede4693120de706b5aebd9d80a7371ac7be33",
        "poster-red-on": "f74517764d8e032a453b8001c82582e69c39914dcd625eaebaeab1e6502309ee",
        "poster-ordinary-on": "71b4401c48053f1191d9e712bb0f4f233598195139f682e94b2e2595e795b258",
        "poster-blue-off": "637d88c789f54050dd368f1806b6896a036d7621d54597a81be465d74bc1c2f4",
        "poster-red-off": "8f85ce21bee4091fd1c620462a3f369af8c4d7ab49d0a40121a41883ed6b2a60",
        "poster-ordinary-off": "864671a1b95b9fea616b7197d1c271ce57e6c58cef21837437798a23d8d92069",
        "1": "0ad247f291b02ef0714762d5d6a7c774a3c9d8a9349e162946b5f06ee117ed8d",
        "2": "70e1cfd444c183bc7c52ef1269a3431c266a56cd39773bdef848a44709db6a45",
        "3": "fd1454880e05b2aa7b5547fafc765ea488225bea34c6d5415c9a900a0948c9da",
        "desk": "9df203ad9b5f044c79324fad02ea06ac9267e0544154c57c63eef164d057dc51",
        "letter": "c2801397f71e5b9f2fb995e1979b9ed5a33a7a9342440cec16e77afe0dea2c40",
        "live": "247f3f4f62d48fccb4fb3c165d09358259ac6512c298f222a53d1963457c6273",
        "meeting-am": "64cf00c7b826b51d4224676ff48b9828d43aa621b396d7871db0ac5021af0b6e",
        "meeting-pm": "da2cb2b0a50e03ed3824adb8241772d3a9c02e08819a1c5e5217ee1f2665cfa8",
        "once-off": "02367262ea690c021e296a3475e60a43c0329a1f8631a4e4c0c60c0bd339fdf9",
        "once-on": "231719165bfe8e2b23e6c0465e3ce30372fcdb15653a3612293c12726b6516ef",
        "print-off": "5bb27ee456b17ff9ba1e0ad3edde7e9116a166d639101e3ea36049c9507fb1c7",
        "print-on": "766e7bc9e882fc4f180ecb912cc351ff4bc3c07849c7edafa1b24a2c0754128f",
        "return/early": "c9f1697a4760c1491d8f9806165969841c6b5dd67d2e9dfc6cd2788a22e1d23c",
        "return/open": "aa25f9b4a9928bd52e055a2ccf444d49a7de2b9e16c4ac95979893c2dc506001",
        "routed/early": "b671606623229044568614d410d96271d4ae9de6740f79489f3274a71a5988d0",
        "routed/open": "71cc2733faacb914a1c4f23acc3a3e0aeb98613a77351299f6df147ec2978d2e",
        "shift-off": "51ba33f4d71475923eb7a86096b07bc528da704b4f1fec36e33fa9d0dab5c04b",
        "shift-on": "81ff298dc4ebeff76b1606bc0ccd71c71763b29251d64d2c84b6067538ad4028",
        "stream-off": "7f45341c541c500dae0988f7810aac4e4c0d84b3ec5a67188403b141ecd0c25e",
        "stream-on": "1a48ab9427bf8fd0edf35cfd494e8ec044a6be7b71cb518429f5c9796054ca07",
    }
    if args.replay is not None and args.replay not in recordings:
        parser.error("可回放的名称有 " + "、".join(recordings))
    files()
    if args.files:
        return
    if args.measure:
        run(sys.executable, ROOT / "comparison/verify_live.py")
        run(sys.executable, ROOT / "comparison/verify_runs.py")
        return
    prepare()
    run(PYTHON, ROOT / "验安装.py")
    if args.daily:
        script, *flags = args.daily
        return run(PYTHON, ROOT / script, *flags)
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
