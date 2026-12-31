"""Check received words against the ledger, show one trial, and verify synthetic questions."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINS = {
    "ledger.json": "0cc80368b5ccdabaf01da8ef9007864ca760958e5d2bab5456f5c2619bfe34e2",
    "actual.json": "d12965405908898144b4bc2317be6f175ee36430e35a5989290abfa7fff12df3",
}
WHEEL="e3dc43b80d4bb4d851a4165ab50c30e923989e72b4b1181c212d0a2ea0fa5014"


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(name):
    data = (HERE/name).read_bytes()
    need(sha256(data).hexdigest()==PINS[name], "证据不同，请使用同一试用包")
    return json.loads(data)


def digest(obj):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode()).hexdigest()


def recorded(ledger, actual):
    seen = set()
    count = 0
    for group in ledger["sets"].values():
        for name, scene in group["scenes"].items():
            case = actual["cases"][name]
            need(digest(case["signals"]) == scene["input"], "输入摘要")
            need(case["signals"]["id"] == case["goals"]["id"] == name, "场次")
            need([r[0] for r in case["signals"]["steps"]] == scene["plan_ms"], "到达节奏")
        for slot, data in group["slots"].items():
            for arm in data["runs"]:
                key = f"{arm['scene']}-{slot}-{arm['arm']}"
                notes = actual["notes"][key]
                need(key not in seen and len(arm["writes"]) == len(notes), "重复或缺失实收")
                seen.add(key)
                for row, proof in zip(notes, arm["writes"]):
                    msg = row["note"]
                    need(proof == [row["ack_us"], msg["kind"], msg["admitted"],
                                   msg.get("answer_to"), digest(msg)], "接收内容、时刻或本人题号不符")
                    count += 1
                want = [(("owner" if g["kind"]=="owner" else "alert"),g["row"])
                        for g in actual["cases"][arm["scene"]]["goals"]["targets"]]
                need(sorted(want) == sorted((g[0],g[1]) for g in arm["targets"]), "任务与评分行不符")
    need(seen==set(actual["notes"]) and len(seen)==84 and len(actual["cases"])==7, "场次不全")
    print(f"已核 {len(seen)} 场，共 {count} 条可见收件。对错沿用工程判据。")


def main():
    parser = argparse.ArgumentParser(description="离线核对合成收件内容与对应题号")
    parser.add_argument("--show",help="例如 meadow-1-focus，显示该场输入节奏和本人实际收到的文字")
    opt=parser.parse_args()
    ledger,actual=[load(n) for n in PINS]
    need(ledger["wheel"]==actual["wheel"]==WHEEL and actual['ledger']==PINS['ledger.json'],"版本冲突")
    recorded(ledger,actual)
    if opt.show:
        if opt.show not in actual["notes"]:
            parser.error("找不到场次，可选 "+", ".join(sorted(actual["notes"])))
        k=opt.show.split("-")[0]
        print("以下为合成输入，含没有送达的内容。")
        for i,row in enumerate(actual["cases"][k]["signals"]["steps"],1):
            print(i, *row)
        print("按接收时刻查看实际收件")
        for w in actual["notes"][opt.show]:
            print(f"{w['ack_us']/1000:9.3f} ms",w["note"]["label"],w["note"]["text"])


if __name__=="__main__":
    try:
        main()
    except (ValueError, KeyError, IndexError, OSError, TypeError) as exc:
        raise SystemExit(f"无法核对本包，请保留原件。{exc}")
