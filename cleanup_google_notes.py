r"""Notes-only cleanup following a verified one-time Microsoft To Do migration.

Requires migrate_google.py and the original verified archive/journal.
No Microsoft/Drive calls, no task/list creations, moves or deletions.
Google task writes are PATCH {"notes": ...} against journaled task IDs only.
Reusable release: configurable full-list exclusions, dynamic record counts.
"""
from __future__ import annotations
import argparse
from collections import Counter
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request
import migrate_google as m

SNAPSHOT="google_notes_cleanup_snapshot.json"
PROGRESS="google_notes_cleanup_progress.jsonl"

VOLATILE={"notes","etag","updated"}
# The list/task response's etag and last modification timestamp may change.
# All other response properties, including raw position strings, are compared.

def digest(obj):
    return hashlib.sha256(m.compact(obj).encode("utf-8")).hexdigest()

def json_new(root,name,obj):
    path=root/name
    with path.open("x",encoding="utf-8",newline="\n") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)
        f.write("\n"); f.flush(); os.fsync(f.fileno())
    return path

def report(root,mode,body):
    name="google_notes_cleanup_"+mode+"_"+dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")+".json"
    return json_new(root,name,body)

def note(row):
    value=row.get("notes","")
    if value is None: return ""
    if not isinstance(value,str): raise m.Stop("Unexpected notes field")
    return value

def stable(row):
    result={k:v for k,v in row.items() if k not in VOLATILE}
    # Optional omitted and false are equivalent for these boolean fields.
    for field in ("deleted","hidden"):
        result[field]=row.get(field,False)
    return result

def excluded_lists(plan,lm,titles):
    casefolded=[t.casefold() for t in titles]
    if len(set(casefolded))!=len(casefolded): raise m.Stop("Duplicate configured cleanup exclusion title")
    keys=set(); ids=set()
    for title in casefolded:
        matches=[b for b in plan if b["title"].casefold()==title]
        if len(matches)!=1: raise m.Stop("Cleanup exclusion absent or ambiguous: "+title)
        b=matches[0]
        if b["key"] not in lm: raise m.Stop("Exclude list not journaled")
        keys.add(b["key"]); ids.add(lm[b["key"]]["id"])
    return keys,ids

def excluded(entry):
    return entry.get("excluded_from_cleanup",False) is True

def context(root):
    cfg=m.configure(root)
    plan,_,_,fp=m.read_plan(root)
    base,lm,rm=m.load_journal(root,fp)
    source_lists={b["key"] for b in plan}
    expected={r["key"]:b["key"] for b in plan for r in b["records"]}
    if not base or set(lm)!=source_lists or set(rm)!=set(expected):
        raise m.Stop("Complete migration required; journal must match all source records and lists")
    if any(rm[k].get("list_key")!=lk for k,lk in expected.items()):
        raise m.Stop("Journal record belongs to wrong list")
    ids=[l["id"] for l in lm.values()]
    baseline=base["baseline_ids"]
    if len(set(ids))!=len(ids) or set(ids)&set(baseline) or len(set(baseline))!=len(baseline):
        raise m.Stop("Unexpected list identifiers")
    pairs=[(lm[lk]["id"],rm[k]["id"]) for k,lk in expected.items()]
    if len(set(pairs))!=len(pairs): raise m.Stop("Duplicate journal task identifiers")
    for lid,tid in pairs: m.part(lid); m.part(tid)
    verified_report=cfg["verification_report"]
    if not re.fullmatch(r"google_compatibility_\d{8}_\d{6}_\d{6}\.json",verified_report):
        raise m.Stop("Set verification_report to the independent verify report filename")
    ver=json.loads(m.safe_file(root,verified_report).read_text(encoding="utf-8-sig"))
    if (ver.get("mode")!="verify" or ver.get("source_manifest_sha256")!=fp
        or ver.get("imported_lists")!=len(source_lists) or ver.get("imported_records")!=len(expected)
        or ver.get("completion_timestamp_differences")!=0 or ver.get("source_archive_unchanged") is not True
        or ver.get("completed_parent_status_exceptions")!=len(ver.get("exceptions",[]))
        or ver.get("sibling_order_exception_groups")!=len(ver.get("sibling_order_exceptions",[]))):
        raise m.Stop("Expected independent final migration verification report")
    # Rebuild descriptions from original bodies, not by stripping a regex or
    # splitting the marker block. Even literal marker-like original text is safe.
    descriptions={}
    for row in m.lines(root/m.SOURCE,"microsoft_tasks.jsonl"):
        k=m.key("task",row["list_id"],row["task"]["id"])
        if k in descriptions: raise m.Stop("Duplicate source task")
        descriptions[k]=m.limit(m.plain(row["task"].get("body")),8192)
    if set(descriptions)!={r["key"] for b in plan for r in b["records"] if r["parent"] is None}:
        raise m.Stop("Original parent description mapping differs")
    excluded_keys,excluded_ids=excluded_lists(plan,lm,cfg["cleanup_exclude_list_titles"])
    desired={}
    for b in plan:
        for r in b["records"]:
            k=r["key"]
            clean,overflow=descriptions[k] if not r["parent"] else ("",False)
            skip=b["key"] in excluded_keys
            if skip: clean,overflow=r["payload"]["notes"],False
            desired[k]={"excluded_from_cleanup":skip,"list_key":b["key"],"list_title":lm[b["key"]]["title"],
                        "list_id":lm[b["key"]]["id"],"task_id":rm[k]["id"],
                        "old_notes":r["payload"]["notes"],"clean_notes":clean,"body_overflow":overflow,
                        "parent_key":r["parent"],"title":r["payload"]["title"]}
    if any(excluded(e)!=(e["list_id"] in excluded_ids) for e in desired.values()):
        raise m.Stop("Excluded list mapping inconsistent")
    return {"plan":plan,"base":base,"lm":lm,"rm":rm,"fp":fp,"desired":desired,
            "journal_hash":m.sha(m.safe_file(root,m.STATE)),
            "verification_hash":m.sha(m.safe_file(root,verified_report)),"verification":ver,"excluded_ids":excluded_ids}

