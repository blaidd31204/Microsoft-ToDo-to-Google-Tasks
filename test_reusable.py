import json
import tempfile
import unittest
from pathlib import Path
import migrate_google as m
import cleanup_google_notes as c

class DynamicTests(unittest.TestCase):
    def fixture(self,root,warnings=False):
        name="inventory_20300101_123456_abcdef12";p=root/name;p.mkdir()
        cfg={"archive_folder":name,"accept_attachment_size_warnings":False,"cleanup_exclude_list_titles":["Protected"],"verification_report":""}
        (root/"migration_config.json").write_text(json.dumps(cfg),encoding="utf-8")
        def write(n,rows):(p/n).write_text("".join(json.dumps(x)+"\n" for x in rows),encoding="utf-8")
        write("microsoft_lists.jsonl",[{"id":"l1","displayName":"One"},{"id":"l2","displayName":"Protected"}])
        write("microsoft_tasks.jsonl",[{"list_id":"l1","task":{"id":"a","title":"A","body":{"content":"Original Microsoft properties:\nactual note","contentType":"text"},"status":"notStarted"}},{"list_id":"l2","task":{"id":"b","title":"B","status":"completed"}}])
        att={"id":"f","name":"sample.jpeg","size":8,"contentType":"image/jpeg"}
        children=[]
        for lid,tid in (("l1","a"),("l2","b")):
            for rel in ("checklistItems","linkedResources","attachments"):
                items=[att] if warnings and lid=="l1" and rel=="attachments" else []
                children.append({"list_id":lid,"task_id":tid,"relation":rel,"items":items})
        write("microsoft_children.jsonl",children)
        if warnings:
            fp=p/"attachment_00000001.bin";fp.write_bytes(b"123")
            write("microsoft_attachments.jsonl",[{"list_id":"l1","task_id":"a","metadata":att,"file":fp.name,"bytes":3,"sha256":m.sha(fp)}])
            write("errors.jsonl",[{"error":"Attachment size mismatch"}])
        else:
            write("microsoft_attachments.jsonl",[]);write("errors.jsonl",[])
        summary={"status":"incomplete; inspect errors" if warnings else "complete (API-visible data only)","errors":int(warnings),"lists":[{"service":"Microsoft","total":1,"completed":0,"steps":0,"attachments":int(warnings)},{"service":"Microsoft","total":1,"completed":1,"steps":0,"attachments":0}]}
        (p/"summary.json").write_text(json.dumps(summary))
        (p/"sha256.txt").write_text("".join(m.sha(f)+"  "+f.name+"\n" for f in sorted(p.iterdir())))
        return cfg

    def test_new_archive_and_configured_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Match the canonical root returned by the production root_dir().
            root=Path(tmp).resolve(strict=True);cfg=self.fixture(root);m.configure(root)
            plan,issues,_,fp=m.read_plan(root)
            self.assertEqual(len(plan),2);self.assertEqual(sum(len(b["records"]) for b in plan),2)
            base={"event":"baseline","source":fp,"baseline_ids":["default"],"baseline_lists":[{"id":"default","title":"My Tasks"}]}
            live_lists=[{"id":"default","title":"My Tasks"}]; tasks={"default":[]}
            with (root/m.STATE).open("x",encoding="utf-8") as f:
                m.append(f,base)
                for i,b in enumerate(plan):
                    lid="list"+str(i)
                    m.create(f,"list",b["key"],lambda:{"id":lid},title=b["title"])
                    live_lists.append({"id":lid,"title":b["title"]});tasks[lid]=[]
                    for j,r in enumerate(b["records"]):
                        tid="task"+str(i)+str(j)
                        m.create(f,"task",r["key"],lambda:{"id":tid},list_key=b["key"])
                        tasks[lid].append({"id":tid,"etag":"test","position":str(j),**r["payload"]})
            class Fake:
                def lists(self):return live_lists
                def tasks(self,lid):return tasks[lid]
            api=Fake();b,l,r=m.load_journal(root,fp);order=[];dates,exc=m.validate_live(api,b,l,r,plan,True,order)
            ver=m.save_report(root,fp,"verify",l,r,dates,exc,m.candidates(plan),order)
            cfg["verification_report"]=ver.name;(root/"migration_config.json").write_text(json.dumps(cfg))
            ctx=c.context(root);body=c.snapshot_body(api,ctx);states=c.check(api,body,ctx)
            self.assertEqual(c.summary(body,states)["eligible_records"],1);self.assertEqual(c.summary(body,states)["excluded_records_unchanged"],1)
            eligible=[e for e in body["entries"].values() if not c.excluded(e)]
            self.assertEqual(eligible[0]["clean_notes"],"Original Microsoft properties:\nactual note")
            c.json_new(root,c.SNAPSHOT,{"sha256":c.digest(body),"snapshot":body})
            self.assertEqual(c.load_snapshot(root,ctx),body)
            cfg["cleanup_exclude_list_titles"]=[];(root/"migration_config.json").write_text(json.dumps(cfg))
            with self.assertRaises(m.Stop):c.load_snapshot(root,c.context(root))

    def test_attachment_warning_requires_explicit_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Match the canonical root returned by the production root_dir().
            root=Path(tmp).resolve(strict=True);cfg=self.fixture(root,True);m.configure(root)
            with self.assertRaises(m.Stop):m.read_plan(root)
            cfg["accept_attachment_size_warnings"]=True;(root/"migration_config.json").write_text(json.dumps(cfg));m.configure(root)
            plan,_,_,_=m.read_plan(root)
            self.assertIn('"size_warning":true',plan[0]["records"][0]["payload"]["notes"])

if __name__=="__main__":unittest.main()
