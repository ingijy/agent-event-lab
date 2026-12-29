"""A human-paced, offline black box. Each next input requires visible acknowledgement."""
from pathlib import Path
from queue import Queue, Empty
from threading import Thread
import subprocess
import sys
from time import monotonic

HERE=Path(__file__).resolve().parent

def replay(route, quote):
    log=[]
    q=Queue()
    with subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", str(HERE/"desk.py"),
                "--data", str(HERE/"harbor.json"), "--route",route],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding="utf-8") as proc:
        def listen():
            for line in proc.stdout:
                q.put(line.rstrip())
            q.put(None)
        stream=Thread(target=listen,daemon=True)
        stream.start()
        def wait(text):
            until=monotonic()+6
            while True:
                try:line=q.get(timeout=max(0.001,until-monotonic()))
                except Empty:raise AssertionError((text,log)) from None
                if line is None:
                    assert text is None, (text,log)
                    return
                log.append(line)
                if text and text in line:
                    return line

        def say(line,reply):
            proc.stdin.write(line+"\n")
            proc.stdin.flush()
            return wait(reply)
        try:
            wait("已提交第 1/3 批")
            say("关注 harbor「驳船班次」","已关注。")
            say("下一批","西一码头")
            if quote:
                offer=say("港区调度的驳船班次，今后只要编号「P26」的，别的班次别再提醒我。","替换关注")
                command="替换关注 2 1"
            else:
                say("港区调度的驳船班次以后只看P26","选词 2")
                offer=say("选词 2「P26」","替换关注")
                command="替换关注 3 1"
            assert command in offer and "追加关注" in offer and "驳船班次" in offer
            say(command,"已替换")
            state=say("关注设置","本次关注")
            assert 'harbor "P26"' in state and "驳船班次" not in state
            say("下一批","东六码头")
            say("撤销关注操作","关注设置")
            old=say("关注设置","本次关注")
            assert 'harbor "驳船班次"' in old and "P26" not in old
            say("退出",None)
            assert proc.wait(4)==0
        finally:
            proc.stdin.close()
            proc.wait(5)
            stream.join(2)
    assert sum("关注待核" in s for s in log)==2
    assert all(w not in ("\n".join(log)) for w in ("P260","P71","西七码头"))
    assert "模型请求 0 次" in log[-1]
    return log

if __name__=="__main__":
    for r in ("notify","refresh"):
        for quote in (False,True):
            log=replay(r,quote)
            print(r,"原文圈选" if not quote else "带引号",next(s for s in log if "东六码头" in s),flush=True)