def list_signature(rows):
    result={}
    for row in rows:
        lid=row["id"]; m.part(lid)
        if lid in result: raise m.Stop("Duplicate Google list identifier")
        result[lid]={k:v for k,v in row.items() if k not in {"etag","updated"}}
    return result

def task_map(rows):
    result={}
    for row in rows:
        if row.get("deleted"): continue
        tid=row["id"]; m.part(tid)
        if tid in result: raise m.Stop("Duplicate Google task identifier")
        result[tid]=row
    return result

class Cached:
    def __init__(self,lists,tasks): self._lists=lists; self._tasks=tasks
    def lists(self): return self._lists
    def tasks(self,lid): return self._tasks[lid]

def capture(api,ctx):
    lists=api.lists()
    expected=set(ctx["base"]["baseline_ids"])|{x["id"] for x in ctx["lm"].values()}
    if set(list_signature(lists))!=expected: raise m.Stop("Google list set changed")
    tasks={lid:api.tasks(lid) for lid in expected}
    return Cached(lists,tasks)

def snapshot_body(api,ctx):
    live=capture(api,ctx)
    order=[]
    dates,exc=m.validate_live(live,ctx["base"],ctx["lm"],ctx["rm"],ctx["plan"],True,order)
    ver=ctx["verification"]
    if (dates or exc!=ver["exceptions"] or order!=ver["sibling_order_exceptions"]):
        raise m.Stop("Current live data does not match independent verification exceptions")
    maps={lid:task_map(rows) for lid,rows in live._tasks.items()}
    entries={}
    for k,w in ctx["desired"].items():
        before=maps[w["list_id"]][w["task_id"]]
        if note(before)!=w["old_notes"]: raise m.Stop("Original migration notes changed")
        if not isinstance(before.get("etag"),str) or not before["etag"]:
            raise m.Stop("Missing Google task ETag; no updates permitted")
        entries[k]={**w,"before":before}
    # Use the original pilot list plus examples of original non-empty notes and
    # Google-normalized completed subtasks, when not already covered.
    pilot_block=m.select_pilot(ctx["plan"])
    pilot=[r["key"] for r in pilot_block["records"] if not excluded(entries[r["key"]]) and entries[r["key"]]["old_notes"]!=entries[r["key"]]["clean_notes"]]
    if not pilot:
        eligible=[k for k,w in entries.items() if not excluded(w) and w["old_notes"]!=w["clean_notes"]]
        pilot=eligible[:min(3,len(eligible))]
    for predicate in (
        lambda k: bool(entries[k]["clean_notes"]),
        lambda k: any(e["record_key"]==k for e in exc),
    ):
        if not any(predicate(k) for k in pilot):
            extra=next((k for k,w in entries.items() if not excluded(w) and w["old_notes"]!=w["clean_notes"] and predicate(k)),None)
            if extra is not None: pilot.append(extra)
    return {"format":2,"source_manifest_sha256":ctx["fp"],"journal_sha256":ctx["journal_hash"],
            "verification_sha256":ctx["verification_hash"],"imported_lists":len(ctx["lm"]),
            "excluded_list_ids":sorted(ctx.get("excluded_ids",{w["list_id"] for w in entries.values() if excluded(w)})),
            "lists":list_signature(live.lists()),
            "entries":entries,"pilot_keys":pilot,"status_exceptions":exc,"order_exceptions":order}

