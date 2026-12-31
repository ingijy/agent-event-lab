"""Small offline engineering trial. Never starts a model server or reads a personal source."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
INDEX = "4a3751df8b1c00ef3cfb7b97fd8dc0596929a13eeb7c61eabf1138c322dd3843"
VERSION = "0.4.0.dev42"
WHEEL = "agent_event_lab-"+VERSION+"-py3-none-any.whl"
PIN = "33c615e67cf36eb094cfffed76a485e0b08cd270f80f36907710f4c289d23310"
ENV = ROOT / ".ael-venv"

def need(condition, text):
    if not condition:
        raise SystemExit("未完成 · " + text)

def integrity():
    need(sys.flags.isolated and sys.dont_write_bytecode and __debug__,"请从解压目录执行 python -I -B -X utf8 run_trial.py")
    need(sys.version_info >= (3,10), "请使用带 venv 的 Python 3.10 或更新版本")
    table=ROOT/"files.json"
    need(table.resolve()==table and sha256(table.read_bytes()).hexdigest()==INDEX,"文件清单不一致")
    pins=json.loads(table.read_bytes())
    for name,dig in pins.items():
        p=ROOT/name
        need(p.resolve()==p and p.is_relative_to(ROOT) and p.is_file()
             and sha256(p.read_bytes()).hexdigest()==dig, f"文件发生变化或缺失 {name}")
    need(pins[WHEEL]==PIN,"安装件不一致")
    print(f"已核对 {VERSION} 工程试用包。全部外部信号都是合成输入。", flush=True)

def command(py, *args):
    return [str(py),"-I","-B","-X","utf8",*map(str,args)]

def run(py,*args):
    status = subprocess.run(command(py,*args), cwd=ROOT).returncode
    need(status == 0, f"操作未通过，退出码 {status}。请保留上面的提示与当前目录。")

def interpreter():
    exe = ENV/("Scripts/python.exe" if os.name=="nt" else "bin/python")
    stamp=ENV/".ael"
    need(ENV.resolve()==ENV, "试用环境路径不一致")
    if not ENV.exists():
        print("首次运行会在当前目录创建 .ael-venv，只安装随附的本地包。", flush=True)
        ENV.mkdir()
        run(sys.executable,"-m","venv","--copies",ENV)
        need(exe.resolve()==exe and exe.is_file(),"缺少本地 Python")
        run(exe,"-m","pip","--isolated","--disable-pip-version-check","install",
            "--no-index","--no-deps","--no-cache-dir","--no-compile",ROOT/WHEEL)
        run(exe,ROOT/"验安装.py")
        with stamp.open("x",encoding="ascii") as f:
            f.write(PIN+"\n"+sha256(exe.read_bytes()).hexdigest())
    else:
        need(exe.resolve()==exe and exe.is_file() and stamp.resolve()==stamp and stamp.is_file()
             and stamp.read_text("ascii").splitlines()==[PIN,sha256(exe.read_bytes()).hexdigest()],
             "原 .ael-venv 不完整或版本不同，请将试用包重新解压到空目录。")
        run(exe,ROOT/"验安装.py")
    return exe

def main():
    cli=argparse.ArgumentParser(allow_abbrev=False,description="三路合成信号。默认离线演示约 5 秒。")
    modes=cli.add_mutually_exclusive_group()
    modes.add_argument("--report",action="store_true",help="不安装，复算两款模型的原始记录")
    modes.add_argument("--listen",action="store_true",help="只听，不改变任何规则")
    modes.add_argument("--once",action="store_true",help="暂停、按次查看、拒读和恢复")
    modes.add_argument("--type",action="store_true",help="键盘插话，额外允许本人按次查阅合成直送件")
    modes.add_argument("--verify",action="store_true",help="安装并自动检查三种模式与换单位的合成输入")
    modes.add_argument("--evidence",action="store_true",help="复核换单位前后与未调试话语得失，无需模型")
    cli.add_argument("--slow",type=int,choices=range(1,31),metavar="1..30")
    a=cli.parse_args()
    if a.slow and not a.type:
        cli.error("--slow 与 --type 配合使用")
    integrity()
    if a.report:
        run(sys.executable,ROOT/"read.py")
        run(sys.executable,ROOT/"read.py","--second")
        return
    if a.evidence:
        run(sys.executable,ROOT/"proof.py")
        return
    py=interpreter()
    trial=ROOT/"trial/try_it.py"
    if a.verify:
        run(sys.executable,ROOT/"proof.py")
        for mode in ("--listen","--demo","--check-once"):
            run(py,trial,mode)
        run(py,ROOT/"proof.py","--installed")
        run(py,"-m","unittest","discover","-s","tests")
        print("自动核对已完成。原始误扰、未执行的指令和回答错误仍计入报告。")
    elif a.type:
        run(py,trial,"--allow-once","--slow",a.slow or 15)
    else:
        run(py,trial,"--check-once" if a.once else "--listen" if a.listen else "--demo")

if __name__=="__main__":
    try:
        main()
    except (OSError, ValueError, UnicodeError) as e:
        raise SystemExit("未完成 · "+str(e)) from None
    except KeyboardInterrupt:
        raise SystemExit("已中断，未结束的步骤不计作通过。") from None
