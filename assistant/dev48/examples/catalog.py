"""One in-memory snapshot per authenticated source, shared by polling and notifications.

Supply the current complete table. A refresh is a host operation. The final
authorization callback never touches SQL, and receives no data from a message.
"""
from threading import Lock
from collections import defaultdict
import re
import sqlite3
import csv
from eventlab.assignments import Assignment, AssignmentInbox
from eventlab.session import Session

SCHEMA = """CREATE TABLE work (
  channel TEXT, item TEXT, revision INTEGER, principal TEXT, phase TEXT, body TEXT,
  begins INTEGER, expires INTEGER, access TEXT, PRIMARY KEY(channel,item))"""
SELECT = """SELECT channel, item, revision, principal, phase, body, begins, expires, access
 FROM work ORDER BY channel,item"""
KEY = re.compile("[a-z0-9_-]{1,64}")


class Catalog:
    """Use one writer. Retain explicit closed rows for the session, even after reassignment."""
    def __init__(self, channels, *, limit=512):
        if isinstance(channels,str) or type(limit) is not int or not 1<=limit<=10000:
            raise ValueError("请提供有限的来源列表和容量")
        self.channels=tuple(channels)
        if (not self.channels or len(set(self.channels))!=len(self.channels)
                or not all(type(k)is str and KEY.fullmatch(k)for k in self.channels)):
            raise ValueError("须绑定不同的来源代号")
        self._lock=Lock()
        self._loading=Lock()
        self._view=None
        self._known={}
        self._conflict=set()
        self.limit=limit

    def update(self, db):
        """Only committed rows. Deny reads throughout a refresh and after any failure."""
        def rows():
            if db.in_transaction:raise ValueError("请先完成数据库事务")
            yield from db.execute(SELECT)
        return self._publish(rows())

    def update_tsv(self, stream):
        """Consume one complete trusted UTF-8 text export; never an email body or partial delta."""
        def rows():
            table = csv.reader(stream, delimiter="\t", strict=True)
            if next(table, None) != ["queue","slot","revision","owner","stage","body","from_ms","to_ms","access"]:
                raise ValueError("请确认导出字段及顺序")
            # The sender authenticates users. Missing permissions stay absent.
            phases = {"queued":"waiting","ready":"active","finished":"done","removed":"cancelled"}
            for fields in table:
                if len(fields)!=9 or fields[4] not in phases:
                    raise ValueError("导出列数或状态有误")
                name, key, version, user, state, body, begin, end, flags = fields
                if not all(re.fullmatch("[0-9]{1,18}", v) for v in (version, begin, end or "0")):
                    raise ValueError("来源版本与生效起止须用毫秒整数")
                yield name, key, int(version), user or None, phases[state], body, int(begin), int(end) if end else None, flags
        return self._publish(rows())

    def _publish(self, rows):
        with self._loading:
            with self._lock:self._view=None
            snapshot={}
            keys=defaultdict(list)
            for channel,key,rev,who,state,text,begin,expire,access in rows:
                if (channel not in self.channels or type(key)is not str or not KEY.fullmatch(key)
                        or type(access)is not str or not re.fullmatch("r?p?i?",access)):
                    raise ValueError("来源、件号或权限字段不符合绑定")
                idx=channel,key
                if idx in snapshot or len(snapshot)>=self.limit:
                    raise ValueError("同号多条或超过会话容量")
                item=Assignment(rev,who,state,text,begin,expire,"r"in access,"p"in access,"i"in access)
                prior=self._known.get(idx)
                if prior is not None:
                    if rev<prior.revision:
                        raise ValueError("版本回退")
                    if rev==prior.revision and (item!=prior or idx in self._conflict):
                        self._conflict.add(idx)
                        raise ValueError("同版内容冲突，请升版")
                snapshot[idx]=item
                keys[channel].append(key)
            if self._known.keys()-snapshot.keys():
                raise ValueError("记录消失，请保留带新版本的明确结单")
            self._known=snapshot
            self._conflict.clear()
            with self._lock:self._view=snapshot
            return {key:tuple(keys[key])for key in self.channels}

    def current(self, channel, key):
        with self._lock:
            if self._view is None:raise ValueError("无可信快照")
            return self._view[channel,key]

    def inbox(self, person, *, factory=AssignmentInbox, **options):
        def reader(channel):
            return lambda key:self.current(channel,key)
        return factory(person,{c:reader(c) for c in self.channels},**options)


def demo():
    db=sqlite3.connect(":memory:")
    try:
        with db:
            db.execute(SCHEMA)
            db.execute("INSERT INTO work VALUES (?,?,?,?,?,?,?,?,?)",
                ("studio","kit",1,"lamp","active","轮到你试装小灯。",0,None,"rpi"))
        stock=Catalog(["studio"])
        keys=stock.update(db)
        box=stock.inbox("lamp")
        port=box.tasks("studio")
        port.notify("kit")
        if port.refresh(keys["studio"])[0].result!="unchanged":raise RuntimeError("补读版本不一致")
        box.close()
        app=Session(box,track_mail=True,method="focus")
        result=app.run(None,max_calls=0)
        if result["alerts"]!=1:raise RuntimeError("应只有一次提醒")
        print("同一件经过通知和补读，只交付了一次。")
    finally:db.close()

if __name__=="__main__":demo()
