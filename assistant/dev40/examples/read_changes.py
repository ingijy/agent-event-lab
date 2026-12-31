"""Replay this one synthetic case, then show only verified writes."""
from hashlib import sha256
import json
from pathlib import Path
from eventlab.replay import check, digest


def run():
    # Anchor the example to this distribution, not an independently copied ID.
    root = Path(__file__).resolve().parents[1]
    path = root / "runs/live"
    manifest = json.loads((root / "SHA256.json").read_bytes())
    def read(name):
        data = (path / name).read_bytes()
        if sha256(data).hexdigest() != manifest["runs/live/" + name]:
            raise ValueError("记录不属于本次交付。请核对整包清单。")
        return data
    read("events.jsonl")
    raw = json.loads(read("observed.json"))
    stats, _ = check(path, digest(raw))
    lines = raw["terminal"]
    if (stats["received"], stats["alerts"], stats["answers"], stats["calls"]) != (15,4,6,0):
        raise ValueError("本次复核与试用记录不一致")
    print("已按原受理顺序复核 15 条合成输入。下列为当时写出的内容，时间为相对毫秒。")
    for line in lines:
        if line["kind"] == "chat":
            print("           本人问  " + line["text"].removeprefix("对话 · "))
        else:
            print(f"{line['at']:5} ms   {line['label']}  {line['text']}")
    print("唯一更正对应 R1。下午场 R2 和另一封同文的 R3 仍可查。")
    print("相对时间来自先前录制。本次未重新计时，也未调用模型。")


if __name__ == "__main__":
    run()
