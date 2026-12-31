"""用标准输入替换探头文件。另一条独立来信是本地合成样例。"""
import sys
from concurrent.futures import ThreadPoolExecutor
from eventlab.ingress import LiveInbox
from eventlab.sensor import post_readings
from eventlab.session import Session, Source


def main():
    box = LiveInbox()
    mail = Source(box, "inbox")
    session = Session(box)
    print("origin_ns", box.origin, flush=True)  # 同机采集器据此换算 sample_ms
    failure = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(session.run, model=None, max_calls=0)
        try:
            mail.post("tray", 1, "@我 陶片已放在蓝色托盘。")
            try:
                post_readings(box, sys.stdin)
            except ValueError as exc:
                failure = str(exc)  # 不跳过坏行，不撤销已接收的样本
            box.post("chat", "local", 1, "当前探头温度是多少？")
            box.post("chat", "local", 2, "现在的提醒设置是什么？")
        finally:
            box.close()
        result = worker.result()
    print(f"接收 {result['received']} 条，提醒 {result['alerts']} 次，模型调用 {result['calls']} 次。", flush=True)
    if failure:
        sys.exit("探头输入中止，" + failure)


if __name__ == "__main__":
    main()
