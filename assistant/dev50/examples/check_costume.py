"""Independently verify the application's receiver output, including failed callbacks."""
from contextlib import redirect_stdout
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from io import StringIO
import json
from pathlib import Path
import re
import runpy
import sys

from eventlab.model import Reply
from eventlab import session

HOME=Path(__file__).resolve().parent
FILE=HOME/"costume.py"
OLD="六号披风送一楼缝台。"
EDIT="六号披风改送二楼熨台。"
LAST="六号披风留在后台，只换银扣。"
PHRASE="使用双股灰线。"


def trial(mode):
    sample=runpy.run_path(str(FILE))
    questions=[]
    def provider(job):
        questions.append(job.events[0].value)
        if mode=="timeout":
            raise TimeoutError()
        if mode=="wrong":
            return Reply("不要使用双股灰线。",finish_reason="stop")
        return sample["thread_guide"](job)
    error=None
    with redirect_stdout(StringIO()) as output:
        try:
            sample["run"](model=provider)
        except (RuntimeError,ValueError,TimeoutError,OSError) as problem:
            error=str(problem) or type(problem).__name__
    lines=output.getvalue().splitlines()
    rows=[re.fullmatch(r"(\d+) ms  输入至第 (\d+) 条  (\S+)  (.*)",s) for s in lines]
    data=[(int(m[2]),m[3],m[4]) for m in rows if m]
    assert questions==["这批银扣用哪种线？"]
    assert [t for _,kind,t in data if kind=="提醒"]==["@我 "+OLD,"@我 "+EDIT]
    assert [t for _,kind,t in data if kind=="偏好"]==["规则已生效 · 暂停所有提醒","规则已生效 · 恢复全部提醒"]
    replies=[(n,t) for n,kind,t in data if kind=="答复"]
    ordinary=[(n,t) for n,kind,t in data if kind=="只读答复"]
    assert [n for n,_ in replies]==[2,6,8]
    assert OLD in replies[0][1] and replies[1][1]=="已暂停所有提醒。"
    assert LAST in replies[2][1] and not any(x in replies[2][1] for x in (OLD,EDIT))
    assert not any(LAST in t for n,_,t in data if n<8)
    assert any(s.startswith("通过。") for s in lines)==(mode=="ok")
    if mode=="ok":
        assert error is None and ordinary==[(9,PHRASE)]
    elif mode=="wrong":
        assert error and ordinary==[(9,"不要使用双股灰线。")]
    else:
        assert error and not ordinary and any(k=="失败" and "未交付" in s for _,k,s in data)
    return dict(mode=mode,lines=lines,questions=questions,error=error)


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    digest=sha256(FILE.read_bytes()).hexdigest()
    module=Path(session.__file__).resolve()
    digest_api=sha256(module.read_bytes()).hexdigest()
    rows=[trial(mode) for mode in ("ok","wrong","timeout")]
    assert sha256(FILE.read_bytes()).hexdigest()==digest
    assert sha256(module.read_bytes()).hexdigest()==digest_api
    try:
        release=version("agent-event-lab")
    except PackageNotFoundError:
        release="source-only"
    report=dict(installation=release,python=sys.version.split()[0],source_sha256=digest,
                session_sha256=digest_api,tests=rows)
    if sys.argv[1:]==["--save"]:
        with (HOME/("observed-"+release+"-"+digest[:8]+".json")).open("x",encoding="utf8",newline="\n") as stream:
            stream.write(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print("Three receiver checks passed",release,digest)


if __name__=="__main__":
    main()
