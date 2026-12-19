import datetime
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import migrate_google as m

class Tests(unittest.TestCase):
    def test_payload(self):
        p,tl,nl=m.payload("Task", "my note",{"importance":"high","recurrence":{"x":1}},"id","completed","2026-01-01T00:00:00.000Z","2025-12-31T12:00:00.000Z")
        self.assertFalse(tl or nl); self.assertIn("my note",p["notes"]); self.assertIn("recurrence",p["notes"]); self.assertEqual(p["status"],"completed")
        self.assertEqual(m.date_only({"dateTime":"2026-01-02T22:45:00","timeZone":"Eastern Standard Time"}),"2026-01-02T00:00:00.000Z")
        self.assertEqual(m.completed_time({"dateTime":"2025-01-02T12:00:00","timeZone":"UTC"}),"2025-01-02T12:00:00.000Z")
        self.assertIsNone(m.completed_time({"dateTime":"2025-01-02T12:00:00","timeZone":"Eastern Standard Time"}))
    def test_limit_html(self):
        s,tr=m.limit("😀"*5000,1024)
        self.assertTrue(tr); self.assertLessEqual(len(s.encode("utf-16-le"))//2,1024)
        self.assertIn("original",s)
        self.assertIn("https://example.com",m.plain({"contentType":"html","content":"<p>A &amp; B <a href='https://example.com'>link</a></p>"}))
    def test_journal_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            with (p/m.STATE).open("x") as f:
                m.append(f,{"event":"baseline","source":"source","baseline_ids":[]})
                with self.assertRaises(RuntimeError): m.create(f,"list","k",lambda:(_ for _ in ()).throw(RuntimeError()))
            with self.assertRaises(m.Stop): m.load_journal(p,"source")
    def test_journal_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            with (p/m.STATE).open("x") as f:
                m.append(f,{"event":"baseline","source":"source","baseline_ids":[]})
                m.create(f,"list","k",lambda:{"id":"new"},title="List")
            _,lists,records=m.load_journal(p,"source")
            self.assertEqual(lists["k"]["id"],"new"); self.assertEqual(records,{})
    def test_guard(self):
        class Credentials: valid=True; token="fake"
        api=m.API(Credentials(),lambda:None)
        for method,path in [("DELETE","/users/@me/lists"),("PATCH","/lists/abc/tasks"),("POST","/lists/old/tasks"),("GET","/drive/v3/files")]:
            with self.assertRaises(m.Stop): api.request(method,path)
        self.assertRaises(m.Stop,m.part,"../drive")
    def test_read_plan(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(m,"SOURCE","inventory_fixture"):
            # Match the canonical root returned by the production root_dir().
            root=Path(tmp).resolve(strict=True); p=root/m.SOURCE; p.mkdir()
            def write(name,rows):
                (p/name).write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf-8")
            write("microsoft_lists.jsonl",[{"id":"l","displayName":"List","isShared":True,"isOwner":True}])
            write("microsoft_tasks.jsonl",[{"list_id":"l","task":{"id":"a","title":"Done","status":"completed"}},{"list_id":"l","task":{"id":"b","title":"Active","status":"notStarted","body":{"content":"hello","contentType":"text"}}}])
            children=[]
            for tid in "ab":
                for rel in ["checklistItems","linkedResources","attachments"]:
                    items=[{"id":"s","displayName":"Step","isChecked":True}] if tid=="b" and rel=="checklistItems" else []
                    children.append({"list_id":"l","task_id":tid,"relation":rel,"items":items})
            write("microsoft_children.jsonl",children); write("microsoft_attachments.jsonl",[]); write("errors.jsonl",[])
            (p/"summary.json").write_text(json.dumps({"status":"complete (API-visible data only)","errors":0,"lists":[{"service":"Microsoft","total":2,"completed":1,"steps":1,"attachments":0}]}))
            (p/"sha256.txt").write_text("".join(m.sha(f)+"  "+f.name+"\n" for f in sorted(p.iterdir())))
            with patch.object(m,"CONFIG",{}):
                plan,issues,details,fingerprint=m.read_plan(root)
                self.assertEqual(len(plan[0]["records"]),3)
                self.assertEqual(m.select_pilot(plan),plan[0])
                r=plan[0]["records"]
                self.assertEqual(r[2]["parent"],r[1]["key"])
                self.assertEqual(r[2]["payload"]["status"],"completed")
                self.assertIn("hello",r[1]["payload"]["notes"])
                (p/"summary.json").write_text("changed")
                with self.assertRaises(m.Stop): m.read_plan(root)
    def test_verify(self):
        rec={"payload":{"title":"Task","notes":"N","status":"completed","due":"2025-01-01T00:00:00.000Z"}}
        self.assertEqual(m.verify_record(rec,rec["payload"],None),[])
        self.assertIn("status",m.verify_record(rec,{**rec["payload"],"status":"needsAction"},None))
        self.assertIn("parent",m.verify_record(rec,rec["payload"],"parent"))
    def test_live_baseline(self):
        class Fake:
            def lists(self): return [{"id":"old","title":"Default"}]
            def tasks(self,lid): return [{"id":"t","title":"Existing task"}]
        with self.assertRaises(m.Stop): m.validate_live(Fake(),{"baseline_ids":["old"]},{},{},[])
    def test_live_migrated(self):
        r={"key":"a","parent":None,"payload":{"title":"Task","notes":"N","status":"needsAction"}}
        plan=[{"key":"l","records":[r]}]
        class Fake:
            def lists(self): return [{"id":"old","title":"Default"},{"id":"new","title":"List"}]
            def tasks(self,lid): return [] if lid=="old" else [{"id":"t","position":"01",**r["payload"]}]
        self.assertEqual(m.validate_live(Fake(),{"baseline_ids":["old"]},{"l":{"id":"new","title":"List"}},{"a":{"id":"t"}},plan),(0,[]))

class CompatibilityTests(unittest.TestCase):
    def setup_case(self):
        pp={"title":"Parent","notes":"P","status":"completed"}
        sp,_,_=m.payload("Step","",{"isChecked":False},"s","needsAction")
        parent={"key":"p","parent":None,"payload":pp}
        step={"key":"s","parent":"p","payload":sp}
        plan=[{"key":"l","title":"List","records":[parent,step]}]
        base={"baseline_ids":["old"]}
        lm={"l":{"id":"new","title":"List"}}
        rm={"p":{"id":"pid"},"s":{"id":"sid"}}
        actual=[{"id":"pid","position":"01",**pp},{"id":"sid","parent":"pid","position":"01",**sp,"status":"completed"}]
        class Fake:
            def lists(self): return [{"id":"old","title":"Default"},{"id":"new","title":"List"}]
            def tasks(self,lid): return [] if lid=="old" else actual
        return Fake(),base,lm,rm,plan,actual

    def test_strict_default(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        with self.assertRaises(m.Stop): m.validate_live(api,base,lm,rm,plan)

    def test_exact_exception_and_notes(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        dates,exceptions=m.validate_live(api,base,lm,rm,plan,True)
        self.assertEqual(dates,0); self.assertEqual(len(exceptions),1)
        e=exceptions[0]
        self.assertEqual((e["source_status"],e["google_status"]),("needsAction","completed"))
        self.assertEqual(e["record_key"],"s"); self.assertTrue(e["original_unchecked_flag_in_verified_notes"])
        self.assertEqual(len(m.candidates(plan)),1)
        self.assertEqual(plan[0]["records"][1]["payload"]["status"],"needsAction")

    def test_other_field_still_strict(self):
        for field,value in [("notes","changed"),("parent","x"),("title","changed"),("due","2020-01-01"),("deleted",True)]:
            with self.subTest(field=field):
                api,base,lm,rm,plan,actual=self.setup_case()
                actual[1][field]=value
                with self.assertRaises(m.Stop): m.validate_live(api,base,lm,rm,plan,True)

    def test_active_parent_not_exception(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        plan[0]["records"][0]["payload"]["status"]="needsAction"
        actual[0]["status"]="needsAction"
        self.assertEqual(m.candidates(plan),[])
        with self.assertRaises(m.Stop): m.validate_live(api,base,lm,rm,plan,True)

    def test_parent_mismatch_not_exception(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        actual[0]["status"]="needsAction"
        with self.assertRaises(m.Stop): m.validate_live(api,base,lm,rm,plan,True)

    def test_reverse_status_not_exception(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        plan[0]["records"][1]["payload"]["status"]="completed"
        actual[1]["status"]="needsAction"
        with self.assertRaises(m.Stop): m.validate_live(api,base,lm,rm,plan,True)

    def test_original_note_not_present_reported(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        plan[0]["records"][1]["payload"]["notes"]="overflow in archive"
        actual[1]["notes"]="overflow in archive"
        dates,exceptions=m.validate_live(api,base,lm,rm,plan,True)
        self.assertFalse(exceptions[0]["original_unchecked_flag_in_verified_notes"])

    def test_report_preserves_details(self):
        api,base,lm,rm,plan,actual=self.setup_case()
        dates,exceptions=m.validate_live(api,base,lm,rm,plan,True)
        with tempfile.TemporaryDirectory() as tmp:
            p=m.save_report(Path(tmp),"fixture","verify",lm,rm,dates,exceptions,m.candidates(plan))
            r=json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(r["completed_parent_status_exceptions"],1)
            self.assertEqual(r["exceptions"][0]["record_key"],"s")
            self.assertEqual(r["imported_records"],2)

class RecoveryTests(unittest.TestCase):
    def fixture(self):
        pp,_,_=m.payload("Parent","",{},"p","needsAction")
        sp,_,_=m.payload("Step","",{"isChecked":False},"s","needsAction")
        plan=[{"key":"l","title":"List","records":[{"key":"p","parent":None,"payload":pp},{"key":"s","parent":"p","payload":sp}]}]
        base={"event":"baseline","source":"source","baseline_ids":["old"]}
        lm={"l":{"id":"new","title":"List","event":"created","kind":"list","key":"l"}}
        rm={"p":{"id":"pid","event":"created","kind":"task","key":"p","list_key":"l"}}
        pending={"event":"intent","kind":"task","key":"s","list_key":"l"}
        actual=[{"id":"pid","position":"01",**pp}]
        child={"id":"sid","parent":"pid","position":"01",**sp}
        class Fake:
            def lists(self): return [{"id":"old","title":"Default"},{"id":"new","title":"List"}]
            def tasks(self,lid): return [] if lid=="old" else actual
        return Fake(),base,lm,rm,pending,plan,actual,child

    def test_absent_task(self):
        a,b,l,r,p,plan,actual,child=self.fixture()
        outcome,event,shadow,*_=m.pending_readback(a,b,l,r,p,plan,True)
        self.assertEqual(outcome,"absent"); self.assertEqual(event["event"],"reconciled_absent"); self.assertEqual(shadow,r)

    def test_present_task(self):
        a,b,l,r,p,plan,actual,child=self.fixture(); actual.append(child)
        outcome,event,shadow,*_=m.pending_readback(a,b,l,r,p,plan,True)
        self.assertEqual(outcome,"present"); self.assertEqual(event["id"],"sid"); self.assertEqual(shadow["s"]["id"],"sid"); self.assertNotIn("s",r)

    def test_unrelated_extra_rejected(self):
        a,b,l,r,p,plan,actual,child=self.fixture(); actual.append({**child,"notes":"Unknown record"})
        with self.assertRaises(m.Stop): m.pending_readback(a,b,l,r,p,plan,True)

    def test_wrong_title_rejected(self):
        a,b,l,r,p,plan,actual,child=self.fixture(); actual.append({**child,"title":"changed"})
        with self.assertRaises(m.Stop): m.pending_readback(a,b,l,r,p,plan,True)

    def test_deleted_pending_rejected(self):
        a,b,l,r,p,plan,actual,child=self.fixture(); actual.append({**child,"deleted":True})
        with self.assertRaises(m.Stop): m.pending_readback(a,b,l,r,p,plan,True)

    def test_multiple_markers_rejected(self):
        a,b,l,r,p,plan,actual,child=self.fixture(); actual.extend([child,{**child,"id":"other"}])
        with self.assertRaises(m.Stop): m.pending_readback(a,b,l,r,p,plan,True)

    def test_pending_list_rejected(self):
        a,b,l,r,p,plan,actual,child=self.fixture()
        with self.assertRaises(m.Stop): m.pending_readback(a,b,l,r,{**p,"kind":"list"},plan,True)

    def test_reconcile_journal_append_only(self):
        a,b,l,r,p,plan,actual,child=self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); path=root/m.STATE
            with path.open("x") as f:
                m.append(f,b)
                for row in (l["l"],r["p"]):
                    intent={k:v for k,v in row.items() if k!="id"}; intent["event"]="intent"
                    m.append(f,intent); m.append(f,row)
                m.append(f,p)
            before=path.read_bytes()
            with patch.object(m.time,"sleep"),patch("builtins.input",return_value="RECORD ABSENT TASK"):
                m.reconcile(root,"source",a,b,l,r,p,plan,True,[])
            after=path.read_bytes()
            self.assertTrue(after.startswith(before))
            base,lm,rm=m.load_journal(root,"source")
            self.assertEqual(rm,r)
            self.assertEqual(lm,l)
            self.assertEqual(json.loads(after.splitlines()[-1])["event"],"reconciled_absent")
            with path.open("a") as f:
                m.append(f,p); m.append(f,{"event":"created","kind":"task","key":"s","list_key":"l","id":"sid"})
            self.assertEqual(m.load_journal(root,"source")[2]["s"]["id"],"sid")

    def test_reconcile_refuses_changed_outcome(self):
        a,b,l,r,p,plan,actual,child=self.fixture()
        first=m.pending_readback(a,b,l,r,p,plan,True)
        actual.append(child)
        second=m.pending_readback(a,b,l,r,p,plan,True)
        with patch.object(m,"pending_readback",side_effect=[first,second]),patch.object(m.time,"sleep"):
            with self.assertRaises(m.Stop): m.reconcile(Path("unused"),"source",a,b,l,r,p,plan,True,[])

    def test_http_reason_safe(self):
        import io
        from urllib.error import HTTPError
        class Credentials: valid=True; token="fake"
        a=m.API(Credentials(),lambda:None)
        error=HTTPError("https://tasks.googleapis.com",403,"Forbidden",{},io.BytesIO(b'{"error":{"message":"PRIVATE","status":"RESOURCE_EXHAUSTED","errors":[{"reason":"quotaExceeded"}]}}'))
        with patch.object(a.opener,"open",side_effect=error):
            with self.assertRaises(m.Stop) as ctx: a.request("POST","/users/@me/lists",body={"title":"test"})
        self.assertIn("quotaExceeded",str(ctx.exception)); self.assertNotIn("PRIVATE",str(ctx.exception))


class MissingListTests(unittest.TestCase):
    def fixture(self):
        records=[{"key":f"t{i}","parent":None,"payload":{"title":f"task {i}","notes":"n","status":"needsAction"}} for i in range(64)]
        keep={"key":"keep_task","parent":None,"payload":{"title":"Keep","notes":"original","status":"needsAction"}}
        plan=[{"key":"lost","title":"Tasks","records":records},{"key":"keep","title":"Travel","records":[keep]}]
        base={"event":"baseline","source":"fixture","baseline_ids":["default"]}
        lm={k:{"event":"created","kind":"list","key":k,"id":lid,"title":title}
            for k,lid,title in [("lost","oldid","Tasks"),("keep","keepid","Travel")]}
        rm={r["key"]:{"event":"created","kind":"task","key":r["key"],"id":"id_"+r["key"],"list_key":"lost"} for r in records}
        rm["keep_task"]={"event":"created","kind":"task","key":"keep_task","id":"keepid_task","list_key":"keep"}
        class Fake:
            def __init__(self):
                self.live=[{"id":"default","title":"My Tasks"},{"id":"keepid","title":"Travel"}]
                self.status=404; self.task_status=404
                self.keep_rows=[{"id":"keepid_task","position":"1",**keep["payload"]}]
                self.checks=0
            def lists(self): return self.live
            def get_list(self,lid):
                self.checks+=1
                if self.status: raise m.HTTPStop(self.status,"GET","test")
                return {"id":lid,"title":"Tasks"}
            def tasks(self,lid):
                if lid=="oldid":
                    if self.task_status: raise m.HTTPStop(self.task_status,"GET","test")
                    return []
                return self.keep_rows if lid=="keepid" else []
        return Fake(),base,lm,rm,plan

    def write_fixture(self,root,base,lm,rm):
        p=root/m.STATE
        with p.open("x") as f:
            m.append(f,base)
            for row in [*lm.values(),*rm.values()]:
                intent={k:v for k,v in row.items() if k!="id"}
                intent["event"]="intent"; m.append(f,intent); m.append(f,row)
        return p

    def test_exact_missing_and_surviving(self):
        a,b,l,r,p=self.fixture()
        e,sl,sr,dates,exc,_,_=m.missing_list_readback(a,b,l,r,p,True)
        self.assertEqual(e["old_list_id"],"oldid"); self.assertEqual(len(e["record_ids"]),64)
        self.assertEqual(set(sl),{"keep"}); self.assertEqual(set(sr),{"keep_task"})
        self.assertEqual((dates,exc),(0,[]))

    def test_further_missing_list_rejected(self):
        a,b,l,r,p=self.fixture(); a.live.pop()
        with self.assertRaises(m.Stop): m.missing_list_readback(a,b,l,r,p,True)

    def test_unexpected_list_rejected(self):
        a,b,l,r,p=self.fixture(); a.live.append({"id":"extra","title":"extra"})
        with self.assertRaises(m.Stop): m.missing_list_readback(a,b,l,r,p,True)

    def test_direct_get_still_accessible_rejected(self):
        a,b,l,r,p=self.fixture(); a.status=0
        with self.assertRaises(m.Stop): m.missing_list_readback(a,b,l,r,p,True)

    def test_tasks_get_still_accessible_rejected(self):
        a,b,l,r,p=self.fixture(); a.task_status=0
        with self.assertRaises(m.Stop): m.missing_list_readback(a,b,l,r,p,True)

    def test_permission_error_rejected(self):
        a,b,l,r,p=self.fixture(); a.status=403
        with self.assertRaises(m.HTTPStop): m.missing_list_readback(a,b,l,r,p,True)

    def test_surviving_notes_mismatch_rejected(self):
        a,b,l,r,p=self.fixture(); a.keep_rows[0]["notes"]="changed"
        with self.assertRaises(m.Stop): m.missing_list_readback(a,b,l,r,p,True)

    def test_incomplete_lost_journal_rejected(self):
        a,b,l,r,p=self.fixture(); del r["t1"]
        with self.assertRaises(m.Stop): m.missing_list_readback(a,b,l,r,p,True)

    def test_recovery_append_and_replay(self):
        a,b,l,r,p=self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=self.write_fixture(root,b,l,r); before=journal.read_bytes()
            with patch.object(m.time,"sleep"),patch("builtins.input",return_value="RECORD MISSING LIST"):
                m.recover_list(root,"fixture",a,b,l,r,p,True,[])
            after=journal.read_bytes()
            self.assertTrue(after.startswith(before)); self.assertEqual(a.checks,2)
            _,sl,sr=m.load_journal(root,"fixture")
            self.assertEqual(set(sl),{"keep"}); self.assertEqual(set(sr),{"keep_task"})
            with journal.open("a") as f:
                m.create(f,"list","lost",lambda:{"id":"replacement"},title="Tasks")
                m.create(f,"task","t0",lambda:{"id":"replacement_task"},list_key="lost")
            _,sl,sr=m.load_journal(root,"fixture")
            self.assertEqual(sl["lost"]["id"],"replacement")
            self.assertEqual(sr["t0"]["id"],"replacement_task")
            self.assertEqual(sr["keep_task"],r["keep_task"])

    def test_cancel_preserves_journal(self):
        a,b,l,r,p=self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=self.write_fixture(root,b,l,r); before=journal.read_bytes()
            with patch.object(m.time,"sleep"),patch("builtins.input",return_value=""):
                m.recover_list(root,"fixture",a,b,l,r,p,True,[])
            self.assertEqual(journal.read_bytes(),before)

    def test_tampered_event_rejected(self):
        a,b,l,r,p=self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=self.write_fixture(root,b,l,r)
            event,*_=m.missing_list_readback(a,b,l,r,p,True)
            del event["record_ids"]["t1"]
            with journal.open("a") as f: m.append(f,event)
            with self.assertRaises(m.Stop): m.load_journal(root,"fixture")

    def test_direct_list_only_get(self):
        class Credentials: valid=True; token="fake"
        api=m.API(Credentials(),lambda:None)
        with self.assertRaises(m.Stop): api.request("POST","/users/@me/lists/oldid")
        with self.assertRaises(m.Stop): api.request("DELETE","/users/@me/lists/oldid")
        with patch.object(api,"request",return_value={"id":"oldid"}) as request:
            self.assertEqual(api.get_list("oldid"),{"id":"oldid"})
            request.assert_called_once_with("GET","/users/@me/lists/oldid")


class OrderTests(unittest.TestCase):
    def fixture(self):
        def rec(k, parent=None, status="needsAction"):
            return {"key":k,"parent":parent,"payload":{"title":k,"notes":"note "+k,"status":status}}
        records=[rec("a"),rec("a1","a"),rec("a2","a"),rec("b",status="completed"),rec("c")]
        block={"key":"l","title":"Tasks","records":records}
        base={"event":"baseline","source":"source","baseline_ids":["default"]}
        lm={"l":{"id":"list","title":"Tasks"}}
        rm={r["key"]:{"id":r["key"]+"_id","list_key":"l"} for r in records}
        live=[]
        for r,pos in zip(records,["10","10","20","30","20"]):
            row={"id":rm[r["key"]]["id"],"position":pos,**r["payload"]}
            if r["parent"]: row["parent"]=rm[r["parent"]]["id"]
            live.append(row)
        class Fake:
            def lists(self): return [{"id":"default","title":"My Tasks"},{"id":"list","title":"Tasks"}]
            def tasks(self,lid): return live if lid=="list" else []
        return Fake(),base,lm,rm,[block],live

    def test_strict_order_default(self):
        api,base,lm,rm,plan,live=self.fixture()
        with self.assertRaisesRegex(m.Stop,"Sibling order"): m.validate_live(api,base,lm,rm,plan,True)

    def test_audit_records_order_only(self):
        api,base,lm,rm,plan,live=self.fixture()
        rows=[]
        dates,status=m.validate_live(api,base,lm,rm,plan,True,rows)
        self.assertEqual((dates,status),(0,[]))
        self.assertEqual(len(rows),1); e=rows[0]
        self.assertEqual(e["source_order"],["a","b","c"])
        self.assertEqual(e["google_order"],["a","c","b"])
        self.assertEqual(e["different_rank_count"],2)
        self.assertTrue(e["active_relative_order_matches"])
        self.assertTrue(e["completed_relative_order_matches"])
        self.assertEqual(e["group_type"],"top-level tasks")

    def test_real_active_order_difference(self):
        b={"key":"l","title":"Tasks"}
        e=m.order_problem(b,"p",[("a","20","needsAction"),("b","10","needsAction")])
        self.assertFalse(e["active_relative_order_matches"]); self.assertEqual(e["group_type"],"subtasks")

    def test_missing_or_duplicate_position_report(self):
        b={"key":"l","title":"Tasks"}
        for pos in (None, "", "10"):
            with self.subTest(pos=pos):
                e=m.order_problem(b,None,[("a","10","needsAction"),("b",pos,"needsAction")])
                self.assertEqual(e["reason"],"indeterminate_position"); self.assertIsNone(e["google_order"])
                self.assertIsNone(e["active_relative_order_matches"])
        self.assertIsNone(m.order_problem(b,None,[("a",None,"completed")]))

    def test_lexical_not_numeric(self):
        b={"key":"l","title":"Tasks"}
        self.assertIsNone(m.order_problem(b,None,[("a","10","needsAction"),("b","2","needsAction")]))

    def test_other_field_mismatch_still_stops(self):
        for field,value in (("title","changed"),("notes","changed"),("parent","other_id"),("status","completed"),("due","2027-01-01")):
            with self.subTest(field=field):
                api,base,lm,rm,plan,live=self.fixture()
                live[0][field]=value
                with self.assertRaises(m.Stop):
                    m.validate_live(api,base,lm,rm,plan,True,[])

    def test_missing_task_still_stops(self):
        api,base,lm,rm,plan,live=self.fixture()
        live.pop()
        with self.assertRaises(m.Stop): m.validate_live(api,base,lm,rm,plan,True,[])

    def test_duplicate_google_id_still_stops(self):
        api,base,lm,rm,plan,live=self.fixture()
        live.append(dict(live[0]))
        with self.assertRaisesRegex(m.Stop,"Duplicate Google"): m.validate_live(api,base,lm,rm,plan,True,[])

    def test_report_order_details(self):
        api,base,lm,rm,plan,live=self.fixture(); rows=[]
        dates,exc=m.validate_live(api,base,lm,rm,plan,True,rows)
        with tempfile.TemporaryDirectory() as tmp:
            p=m.save_report(Path(tmp),"source","audit-order",lm,rm,dates,exc,[],rows)
            report=json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(report["sibling_order_exception_groups"],1)
            self.assertEqual(report["sibling_order_exceptions"],rows)

    def test_audit_mode_read_only(self):
        api,base,lm,rm,plan,live=self.fixture()
        # Fake API exposes only GET-like list/task reads, no create/update/move.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=root/m.STATE; journal.write_bytes(b"untouched")
            (root/"summary.json").write_text(json.dumps({"lists":[{"total":3,"completed":1,"steps":2,"attachments":0}]}))
            with patch.object(m,"root_dir",return_value=root),patch.object(m,"configure"),patch.object(m,"SOURCE",""),patch.object(m,"read_plan",return_value=(plan,{},[],"source")),patch.object(m,"select_pilot",return_value=plan[0]),patch.object(m,"load_journal",return_value=(base,lm,rm)),patch.object(m,"auth",return_value=api),patch.object(m.sys,"argv",["migrate_google_v5.py","audit-order","--allow-completed-parent-subtasks"]):
                m.main()
            self.assertEqual(journal.read_bytes(),b"untouched")
            self.assertFalse((root/"google_migration.lock").exists())
            report=json.loads(next(root.glob("google_compatibility_*.json")).read_text())
            self.assertEqual(report["sibling_order_exception_groups"],1)
            self.assertEqual(report["imported_records"],5)


if __name__=="__main__": unittest.main()
