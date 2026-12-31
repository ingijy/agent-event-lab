"""Local synthetic records. No network, private data or model calls."""
import base64
import copy
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import native
import audit
import progress
import guardian
import measures
import boundary

A = "10000000-0000-0000-0000-000000000000"
B = "20000000-0000-0000-0000-000000000000"
C = "30000000-0000-0000-0000-000000000000"
LEAK = "PRIVATE_INPUT_CANARY"
READY = "c"*40
T0="2025-01-01T01:00:00Z"


def line(kind,sec=0,**p):
    return (json.dumps(dict(timestamp=f"2025-01-01T01:00:{sec:02d}Z",ordinal=sec,type=kind,payload=p),
                       separators=(",",":"))+"\n").encode()


def call(x,sec,rid,n=5,thread=5,turn="one"):
    return line("token_usage_record",sec,thread_id=x,response_id=rid,turn_id=turn,
                model="gpt-5",usage=dict(input_tokens=n-2,cached_input_tokens=1,output_tokens=2,
                reasoning_output_tokens=1,total_tokens=n),thread_token_usage=dict(total_tokens=thread))


def top(x,parent=None):
    return line("session_meta",id=x,parent_thread_id=parent,base_instructions=LEAK)


def start(x,sec=1,turn="one"):
    return (line("event_msg",sec,type="task_started",turn_id=turn)+line("turn_context",sec,turn_id=turn,effort="high")
            +line("event_msg",sec,type="thread_settings_applied",thread_id=x))


class Fake(progress.Client):
    def __init__(self):
        super().__init__(dict(name="owner/example",id="12345"))
        self.slots={}
        self.allowed=True
        self.conflict=self.mismatch=self.race=False
        self.lookups=0

    def call(self,path,body=None):
        if path==self.prefix+"/git/ref/heads/"+progress.BRANCH:
            return {"ref":"refs/heads/"+progress.BRANCH,"object":{"sha":"d"*40,"type":"commit"}}
        if path==self.prefix:
            self.lookups+=1
            return dict(private=self.allowed and (not self.race or self.lookups==1),visibility="private",id=12345,full_name=self.repo)
        filename=path.split("?")[0].split("contents/")[1]
        if body is not None:
            if self.conflict:
                raise ValueError("concurrent")
            assert body["branch"]==progress.BRANCH
            assert self.slots.get(filename,{}).get("sha")==body.get("sha")
            self.writes+=1
            row=dict(content=body["content"],sha=("a" if self.writes==1 else "b")*40,type="file",
                     path=filename,encoding="base64",size=len(base64.b64decode(body["content"])))
            self.slots[filename]=row
            return dict(commit=dict(sha="d"*40),content=row)
        raw=self.slots.get(filename)
        return dict(raw,sha="e"*40) if raw and self.mismatch and "?ref="+progress.BRANCH not in path else raw


