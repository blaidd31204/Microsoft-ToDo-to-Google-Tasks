"""Offline, private review of archived properties that may require manual reconstruction."""
import datetime as dt
import html
import json
import os
import sys
import migrate_google as m

def main():
    root=m.root_dir();m.configure(root);plan,issues,details,fp=m.read_plan(root)
    folder=root/m.SOURCE
    lists={x["id"]:x for x in m.lines(folder,"microsoft_lists.jsonl")}
    children={}
    for row in m.lines(folder,"microsoft_children.jsonl"):
        if row["relation"] in ("attachments","linkedResources") and row["items"]:
            children.setdefault((row["list_id"],row["task_id"]),{})[row["relation"]]=row["items"]
    rows=[]
    for row in m.lines(folder,"microsoft_tasks.jsonl"):
        task=row["task"];group=lists[row["list_id"]]
        manual={}
        for k in ("recurrence","reminderDateTime","isReminderOn","importance","categories","startDateTime","dueDateTime"):
            if task.get(k) not in (None,False,"",[],{}):manual[k]=task[k]
        manual.update(children.get((row["list_id"],task["id"]),{}))
        if group.get("isShared"):manual["shared_list_copy"]=True
        if manual:rows.append({"list":group.get("displayName"),"task":task.get("title"),"status":task.get("status"),"properties":manual})
    name="manual_review_"+dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".html"
    esc=lambda v:html.escape(str(v))
    table="".join("<tr><td>"+esc(r["list"])+"</td><td>"+esc(r["task"])+"</td><td>"+esc(r["status"])+"</td><td><pre>"+esc(json.dumps(r["properties"],ensure_ascii=False,indent=2))+"</pre></td></tr>" for r in rows)
    doc='<!doctype html><html lang="en"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Manual review</title><style>body{font:16px system-ui;margin:2em}table{border-collapse:collapse;width:100%}td,th{border:1px solid #bbb;padding:.5em;vertical-align:top}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><h1>Archived properties — manual review</h1><p>Includes completed items. Some fields already migrated natively; review only what is needed. No cloud connections.</p><p>Compatibility counts: '+esc(dict(issues))+'</p><table><tr><th>List</th><th>Task</th><th>Status</th><th>Original properties</th></tr>'+table+'</table></html>'
    with (root/name).open("x",encoding="utf-8") as f:f.write(doc);f.flush();os.fsync(f.fileno())
    print("Private local review:",name,"| rows:",len(rows))

if __name__=="__main__":
    try:main()
    except m.Stop as e:print("STOP:",e);sys.exit(1)
    except Exception as e:print("STOP:",type(e).__name__);sys.exit(1)
