"""单探头文本适配。默认读标准输入至 EOF，--demo hot 或 --demo retry 使用合成样本。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("字段重复")
    return fields


def post_readings(inbox, stream, *, start_ms=None, limit=256):
    """逐行提交，不关闭调用方的收件箱。只有合成回放才传 start_ms。"""
    if type(limit) is not int or not 1 <= limit <= 256:
        raise ValueError("行数上限应在 1 至 256 之间")
    if start_ms is not None and (type(start_ms) is not int or start_ms < 0):
        raise ValueError("合成起点应为非负整数毫秒")
    count = 0
    while line := stream.readline(257):
        if count == limit or len(line) > 256:
            raise ValueError(f"第 {count + 1} 行超出行数或长度限制")
        try:
            row = json.loads(line, object_pairs_hook=_unique)
            if not isinstance(row, dict) or row.keys() != {"seq", "sample_ms", "celsius"}:
                raise ValueError("只接受 seq、sample_ms 和 celsius")
            seq, stamp, value = row["seq"], row["sample_ms"], row["celsius"]
            latest = inbox.clock() if start_ms is None else count * 40
            if type(seq) is not int or not 1 <= seq <= 2**31 - 1:
                raise ValueError("序号应为正的 32 位有符号整数")
            if type(stamp) is not int or not 0 <= stamp <= latest:
                raise ValueError("采样时刻须为本轮已经过的整数毫秒")
            if type(value) not in (int, float) or not -100 <= value <= 200:
                raise ValueError("超出本例的数值范围 -100 至 200 ℃")
        except ValueError as error:
            raise ValueError(f"第 {count + 1} 行无效，{error}") from None
        if start_ms is not None:
            # 模拟的是投递节奏。重投仍携带原样本的序号和采样时刻。
            while (remaining := start_ms + latest - inbox.clock()) > 0:
                time.sleep(remaining / 1000)
            stamp += start_ms
        inbox.post("probe", "case", seq, str(value), issued=stamp)
        count += 1
    if not count:
        raise ValueError("未收到读数")
    return count


def main():
    from eventlab.ingress import LiveInbox
    from .session import Session

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", choices=("hot", "retry"))
    args = parser.parse_args()
    box = LiveInbox()
    engine = Session(box)
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(box.run, None, engine, max_calls=0)
        try:
            if args.demo:
                with (Path(__file__).with_name("samples") / (args.demo + ".jsonl")).open(encoding="utf-8") as stream:
                    count = post_readings(box, stream, start_ms=box.clock() + 40)
            else:
                count = post_readings(box, sys.stdin)
        finally:
            box.close()
        result = running.result()
    if not result["ingress"]["complete"] or result["ingress"]["consumed"] != count:
        raise RuntimeError("收件未完成")
    last = engine.state.latest.get(("probe", "case"))
    retries = sum(kind == "probe" and text.startswith("重复投递") for _, kind, text in result["log"])
    print(f"接收 {count} 条，重复投递 {retries} 条，提醒 {len(result['notifications'])} 次。")
    print(f"最后采样 {last.issued} ms，{last.value} ℃。" if last else "本轮没有有效采样。")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, OverflowError, RuntimeError) as exc:
        sys.exit(f"探头输入中止，{exc}")
