r"""One-way Microsoft To Do archive -> Google Tasks. Preview, pilot, full.
Only GET and POST on Google Tasks endpoints; no deletes or updates.
Reusable release: archive-specific configuration, dynamic counts, reviewed recovery and notes-only follow-up.
Run with -B, from %LOCALAPPDATA%\ToDoMigrationRun-<label>. Python 3.13.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import datetime as dt
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

SOURCE = ""
CONFIG = {}
STATE = "google_migration_journal.jsonl"
BASE = "https://tasks.googleapis.com/tasks/v1"
SCOPE = "https://www.googleapis.com/auth/tasks"
class Stop(Exception): pass

class HTTPStop(Stop):
    def __init__(self, code, method, message):
        super().__init__(message)
        self.code=code
        self.method=method

def linked(p):
    return p.is_symlink() or bool(getattr(p.lstat(), "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024))

def root_dir():
    if os.name != "nt" or not os.environ.get("LOCALAPPDATA"):
        raise Stop("Windows LOCALAPPDATA required")
    root = Path(__file__).resolve().parent
    if root.parent != Path(os.environ["LOCALAPPDATA"]).resolve() or not re.fullmatch(r"ToDoMigrationRun-[A-Za-z0-9_-]+",root.name):
        raise Stop("Use a fresh folder directly under LOCALAPPDATA named ToDoMigrationRun-<label>")
    if not root.is_dir() or linked(root) or root.resolve() != root.absolute() or Path(__file__).resolve().parent != root.resolve():
        raise Stop("Place script in the dedicated LOCALAPPDATA run folder (not a link)")
    for k,v in os.environ.items():
        if k.upper() in {"ONEDRIVE","ONEDRIVECONSUMER","ONEDRIVECOMMERCIAL"} and v and root.resolve().is_relative_to(Path(v).resolve()):
            raise Stop("Working folder is in a known OneDrive root")
    return root

def safe_file(folder, name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in {".",".."}: raise Stop("Invalid archive filename")
    p = folder / name
    if not p.is_file() or linked(p) or p.resolve().parent != folder.resolve(): raise Stop("Missing or redirected file: " + name)
    return p

def configure(root):
    global SOURCE,CONFIG
    cfg=json.loads(safe_file(root,"migration_config.json").read_text(encoding="utf-8-sig"))
    if not isinstance(cfg,dict) or set(cfg)!={"archive_folder","accept_attachment_size_warnings","cleanup_exclude_list_titles","verification_report"}:
        raise Stop("Expected migration_config.json with the four documented keys")
    name=cfg["archive_folder"]
    if not isinstance(name,str) or not re.fullmatch(r"inventory_\d{8}_\d{6}_[0-9a-f]{8}",name):
        raise Stop("Set archive_folder to the exact new inventory directory name")
    if not isinstance(cfg["accept_attachment_size_warnings"],bool) or not isinstance(cfg["cleanup_exclude_list_titles"],list) or any(not isinstance(x,str) or not x for x in cfg["cleanup_exclude_list_titles"]):
        raise Stop("Invalid configuration values")
    if not isinstance(cfg["verification_report"],str): raise Stop("Invalid verification_report")
    SOURCE=name; CONFIG=cfg
    return cfg

def sha(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def lines(folder,name):
    with safe_file(folder,name).open(encoding="utf-8-sig") as f:
        return [json.loads(line) for line in f if line.strip()]

def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",",":"), sort_keys=True)

def key(*parts):
    return hashlib.sha256(compact(parts).encode("utf-8")).hexdigest()[:24]

class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.parts=[]; self.skip=0
    def handle_starttag(self, tag, attrs):
        if tag in ("script","style"): self.skip += 1
        if tag in ("p","div","br","li","tr","h1","h2","h3") and not self.skip: self.parts.append("\n")
        if tag == "a" and not self.skip:
            href = dict(attrs).get("href")
            if href: self.parts.append("[" + href + "] ")
    def handle_endtag(self,tag):
        if tag in ("script","style") and self.skip: self.skip -= 1
        elif tag in ("p","div","li","tr") and not self.skip: self.parts.append("\n")
    def handle_data(self,data):
        if not self.skip: self.parts.append(data)

def plain(body):
    if not isinstance(body,dict): return str(body or "")
    value = str(body.get("content") or "")
    if str(body.get("contentType","")).lower()=="html":
        p=HTMLText(); p.feed(value); p.close(); return "".join(p.parts).strip()
    return value

def limit(value,max_units):
    # Conservatively count UTF-16 code units so emoji do not exceed service limits.
    b=value.encode("utf-16-le")
    if len(b)<=max_units*2: return value, False
    suffix="… [full original in local archive]"
    return b[:(max_units-len(suffix))*2].decode("utf-16-le","ignore")+suffix,True

def date_only(value):
    if not isinstance(value,dict): return None
    try: return dt.date.fromisoformat(value["dateTime"][:10]).isoformat()+"T00:00:00.000Z"
    except (ValueError,TypeError,KeyError): return None

def completed_time(value):
    if isinstance(value,dict):
        s=value.get("dateTime"); zone=str(value.get("timeZone","")).lower()
    else: s=value; zone=""
    if not isinstance(s,str): return None
    try:
        t=dt.datetime.fromisoformat(s.replace("Z","+00:00"))
        if t.tzinfo is None:
            if zone not in {"utc","etc/utc",""}: return None
            if zone=="": return None
            t=t.replace(tzinfo=dt.timezone.utc)
        return t.astimezone(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")
    except ValueError: return None

def payload(title, note, meta, code, status, due=None, completed=None):
    title, tl=limit(str(title or "(Untitled Microsoft task)"),1024)
    # Keep the identifier at the front; preserve as much original body as possible.
    prefix=f"[Microsoft To Do archive: {code}]\n"
    notes, nl=limit(prefix+note+("\n\nOriginal Microsoft properties:\n"+compact(meta) if meta else ""),8192)
    out={"title":title,"notes":notes,"status":status}
    if due: out["due"]=due
    if completed and status=="completed": out["completed"]=completed
    return out,tl,nl

def read_plan(root):
    folder=root/SOURCE
    if not folder.is_dir() or linked(folder) or folder.resolve()!=folder.absolute(): raise Stop("Original archive folder missing or redirected")
    manifest=safe_file(folder,"sha256.txt")
    verified=set()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, sep, name=line.partition("  ")
        if not sep or not re.fullmatch("[0-9a-f]{64}",expected) or name in verified or sha(safe_file(folder,name))!=expected: raise Stop("Archive SHA-256 check failed")
        verified.add(name)
    required={"microsoft_lists.jsonl","microsoft_tasks.jsonl","microsoft_children.jsonl","microsoft_attachments.jsonl","errors.jsonl","summary.json"}
    if not required<=verified: raise Stop("Archive manifest missing required files")
    lists=lines(folder,"microsoft_lists.jsonl"); tasks=lines(folder,"microsoft_tasks.jsonl"); children=lines(folder,"microsoft_children.jsonl"); attachments=lines(folder,"microsoft_attachments.jsonl")
    errors=lines(folder,"errors.jsonl")
    summary=json.loads(safe_file(folder,"summary.json").read_text(encoding="utf-8-sig"))
    if summary.get("errors")!=len(errors): raise Stop("Archive summary error count mismatch")
    if errors:
        if (not CONFIG.get("accept_attachment_size_warnings",False) or
            any(r.get("error")!="Attachment size mismatch" for r in errors) or
            summary.get("status")!="incomplete; inspect errors"):
            raise Stop("Archive has unresolved errors; review and explicitly accept only verified attachment size warnings")
    elif not str(summary.get("status","")).startswith("complete"):
        raise Stop("Incomplete or interrupted archive")
    bylist={r["id"]:[] for r in lists}
    if len(bylist)!=len(lists): raise Stop("Duplicate list IDs")
    tkeys=set()
    for row in tasks:
        pair=(row["list_id"],row["task"]["id"])
        if pair in tkeys or pair[0] not in bylist: raise Stop("Unexpected task ID or list")
        tkeys.add(pair); bylist[pair[0]].append(row["task"])
    rel={}
    for row in children:
        pair=(row["list_id"],row["task_id"])
        k=(*pair,row["relation"])
        if pair not in tkeys or k in rel or row["relation"] not in {"checklistItems","linkedResources","attachments"}: raise Stop("Unexpected child record")
        rel[k]=row["items"]
    if len(rel)!=3*len(tasks): raise Stop("Missing child collections")
    att=defaultdict(list); seen_att=set()
    for row in attachments:
        pair=(row["list_id"],row["task_id"])
        if pair not in tkeys or row["file"] not in verified or sha(safe_file(folder,row["file"]))!=row["sha256"]: raise Stop("Attachment archive mismatch")
        ident=(*pair,row["metadata"]["id"])
        if ident in seen_att: raise Stop("Duplicate attachment")
        seen_att.add(ident)
        size=safe_file(folder,row["file"]).stat().st_size
        if row.get("bytes")!=size: raise Stop("Archived attachment byte count mismatch")
        expected_size=row["metadata"].get("size")
        att[pair].append({"filename":row["metadata"].get("name"),"archive_file":row["file"],"size_warning":isinstance(expected_size,int) and expected_size!=size})
    expected_att={(*k[:2],item["id"]) for k,v in rel.items() if k[2]=="attachments" for item in v}
    if seen_att!=expected_att: raise Stop("Attachment index mismatch")
    counts=(len(lists),len(tasks),sum(r["task"].get("status")=="completed" for r in tasks),sum(len(v) for k,v in rel.items() if k[2]=="checklistItems"),len(attachments))
    summary_rows=summary.get("lists",[])
    summary_counts=(len(summary_rows),sum(r["total"] for r in summary_rows),sum(r["completed"] for r in summary_rows),sum(r["steps"] for r in summary_rows),sum(r["attachments"] for r in summary_rows))
    if counts!=summary_counts or any(r.get("service")!="Microsoft" for r in summary_rows):
        raise Stop("Archive totals differ from inventory summary")
    if sum(a["size_warning"] for values in att.values() for a in values)!=len(errors): raise Stop("Attachment warning count does not match archived sizes")
    if not lists: raise Stop("No source lists to migrate")
    plan=[]; issues=Counter(); detailed=[]
    for group in lists:
        lk=key("list",group["id"]); title,lt=limit(str(group.get("displayName") or "(Untitled list)"),1024)
        if lt: issues["list_title_overflow"]+=1
        block={"key":lk,"title":title,"shared":group.get("isShared"),"owner":group.get("isOwner"),"records":[]}
        for task in bylist[group["id"]]:
            pair=(group["id"],task["id"]); tk=key("task",*pair)
            status="completed" if task.get("status")=="completed" else "needsAction"
            meta={k:v for k,v in task.items() if k not in {"id","title","body","@odata.etag","@odata.context"}}
            meta["source_list"]=group.get("displayName")
            if group.get("isShared"): meta["shared_list_copy"]=True
            links=rel[(*pair,"linkedResources")]
            if links: meta["linked_resources"]=links
            if att[pair]: meta["attachments_preserved_locally"]=att[pair]
            if task.get("recurrence"): issues["recurrence_manual"]+=1
            if task.get("isReminderOn"): issues["reminder_manual"]+=1
            due=date_only(task.get("dueDateTime")); complete=completed_time(task.get("completedDateTime"))
            if task.get("dueDateTime") and not due: issues["due_archive_only"]+=1
            if status=="completed" and task.get("completedDateTime") and not complete: issues["completion_time_archive_only"]+=1
            p,tl,nl=payload(task.get("title"),plain(task.get("body")),meta,tk,status,due,complete)
            block["records"].append({"key":tk,"parent":None,"payload":p})
            if tl or nl:
                issues["truncated_google_text"]+=1; detailed.append({"key":tk,"title_overflow":tl,"notes_overflow":nl})
            for i,step in enumerate(rel[(*pair,"checklistItems")]):
                sk=key("step",*pair,step.get("id",i)); sm={k:v for k,v in step.items() if k not in {"id","displayName","@odata.etag"}}
                sc=completed_time(step.get("checkedDateTime"))
                if step.get("isChecked") and step.get("checkedDateTime") and not sc: issues["completion_time_archive_only"]+=1
                sp,tl,nl=payload(step.get("displayName"),"",sm,sk,"completed" if step.get("isChecked") else "needsAction",completed=sc)
                block["records"].append({"key":sk,"parent":tk,"payload":sp})
                if tl or nl: issues["truncated_google_text"]+=1; detailed.append({"key":sk,"title_overflow":tl,"notes_overflow":nl})
        plan.append(block)
    if len({r["key"] for l in plan for r in l["records"]})!=counts[1]+counts[3]: raise Stop("Duplicate migration keys")
    return plan,issues,detailed,sha(manifest)

def select_pilot(plan):
    candidates=[l for l in plan if len(l["records"])<=50 and any(r["parent"] for r in l["records"]) and {r["payload"]["status"] for r in l["records"] if not r["parent"]}=={"completed","needsAction"}]
    if not candidates: candidates=[l for l in plan if l["records"]] or plan
    if not candidates: raise Stop("No source list available for pilot")
    return min(candidates,key=lambda l:len(l["records"]))

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): raise Stop("Redirect blocked")

def part(s):
    if not isinstance(s,str) or not re.fullmatch(r"[A-Za-z0-9_@=+.-]{1,1024}",s) or s in {".",".."}: raise Stop("Unexpected Google identifier")
    return quote(s,safe="")

class API:
    def __init__(self,creds,refresh):
        self.creds=creds; self.refresh=refresh; self.opener=build_opener(NoRedirect()); self.allowed=set(); self.last_post=None; self.write_delay=2.1
    def request(self,method,path,params=None,body=None):
        direct_list=method=="GET" and re.fullmatch(r"/users/@me/lists/[A-Za-z0-9_%@=+.~-]+",path)
        if path!="/users/@me/lists" and not direct_list and not re.fullmatch(r"/lists/[A-Za-z0-9_%@=+.~-]+/tasks",path): raise Stop("Unexpected API path")
        if method not in {"GET","POST"} or (method=="POST" and path!="/users/@me/lists" and path not in self.allowed): raise Stop("Unapproved write path")
        if method=="POST":
            if self.last_post is not None:
                pause=self.write_delay-(time.monotonic()-self.last_post)
                if pause>0: time.sleep(pause)
            self.last_post=time.monotonic()
        if not self.creds.valid: self.creds.refresh(self.refresh())
        url=BASE+path+("?" + urlencode(params) if params else "")
        data=None if body is None else compact(body).encode("utf-8")
        req=Request(url,data=data,method=method,headers={"Authorization":"Bearer "+self.creds.token,"Content-Type":"application/json","Accept":"application/json"})
        # Never automatically retry a POST: server may have created a record even if response was lost.
        try:
            with self.opener.open(req,timeout=60) as f: raw=f.read(16*1024*1024+1)
            if len(raw)>16*1024*1024: raise Stop("Oversized response")
            return json.loads(raw)
        except HTTPError as e:
            # Print only structured reason/status codes, not raw response bodies or identifiers.
            reasons=[]
            try:
                err=json.loads(e.read(64*1024)).get("error",{})
                values=[err.get("status")]+[x.get("reason") for x in err.get("errors",[]) if isinstance(x,dict)]+[x.get("reason") for x in err.get("details",[]) if isinstance(x,dict)]
                reasons=sorted({v for v in values if isinstance(v,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,99}",v)})
            except Exception:
                pass
            raise HTTPStop(e.code,method,"Google HTTP "+str(e.code)+" ("+method+"). Reason codes: "+(", ".join(reasons) if reasons else "unavailable")+". Stop; do not clear journal.") from None
    def pages(self,path,params):
        seen=set(); result=[]
        for _ in range(10000):
            obj=self.request("GET",path,params)
            items=obj.get("items",[])
            if not isinstance(items,list): raise Stop("Unexpected Google response")
            result.extend(items)
            t=obj.get("nextPageToken")
            if not t: return result
            if t in seen: raise Stop("Repeated page token")
            seen.add(t); params={**params,"pageToken":t}
        raise Stop("Page limit")
    def lists(self): return self.pages("/users/@me/lists",{"maxResults":100})
    def get_list(self,lid): return self.request("GET","/users/@me/lists/"+part(lid))
    def tasks(self,lid): return self.pages("/lists/"+part(lid)+"/tasks",{"maxResults":100,"showCompleted":"true","showHidden":"true","showDeleted":"true","showAssigned":"true"})
    def create_list(self,title): return self.request("POST","/users/@me/lists",body={"title":title})
    def create_task(self,lid,payload,parent,previous):
        path="/lists/"+part(lid)+"/tasks"
        params={}
        if parent: params["parent"]=parent
        if previous: params["previous"]=previous
        return self.request("POST",path,params,payload)

def auth(root):
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request as Refresh
    cfg=json.loads(safe_file(root,"google_credentials.json").read_text(encoding="utf-8-sig"))
    inst=cfg.get("installed",{})
    if inst.get("auth_uri")!="https://accounts.google.com/o/oauth2/auth" or inst.get("token_uri")!="https://oauth2.googleapis.com/token": raise Stop("Not expected Google desktop credentials")
    flow=InstalledAppFlow.from_client_config({"installed":inst},scopes=[SCOPE],autogenerate_code_verifier=True)
    creds=flow.run_local_server(host="127.0.0.1",port=0,open_browser=True,prompt="consent select_account")
    if creds.granted_scopes is not None and set(creds.granted_scopes)!={SCOPE}: raise Stop("Unexpected granted scopes")
    if input("Confirm the intended Gmail account and Tasks-only consent [y/N]: ").lower().strip()!="y": raise Stop("Account not confirmed")
    return API(creds,Refresh)

def append(f,obj):
    f.write(compact(obj)+"\n"); f.flush(); os.fsync(f.fileno())

def scan_journal(root,fingerprint):
    p=root/STATE
    if not p.exists(): return None,{},{},None
    rows=lines(root,STATE)
    if not rows or rows[0].get("source")!=fingerprint or rows[0].get("event")!="baseline": raise Stop("Journal source mismatch")
    base=rows[0]; lists={}; records={}; pending=None; retired=set()
    for row in rows[1:]:
        kind=row.get("kind"); k=row.get("key")
        if kind not in {"list","task"} or not isinstance(k,str): raise Stop("Unexpected journal row")
        target=lists if kind=="list" else records
        if row.get("event")=="retired_missing_list":
            old=lists.get(k)
            recorded={rk:r["id"] for rk,r in records.items() if r.get("list_key")==k}
            if (k in retired or pending is not None or kind!="list" or not old
                or old.get("title")!=row.get("old_title") or old.get("id")!=row.get("old_list_id")
                or row.get("readbacks")!=2 or row.get("record_ids")!=recorded
                or old["id"] in base["baseline_ids"]):
                raise Stop("Invalid retired-list journal event")
            del lists[k]
            for rk in recorded: del records[rk]
            retired.add(k)
        elif row.get("event")=="intent" and pending is None and k not in target:
            pending=row
        elif pending and k==pending["key"] and kind==pending["kind"] and row.get("list_key")==pending.get("list_key"):
            if row.get("event")=="created" and isinstance(row.get("id"),str) and row["id"] and k not in target:
                target[k]=row; pending=None
            elif row.get("event")=="reconciled_absent" and kind=="task" and row.get("readbacks")==2:
                pending=None
            else: raise Stop("Unexpected journal resolution")
        else: raise Stop("Journal inconsistent")
    return base,lists,records,pending

def load_journal(root,fingerprint):
    base,lists,records,pending=scan_journal(root,fingerprint)
    if pending: raise Stop("Previous POST outcome uncertain. Run reconciliation, not another import. Do not clear journal.")
    return base,lists,records

def create(f,kind,k,action,**details):
    append(f,{"event":"intent","kind":kind,"key":k,**details})
    result=action()
    if not isinstance(result.get("id"),str) or not result["id"]: raise Stop("Missing created ID")
    item={"event":"created","kind":kind,"key":k,"id":result["id"],**details}
    append(f,item); return item

def verify_record(rec,actual,parent):
    p=rec["payload"]; problems=[]
    for field in ("title","notes","status"):
        if actual.get(field,"")!=p[field]: problems.append(field)
    if (actual.get("parent") or None)!=parent: problems.append("parent")
    if (actual.get("due") or "")[:10]!=(p.get("due") or "")[:10]: problems.append("due")
    if actual.get("deleted"): problems.append("deleted")
    return problems

def has_original_unchecked_note(rec):
    """Confirm that the unmodified Google notes retain the source checklist flag."""
    try:
        obj=json.loads(rec["payload"]["notes"].rsplit("\n\nOriginal Microsoft properties:\n",1)[1])
        return isinstance(obj,dict) and obj.get("isChecked") is False
    except (ValueError,IndexError,TypeError,KeyError):
        return False

def candidates(plan):
    result=[]
    for block in plan:
        bykey={r["key"]:r for r in block["records"]}
        for r in block["records"]:
            parent=bykey.get(r["parent"])
            if parent and parent["payload"]["status"]=="completed" and r["payload"]["status"]=="needsAction":
                result.append({"list_key":block["key"],"list_title":block["title"],"record_key":r["key"],"parent_key":parent["key"],"source_status":"needsAction","original_unchecked_flag_in_planned_notes":has_original_unchecked_note(r)})
    return result

def readback_exception(block,rec,actual,source_parent,actual_parent,problems):
    # Allow precisely the observed direction of Google's completion cascade;
    # title, notes, due date, hierarchy, deletion and all other checks stay strict.
    if (problems==["status"] and rec["parent"] and source_parent and actual_parent
        and rec["payload"]["status"]=="needsAction" and actual.get("status")=="completed"
        and source_parent["payload"]["status"]=="completed" and actual_parent.get("status")=="completed"
        and not actual_parent.get("deleted") and not actual.get("deleted")):
        return {"list_key":block["key"],"list_title":block["title"],"record_key":rec["key"],"parent_key":rec["parent"],
                "source_title":rec["payload"]["title"],"source_parent_title":source_parent["payload"]["title"],
                "source_status":"needsAction","google_status":"completed","source_parent_status":"completed",
                "google_parent_status":"completed","original_unchecked_flag_in_verified_notes":has_original_unchecked_note(rec),
                "google_reported_completed":actual.get("completed"),
                "reason":"Google completed-parent subtask status normalization; original preserved in verified source archive"}
    return None

def order_problem(block,parent_key,rows):
    # Each row is (source key, Google position, Google status). The source
    # sequence is the same archived sequence used for every creation.
    if len(rows)<2: return None
    def unique_positions(items):
        values=[v for _,v,_ in items]
        return all(isinstance(v,str) and bool(v) for v in values) and len(set(values))==len(values)
    def ordered(items):
        if len(items)<2: return True
        if not unique_positions(items): return None
        positions=[v for _,v,_ in items]
        return positions==sorted(positions)
    valid=unique_positions(rows)
    if valid and ordered(rows): return None
    invalid=sum(not isinstance(v,str) or not v for _,v,_ in rows)
    positions=[v for _,v,_ in rows if isinstance(v,str) and v]
    repeated=len(positions)-len(set(positions))
    source_order=[k for k,_,_ in rows]
    google_order=[k for k,_,_ in sorted(rows,key=lambda r:r[1])] if valid else None
    return {"list_key":block["key"],"list_title":block["title"],
            "parent_key":parent_key,"group_type":"subtasks" if parent_key else "top-level tasks",
            "records":len(rows),"reason":"different_order" if valid else "indeterminate_position",
            "missing_or_invalid_positions":invalid,"duplicate_positions":repeated,
            "source_order":source_order,"google_order":google_order,
            "different_rank_count":sum(a!=b for a,b in zip(source_order,google_order)) if valid else None,
            "google_active_records":sum(st=="needsAction" for _,_,st in rows),
            "google_completed_records":sum(st=="completed" for _,_,st in rows),
            "active_relative_order_matches":ordered([r for r in rows if r[2]=="needsAction"]),
            "completed_relative_order_matches":ordered([r for r in rows if r[2]=="completed"])}

def print_order_report(rows):
    print("Sibling order exception groups:",len(rows))
    for item in rows:
        print("  List:",item["list_title"],"| group:",item["group_type"],
              "| records:",item["records"],"| reason:",item["reason"],
              "| different rank count:",item["different_rank_count"],
              "| active order matches:",item["active_relative_order_matches"],
              "| completed order matches:",item["completed_relative_order_matches"],
              "| missing/invalid positions:",item["missing_or_invalid_positions"],
              "| repeated positions:",item["duplicate_positions"])
    if rows: print("Original sequence retained in source archive and order report; no task moves were performed.")

def validate_live(api,base,lm,rm,plan,allow_cascade=False,order_exceptions=None):
    sources={b["key"]:b for b in plan}
    records={r["key"]:b["key"] for b in plan for r in b["records"]}
    if not set(lm)<=set(sources) or not set(rm)<=set(records) or any(records[k] not in lm or (rm[k].get("list_key",records[k])!=records[k]) for k in rm):
        raise Stop("Journal mapping differs from source")
    if len({x["id"] for x in lm.values()})!=len(lm) or set(base["baseline_ids"])&{x["id"] for x in lm.values()}:
        raise Stop("Duplicate or baseline journaled list ID")
    live=api.lists(); live_ids={l["id"] for l in live}; base_ids=set(base["baseline_ids"])
    if len(live_ids)!=len(live) or live_ids!=base_ids|{l["id"] for l in lm.values()}: raise Stop("Google list set changed; wrong account or external changes")
    for lid in base_ids:
        if any(not t.get("deleted") for t in api.tasks(lid)): raise Stop("Existing Google tasks detected; will not modify")
    dates=0; exceptions=[]
    for block in plan:
        lk=block["key"]
        if lk not in lm: continue
        lid=lm[lk]["id"]
        if next(l for l in live if l["id"]==lid).get("title")!=lm[lk]["title"]: raise Stop("Migrated list title changed")
        actual_rows=[t for t in api.tasks(lid) if not t.get("deleted")]
        actual={t["id"]:t for t in actual_rows}
        if len(actual)!=len(actual_rows): raise Stop("Duplicate Google task identifiers in readback")
        bykey={r["key"]:r for r in block["records"]}
        known=[r for r in block["records"] if r["key"] in rm]
        if len({rm[r["key"]]["id"] for r in known})!=len(known) or set(actual)!={rm[r["key"]]["id"] for r in known}: raise Stop("Unexpected/missing tasks in migrated list")
        siblings=defaultdict(list)
        for r in known:
            parent=rm[r["parent"]]["id"] if r["parent"] else None
            a=actual[rm[r["key"]]["id"]]
            problems=verify_record(r,a,parent)
            if problems:
                e=readback_exception(block,r,a,bykey.get(r["parent"]),actual.get(parent),problems) if allow_cascade else None
                if e is None: raise Stop("Verification mismatch for "+r["key"]+": "+", ".join(problems))
                exceptions.append(e)
            siblings[r["parent"]].append((r["key"],a.get("position"),a.get("status")))
            want=r["payload"].get("completed")
            if want and completed_time(a.get("completed"))!=completed_time(want): dates+=1
        for parent_key,rows in siblings.items():
            problem=order_problem(block,parent_key,rows)
            if problem:
                if order_exceptions is None: raise Stop("Sibling order verification mismatch in "+block["title"]+"; run audit-order")
                order_exceptions.append(problem)
    return dates,exceptions

def save_report(root,fingerprint,mode,lm,rm,dates,exceptions,possible,order_exceptions=()):
    report={"source":SOURCE,"source_manifest_sha256":fingerprint,"mode":mode,"imported_lists":len(lm),"imported_records":len(rm),
            "completion_timestamp_differences":dates,"completed_parent_status_exceptions":len(exceptions),
            "possible_source_completed_parent_unchecked_subtasks":len(possible),"exceptions":exceptions,
            "sibling_order_exception_groups":len(order_exceptions),"sibling_order_exceptions":list(order_exceptions),
            "source_archive_unchanged":True,"note":"Original status and sequence preserved in source archive. No update/delete/move operations. Order exceptions are reported, not corrected. This report covers only journaled records checked so far."}
    p=root/("google_compatibility_"+dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".json")
    with p.open("x",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2)
    print("Compatibility report saved:",p.name)
    return p

def pending_readback(api,base,lm,rm,pending,plan,allow,allow_order=False):
    if not base or not pending or pending["kind"]!="task": raise Stop("Only an unresolved task creation in an existing journaled list can be reconciled automatically")
    lk=pending.get("list_key"); k=pending["key"]
    block=next((b for b in plan if b["key"]==lk),None)
    if not block or lk not in lm or k in rm: raise Stop("Pending task/list does not match source and journal")
    record=next((r for r in block["records"] if r["key"]==k),None)
    if not record: raise Stop("Pending source record not found")
    ordered=[r["key"] for r in block["records"]]
    known=[r["key"] for r in block["records"] if r["key"] in rm]
    if known!=ordered[:len(known)] or len(known)>=len(ordered) or ordered[len(known)]!=k: raise Stop("Pending task is not the next expected source record")
    lid=lm[lk]["id"]
    # Include deleted/hidden records in marker search. Never adopt a deleted record.
    rows=api.tasks(lid)
    marker="[Microsoft To Do archive: "+k+"]"
    matching=[a for a in rows if isinstance(a.get("notes"),str) and a["notes"].startswith(marker+"\n")]
    if len(matching)>1 or (matching and matching[0].get("deleted")): raise Stop("Pending record is duplicated or deleted; manual review needed")
    shadow=dict(rm)
    if matching:
        actual=matching[0]
        if actual.get("id") in {v["id"] for v in rm.values()}: raise Stop("Pending marker belongs to an already registered record")
        event={"event":"created","kind":"task","key":k,"list_key":lk,"id":actual["id"],"reconciled_by_readback":True}
        shadow[k]=event
        outcome="present"
    else:
        event={"event":"reconciled_absent","kind":"task","key":k,"list_key":lk,"readbacks":2,"reason":"No pending marker or unjournaled task found in two verified readbacks"}
        outcome="absent"
    # Reject unjournaled records (including extras without our marker), missing records,
    # wrong account, changed notes/status other than opted-in cascade, hierarchy or order.
    order_rows=[] if allow_order else None
    dates,exceptions=validate_live(api,base,lm,shadow,plan,allow,order_rows)
    return outcome,event,shadow,dates,exceptions,block["title"],len(known),len(ordered),order_rows or []

def reconcile(root,fingerprint,api,base,lm,rm,pending,plan,allow,possible,allow_order=False):
    first=pending_readback(api,base,lm,rm,pending,plan,allow,allow_order)
    print("Pending list:",first[5],"| previously recorded in list:",first[6],"of",first[7])
    print("First verified readback:",first[0],"| cumulative verified:",len(first[2]))
    print("Waiting 10 seconds for a second independent readback. No cloud writes.")
    time.sleep(10)
    second=pending_readback(api,base,lm,rm,pending,plan,allow,allow_order)
    if first[0]!=second[0] or first[1]!=second[1] or first[2]!=second[2]: raise Stop("Pending request outcome changed between reads; stop for manual review")
    outcome,event,shadow,dates,exceptions,_,_,_,order_rows=second
    if dates: raise Stop("Completion timestamp difference; manual review needed")
    print_order_report(order_rows)
    print("Second verified readback:",outcome,"| verified records:",len(shadow),"| status exceptions:",len(exceptions),"| completion timestamp differences:",dates)
    phrase="RECORD EXISTING TASK" if outcome=="present" else "RECORD ABSENT TASK"
    print("This action appends one resolution to the local journal ONLY; it performs no Google task writes.")
    if input("Type "+phrase+" to continue: ").strip()!=phrase: print("Cancelled; journal unchanged."); return
    # Reconfirm journal state immediately before append; a lock protects against concurrent importer sessions.
    b,l,r,p=scan_journal(root,fingerprint)
    if (b,l,r,p)!=(base,lm,rm,pending): raise Stop("Journal changed during reconciliation")
    with safe_file(root,STATE).open("a",encoding="utf-8",newline="\n") as f: append(f,event)
    print("Journal reconciliation recorded; previous journal entries retained.")
    print("Verified lists:",len(lm),"| verified records:",len(shadow),"| remaining records:",sum(len(b["records"]) for b in plan)-len(shadow))
    save_report(root,fingerprint,"reconcile",lm,shadow,dates,exceptions,possible,order_rows)

def inaccessible_404(action):
    try:
        action()
    except HTTPStop as e:
        if e.code==404 and e.method=="GET": return
        raise
    raise Stop("Missing list or its task collection is still accessible; no recovery recorded")

def missing_list_readback(api,base,lm,rm,plan,allow,allow_order=False):
    if not base: raise Stop("Existing migration journal required")
    all_expected=set(base["baseline_ids"])|{x["id"] for x in lm.values()}
    live=api.lists(); actual={x["id"] for x in live}
    missing=all_expected-actual
    if len(actual)!=len(live) or len(missing)!=1 or actual-all_expected or missing&set(base["baseline_ids"]):
        raise Stop("Exactly one missing imported list and no other inventory changes required")
    oldid=next(iter(missing))
    candidates=[(k,v) for k,v in lm.items() if v["id"]==oldid]
    if len(candidates)!=1: raise Stop("Missing list not uniquely journaled")
    lk,old=candidates[0]
    block=next((b for b in plan if b["key"]==lk),None)
    if not block: raise Stop("Missing list absent from source")
    recorded={k:r["id"] for k,r in rm.items() if r.get("list_key")==lk}
    if set(recorded)!={r["key"] for r in block["records"]}: raise Stop("Only a fully journaled missing list can be recovered automatically")
    shadow_lm={k:v for k,v in lm.items() if k!=lk}
    shadow_rm={k:v for k,v in rm.items() if k not in recorded}
    inaccessible_404(lambda:api.get_list(oldid))
    inaccessible_404(lambda:api.tasks(oldid))
    order=[] if allow_order else None
    dates,exceptions=validate_live(api,base,shadow_lm,shadow_rm,plan,allow,order)
    if dates: raise Stop("Completion timestamp differences in surviving records; manual review required")
    event={"event":"retired_missing_list","kind":"list","key":lk,
           "old_list_id":oldid,"old_title":old["title"],"record_ids":recorded,"readbacks":2}
    return event,shadow_lm,shadow_rm,dates,exceptions,order or [],len(block["records"])

def recover_list(root,fingerprint,api,base,lm,rm,plan,allow,possible,allow_order=False):
    first=missing_list_readback(api,base,lm,rm,plan,allow,allow_order)
    print("First check: missing list and task collection return 404. Surviving records checked:",len(first[2]))
    print("Waiting 10 seconds before second check. No cloud writes.")
    time.sleep(10)
    second=missing_list_readback(api,base,lm,rm,plan,allow,allow_order)
    if first!=second: raise Stop("Verification changed between reads; no recovery recorded")
    event,shadow_lm,shadow_rm,dates,exceptions,order,total=second
    if any(x.get("event")=="retired_missing_list" and x.get("key")==event["key"] for x in lines(root,STATE)):
        raise Stop("This missing list was already recovered once; manual review needed")
    print("Missing list:",event["old_title"],"| previously journaled:",len(event["record_ids"]),"| original source records:",total)
    print("Verified surviving lists:",len(shadow_lm),"| records:",len(shadow_rm),"| status exceptions:",len(exceptions),"| completion timestamps differing:",dates)
    print_order_report(order)
    print("Proceed only if you believe this list was deleted and want it recreated. Original entries will remain.")
    if input("Type RECORD MISSING LIST to continue: ").strip()!="RECORD MISSING LIST":
        print("Cancelled; journal unchanged."); return
    b,l,r,p=scan_journal(root,fingerprint)
    if (b,l,r,p)!=(base,lm,rm,None): raise Stop("Journal changed during recovery")
    with safe_file(root,STATE).open("a",encoding="utf-8",newline="\n") as f: append(f,event)
    print("Missing list recorded; no Google writes. If pilot was lost, rerun pilot before full.")
    save_report(root,fingerprint,"recover-list",shadow_lm,shadow_rm,dates,exceptions,possible,order)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["preview","pilot","full","verify","audit-order","reconcile","recover-list"])
    parser.add_argument("--allow-completed-parent-subtasks",action="store_true",help="Explicitly accept only unchecked source subtasks that Google marks complete under a completed parent; report each exception.")
    parser.add_argument("--allow-order-differences",action="store_true",help="Explicitly accept only sibling order differences or indeterminate positions; record them in the report. All non-order checks remain enforced.")
    args=parser.parse_args()
    root=root_dir(); configure(root); plan,issues,details,fingerprint=read_plan(root); pilot=select_pilot(plan)
    counts=json.loads(safe_file(root/SOURCE,"summary.json").read_text(encoding="utf-8-sig"))["lists"]
    totals=(len(counts),sum(r["total"] for r in counts),sum(r["completed"] for r in counts),sum(r["steps"] for r in counts),sum(r["attachments"] for r in counts))
    possible=candidates(plan)
    print("Source unchecked subtasks under completed parents (possible exceptions):",len(possible))
    print("Source manifest verified. Lists, parents, completed parents, steps, attachments:",totals)
    print("Google records:",sum(len(l["records"]) for l in plan))
    print("Compatibility counts:",dict(issues))
    print("Pilot:",pilot["title"],"| Records:",len(pilot["records"]))
    if args.mode=="preview":
        report={"source":SOURCE,"counts":totals,"pilot":pilot["title"],"pilot_records":len(pilot["records"]),"issues":dict(issues),"overflow":details,"possible_status_exceptions":possible,"lists":[{"title":l["title"],"records":len(l["records"]),"shared":l["shared"],"owner":l["owner"]} for l in plan]}
        p=root/("google_preview_"+dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".json")
        with p.open("x",encoding="utf-8") as f: json.dump(report,f,ensure_ascii=False,indent=2)
        print("Preview saved:",p.name,"; no cloud connections."); return
    if args.allow_completed_parent_subtasks:
        print("Compatibility mode: preserve completed parents and hierarchy; report source unchecked subtasks marked complete by Google.")
    allow_order=args.allow_order_differences
    if allow_order: print("Order compatibility accepted: report position differences; do not move tasks.")
    # Exclusive lock protects against simultaneous sessions. Crash leaves lock intentionally.
    if args.mode not in ("verify","audit-order") and (root/"google_notes_cleanup_snapshot.json").exists():
        raise Stop("Cleanup phase has begun; use cleanup_google_notes.py verify, not import")
    lock=root/"google_migration.lock"
    with lock.open("x",encoding="utf-8") as f: f.write("Migration in progress; do not remove after crash without review.\n")
    try:
        if args.mode=="reconcile":
            base,lm,rm,pending=scan_journal(root,fingerprint)
            if not pending: raise Stop("No unresolved request; use verify instead")
            if pending.get("kind")!="task": raise Stop("Pending list creation requires manual review; no action taken")
            reconcile(root,fingerprint,auth(root),base,lm,rm,pending,plan,args.allow_completed_parent_subtasks,possible,allow_order)
            return
        base,lm,rm=load_journal(root,fingerprint)
        if args.mode=="recover-list":
            if base is None: raise Stop("Existing journal required")
            recover_list(root,fingerprint,auth(root),base,lm,rm,plan,args.allow_completed_parent_subtasks,possible,allow_order)
            return
        if args.mode in ("full","verify","audit-order") and (base is None or pilot["key"] not in lm or any(r["key"] not in rm for r in pilot["records"])): raise Stop("Complete pilot and review before full/verify")
        api=auth(root)
        dates=0; exceptions=[]; order_rows=[]
        if base is None:
            existing=api.lists()
            if any(not t.get("deleted") for l in existing for t in api.tasks(l["id"])): raise Stop("Existing Google tasks detected; no writes performed")
            base={"event":"baseline","source":fingerprint,"baseline_ids":[l["id"] for l in existing],"baseline_lists":[{"id":l["id"],"title":l.get("title")} for l in existing]}
        else:
            dates,exceptions=validate_live(api,base,lm,rm,plan,args.allow_completed_parent_subtasks,order_rows if allow_order or args.mode=="audit-order" else None)
            print("Previously imported records checked:",len(rm),"| completion timestamps differing:",dates,"| documented status exceptions:",len(exceptions))
            print_order_report(order_rows)
        if args.mode in ("verify","audit-order"):
            if len(lm)!=len(plan) or len(rm)!=sum(len(b["records"]) for b in plan):
                print("Partial migration: not all source records have been imported.")
            print("Read-only check complete; imported",len(lm),"lists and",len(rm),"records; documented status exceptions:",len(exceptions))
            save_report(root,fingerprint,args.mode,lm,rm,dates,exceptions,possible,order_rows); return
        if dates: raise Stop("Completion timestamp differences in previously imported records; run audit-order and review before writes")
        selection=[pilot] if args.mode=="pilot" else plan
        if args.mode=="full" and input("Have you visually reviewed the pilot in Google Tasks? [y/N]: ").strip().lower()!="y": raise Stop("Pilot review required")
        count=sum(r["key"] not in rm for l in selection for r in l["records"])
        print("Will create",sum(l["key"] not in lm for l in selection),"new lists and",count,"new tasks/subtasks. No existing lists or tasks will be updated or deleted.")
        print("Conservative write pacing: at least 2.1 seconds between POST requests; this may take over an hour.")
        phrase="IMPORT PILOT" if args.mode=="pilot" else "IMPORT ALL REMAINING"
        if input("Type "+phrase+" to continue: ").strip()!=phrase: print("Cancelled before writes."); return
        exists=(root/STATE).exists()
        with (safe_file(root,STATE) if exists else root/STATE).open("a" if exists else "x",encoding="utf-8",newline="\n") as f:
            if not exists: append(f,base)
            names={l.get("title") for l in api.lists()}
            for l in selection:
                lk=l["key"]
                if lk in lm and all(r["key"] in rm for r in l["records"]):
                    print("Already verified:",lm[lk]["title"]); continue
                if lk not in lm:
                    name=l["title"]; i=1
                    while name in names:
                        suffix=" (Microsoft To Do"+(f" {i}" if i>1 else "")+")"
                        name=limit(l["title"],1024-len(suffix))[0]+suffix; i+=1
                    lm[lk]=create(f,"list",lk,lambda:api.create_list(name),title=name); names.add(name)
                lid=lm[lk]["id"]; api.allowed.add("/lists/"+part(lid)+"/tasks")
                previous={}
                print("Migrating:",lm[lk]["title"])
                created_here=0
                for r in l["records"]:
                    parent=rm[r["parent"]]["id"] if r["parent"] else None
                    k=r["key"]
                    if k not in rm:
                        rm[k]=create(f,"task",k,lambda:api.create_task(lid,r["payload"],parent,previous.get(parent)),list_key=lk)
                        created_here+=1
                        if created_here%25==0: print("  New records in this list:",created_here,"| cumulative journaled:",len(rm),flush=True)
                    previous[parent]=rm[k]["id"]
                order_rows=[]
                dates,exceptions=validate_live(api,base,lm,rm,plan,args.allow_completed_parent_subtasks,order_rows if allow_order else None)
                print("Verified cumulative records:",len(rm),"| completion timestamp differences:",dates,"| documented status exceptions:",len(exceptions),
                      "| sibling order exception groups:",len(order_rows))
                if dates: raise Stop("Completion timestamp differences; run audit-order and review before further writes")
        print("Finished:",len(lm),"lists;",len(rm),"tasks/subtasks. Original Microsoft archive unchanged.")
        print_order_report(order_rows)
        save_report(root,fingerprint,args.mode,lm,rm,dates,exceptions,possible,order_rows)
        if args.mode=="pilot": print("Inspect pilot in Google Tasks before full migration. Do not edit it yet.")
    finally:
        # Remove only the lock file this invocation created; journal persists.
        lock.unlink()

if __name__=="__main__":
    try: main()
    except KeyboardInterrupt: print("Interrupted. Retain journal and all archives."); sys.exit(1)
    except Stop as e: print("STOP:",e); sys.exit(1)
    except Exception as e: print("STOP:",type(e).__name__,". Retain journal and all archives."); sys.exit(1)