def load_snapshot(root,ctx):
    envelope=json.loads(m.safe_file(root,SNAPSHOT).read_text(encoding="utf-8"))
    body=envelope["snapshot"]
    if envelope.get("sha256")!=digest(body): raise m.Stop("Cleanup snapshot SHA-256 mismatch")
    if (body.get("format")!=2 or body.get("source_manifest_sha256")!=ctx["fp"]
        or body.get("journal_sha256")!=ctx["journal_hash"] or body.get("verification_sha256")!=ctx["verification_hash"]):
        raise m.Stop("Cleanup snapshot does not match source, journal and verification report")
    entries=body["entries"]
    if set(entries)!=set(ctx["desired"]): raise m.Stop("Cleanup snapshot record set mismatch")
    for k,e in entries.items():
        w=ctx["desired"][k]
        if {a:b for a,b in e.items() if a!="before"}!=w or note(e["before"])!=w["old_notes"] or e["before"].get("id")!=w["task_id"]:
            raise m.Stop("Cleanup snapshot identity or description mismatch")
    pilot=body["pilot_keys"]
    if (not pilot and any(not excluded(e) and e["old_notes"]!=e["clean_notes"] for e in entries.values())) or len(set(pilot))!=len(pilot) or not set(pilot)<=set(entries) or any(excluded(entries[k]) for k in pilot):
        raise m.Stop("Invalid cleanup pilot")
    if set(body["excluded_list_ids"])!=set(ctx.get("excluded_ids",{w["list_id"] for w in entries.values() if excluded(w)})):
        raise m.Stop("Excluded destination list IDs changed")
    return body

def state_for(entry,actual):
    observed=stable(actual); expected=stable(entry["before"])
    if observed!=expected:
        changed=sorted(k for k in observed.keys()|expected.keys() if observed.get(k)!=expected.get(k) or (k in observed)!=(k in expected))
        raise m.Stop("Non-note Google task fields changed in "+entry["list_title"]+": "+", ".join(changed))
    actual_note=note(actual)
    if excluded(entry):
        if actual_note!=entry["old_notes"]: raise m.Stop("Excluded list notes changed; no cleanup write permitted")
        return "excluded"
    if actual_note==entry["clean_notes"]: return "clean"
    if actual_note==entry["old_notes"]: return "pending"
    raise m.Stop("Google task notes differ from both snapshot and requested cleanup in "+entry["list_title"])

def check(api,body,ctx,only_lid=None):
    if only_lid is None:
        live=capture(api,ctx)
        if list_signature(live.lists())!=body["lists"]: raise m.Stop("Google list metadata changed")
        rows=live._tasks
    else:
        rows={only_lid:api.tasks(only_lid)}
    bylist={}
    for k,e in body["entries"].items():
        bylist.setdefault(e["list_id"],{})[e["task_id"]]=(k,e)
    states={}
    for lid,items in rows.items():
        actual=task_map(items); expected=bylist.get(lid,{})
        if set(actual)!=set(expected): raise m.Stop("Unexpected/missing Google tasks during cleanup")
        for tid,(k,e) in expected.items(): states[k]=state_for(e,actual[tid])
    return states

