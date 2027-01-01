"""Original clauses are not evidence of having dealt with the next clause."""
from eventlab import replay
from eventlab.session import Session
from eventlab.mailboxes import Mailboxes

class Flow(Mailboxes):
    def __init__(self, readable=True):
        super().__init__({"feed":lambda *a: readable},explicit_recipients=True)
        self.t=0
        self.plan=[]
    def clock(self):
        return self.t
    def pause(self, active, deadline):
        assert not active
        if self.due(self.t):
            return
        if self.plan and (deadline is None or self.plan[0][0]<=deadline):
            self.t,action=self.plan.pop(0)
            action()
        elif deadline is not None:
            self.t=max(self.t,deadline)
        else:
            self.close()

def current(text, method, copy_only=False, read=True):
    q=Flow(read)
    user=[]
    def receive(message):
        user.append([message.kind,message.at,message.text])
        return True
    app=Session(q,method,receiver=receive,capture=True,track_mail=True,window=3)
    q.plan=[(40,lambda:q.mailbox("feed").post("r",1,text,direct=True,copy_only=copy_only))]
    d=app.run(None,max_calls=0)
    assert d["calls"]==0 and replay.verify(*replay.snapshot(app))==d
    return dict(ack=user,alerts=d["alerts"])

def check():
    examples={
       "respond":(
          "门卡已归还，你不用处理。速来签收样品。",
          "消息不用回复。去给样品签个字。",
          "不用回复，十分钟内交原件。",
          "原址取消，改到东廊交接。你不用回复。",
          "仅供参考，签个字，不用回复。",
          "票据你不用再处理。水管漏了，速来。",
          "火情已核实过了，不必回复。",
          "失电已确认。你无须再处理票据。",
          "空调已核实，留意告警。你不用处理。",
          "我已归档。你负责确认下一批。",
          "登记已完成，仍需本人签收。",
          "仅供你留存，稍后来拿钥匙。"),
       "quiet":(
          "夜班已经备份了全部分镜，文件也核对过了，你这边不用再处理。",
          "本人无需处理。","表格已经归档，不用处理。","你仅需知悉。","你不需要再操作。",
          "你只是抄送。","小王全权办理，你不必到场。","文件已归还，你无需处理。",
          "你无需跟进。","发票已经交给财务，你不用再处理。",
          "手册仅供参考。","这次调换已完成，你不用再处理。")}
    out={}
    for method in ("focus","rule_first"):
        for role,samples in examples.items():
            result=[]
            for text in samples:
                r=current(text,method)
                result.append(dict(text=text,got=r,ok=(r["alerts"]==int(role=="respond"))))
            out[method+"-"+role]=result
    for case in ("denied","copy"):
        out[case]=[]
        for text in examples["respond"]:
            r=current(text,"focus",copy_only=case=="copy",read=case!="denied")
            out[case].append(dict(text=text,got=r,ok=(r["alerts"]==0)))
    return out
