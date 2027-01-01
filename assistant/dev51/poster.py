"""Check six stored, synthetic print-room receipts and the fields displayed by the viewer."""
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
PINS={
    "poster-blue-on": "88fe07bb8b5c1949f7e68320f2db81718a1aeb0b5ceaa377969f66fac8667436",
    "poster-red-on": "43b9a84c539a38dcb761827e8bca509c191adaea1ae4b6d38ad4040c885f86e4",
    "poster-ordinary-on": "76c8debefe4ff913034dda316780b4c4dee97369eed11390e3175c9d29a2e245",
    "poster-blue-off": "25c06a9b28ee336604e2d834f0e3b629fec6c5322e96075aee92a25c722d19ae",
    "poster-red-off": "ab4e407f183640202b78250505975dd6393fed85ccbd35c449a7caa595bb9c65",
    "poster-ordinary-off": "c1ee4bc4707e634513fea6ccf2a64a7fc1e19480fee7b2d51763233194c93c2a"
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
    assert raw["method"]=="rule_first" and raw["install"]=="0.4.0.dev51" and raw["slots"]==1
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
    page=(HERE/"值班回放.html").read_text("utf8")
    shown=json.loads(page.split('<script type="application/json" id="data">',1)[1].split("</script>",1)[0])
    assert data==shown["posters"]
    print("海报实验六份原始回放与页面数据一致。直送且开启时按原文答 2/2，其他情形均拒读 4/4，普通追问拒读 6/6，恢复后只收到新信 6/6。")