class NotesAPI:
    """The sole cloud write path: PATCH exact approved task, exact planned note."""
    def __init__(self,api,entries,allowed=()):
        self.api=api; self.entries=entries; self.allowed=set(allowed); self.last_patch=None
        self.blocked_lists={e["list_id"] for e in entries.values() if excluded(e)}
        if not self.allowed<=set(entries) or any(entries[k]["list_id"] in self.blocked_lists for k in self.allowed):
            raise m.Stop("Unapproved cleanup keys or excluded list")
    def lists(self): return self.api.lists()
    def tasks(self,lid): return self.api.tasks(lid)
    def _request(self,method,key,etag=None):
        if key not in self.entries or method not in ("GET","PATCH"): raise m.Stop("Unexpected cleanup request")
        e=self.entries[key]; path="/lists/"+m.part(e["list_id"])+"/tasks/"+m.part(e["task_id"])
        if method=="PATCH":
            if key not in self.allowed or e["list_id"] in self.blocked_lists or excluded(e) or not isinstance(etag,str) or not etag or any(ord(c)<32 or ord(c)>126 for c in etag):
                raise m.Stop("Unapproved PATCH or missing ETag")
            if self.last_patch is not None:
                pause=2.1-(time.monotonic()-self.last_patch)
                if pause>0: time.sleep(pause)
        if not self.api.creds.valid: self.api.creds.refresh(self.api.refresh())
        headers={"Authorization":"Bearer "+self.api.creds.token,"Accept":"application/json"}
        data=None
        if method=="PATCH":
            headers["Content-Type"]="application/json"
            headers["If-Match"]=etag
            data=m.compact({"notes":e["clean_notes"]}).encode("utf-8")
            self.last_patch=time.monotonic()
        request=Request(m.BASE+path,data=data,method=method,headers=headers)
        try:
            with self.api.opener.open(request,timeout=60) as response:
                raw=response.read(16*1024*1024+1)
            if len(raw)>16*1024*1024: raise m.Stop("Oversized Google response")
            result=json.loads(raw)
            if not isinstance(result,dict) or result.get("id")!=e["task_id"]:
                raise m.Stop("Unexpected task response identifier")
            return result
        except HTTPError as err:
            reasons=[]
            try:
                obj=json.loads(err.read(65536)).get("error",{})
                values=[obj.get("status")]+[x.get("reason") for x in obj.get("errors",[]) if isinstance(x,dict)]+[x.get("reason") for x in obj.get("details",[]) if isinstance(x,dict)]
                reasons=sorted({x for x in values if isinstance(x,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,99}",x)})
            except Exception: pass
            raise m.HTTPStop(err.code,method,"Google HTTP "+str(err.code)+" ("+method+"); reasons: "+(", ".join(reasons) or "unavailable")+". Stop and retain snapshot.") from None
    def one(self,key,progress):
        # Read the current task immediately before the conditional PATCH.
        entry=self.entries[key]
        if key not in self.allowed or entry["list_id"] in self.blocked_lists or excluded(entry):
            raise m.Stop("Unapproved or excluded task; no write attempted")
        current=self._request("GET",key)
        if state_for(entry,current)=="clean": return False
        etag=current.get("etag")
        if not isinstance(etag,str) or not etag: raise m.Stop("Missing current task ETag")
        m.append(progress,{"event":"intent","source_key":key,"before_etag":etag})
        updated=self._request("PATCH",key,etag)
        if state_for(entry,updated)!="clean": raise m.Stop("PATCH response did not contain expected notes")
        fresh=self._request("GET",key)
        if state_for(entry,fresh)!="clean": raise m.Stop("Independent task readback did not confirm cleanup")
        m.append(progress,{"event":"verified","source_key":key})
        return True

def summary(body,states):
    entries=body["entries"]
    return {"lists":body["imported_lists"],"task_records":len(entries),
            "clean_records":sum(s=="clean" for s in states.values()),
            "pending_records":sum(s=="pending" for s in states.values()),
            "excluded_records_unchanged":sum(s=="excluded" for s in states.values()),
            "eligible_records":sum(not excluded(e) for e in entries.values()),
            "empty_final_notes":sum(not e["clean_notes"] for e in entries.values() if not excluded(e)),
            "nonempty_final_notes":sum(bool(e["clean_notes"]) for e in entries.values() if not excluded(e)),
            "original_description_overflow":sum(e["body_overflow"] for e in entries.values() if not excluded(e)),
            "pilot_records":len(body["pilot_keys"]),
            "pilot_clean":sum(states.get(k)=="clean" for k in body["pilot_keys"]),
            "known_status_exceptions":len(body["status_exceptions"]),
            "known_order_exception_groups":len(body["order_exceptions"]),
            "source_manifest_sha256":body["source_manifest_sha256"],
            "original_journal_sha256":body["journal_sha256"]}

def print_summary(s):
    for field in ("lists","task_records","eligible_records","clean_records","pending_records","excluded_records_unchanged","empty_final_notes",
                  "nonempty_final_notes","original_description_overflow","pilot_records","pilot_clean",
                  "known_status_exceptions","known_order_exception_groups"):
        print(field.replace("_"," ").capitalize()+":",s[field])

def perform(root,api,ctx,body,mode):
    states=check(api,body,ctx)
    pilot=set(body["pilot_keys"])
    if mode=="verify":
        s=summary(body,states); print_summary(s)
        p=report(root,"verify",s); print("Read-only verification report:",p.name)
        if s["pending_records"]: print("Cleanup is not yet complete.")
        else: print("All eligible notes verified; excluded list notes unchanged. Other snapshotted Google fields unchanged (except server etag/updated).")
        return
    if mode=="pilot":
        if any(state=="clean" and key not in pilot and body["entries"][key]["old_notes"]!=body["entries"][key]["clean_notes"] for key,state in states.items()):
            raise m.Stop("Cleanup has progressed beyond pilot; use verify or full")
        wanted=[k for k in body["pilot_keys"] if states[k]=="pending"]
        phrase="CLEAN PILOT NOTES"
        print("Pilot tasks (local display only):")
        for k in body["pilot_keys"]:
            e=body["entries"][k]
            print(" ",e["list_title"],"|",e["title"],"| final notes:", "nonempty" if e["clean_notes"] else "empty")
    else:
        if any(states[k]!="clean" for k in pilot): raise m.Stop("Complete and review cleanup pilot first")
        if input("Have you reviewed the cleaned pilot in Google Tasks? [y/N]: ").strip().lower()!="y": raise m.Stop("Pilot review required")
        wanted=[k for k,s in states.items() if s=="pending"]
        phrase="CLEAN ALL REMAINING NOTES"
    if any(excluded(body["entries"][k]) for k in wanted): raise m.Stop("Excluded record in cleanup selection")
    print("Will change notes only for",len(wanted),"journaled task records. No create, move or delete operations.")
    print("Excluded-list records unchanged:",sum(s=="excluded" for s in states.values()))
    if not wanted:
        print("No notes require changes in this mode."); print_summary(summary(body,states)); return
    if input("Type "+phrase+" to continue: ").strip()!=phrase: print("Cancelled before writes."); return
    if m.sha(m.safe_file(root,m.STATE))!=ctx["journal_hash"]: raise m.Stop("Original migration journal changed")
    again=check(api,body,ctx)
    if again!=states: raise m.Stop("Google notes changed while awaiting confirmation")
    writer=NotesAPI(api,body["entries"],wanted)
    p=root/PROGRESS
    path=m.safe_file(root,PROGRESS) if p.exists() else p
    count=0
    with path.open("a" if p.exists() else "x",encoding="utf-8",newline="\n") as f:
        grouped={}
        for k in wanted: grouped.setdefault(body["entries"][k]["list_id"],[]).append(k)
        for lid,keys in grouped.items():
            print("Cleaning:",body["entries"][keys[0]]["list_title"])
            for k in keys:
                if writer.one(k,f): count+=1
                if count and count%25==0: print("  Notes cleaned this run:",count,flush=True)
            group=check(api,body,ctx,lid)
            if any(group[k]!="clean" for k in keys): raise m.Stop("List-level cleanup readback incomplete")
    if m.sha(m.safe_file(root,m.STATE))!=ctx["journal_hash"]: raise m.Stop("Original migration journal changed")
    after=check(api,body,ctx)
    if any(after[k]!="clean" for k in wanted): raise m.Stop("Cleanup final readback incomplete")
    s=summary(body,after); s["updated_this_run"]=count
    print_summary(s)
    p=report(root,mode,s); print("Cleanup report:",p.name)
    if mode=="pilot": print("Review cleaned pilot in Google Tasks; do not change it.")
    else: print("Cleanup complete. Run independent cleanup verify.")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["preview","pilot","full","verify"])
    args=parser.parse_args()
    root=m.root_dir()
    if Path(__file__).resolve().parent!=root.resolve(): raise m.Stop("Place cleanup script in migration working directory")
    lock=root/"google_migration.lock"
    with lock.open("x",encoding="utf-8") as f: f.write("Notes cleanup; retain after a crash until reviewed.\n")
    try:
        ctx=context(root)
        if args.mode=="preview":
            if (root/SNAPSHOT).exists(): raise m.Stop("Cleanup snapshot already exists; use verify or pilot, do not overwrite it")
            api=m.auth(root)
            body=snapshot_body(api,ctx)
            envelope={"sha256":digest(body),"snapshot":body}
            json_new(root,SNAPSHOT,envelope)
            states={k:"excluded" if excluded(e) else ("clean" if e["old_notes"]==e["clean_notes"] else "pending") for k,e in body["entries"].items()}
            s=summary(body,states); print_summary(s)
            p=report(root,"preview",s); print("Preview report:",p.name)
            print("Private original Google notes and comparison fields saved in",SNAPSHOT)
            print("Preview complete. No Google task writes; original migration journal unchanged.")
        else:
            body=load_snapshot(root,ctx)
            api=m.auth(root)
            perform(root,api,ctx,body,args.mode)
    finally:
        lock.unlink()

if __name__=="__main__":
    try: main()
    except KeyboardInterrupt: print("Interrupted. Keep snapshot, journal, and progress file."); sys.exit(1)
    except m.Stop as e: print("STOP:",e); sys.exit(1)
    except Exception as e: print("STOP:",type(e).__name__,". Retain snapshot, journal, and progress file."); sys.exit(1)
