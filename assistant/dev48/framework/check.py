"""Independent of any workstation. Verify actual messages, including a disk-format replay."""
from importlib.metadata import version
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
from pathlib import Path
import runpy
import sys
from eventlab import replay
from eventlab.session import OwnerInput, Session

HERE=Path(__file__).resolve().parent

def main():
    if not (__debug__ and sys.flags.isolated and sys.dont_write_bytecode):
        raise RuntimeError("run this check with -I -B")
    if version("agent-event-lab")!=replay.VERSION or replay.VERSION!="0.4.0.dev48":
        raise RuntimeError("version")
    if not Path(replay.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("installed environment required")
    app=runpy.run_path(str(HERE/"desk.py"))
    seen=[]
    for method in ("notify","refresh"):
        facts=app["load"](HERE/"sample.json")
        hub,tables=app["connect"](facts)
        owner=OwnerInput(hub)
        sent=[]
        menu=Event()
        def deliver(note):
            sent.append(note)
            if "记住问法 1 查看待办" in getattr(note,"choices",()):
                menu.set()
            return True
        session=Session(hub,receiver=deliver,work="local",capture=True,track_mail=True)
        for batch in facts["batches"][:2]:
            app["feed"](hub,tables,batch,method)
        owner.work(1,"今天被分到了什么")
        # A pre-queued guess is not consent. Wait for the actual offer at this receiver.
        with ThreadPoolExecutor(1) as workers:
            running=workers.submit(session.run,None,max_calls=0)
            try:
                assert menu.wait(4), "本人尚未收到可选择的操作"
                owner.work(2,"记住问法 1 查看待办")
                owner.work(3,"今天被分到了什么")
                owner.work(4,"忘记常用问法")
                owner.work(5,"今天被分到了什么")
            finally:
                hub.close()
            summary=running.result(timeout=5)
        events,info=replay.snapshot(session)
        assert replay.verify(events,json.loads(json.dumps(info)))==summary
        assert len([m for m in sent if m.kind=="answer" and "东门" in m.text])==2
        assert [m.answer_to for m in sent if m.label=="可直接操作"]==[1,5]
        assert summary["calls"]==summary["alerts"]==0
        seen.append([(m.kind,m.text)for m in sent])
        # Contrast the same five lines, all sent before any choice was visible.
        box,store=app["connect"](facts)
        premature=[]
        early=Session(box,receiver=lambda m:premature.append(m) is None,
                      work="local",capture=True,track_mail=True)
        for batch in facts["batches"][:2]:
            app["feed"](box,store,batch,method)
        sender=OwnerInput(box)
        for n,command in enumerate(("今天被分到了什么","记住问法 1 查看待办",
                                    "今天被分到了什么","忘记常用问法","今天被分到了什么"),1):
            sender.work(n,command)
        box.close()
        rejected=early.run(None,max_calls=0)
        assert replay.verify(*replay.snapshot(early))==rejected
        assert not [m for m in premature if m.kind=="answer"]
        assert [m.answer_to for m in premature if m.label=="可直接操作"]==[1,3,5]
        assert sum("未记住，也未读取" in m.text for m in premature)==1
        assert [m.text for m in premature if m.kind=="push"]==["事项 R1 · 请在东门核对借用单"]
    assert seen[0]==seen[1]
    print("两种来源入口实收一致。确认后可复问，清除后重新询问。提前排入的同一句未获认可。")
    run=runpy.run_path(str(HERE/"permutations.py"))["run"]
    rows=run("ael-dev48-contract")
    assert len(rows)==192
    for row in rows:
        if not row["equal"]or not row["passed"]:
            raise AssertionError(row)
    print("更换身份、业务字段、顺序和权限后的 192 种结构化条件均符合预期。")

if __name__=="__main__":main()