class Observer(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.home=self.root/"home"
        self.base=self.home/"sessions"
        self.base.mkdir(parents=True)
        self.scope=dict(database="state_1.sqlite",project=str(self.root),roots=dict(engine=A),since=T0)
        self.a=self.base/("rollout-date-"+A+".jsonl")
        self.b=self.base/("rollout-date-"+B+".jsonl")
        self.a.write_bytes(top(A)+start(A)+line("response_item",2,type="reasoning",content=LEAK)+
                           line("response_item",2,type="message",content=LEAK)+call(A,3,"x")+
                           line("event_msg",4,type="token_count",info=dict(total_token_usage=dict(total_tokens=5)))+
                           line("event_msg",4,type="item_completed",thread_id=A,item=dict(type="SubAgentActivity",kind="started",
                           agent_thread_id=B,model="gpt-5",reasoning_effort="high",id="start-b")))
        self.b.write_bytes(top(B,A)+top(A)+start(A)+call(A,3,"x")+line("response_item",4,type="function_call",
                          name="spawn_agent",arguments="{}",call_id="not-b")+start(B,5)+call(B,6,"y",9,9)+
                          line("event_msg",7,type="task_complete",turn_id="one",last_agent_message=LEAK))
        self.src=sqlite3.connect(self.home/self.scope["database"])
        self.addCleanup(self.src.close)
        self.src.executescript("""CREATE TABLE threads(id TEXT,rollout_path TEXT,cwd TEXT,agent_path TEXT,created_at_ms INT,tokens_used INT);
            CREATE TABLE thread_spawn_edges(parent_thread_id TEXT,child_thread_id TEXT);""")
        self.src.executemany("INSERT INTO threads VALUES(?,?,?,?,?,?)",[(A,str(self.a),str(self.root),None,1,5),
             (B,str(self.b),str(self.root/"other"),"/root/test",2,9),(C,"forbidden",str(self.root),None,3,1)])
        self.src.execute("INSERT INTO thread_spawn_edges VALUES(?,?)",(A,B))
        self.src.commit()
        self.path=self.root/"index.sqlite3"
        self.db=native.initialize(self.path)
        self.addCleanup(self.db.close)

    def scan(self):
        self.stats,nodes=native.scan(self.home,self.scope,self.db)
        view=measures.summarize(self.db,nodes,native.ms(T0))
        view["coverage"]={k:self.stats[k] for k in ("partial","missing","detached")}
        return view

    def test_local_only_incremental_return_counts(self):
        old=self.scan()
        self.assertIsNone(old["lanes"]["engine"]["local_returns"])
        def frame(uid,items):
            req=line("response_item",8,type="custom_tool_call",name="exec",call_id=uid)
            res=line("response_item",9,type="custom_tool_call_output",call_id=uid,output=items)
            return req+res+res
        with self.a.open("ab") as f:
            f.write(frame("long",[dict(type="input_text",text="Warning: truncated output "+LEAK*530)]))
            f.write(frame("big","x"*270000))
        with self.b.open("ab") as f:
            f.write(frame("pic",[dict(type="input_image",image_url=LEAK)]*2))
        now=self.scan()
        stats=now["lanes"]["engine"]["local_returns"]
        lead=stats["lead"]
        self.assertEqual((lead["frames"],lead["large_text"],lead["truncated"],lead["text_unknown"]),(2,1,1,1))
        self.assertEqual((stats["children"]["images"],stats["children"]["with_images"]),(2,1))
        self.assertEqual(self.scan(),now)
        self.assertEqual(self.stats["bytes"],0)
        self.assertNotIn(LEAK.encode(),self.path.read_bytes())
        second=copy.deepcopy(now)
        second["lanes"]["engine"].pop("local_returns")
        self.assertEqual(progress.compact(now,"engine",READY),progress.compact(second,"engine",READY))

    def test_scope_resume_and_fork(self):
        first=self.scan()
        a=first["lanes"]["engine"]
        self.assertEqual((a["children"],a["all"]["calls"],a["all"]["total"]),(1,2,14))
        self.assertEqual(a["all"]["cached"],2)
        self.assertEqual(a["agents"][1]["tool_requests"],0)
        self.assertEqual(a["agents"][1]["turns"][0]["status"],"completed")
        self.assertEqual(a["agents"][1]["effort"]["high"]["total"],9)
        self.assertEqual(a["quality"]["foreign"],1)
        self.assertNotIn(LEAK.encode(),self.path.read_bytes())
        self.assertEqual(self.scan(), first)
        self.assertEqual(self.stats["bytes"],0)
        with self.a.open("ab") as f:
            f.write(call(A,3,"x")+start(A,8,"new")+call(A,9,"z",6,11,"new"))
        changed=self.scan()["lanes"]["engine"]
        self.assertEqual(changed["all"]["total"],20)
        self.assertEqual(changed["quality"]["dup_usage"],1)
        self.assertEqual(self.stats["streams"],1)

    def test_atomic_collision_and_unterminated_tail(self):
        self.scan()
        inc=call(A,8,"new",8,13)
        with self.a.open("ab") as f:f.write(inc[:62])
        partial=self.scan()
        self.assertEqual(partial["coverage"]["partial"],1)
        with self.assertRaises(ValueError):progress.publish(Fake(),partial,"engine",READY)
        with self.a.open("ab") as f:f.write(inc[62:])
        self.assertEqual(self.scan()["lanes"]["engine"]["all"]["total"],22)
        with self.a.open("ab") as f:f.write(call(A,9,"new",9,14))
        with self.assertRaises(ValueError):self.scan()
        self.assertEqual(self.db.execute("SELECT SUM(total) FROM usage").fetchone()[0],22)

    def test_rotation_truncation_and_restart(self):
        self.scan()
        old=self.a.read_bytes()
        self.a.write_bytes(top(A))
        with self.assertRaises(ValueError):self.scan()
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM usage").fetchone()[0],2)
        self.a.write_bytes(old+call(A,8,"more",5,10))
        new=self.home/"archived_sessions"/self.a.name
        new.parent.mkdir()
        new.write_bytes(self.a.read_bytes())
        self.src.execute("UPDATE threads SET rollout_path=? WHERE id=?",(str(new),A))
        self.src.commit()
        self.db.close()
        self.db=native.initialize(self.path)
        self.addCleanup(self.db.close)
        self.assertEqual(self.scan()["lanes"]["engine"]["all"]["total"],19)
        self.assertEqual(self.stats["rotations"],1)

    def test_rollback_before_commit(self):
        first=self.scan()
        with self.a.open("ab") as f:f.write(call(A,9,"z",5,10))
        with patch.object(native,"marker",side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):self.scan()
        self.assertEqual(self.db.execute("SELECT sum(total) FROM usage").fetchone()[0],14)
        self.assertEqual(self.scan()["lanes"]["engine"]["all"]["total"],19)

    def test_bad_identity_or_wrong_scope(self):
        self.b.write_bytes(top(B,C))
        with self.assertRaises(ValueError):self.scan()
        self.assertFalse(self.db.execute("SELECT * FROM usage").fetchall())
        self.scope["project"]=str(self.home)
        with self.assertRaises(ValueError):self.scan()

    def test_missing_is_unknown_not_zero(self):
        self.b.write_bytes(top(B,A)+start(B))
        data=self.scan()
        self.assertIsNone(data["lanes"]["engine"]["agents"][1]["usage"]["total"])
        self.assertNotEqual(data["lanes"]["engine"]["meter"]["with_usage"],2)
        self.assertEqual(progress.compact(data,"engine",READY)["coverage"]["no_detail"],1)
        self.assertEqual(progress.publish(Fake(),data,"engine",READY)["status"],"verified")

    def test_change_same_total_on_rotation_is_held(self):
        self.scan()
        new=self.home/"archived_sessions"/self.a.name
        new.parent.mkdir()
        new.write_bytes(self.a.read_bytes().replace(b'gpt-5',b'gpt-6'))
        self.src.execute("UPDATE threads SET rollout_path=? WHERE id=?",(str(new),A))
        self.src.commit()
        with self.assertRaises(ValueError):self.scan()
        self.assertEqual(self.db.execute("SELECT DISTINCT model FROM usage").fetchall(),[("gpt-5",)])

    def test_separate_reviews_and_cached_preferences(self):
        v=self.scan()
        p=dict(role="engine",release=READY,ready="f"*40,observed="a"*40,
               status="ready_next_task",program_status="review_required")
        row=progress.compact(v,"engine",READY,program="unchanged",preference=p)
        self.assertEqual(row["management"]["observer_release"],"unchanged")
        self.assertEqual(row["management"]["coordination_review"]["program_status"],"review_required")
        self.assertEqual(row,progress.compact(v,"engine",READY,program="unchanged",preference=dict(p,status="cached")))
        self.assertIsNone(row["management"]["role_adopted_collector"])
        self.assertEqual(row["context_levels"]["high"]["total"],14)
        with self.assertRaises(ValueError):progress.compact(v,"engine",READY,preference=dict(p,role="review"))

    def test_token_counter_gap_and_compaction(self):
        with self.a.open("ab") as f:
            f.write(call(A,5,"compact",7,12)+line("compacted",6,message=LEAK))
        view=self.scan()
        self.assertEqual(view["lanes"]["engine"]["meter"]["linked_tokens"],7)
        self.assertEqual(view["lanes"]["engine"]["meter"]["reconciled"],1)
        with self.a.open("ab") as f:f.write(call(A,7,"broken",7,99))
        with self.assertRaises(ValueError):progress.publish(Fake(),self.scan(),"engine",READY)

    def test_publish_redaction_privacy_race_noop(self):
        f=Fake()
        v=self.scan()
        v["lanes"]["engine"]["prompt"]=LEAK
        self.assertEqual(progress.publish(f,v,"engine",READY)["status"],"verified")
        self.assertEqual(progress.publish(f,v,"engine",READY)["status"],"unchanged")
        self.assertEqual(f.writes,1)
        msg=base64.b64decode(next(iter(f.slots.values()))["content"])
        self.assertNotIn(LEAK.encode(),msg)
        self.assertNotIn(A.encode(),msg)
        f=Fake()
        f.race=True
        with self.assertRaises(ValueError):progress.publish(f,v,"engine",READY)
        self.assertEqual(f.writes,0)
        f.allowed=False
        with self.assertRaises(ValueError):progress.publish(f,v,"engine",READY)
        f=Fake()
        f.conflict=True
        with self.assertRaises(ValueError):progress.publish(f,v,"engine",READY)
        f=Fake()
        f.mismatch=True
        with self.assertRaises(ValueError):progress.publish(f,v,"engine",READY)

    def test_observed_role_requires_root_two_phases_same_release_no_echo(self):
        from test_audit import SYNC
        def event(op,sec,*,rev=READY,role="engine",thread=A,cmdprefix="",cwd=None,code=0):
            data=dict(SYNC,base=READY,scope="preferences_only") if op=="check" else dict(status="verified")
            out=json.dumps(dict(data,collector=rev,role=role))
            cmd=cmdprefix+"python -I -B -S -X utf8 guardian.py "+op+" --root . --role "+role
            return line("event_msg",sec,type="item_completed",thread_id=thread,item=dict(type="CommandExecution",
                        id="synthetic-"+str(sec),command=["powershell.exe","-Command",cmd],exit_code=code,
                        cwd=str(cwd or self.root),aggregated_output=out))
        def extend(*events):
            with self.a.open("ab") as f:
                f.write(b"".join(events))
            return progress.compact(self.scan(),"engine",READY)["management"]
        with patch.object(native,"ROOT",self.root/"versions"/READY):
            with self.b.open("ab") as f:f.write(event("check",8,thread=B)+event("stage",9,thread=B))
            r=extend(event("stage",8),event("check",9,cmdprefix="echo "),event("check",10,cwd=self.home),
                     event("check",11,code=1),event("check",12,role="review"),event("stage",13))
            self.assertIsNone(r["role_check_at"])
            self.assertIsNone(r["role_adopted_collector"])
            r=extend(event("check",14),event("stage",15,rev="d"*40),event("stage",16,code=2))
            self.assertIsNotNone(r["role_check_at"])
            self.assertIsNone(r["role_adopted_collector"])
            r=extend(event("stage",17))
            self.assertEqual(r["role_adopted_collector"],READY)
            self.assertEqual(r["role_use_pair"]["ready"],SYNC["ready"])
            self.assertIsNone(r["tickets"])
            self.assertIsNone(progress.compact(self.scan(),"engine","d"*40)["management"]["role_adopted_collector"])

    def test_observer_accepts_only_installation_file_uri(self):
        # The desktop records the execution cwd as a file URI even on Windows.
        from test_audit import SYNC
        install=self.root/"管理 folder"
        uri=install.as_uri()
        def record(sec,op,directory):
            data=dict(SYNC,base=READY,scope="preferences_only") if op=="check" else dict(status="cached")
            output=json.dumps(dict(data,collector=READY,role="engine"))+"\r\n"
            cmd=f"python -I -B -S -X utf8 guardian.py {op} --root . --role engine"
            return line("event_msg",sec,type="item_completed",thread_id=A,item=dict(type="CommandExecution",
                        id="desktop-"+str(sec),command=["pwsh.exe","-Command",cmd],exit_code=0,status="completed",
                        cwd=directory,aggregated_output=output))
        def add(*events):
            with self.a.open("ab") as f:
                f.write(b"".join(events))
            return progress.compact(self.scan(),"engine",READY)["management"]
        with patch.object(native,"ROOT",install/"versions"/READY):
            bad=[self.root.as_uri(),uri+"/other",uri+"?a",uri+"#b",uri.replace("file:///","file://other/")]
            self.assertIsNone(add(*(record(10+j,"check",p) for j,p in enumerate(bad)))["role_check_at"])
            r=add(record(20,"check",uri),record(21,"stage",uri+"/other"))
            self.assertIsNotNone(r["role_check_at"])
            self.assertIsNone(r["role_use_pair"])
            r=add(record(22,"stage",uri))
            self.assertEqual(r["role_adopted_collector"],READY)
            self.assertEqual(r["role_use_pair"]["ready"],SYNC["ready"])

    def test_earlier_and_malformed_observations_rejected(self):
        f=Fake()
        v=self.scan()
        progress.publish(f,v,"engine",READY)
        with self.a.open("ab") as file:file.write(call(A,9,"more",7,12))
        progress.publish(f,self.scan(),"engine",READY)
        with self.assertRaises(ValueError):progress.publish(f,v,"engine",READY)
        v["lanes"]["engine"]["hints"]["multi_actor"]=True
        with self.assertRaises(ValueError):progress.compact(v,"engine",READY)

    def test_same_activity_requires_known_previous_management_decision(self):
        f=Fake()
        v=self.scan()
        progress.publish(f,v,"engine",READY)
        prior=audit.fingerprint(progress.compact(v,"engine",READY))
        with self.assertRaises(ValueError):
            progress.publish(f,v,"engine",READY,program="review_required")
        self.assertEqual(progress.publish(f,v,"engine",READY,program="review_required",previous_hash=prior)["status"],"verified")
        with self.assertRaises(ValueError):
            progress.publish(f,v,"engine",READY,program="unchanged",previous_hash=prior)

    def send(self, client, rev):
        view=self.scan()
        packed=progress.compact(view,"engine",rev)
        with patch.object(progress,"Client",return_value=client):
            return boundary.deliver(self.root,self.root,"engine",view,rev,packed,{},"unknown")

    def test_pending_write_can_recover_before_next_distinct_update(self):
        client=Fake()
        (self.root/"target.json").write_bytes(b"{}")
        self.assertEqual(self.send(client,READY),0)
        receipt=self.root/"delivery.json"
        first=audit.decode(receipt.read_bytes())
        client.mismatch=True
        with self.assertRaises(ValueError):self.send(client,"b"*40)
        self.assertEqual(client.writes,2)
        pending=audit.decode(receipt.read_bytes())
        self.assertEqual(pending["status"],"pending")
        self.assertEqual(pending["confirmed"]["commit"],first["commit"])
        self.assertEqual(self.send(client,"b"*40),1)
        client.mismatch=False
        self.assertEqual(self.send(client,"f"*40),0)
        self.assertEqual(client.writes,3)
        self.assertEqual(audit.decode(receipt.read_bytes())["previous_hash"],pending["data_hash"])
        self.assertEqual(self.send(client,"f"*40),0)
        self.assertEqual(client.writes,3)

    def test_disconnect_during_put_and_foreign_writer(self):
        f=Fake()
        (self.root/"target.json").write_bytes(b"{}")
        self.send(f,READY)
        put=f.call
        def disconnect(path,body=None):
            result=put(path,body)
            if body:raise OSError("response lost")
            return result
        with patch.object(f,"call",side_effect=disconnect):
            with self.assertRaises(OSError):self.send(f,"d"*40)
        saved=(self.root/"delivery.json").read_bytes()
        name="management/engine.metrics.json"
        original=f.slots[name]
        # Another writer with the same observer id but a different submission time.
        doc=audit.decode(base64.b64decode(original["content"]))
        doc["sent_at"]=T0
        f.slots[name]=dict(original,content=base64.b64encode(audit.canonical(doc).encode()).decode())
        with self.assertRaises(ValueError):self.send(f,"e"*40)
        self.assertEqual(f.writes,2)
        self.assertEqual((self.root/"delivery.json").read_bytes(),saved)
        f.slots[name]=original
        self.assertEqual(self.send(f,"e"*40),0)
        self.assertEqual(f.writes,3)

    def test_failed_before_put_preserves_previous_and_cannot_recreate_missing_remote(self):
        f=Fake()
        (self.root/"target.json").write_bytes(b"{}")
        self.send(f,READY)
        f.conflict=True
        with self.assertRaises(ValueError):self.send(f,"d"*40)
        f.conflict=False
        self.assertEqual(self.send(f,"e"*40),0)
        self.assertEqual(f.writes,2)
        f.slots.clear()
        with self.assertRaises(ValueError):self.send(f,"f"*40)
        self.assertEqual(f.writes,2)

    def test_guard_before_reading_any_role_snapshot(self):
        folder=self.root/"engine"
        folder.mkdir()
        (folder/"local.json").write_text(json.dumps(dict(role="engine",scope=self.scope)))
        lock=sqlite3.connect(folder/"writer.sqlite3")
        try:
            lock.execute("BEGIN IMMEDIATE")
            with patch.object(boundary,"update",side_effect=AssertionError("read before lock")):
                for op in ("stage","preview","check"):
                    with self.assertRaises(sqlite3.OperationalError):
                        boundary.execute(self.root,op,"engine","current",False)
        finally:lock.close()

    def test_check_failure_cannot_reuse_last_valid_status(self):
        root=self.root/"engine"
        root.mkdir()
        release="c"*40
        (root/"local.json").write_text(json.dumps(dict(role="engine",scope=self.scope)))
        original=dict(ready="a"*40,role="engine",program_status="unchanged",status="cached",release=release)
        native.save(root/"preferences.json",original)
        with patch.object(boundary,"HERE",self.root/release):
            self.assertEqual(boundary.execute(self.root,"check","engine","current",False),2)
        data,_=boundary.report(root,self.scan(),"engine",release,{},"unknown")
        cfg=data["management"]["coordination_review"]
        self.assertEqual((cfg["ready"],cfg["program_status"],cfg["read"]),("a"*40,"local_error","keep_previous"))

    def test_structured_success_takes_priority_over_failure_words_in_names(self):
        with self.a.open("ab") as f:
            for j,body in enumerate(['{"task_name":"/root/error_analysis"}','{"task_name":"/root/failed_limit"}',
                    '{"task_name":"/root/already_done"}',"Agent spawn failed: agent thread limit reached",
                    "agent name "+chr(96)+"demo"+chr(96)+" already exists","unknown error annotation"]):
                f.write(line("response_item",7,type="function_call",name="spawn_agent",arguments="{}",call_id=str(j)))
                f.write(line("response_item",8,type="function_call_output",call_id=str(j),output=body))
        data=self.scan()["lanes"]["engine"]["dispatch"]["spawn_agent"]
        self.assertEqual(data["states"],dict(created=3,limit=1,rejected=1,returned=1))

    def test_inherited_settings_short_child_turn_without_response(self):
        self.b.write_bytes(top(B,A)+top(A)+start(A)+start(B,5,"short")+
                           line("event_msg",6,type="turn_aborted",turn_id="short"))
        row=self.scan()["lanes"]["engine"]["agents"][1]
        self.assertEqual(len(row["turns"]),1)
        self.assertEqual(row["turns"][0]["status"],"aborted")
        self.assertEqual(row["usage"]["calls"],0)
        self.assertIsNone(row["usage"]["total"])

    def test_recent_workers_are_counted_by_creation_not_reuse(self):
        ts=native.ms(T0)
        self.src.execute("UPDATE threads SET created_at_ms=? WHERE id=?",(ts+4200,B))
        self.src.commit()
        report=progress.compact(self.scan(),"engine",READY)
        self.assertEqual(report["recent_workers"]["linked"],1)
        self.assertEqual(report["recent_workers"]["last_hours"],6)
        with self.b.open("ab") as f:
            f.write(start(B,8,"second")+call(B,9,"next",5,14,"second").replace(b"01:00:09",b"07:00:09"))
        row=progress.compact(self.scan(),"engine",READY)
        self.assertEqual(row["recent_workers"]["linked"],0)
        self.assertEqual(row["dispatch"]["linked"],1)

    def test_live_ledger_readonly_and_role_conflict(self):
        from test_audit import STATE,TICKET,SYNC
        path=self.root/"t.db"
        audit.observe(path,"engine","begin",dict(ticket=TICKET,sync=SYNC,state=STATE))
        old=path.read_bytes()
        record=progress.read_tickets(path,"engine")
        self.assertEqual(record["open"],1)
        self.assertEqual(record["observed_report"],0)
        with self.assertRaises(ValueError):progress.read_tickets(path,"review")
        self.assertEqual(old,path.read_bytes())

    def revision_case(self):
        layout=dict(pattern=r"sample-(?P<version>1\.0\.0\.dev(?P<n>\d+))(?P<revision>r\d+)?\.zip",
                    bind="bind",result="{slot}",log="{slot}.log",delivery="done",
                    revised=dict(bind="{revision}/bind",result="{revision}/{slot}",
                                 log="{revision}/{slot}.log",delivery="{revision}/done"))
        def prepare(tag,exit_code):
            folder=self.root/tag
            folder.mkdir(exist_ok=True)
            item=self.root/("sample-1.0.0.dev2"+tag+".zip")
            item.write_bytes(("fixture"+tag).encode())
            archive=progress.sha(item)
            (folder/"bind").write_text(json.dumps(dict(archive=archive,at=T0,rules=dict(role="engine",ready=READY))))
            records=[]
            for slot in "ab":
                log=folder/(slot+".log")
                log.write_text(tag+slot)
                row=dict(archive=archive,slot=slot,started=T0,finished=T0,log=progress.sha(log),code=exit_code)
                records.append(row)
                (folder/slot).write_text(json.dumps(row))
            if not exit_code:
                (folder/"done").write_text(json.dumps(dict(archive=archive,deliveries=records,
                                                          result="local verified",at=T0)))
            return item
        return layout,prepare

    def test_revision_is_distinct_even_if_old_package_is_touched(self):
        layout,prepare=self.revision_case()
        base=prepare("",1)
        cache=self.root/"cache"
        self.assertEqual(progress.current_product(self.root,layout,cache)["result"],"failed")
        item=prepare("r1",0)
        os.utime(base,(base.stat().st_atime,item.stat().st_mtime+60))
        row=progress.current_product(self.root,layout,cache)
        self.assertEqual(row["archive"],progress.sha(item)[:16])
        self.assertEqual((row["version"],row["passed"],row["direct_links"]),("1.0.0.dev2",2,2))
        self.assertIsNotNone(row["delivered"])
        self.assertEqual(progress.evidence(self.root,layout,base)["passed"],0)
        self.assertEqual(progress.current_product(self.root,layout,cache)["passed"],2)
        next_item=prepare("r10",0)
        prepare("r2",1)
        self.assertEqual(progress.current_product(self.root,layout,cache)["archive"],progress.sha(next_item)[:16])

    def test_revision_cannot_reuse_prior_success(self):
        layout,prepare=self.revision_case()
        prepare("",0)
        item=self.root/"sample-1.0.0.dev2r1.zip"
        item.write_bytes(b"other")
        row=progress.current_product(self.root,layout)
        self.assertEqual((row["result"],row["passed"],row["delivered"]),("unbound",None,None))
        prepare("r1",1)
        self.assertEqual(progress.current_product(self.root,layout)["result"],"failed")
        for old in (True,False):
            receipt=self.root/"r1/a"
            data=audit.decode((self.root/"a").read_bytes())
            data["log"]=progress.sha(self.root/"r1/a.log")
            if not old:
                data.pop("archive")
            receipt.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                progress.current_product(self.root,layout)

    def test_revision_requires_separate_safe_paths(self):
        layout,prepare=self.revision_case()
        prepare("r1",0)
        for key in ("bind","delivery","result","log"):
            for bad in (layout[key],"../{revision}/untrusted"):
                cfg=copy.deepcopy(layout)
                cfg["revised"][key]=bad
                with self.assertRaises(ValueError):
                    progress.current_product(self.root,cfg)
        layout.pop("revised")
        with self.assertRaises(ValueError):
            progress.current_product(self.root,layout)
        prepare("r0",0)
        with self.assertRaisesRegex(ValueError,"invalid revision"):
            progress.current_product(self.root,layout)

    def test_build_change_cannot_inherit_success(self):
        folder=self.root/"sample"
        folder.mkdir()
        layout=dict(pattern=r"sample-(?P<version>1\.0\.0\.dev(?P<n>\d+))\.zip",bind="bind",result="{slot}",log="{slot}.log")
        zipfile=folder/"sample-1.0.0.dev2.zip"
        zipfile.write_bytes(b"sample")
        bind=dict(archive=progress.sha(zipfile),at=T0,rules=dict(role="engine",ready=READY))
        (folder/"bind").write_text(json.dumps(bind))
        for slot in "ab":
            log=folder/(slot+".log")
            log.write_text(LEAK)
            (folder/slot).write_text(json.dumps(dict(slot=slot,started=T0,finished=T0,log=progress.sha(log),code=0)))
        row=progress.current_product(folder,layout)
        self.assertEqual(row["result"],"checks_passed")
        self.assertIsNone(row["delivered"])
        self.assertEqual(row["direct_links"],0)
        layout["delivery"]="done"
        receipt=dict(archive=bind["archive"],deliveries=[audit.decode((folder/s).read_bytes()) for s in "ab"],
                     result="local verified",at=T0)
        (folder/"done").write_text(json.dumps(receipt))
        self.assertIsNotNone(progress.current_product(folder,layout)["delivered"])
        (folder/"done").write_text(json.dumps(dict(receipt,archive="f"*64)))
        with self.assertRaises(ValueError):progress.current_product(folder,layout)
        layout.pop("delivery")
        (folder/"a.log").write_text("other")
        with self.assertRaises(ValueError):progress.current_product(folder,layout)
        zipfile.write_bytes(b"modified")
        row=progress.current_product(folder,layout)
        self.assertEqual((row["result"],row["passed"]),("unbound",None))


class Releases(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.db=guardian.store(self.root)
        self.addCleanup(self.db.close)
        self.tip="b"*40
        self.blobs={name:b"raise RuntimeError('stage only')\n" for name in guardian.MODULES}
        self.manifest=guardian.manifest(self.blobs)

    def fake(self,path):
        if path.startswith("/branches/"):
            return dict(name=guardian.BRANCH,commit=dict(sha=self.tip))
        name=path.split("?")[0].split("/")[-1]
        raw=self.manifest if name=="release.json" else self.blobs[name]
        return dict(type="file",encoding="base64",path="audit/"+name,size=len(raw),content=base64.b64encode(raw).decode())

    def approve(self,previous):
        proof=dict(reviewed=True,checks_passed=True,manifest=guardian.sha(self.manifest),
                   commit=self.tip,protocol=guardian.SPEC,test_digest="1"*64)
        return guardian.switch(self.root,self.db,previous,proof)

    def test_no_activation_before_local_review_and_rollback(self):
        self.assertEqual(guardian.discover(self.root,self.db,self.fake)["status"],"review_required")
        with self.assertRaises(ValueError):guardian.selected(self.root,self.db)
        old=self.approve(None)
        self.tip="f"*40
        self.blobs["policy.py"]+=b"# version two\n"
        self.manifest=guardian.manifest(self.blobs)
        self.assertEqual(guardian.discover(self.root,self.db,self.fake,True)["status"],"review_required")
        self.assertEqual(guardian.selected(self.root,self.db)[0].name,old)
        with self.assertRaises(ValueError):self.approve(None)
        self.approve(old)
        (self.root/self.tip/"policy.py").write_bytes(b"edited")
        self.assertTrue(guardian.selected(self.root,self.db)[1])
        self.assertEqual(guardian.switch(self.root,self.db,self.tip),old)

    def test_invalid_digest_incompatible_and_offline_preserve_approved(self):
        guardian.discover(self.root,self.db,self.fake)
        old=self.approve(None)
        self.tip="e"*40
        initial=self.manifest
        self.manifest=initial.replace(b'"local_api": 1',b'"local_api": 2')
        self.assertEqual(guardian.discover(self.root,self.db,self.fake,True)["status"],"incompatible")
        self.manifest=initial
        self.blobs["audit.py"]=b"mismatch"
        self.assertEqual(guardian.discover(self.root,self.db,self.fake,True)["status"],"invalid")
        def offline(_):
            raise OSError()
        self.assertEqual(guardian.discover(self.root,self.db,offline,True)["status"],"unavailable")
        self.assertEqual(guardian.selected(self.root,self.db)[0].name,old)

    def test_same_program_at_later_document_commit_keeps_pin(self):
        guardian.discover(self.root,self.db,self.fake)
        old=self.approve(None)
        self.tip="f"*40
        self.assertEqual(guardian.discover(self.root,self.db,self.fake,True)["status"],"current")
        self.assertEqual(guardian.selected(self.root,self.db)[0].name,old)
        self.assertFalse((self.root/self.tip).exists())

    def test_capacity(self):
        folder=self.root/"versions"
        folder.mkdir()
        backup=self.root/"previous"
        backup.mkdir()
        db=guardian.store(folder)
        self.addCleanup(db.close)
        with db:
            for n in range(1,13):
                p=folder/f"{n:040x}"
                p.mkdir()
                for name,data in self.blobs.items():
                    (p/name).write_bytes(data)
                (p/"release.json").write_bytes(self.manifest)
            keys=[f"{n:040x}" for n in range(1,13)]
            db.execute("INSERT INTO approvals VALUES(?,?,?)",(keys[0],"a"*64,"b"*64))
            db.execute("INSERT INTO switches VALUES(1,?,?,0)",(keys[1],keys[2]))
            db.commit()
            (folder/keys[3]/"extra").touch()
            (folder/keys[4]/"audit.py").write_bytes(b"changed")
            def run():
                return guardian.discover(folder,db,self.fake,True)["status"]
            self.assertEqual(run(),"invalid")
            (backup/"auto-archive-v1").write_bytes(b"enabled")
            (self.root/"STOP").touch()
            self.assertEqual(run(),"invalid")
            (self.root/"STOP").unlink()
            self.assertEqual(run(),"review_required")
            self.assertEqual(guardian.active(db),tuple(keys[1:3]))
            self.assertTrue(all((folder/k).exists() for k in keys[:5]))
            self.assertEqual(sum(p.is_dir() for p in folder.iterdir()),10)
            receipts=list(backup.glob("*/original"))
            self.assertEqual(len(receipts),3)
            (folder/self.tip).rename(self.root/"staged")
            for original in receipts:
                dest=folder/original.parent.name[:40]
                self.assertFalse(dest.exists())
                guardian.check(original.parent/"copy",guardian.sha(self.manifest))
                original.rename(dest)
                guardian.check(dest,guardian.sha(self.manifest))

    def full_history(self):
        folder=self.root/"versions"
        backup=self.root/"previous"
        backup.mkdir()
        db=guardian.store(folder)
        self.addCleanup(db.close)
        self.root,self.db=folder,db
        previous=None
        for n in range(1,13):
            self.tip=f"{n:040x}"
            self.blobs["policy.py"]+=b"# approved revision\n"
            self.manifest=guardian.manifest(self.blobs)
            self.assertEqual(guardian.discover(folder,db,self.fake,True)["status"],"review_required")
            previous=self.approve(previous)
        flag=backup/"auto-archive-v1"
        flag.write_bytes(b"enabled")
        self.blobs["policy.py"]+=b"# candidate\n"
        self.manifest=guardian.manifest(self.blobs)
        self.tip="d"*40
        return flag

    def test_approved_history_leaves_room_for_review_and_rollback(self):
        flag=self.full_history()
        folder,db=self.root,self.db
        active=guardian.active(db)
        history=dict(db.execute("SELECT id,manifest FROM approvals"))
        self.assertEqual(len(history),12)
        def poll():
            return guardian.discover(folder,db,self.fake,True)["status"]
        self.assertEqual(poll(),"review_required")
        self.assertEqual(poll(),"review_required")
        self.assertEqual(guardian.active(db),active)
        self.assertEqual(dict(db.execute("SELECT id,manifest FROM approvals")),history)
        self.assertEqual(guardian.selected(folder,db),(folder/active[0],False))
        first=self.approve(active[0])
        self.tip="e"*40
        self.blobs["policy.py"]+=b"# next revision\n"
        self.manifest=guardian.manifest(self.blobs)
        self.assertEqual(poll(),"review_required")
        self.assertEqual(guardian.active(db),(first,active[0]))
        self.assertEqual(guardian.switch(folder,db,first),active[0])
        self.assertEqual(guardian.selected(folder,db),(folder/active[0],False))
        for key,digest in history.items():
            guardian.check(folder/key,digest)
        self.assertEqual(list(flag.parent.iterdir()),[flag])

    def test_history_headroom_is_local_bounded_and_respects_stop(self):
        flag=self.full_history()
        folder,db=self.root,self.db
        active=guardian.active(db)
        def poll():
            return guardian.discover(folder,db,self.fake,True)["status"]
        stop=folder.parent/"STOP"
        stop.touch()
        self.assertEqual(poll(),"invalid")
        stop.unlink()
        flag.unlink()
        self.assertEqual(poll(),"invalid")
        self.assertFalse((folder/self.tip).exists())
        flag.write_bytes(b"enabled")
        self.assertEqual(poll(),"review_required")
        self.assertFalse(guardian.at_capacity(folder,db))
        pending=folder/"pending-incomplete"
        pending.mkdir()
        self.tip="e"*40
        self.assertTrue(guardian.at_capacity(folder,db))
        self.assertEqual(poll(),"invalid")
        self.assertFalse((folder/self.tip).exists())
        self.assertTrue(pending.is_dir())
        self.assertEqual(guardian.active(db),active)

    def test_paused_lane_never_enters_stage(self):
        (self.root/"engine").mkdir()
        (self.root/"STOP-engine").touch()
        with self.assertRaises(ValueError):
            boundary.execute(self.root,"stage","engine","current",False)


if __name__=="__main__":
    unittest.main()
