"""Start the companion demonstration using the unmodified sibling dev40 kit."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import runpy
import subprocess
import sys

BASE = Path(__file__).resolve().parent
KIT = BASE.parent / "dev40"
INDEX = "d24f6eb0730ecd319507d234e54723bbf8295094c69e8335651d227b78415037"
STARTER = "6d3152d3d26d468a92af07b0fe9d3fc520068e8c39fc5cc135bec8b654f8df63"


def expect(path, wanted):
    if path.resolve() != path or not path.is_file() or sha256(path.read_bytes()).hexdigest() != wanted:
        raise SystemExit(f"文件缺失或与发布记录不符，请用原版完整解压。{path.name}")


def main():
    cli = argparse.ArgumentParser(description="离线试用同一安装件。默认从键盘读取本人操作。")
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--report", action="store_true", help="不安装，核对两款模型的收件与账单")
    group.add_argument("--install", action="store_true", help="只做本目录的离线安装和核对")
    group.add_argument("--verify", action="store_true", help="运行原包完整检查及两款模型的离线复算")
    cli.add_argument("--slow", type=int, help="终端信号放慢倍数，默认 15")
    opt = cli.parse_args()
    if not (sys.flags.isolated and sys.dont_write_bytecode and __debug__):
        cli.error("请用 python -I -B -X utf8 joint40/start.py")
    if opt.slow is not None and (opt.report or opt.install or opt.verify or not 1 <= opt.slow <= 30):
        cli.error("--slow 仅用于终端，取 1 到 30 的整数")
    manifest = BASE / "files.json"
    expect(manifest, "777fed4e3813ce9aee5bb2043360eeaa3582e35b13b446a8073f7d069ccc3671")
    for name, wanted in json.loads(manifest.read_bytes()).items():
        path = BASE / name
        if not path.resolve().is_relative_to(BASE):
            raise SystemExit("清单路径异常。")
        expect(path, wanted)
    if opt.report or opt.verify:
        for args in ([], ["--second"]):
            subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8", str(BASE / "read.py"), *args],check=True)
        if opt.report:
            return
    expect(KIT / "SHA256.json", INDEX)
    expect(KIT / "start.py", STARTER)
    kit = runpy.run_path(str(KIT / "start.py"))
    if opt.verify:
        kit["run"](sys.executable, KIT/"start.py", "--verify")
        return
    kit["files"]()
    kit["prepare"]()
    kit["run"](kit["PYTHON"], KIT / "验安装.py")
    if not opt.install:
        kit["run"](kit["PYTHON"], BASE / "D2/try_it.py", "--slow", str(opt.slow or 15))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as err:
        raise SystemExit(f"试用未完成，退出码 {err.returncode}。检查上方提示，保留当前目录。") from None
