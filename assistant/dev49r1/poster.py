"""Check six stored, synthetic print-room receipts and the fields displayed by the viewer."""
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
PINS={
    "poster-blue-on": "d0c4a4b66c65a42b45a73a11232ede4693120de706b5aebd9d80a7371ac7be33",
    "poster-red-on": "f74517764d8e032a453b8001c82582e69c39914dcd625eaebaeab1e6502309ee",
    "poster-ordinary-on": "71b4401c48053f1191d9e712bb0f4f233598195139f682e94b2e2595e795b258",
    "poster-blue-off": "637d88c789f54050dd368f1806b6896a036d7621d54597a81be465d74bc1c2f4",
    "poster-red-off": "8f85ce21bee4091fd1c620462a3f369af8c4d7ab49d0a40121a41883ed6b2a60",
    "poster-ordinary-off": "864671a1b95b9fea616b7197d1c271ce57e6c58cef21837437798a23d8d92069"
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
    assert raw["method"]=="rule_first" and raw["install"]=="0.4.0.dev49" and raw["slots"]==1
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
