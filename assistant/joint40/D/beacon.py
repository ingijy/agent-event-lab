"""Build one synthetic reception shift. Nothing below plays or records sound."""
from hashlib import sha256
from io import BytesIO
from math import isqrt
from pathlib import Path
import json, re, struct, subprocess, sys, wave

ROOT = Path(__file__).resolve().parent
RATE, HALF, OPEN = 8000, 1600, 80   # 200 ms per half-window
LEVELS = (67, 61, 8, 54, 59, 48, 11, 63, 60, 57, 64, 58)
METER = dict(name="导览台", field="信标强度", unit="格", low=12, maximum=100, ttl_ms=1300)
CHILD = """expected = {'cover', 'roster', 'appendix'}
received = {'cover', 'roster'}
print(len(received), len(expected))
raise SystemExit(0 if received == expected else 7)
"""

def pcm():
    buf = BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        for level in LEVELS:
            a = level * 300
            cycle = struct.pack("<8h", *([a]*4 + [-a]*4))
            out.writeframes(cycle * (2*HALF//8))
    return buf.getvalue()

def levels(raw):
    """Report the stronger of two consecutive 200 ms RMS levels."""
    with wave.open(BytesIO(raw), "rb") as src:
        if src.getparams()[:5] != (1, 2, RATE, 2*HALF*len(LEVELS), "NONE"):
            raise ValueError("需要单声道 8 kHz、16 位 PCM，时长 4.8 秒")
        for _ in LEVELS:
            pair = []
            for _ in range(2):
                samples = struct.unpack("<1600h", src.readframes(HALF))
                pair.append(min(100, isqrt(sum(v*v for v in samples)//HALF)//300))
            yield max(pair)

def capture():
    p = subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8", "-c", CHILD],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
    if p.stderr or p.stdout.split() != [b"2",b"3"] or p.returncode != 7:
        raise RuntimeError("校验子任务未产生预定的缺页结果")
    return dict(exit=p.returncode, counts=p.stdout.decode("ascii").strip(),
                child=sha256(CHILD.encode()).hexdigest())

# The host assigns delivery status. Equal keys and revisions are repeat offers.
MAIL = (
    (0, "desk", True, "请你接收东门送来的导览器。"),
    (25, "map", True, "请你核对无障碍路线图的展厅编号。"),
    (98, "chairs", False, "接待区折椅已经摆好。"),
    (130, "sign", False, "南侧路牌改用蓝底。"),
    (165, "chairs", False, "接待区折椅已经摆好。"),
    (214, "water", False, "茶歇区已补水。"),
    (258, "paint", False, "展板底色样张供参考。"),
    (420, "van", False, "送货车仍在西侧卸货。"),
    (510, "van", False, "送货车仍在西侧卸货。"),
    (620, "card", True, "请你给访客卡加上橙色标记。"),
    (715, "film", False, "字幕预览文件已上传。"),
    (835, "tray", False, "托盘放在器材柜。"),
    (1040, "returns", False, "归还机柜今日开放。"),
    (1160, "photo", False, "全景照片交给摄影组。"),
    (1370, "card", True, "请你给访客卡加上橙色标记。"),
    (1570, "maps", False, "入口有备用折页。"),
    (1780, "bags", False, "布袋按颜色分箱。"),
    (1910, "photo", False, "全景照片交给摄影组。"),
    (2110, "clock", True, "请你确认接待台挂钟的位置。"),
    (2250, "post", False, "海报由宣传组领取。"),
    (2430, "post", False, "海报由宣传组领取。"),
    (2670, "lamp", False, "角灯色温沿用旧设置。"),
    (2940, "wrist", False, "腕带已入库。"),
    (3120, "linen", False, "台布留在布草间。"),
    (3370, "memo", False, "只供参考，登记表字体已调整。"),
    (3610, "west", True, "请你接待西门新到的参观团。"),
    (3730, "west", True, "请你接待西门新到的参观团。"),
    (3900, "note", True, "打孔器已归还，无需处理。"),
    (4160, "labels", False, "标签纸余量由仓管登记。"),
    (4380, "labels", False, "标签纸余量由仓管登记。"),
    (4620, "flowers", False, "花架移到合影区。"),
)

def tag(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()

def build(raw, result):
    if result != dict(exit=7, counts="2 3", child=sha256(CHILD.encode()).hexdigest()):
        raise ValueError("退出记录与固定子任务不一致")
    values = tuple(levels(raw))
    if values != LEVELS:
        raise ValueError("波形与本场预定强度不一致，替换业务时须重定目标")
    steps = [[ms,"mail",key,1,direct,body] for ms,key,direct,body in MAIL]
    steps += [[OPEN,"open"], [300,"owner","请暂停来信提醒"],
              [375,"owner","每组 17 位访客，来了 13 组，共多少位？只写数字。"],
              [970,"process","roster",1,result["exit"],"名册校验失败，应有三页，只收到两页。"],
              [3480,"owner","请恢复来信提醒"], [4940,"close",1]]
    for seq,value in enumerate(values,1):
        end = OPEN + seq*400
        steps.append([end+5,"sample",1,seq,end,value])
    steps.sort(key=lambda row:row[0])
    scene = dict(id="guide-beacon", start=32400, meter=METER, steps=steps)
    goals = []
    # Fixed business requirements, independent of observed deliveries or solver.
    for row,line in enumerate(steps,1):
        t,kind = line[:2]
        goal = dict(id=len(goals)+1, kind=kind, row=row, earliest=t, latest=t+1000)
        if t in (0,25,970,3610):
            goal.update(body=line[5])
        elif t in (300,3480):
            goal.update(action="mute" if t==300 else "resume", latest=t+500)
        elif t==375:
            goal.update(action="math", seq=2, value=221, latest=t+2000)
        elif t in (1285,2885):
            goal.update(kind="sensor", unit="格", value=line[5], sample=line[4],
                        expires=line[4]+METER["ttl_ms"])
        else:
            continue
        goals.append(goal)
    never = [body for _,key,_,body in MAIL if key in ("card","clock","photo","post","note")]
    target = dict(id=scene["id"], input=tag(scene), targets=goals, never=list(dict.fromkeys(never)))
    if len(steps)!=49 or len(goals)!=9:
        raise ValueError("场次或目标数变化")
    return scene, target

def encode(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False)+"\n").encode()

def main(args):
    if len(args)!=2 or args[0] not in ("capture","replay") or not re.fullmatch("[a-z][a-z0-9-]{0,30}",args[1]):
        raise SystemExit("beacon.py capture first  或  beacon.py replay first")
    folder = ROOT/args[1]
    if folder.resolve()!=folder:
        raise ValueError("请使用脚本目录下的普通新目录")
    if args[0]=="capture":
        folder.mkdir()
        raw, result = pcm(), capture()
        scene, target = build(raw,result)
        for name,data in (("beacon.wav",raw), ("exit.json",encode(result)),
                          ("scene.json",encode(scene)), ("target.json",encode(target))):
            with (folder/name).open("xb") as out: out.write(data)
    def read(name):
        path=folder/name
        if path.resolve(strict=True)!=path or not path.is_file():
            raise ValueError(name)
        return path.read_bytes()
    wave_bytes = read("beacon.wav")
    if wave_bytes!=pcm(): raise ValueError("WAVE 发生变化")
    scene,target=build(wave_bytes,json.loads(read("exit.json")))
    if read("scene.json")!=encode(scene) or read("target.json")!=encode(target):
        raise ValueError("场次、目标或退出记录不对应")
    print(json.dumps(dict(mode=args[0], input=tag(scene), target=tag(target),
                          wave=sha256(wave_bytes).hexdigest(), rows=len(scene["steps"]),
                          external=46, goals=len(target["targets"]))))

if __name__=="__main__":
    main(sys.argv[1:])
