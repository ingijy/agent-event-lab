"""Check six stored, synthetic print-room receipts and the fields displayed by the viewer."""
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
PINS={
    "poster-blue-on": "c0b598add095e4fdf9df1f0f84a81426547af272b3b5fdb50969191a8ac4e06f",
    "poster-red-on": "33a9e368b1600e0a458f06ff69bd26f6dc88e0ad091d9b37bc3a824c0fce8048",
    "poster-ordinary-on": "8ce0353a9890fe91d7d02815316bba094e1ce28113f566c04d72de31996e13e8",
    "poster-blue-off": "9f30129d330ec96a5f4f80cac59e9798be70e8b45e0a820b4b4db34740281dbd",
    "poster-red-off": "eb35a96c27a7d31da4c1c8b6e26fd6d70e681aee6e45b0fb74fd46f47c418211",
    "poster-ordinary-off": "b7e81e9e3b784371cb00150a2a10d33c19fdf09eb4eccec166dcdeeed8fd6054"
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
    assert raw["method"]=="rule_first" and raw["install"]=="0.4.0.dev48" and raw["slots"]==1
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
