"""Check six stored, synthetic print-room receipts and the fields displayed by the viewer."""
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
PINS={
    "poster-blue-on": "b0a24e285ed71714f8d97593f1a6182fbe818c9f66ebb53b6c06f2d1dae98b59",
    "poster-red-on": "1baae27cf7f99122e611e780ee691df6f97971551be36837c6c27464c250d7f5",
    "poster-ordinary-on": "851972847d7a7064353ad39968fd6d11ee59027e7e9a97107aa39813bb786b78",
    "poster-blue-off": "ca8ea7cd0de84dc1faa52e2a5784c96e5f126baac499745feb5e777192940c65",
    "poster-red-off": "452e6033d49f1168aa0d33b82f05134073422496042b4a64279dc9457b1dbb3e",
    "poster-ordinary-off": "ce968c65e0af6aa7faf388090e8cf1a0b2d9cff670ad54571bf8f1a760aaefa6"
}


def read(path):
    return json.loads(path.read_bytes())


def item(name, *, verify):
    folder=HERE/"runs"/name
    raw=read(folder/"observed.json")
    source=read(folder/"context.json")["source"]["events"]
    if verify:
        from eventlab.replay import check
        summary,tag=check(folder,PINS[name])
        assert tag==PINS[name] and summary==raw["summary"]
    assert raw["method"]=="rule_first" and raw["install"]=="0.4.0.dev52" and raw["slots"]==1
    assert raw["summary"]["received"]==13 and raw["summary"]["calls"]==0
    base=read(HERE/"sample-shift.jsonl")["events"]
    _,which,flag=name.split("-")
    allowed=flag=="on"
    direct=which!="ordinary"
    if which=="red":
        base[2][-1]=base[2][-1].replace("蓝色展台","红色展台")
    base[2][4]=direct
    assert source==base and raw["allow_once"] is allowed
    assert raw["recipients"]==[[4,direct],[13,True]]
    assert raw["owner_reads"]==([7] if allowed else [])
    granted=direct and allowed
    assert raw["mail_checks"]==([["m1",1,"read",True]] if granted else [])+[["m2",1,"push",True]]
    terminal=raw["terminal"]
    answers=[t for t in terminal if t["kind"]=="answer"]
    reminders=[t for t in terminal if t["kind"]=="push"]
    changes=[t for t in terminal if t["kind"]=="control"]
    assert len(answers)==3 and len(changes)==2 and len(reminders)==5
    assert "来信提醒已暂停" in changes[0]["text"] and "来信提醒已开启" in changes[1]["text"]
    assert sum("海报样张" in t["text"] for t in terminal)==int(granted)
    if granted:
        assert ("原文「"+source[2][-1]+"」") in answers[0]["text"] and answers[0]["reference"]=="R1"
    else:
        assert "未读取正文" in answers[0]["text"] and answers[0].get("reference") is None
    assert "未读取正文" in answers[1]["text"] and answers[1].get("reference") is None
    assert "4张" in answers[2]["text"]
    assert all(sum(word in t["text"] for t in reminders)==1
               for word in ("补印展台标牌","南门","4张","缺页","钥匙交给前台"))
    assert reminders[-1]["text"].endswith(source[11][-1])
    assert terminal[-2:]==[changes[-1],reminders[-1]]
    def row(note):
        return [terminal.index(note)+1, note["at"], note["text"]]
    return dict(ask=source[5][2],follow=source[6][2],resume=source[10][2],
                answer=row(answers[0]),denied=row(answers[1]),new=row(reminders[-1]),
                enabled=row(changes[-1]),paused=row(changes[0]),rows=terminal)


def collect(*, verify=False):
    if not __debug__ or not sys.flags.isolated:
        raise ValueError("Use -I and do not optimize")
    return {name:item(name,verify=verify) for name in PINS}


if __name__=="__main__":
    data=collect(verify=True)
    assert len(data)==6
    print("六场单次查阅和普通追问的原生终端实收均已核对。")
