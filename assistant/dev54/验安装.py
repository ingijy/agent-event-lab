"""用已安装 dev54 的 Python 运行 python -I -B -X utf8 验安装.py。只比对本机安装与随附 wheel。"""
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

VERSION = "0.4.0.dev54"
WHEEL = Path(__file__).resolve().with_name(f"agent_event_lab-{VERSION}-py3-none-any.whl")
WHEEL_SHA = "9f881811459fbc813ec2a7527e35fd69fd5c8ddec45d0582dc61d999e771efb3"


def check(ok, message):
    if not ok:
        sys.exit("验证未通过，" + message)


def verify_install():
    check(sys.flags.isolated, "请用本环境的 Python 加 -I -B -X utf8 运行。")
    check(WHEEL.resolve() == WHEEL, "请使用随包的安装文件。")
    data = WHEEL.read_bytes()
    check(sha256(data).hexdigest() == WHEEL_SHA, "请核对随附的 dev54 安装包。")
    dist = distribution("agent-event-lab")
    spec = find_spec("eventlab")
    root = Path(dist.locate_file("")).resolve()
    check(dist.version == VERSION and root.is_relative_to(Path(sys.prefix).resolve())
          and spec and spec.origin and Path(spec.origin).resolve() == root / "eventlab/__init__.py",
          "当前 Python 没有从本环境加载 dev54，请核对安装环境。")
    with ZipFile(BytesIO(data)) as archive:
        # pip 安装时会重写 RECORD。使用已核过摘要的同一份 wheel 字节。
        package = [n for n in archive.namelist() if n.startswith("eventlab/")]
        metadata = [n for n in archive.namelist() if ".dist-info/" in n and not n.endswith("/RECORD")]
        check((len(package), len(metadata)) == (97, 4), "请核对 dev54 文件清单。")
        for folder in ("eventlab", "eventlab/samples"):
            for item in (root / folder).glob("*"):
                rel = item.relative_to(root).as_posix()
                if rel in package:
                    continue
                if item.name == "__pycache__" or rel == "eventlab/samples":
                    check(item.resolve() == item and item.is_dir(), f"包目录异常，{rel}")
                    continue
                check(False, f"包内出现额外文件，{rel}")
        for name in package + metadata:
            file = root / name
            check(file.resolve() == file and file.is_file() and file.read_bytes() == archive.read(name),
                  f"安装内容不同，{name}")
    print(f"已核对 dev54 安装包、{len(package)} 个包文件和 {len(metadata)} 个安装元数据文件。", flush=True)


if __name__ == "__main__":
    try:
        verify_install()
    except PackageNotFoundError:
        sys.exit("当前 Python 未安装 agent-event-lab，请先安装随附的 wheel。")
    except (OSError, UnicodeError, BadZipFile) as error:
        sys.exit(f"验证未完成，请检查本地文件和运行环境。{error}")
