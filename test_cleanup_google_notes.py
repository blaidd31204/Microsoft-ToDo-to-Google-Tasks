import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlparse, unquote
import cleanup_google_notes as c
import migrate_google as m

class FakeAPI:
    class Credentials:
        valid=True; token="fake-test-only"
    def __init__(self,lists,rows):
        self._lists=lists; self.rows=rows; self.calls=[]; self.creds=self.Credentials(); self.opener=self
        self.failure=None; self.side_effect=None
    def lists(self): return json.loads(json.dumps(self._lists))
    def tasks(self,lid): return json.loads(json.dumps(self.rows[lid]))
    def open(self,request,timeout=60):
        method=request.get_method(); path=urlparse(request.full_url)
        self.assert_path(path)
        _,_,_,_,lid,_,tid=path.path.split("/")
        lid,tid=unquote(lid),unquote(tid)
        row=next(r for r in self.rows[lid] if r["id"]==tid)
        body=json.loads(request.data) if request.data else None
        self.calls.append((method,lid,tid,body,request.get_header("If-match")))
        if self.failure and method=="PATCH":
            raise HTTPError(request.full_url,self.failure,"test",{},io.BytesIO(b'{"error":{"status":"PERMISSION_DENIED"}}'))
        if method=="PATCH":
            if not isinstance(body,dict) or set(body)!={"notes"}: raise AssertionError("not notes-only")
            if request.get_header("If-match")!=row["etag"]: raise AssertionError("missing correct etag")
            row["notes"]=body["notes"]
            row["etag"]="etag-new"; row["updated"]="2030-01-01T00:00:00Z"
            if self.side_effect: self.side_effect(row)
        elif method!="GET": raise AssertionError("unexpected method")
        return io.BytesIO(json.dumps(row).encode())
    @staticmethod
    def assert_path(path):
        if path.scheme!="https" or path.netloc!="tasks.googleapis.com" or not path.path.startswith("/tasks/v1/lists/"):
            raise AssertionError("unexpected domain or endpoint")

class Tests(unittest.TestCase):
    def fixture(self):
        pp,_,_=m.payload("Parent","Original notes",{"source_list":"List"},"p","completed",completed="2026-01-01T00:00:00.000Z")
        sp,_,_=m.payload("Step","",{"isChecked":False},"s","needsAction")
        ap,_,_=m.payload("Active","Original Microsoft properties:\nthis is my own note",{},"a","needsAction")
        recs=[{"key":"p","parent":None,"payload":pp},{"key":"s","parent":"p","payload":sp},{"key":"a","parent":None,"payload":ap}]
        plan=[{"key":"l","title":"List","records":recs}]
        base={"baseline_ids":["default"]}
        lm={"l":{"id":"list","title":"List"}}
        rm={r["key"]:{"id":r["key"]+"_id","list_key":"l"} for r in recs}
        actual=[]
        for r,pos in zip(recs,["1","1","2"]):
            row={"id":rm[r["key"]]["id"],"position":pos,"etag":"etag-"+r["key"],"updated":"old",
                 **r["payload"]}
            if r["parent"]: row["parent"]=rm[r["parent"]]["id"]; row["status"]="completed"
            actual.append(row)
        api=FakeAPI([{"id":"default","title":"My Tasks"},{"id":"list","title":"List"}],{"default":[],"list":actual})
        order=[]; dates,exc=m.validate_live(api,base,lm,rm,plan,True,order)
        notes={"p":"Original notes","s":"","a":"Original Microsoft properties:\nthis is my own note"}
        desired={r["key"]:{"list_key":"l","list_title":"List","list_id":"list","task_id":rm[r["key"]]["id"],
                  "old_notes":r["payload"]["notes"],"clean_notes":notes[r["key"]],"body_overflow":False,
                  "parent_key":r["parent"],"title":r["payload"]["title"]} for r in recs}
        ctx={"plan":plan,"base":base,"lm":lm,"rm":rm,"fp":"source","desired":desired,"journal_hash":"journal",
             "verification_hash":"verification","verification":{"exceptions":exc,"sibling_order_exceptions":order}}
        with patch.object(m,"select_pilot",return_value=plan[0]):
            body=c.snapshot_body(api,ctx)
        return api,ctx,body

    def test_snapshot_exact_notes(self):
        api,ctx,body=self.fixture()
        self.assertEqual(body["entries"]["s"]["clean_notes"],"")
        self.assertEqual(body["entries"]["a"]["clean_notes"],"Original Microsoft properties:\nthis is my own note")
        self.assertEqual(len(body["status_exceptions"]),1)
        self.assertEqual(c.check(api,body,ctx),{k:"pending" for k in ctx["desired"]})
        self.assertEqual(api.calls,[])

    def test_snapshot_changed_original_notes_rejected(self):
        api,ctx,body=self.fixture(); api.rows["list"][0]["notes"]="changed"
        with patch.object(m,"select_pilot",return_value=ctx["plan"][0]):
            with self.assertRaises(m.Stop): c.snapshot_body(api,ctx)

    def test_snapshot_integrity(self):
        api,ctx,body=self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); envelope={"sha256":c.digest(body),"snapshot":body}
            path=c.json_new(root,c.SNAPSHOT,envelope)
            self.assertEqual(c.load_snapshot(root,ctx),body)
            envelope["snapshot"]["entries"]["p"]["clean_notes"]="bad"
            path.write_text(json.dumps(envelope))
            with self.assertRaises(m.Stop): c.load_snapshot(root,ctx)

    def test_note_checks_reject_third_value(self):
        api,ctx,body=self.fixture()
        api.rows["list"][0]["notes"]="unexpected edit"
        with self.assertRaises(m.Stop): c.check(api,body,ctx)

    def test_non_notes_invariants(self):
        for field,value in (("title","other"),("status","needsAction"),("completed","different"),
                            ("parent","wrong"),("position","999"),("due","2026-01-01"),
                            ("hidden",True),("links",[{"link":"changed"}]),("deadline",{"date":"changed"})):
            with self.subTest(field=field):
                api,ctx,body=self.fixture(); api.rows["list"][0][field]=value
                with self.assertRaises(m.Stop): c.check(api,body,ctx)

    def test_extra_or_missing_records(self):
        for extra in (True,False):
            api,ctx,body=self.fixture()
            if extra: api.rows["default"].append({"id":"extra"})
            else: api.rows["list"].pop()
            with self.assertRaises(m.Stop): c.check(api,body,ctx)

    def test_patch_only_notes_etag_and_readback(self):
        api,ctx,body=self.fixture(); n=c.NotesAPI(api,body["entries"],["s"])
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as f:
            self.assertTrue(n.one("s",f))
            self.assertFalse(n.one("s",f))
            f.seek(0); events=[json.loads(x) for x in f]
        self.assertEqual([e["event"] for e in events],["intent","verified"])
        patches=[call for call in api.calls if call[0]=="PATCH"]
        self.assertEqual(patches,[("PATCH","list","s_id",{"notes":""},"etag-s")])
        self.assertEqual(c.check(api,body,ctx)["s"],"clean")
        self.assertEqual(api.rows["list"][1]["status"],"completed")

    def test_patch_original_text_preserved(self):
        api,ctx,body=self.fixture(); n=c.NotesAPI(api,body["entries"],["a"])
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as f: self.assertTrue(n.one("a",f))
        self.assertEqual(api.rows["list"][2]["notes"],"Original Microsoft properties:\nthis is my own note")

    def test_unapproved_write_path(self):
        api,ctx,body=self.fixture(); n=c.NotesAPI(api,body["entries"],["s"])
        for meth,key in (("DELETE","s"),("POST","s"),("PATCH","p"),("PATCH","unknown")):
            with self.subTest(meth=meth,key=key):
                with self.assertRaises(m.Stop): n._request(meth,key,"etag")
        self.assertEqual(api.calls,[])

    def test_missing_etag_no_patch(self):
        api,ctx,body=self.fixture(); del api.rows["list"][1]["etag"]
        n=c.NotesAPI(api,body["entries"],["s"])
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as f:
            with self.assertRaises(m.Stop): n.one("s",f)
        self.assertFalse(any(x[0]=="PATCH" for x in api.calls))

    def test_unknown_notes_no_patch(self):
        api,ctx,body=self.fixture(); api.rows["list"][1]["notes"]="user edit"
        n=c.NotesAPI(api,body["entries"],["s"])
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as f:
            with self.assertRaises(m.Stop): n.one("s",f)
        self.assertFalse(any(x[0]=="PATCH" for x in api.calls))

    def test_patch_error_no_retry(self):
        api,ctx,body=self.fixture(); api.failure=403
        n=c.NotesAPI(api,body["entries"],["s"])
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as f:
            with self.assertRaises(m.HTTPStop): n.one("s",f)
        self.assertEqual(len([x for x in api.calls if x[0]=="PATCH"]),1)

    def test_patch_side_effect_detected(self):
        api,ctx,body=self.fixture(); api.side_effect=lambda r:r.update(status="needsAction")
        n=c.NotesAPI(api,body["entries"],["s"])
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as f:
            with self.assertRaises(m.Stop): n.one("s",f)

    def test_final_verification_read_only(self):
        api,ctx,body=self.fixture()
        for row in api.rows["list"]:
            entry=next(e for e in body["entries"].values() if e["task_id"]==row["id"])
            row["notes"]=entry["clean_notes"]; row["etag"]="changed"; row["updated"]="changed"
        with tempfile.TemporaryDirectory() as tmp:
            c.perform(Path(tmp),api,ctx,body,"verify")
            r=json.loads(next(Path(tmp).glob("google_notes_cleanup_verify_*.json")).read_text())
            self.assertEqual(r["clean_records"],3); self.assertEqual(r["pending_records"],0)
        self.assertEqual(api.calls,[])

    def test_full_requires_pilot(self):
        api,ctx,body=self.fixture()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(m.Stop,"pilot"): c.perform(Path(tmp),api,ctx,body,"full")
        self.assertEqual(api.calls,[])

    def test_pilot_cancel_no_patches(self):
        api,ctx,body=self.fixture()
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.input",return_value="NO"):
            c.perform(Path(tmp),api,ctx,body,"pilot")
        self.assertEqual(api.calls,[])

    def test_preview_body_unchanged_non_note_fields(self):
        api,ctx,body=self.fixture()
        # Updated and etag are the only non-note response fields permitted to change.
        api.rows["list"][0]["etag"]="new"; api.rows["list"][0]["updated"]="new"
        self.assertEqual(c.check(api,body,ctx)["p"],"pending")


    def test_pilot_then_full_and_verify(self):
        api,ctx,body=self.fixture(); body["pilot_keys"]=["p","s"]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=root/m.STATE; journal.write_bytes(b"original journal")
            ctx["journal_hash"]=m.sha(journal); body["journal_sha256"]=ctx["journal_hash"]
            with patch.object(c.time,"sleep"),patch("builtins.input",return_value="CLEAN PILOT NOTES"):
                c.perform(root,api,ctx,body,"pilot")
            self.assertEqual(c.check(api,body,ctx),{"p":"clean","s":"clean","a":"pending"})
            with patch.object(c.time,"sleep"),patch("builtins.input",side_effect=["y","CLEAN ALL REMAINING NOTES"]):
                c.perform(root,api,ctx,body,"full")
            self.assertEqual(c.check(api,body,ctx),{"p":"clean","s":"clean","a":"clean"})
            self.assertEqual(journal.read_bytes(),b"original journal")
            prior=len(api.calls); c.perform(root,api,ctx,body,"verify")
            self.assertEqual(len(api.calls),prior)
            self.assertEqual(len([r for r in api.calls if r[0]=="PATCH"]),3)

    def test_resume_skips_clean_task(self):
        api,ctx,body=self.fixture(); body["pilot_keys"]=["p"]
        api.rows["list"][0]["notes"]=body["entries"]["p"]["clean_notes"]
        api.rows["list"][1]["notes"]=body["entries"]["s"]["clean_notes"]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=root/m.STATE; journal.write_bytes(b"original journal")
            ctx["journal_hash"]=m.sha(journal); body["journal_sha256"]=ctx["journal_hash"]
            with patch.object(c.time,"sleep"),patch("builtins.input",side_effect=["y","CLEAN ALL REMAINING NOTES"]):
                c.perform(root,api,ctx,body,"full")
            patches=[r for r in api.calls if r[0]=="PATCH"]
            self.assertEqual(len(patches),1); self.assertEqual(patches[0][2],"a_id")
            self.assertEqual(c.summary(body,c.check(api,body,ctx))["pending_records"],0)


    def fixture_with_exclusions(self):
        api,ctx,body=self.fixture()
        title="🔖Reference projects"
        pp,_,_=m.payload("Backed parent","my manual note",{},"b","needsAction")
        sp,_,_=m.payload("Backed step","",{"isChecked":False},"bs","needsAction")
        recs=[{"key":"b","parent":None,"payload":pp},{"key":"bs","parent":"b","payload":sp}]
        ctx["plan"].append({"key":"bl","title":title,"records":recs})
        ctx["lm"]["bl"]={"id":"backed","title":title}
        api._lists.append({"id":"backed","title":title})
        api.rows["backed"]=[]
        for r in recs:
            k=r["key"]; tid=k+"_id"
            ctx["rm"][k]={"id":tid,"list_key":"bl"}
            row={"id":tid,"position":"1","etag":"etag-"+k,"updated":"old",**r["payload"]}
            if r["parent"]: row["parent"]=r["parent"]+"_id"
            api.rows["backed"].append(row)
            ctx["desired"][k]={"excluded_from_cleanup":True,"list_key":"bl","list_title":title,"list_id":"backed","task_id":tid,
                               "old_notes":r["payload"]["notes"],"clean_notes":r["payload"]["notes"],"body_overflow":False,
                               "parent_key":r["parent"],"title":r["payload"]["title"]}
        order=[]; dates,exc=m.validate_live(api,ctx["base"],ctx["lm"],ctx["rm"],ctx["plan"],True,order)
        ctx["verification"]={"exceptions":exc,"sibling_order_exceptions":order}
        with patch.object(m,"select_pilot",return_value=ctx["plan"][0]):
            body=c.snapshot_body(api,ctx)
        return api,ctx,body

    def test_exact_excluded_list_identity_and_count(self):
        block={"key":"bl","title":"🔖Reference projects","records":[{"key":str(i)} for i in range(7)]}
        lm={"bl":{"id":"dest","title":"🔖Reference Projects"}}
        self.assertEqual(c.excluded_lists([block],lm,["🔖REFERENCE PROJECTS"]),({"bl"},{"dest"}))
        self.assertEqual(c.excluded_lists([block],lm,[]),(set(),set()))
        with self.assertRaises(m.Stop): c.excluded_lists([block,block],lm,["🔖Reference projects"])
        with self.assertRaises(m.Stop): c.excluded_lists([block],lm,["Other"])
        with self.assertRaises(m.Stop): c.excluded_lists([block],{},["🔖Reference projects"])
        with self.assertRaises(m.Stop): c.excluded_lists([block],lm,["🔖Reference projects","🔖REFERENCE PROJECTS"])

    def test_excluded_parent_and_subtask_unchanged(self):
        api,ctx,body=self.fixture_with_exclusions()
        states=c.check(api,body,ctx)
        self.assertEqual(states["b"],"excluded"); self.assertEqual(states["bs"],"excluded")
        self.assertFalse({"b","bs"} & set(body["pilot_keys"]))
        self.assertEqual(c.summary(body,states)["excluded_records_unchanged"],2)
        self.assertEqual(c.summary(body,states)["eligible_records"],3)

    def test_excluded_list_rejected_at_write_boundary(self):
        api,ctx,body=self.fixture_with_exclusions()
        for k in ("b","bs"):
            with self.assertRaises(m.Stop): c.NotesAPI(api,body["entries"],[k])
        # Even if one individual exclusion flag is incorrectly false,
        # the independently blocked destination list prevents writing.
        body["entries"]["bs"]["excluded_from_cleanup"]=False
        with self.assertRaises(m.Stop): c.NotesAPI(api,body["entries"],["bs"])
        writer=c.NotesAPI(api,body["entries"],["p"])
        with self.assertRaises(m.Stop): writer._request("PATCH","b","etag-b")
        self.assertEqual(api.calls,[])

    def test_manual_excluded_edit_detected(self):
        api,ctx,body=self.fixture_with_exclusions(); api.rows["backed"][1]["notes"]="manually edited"
        with self.assertRaisesRegex(m.Stop,"Excluded list"): c.check(api,body,ctx)
        self.assertEqual(api.calls,[])

    def test_full_cleanup_excludes_entire_backed_list(self):
        api,ctx,body=self.fixture_with_exclusions()
        body["pilot_keys"]=["p","s"]
        old=json.loads(json.dumps(api.rows["backed"]))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); journal=root/m.STATE; journal.write_bytes(b"original journal")
            ctx["journal_hash"]=m.sha(journal); body["journal_sha256"]=ctx["journal_hash"]
            with patch.object(c.time,"sleep"),patch("builtins.input",return_value="CLEAN PILOT NOTES"):
                c.perform(root,api,ctx,body,"pilot")
            with patch.object(c.time,"sleep"),patch("builtins.input",side_effect=["y","CLEAN ALL REMAINING NOTES"]):
                c.perform(root,api,ctx,body,"full")
            s=c.summary(body,c.check(api,body,ctx))
            self.assertEqual((s["clean_records"],s["pending_records"],s["excluded_records_unchanged"]),(3,0,2))
            self.assertEqual(api.rows["backed"],old)
            self.assertTrue(all(call[1]!="backed" for call in api.calls if call[0]=="PATCH"))
            self.assertEqual(journal.read_bytes(),b"original journal")

    def test_excluded_pilot_snapshot_rejected(self):
        api,ctx,body=self.fixture_with_exclusions()
        body["pilot_keys"].append("b")
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            c.json_new(root,c.SNAPSHOT,{"sha256":c.digest(body),"snapshot":body})
            with self.assertRaisesRegex(m.Stop,"Invalid cleanup pilot"): c.load_snapshot(root,ctx)


if __name__=="__main__": unittest.main()
