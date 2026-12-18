"""Read-only attachment inspection; optional Graph GET comparison. Never writes files."""
import argparse
import base64
import hashlib
import json
import re
import sys
import migrate_google as m
import inventory as inv
import graph_inventory as graph

def digest(data): return hashlib.sha256(data).hexdigest()

def inspect(row,local,reader):
    meta=row["metadata"]; expected=meta.get("size")
    print("Archive file:",row["file"],"| original filename:",meta.get("name"),
          "| metadata size:",expected,"| archived bytes:",len(local),"| SHA256 verified:",digest(local)==row["sha256"])
    if meta.get("contentType")=="image/jpeg" or local.startswith(b"\xff\xd8"):
        end=local.rfind(b"\xff\xd9")
        print("  JPEG start marker:",local.startswith(b"\xff\xd8"),"| last end marker found:",end>=0,
              "| bytes after marker:",len(local)-end-2 if end>=0 else "not applicable")
        print("  Markers alone do not establish image completeness.")
    if reader is None: return
    path="/v1.0/me/todo/lists/"+inv.segment(row["list_id"])+"/tasks/"+inv.segment(row["task_id"])+"/attachments/"+inv.segment(meta["id"])
    decoded=raw=None
    try:
        obj=reader.get(path); b64=obj.get("contentBytes")
        if isinstance(b64,str) and b64:
            decoded=base64.b64decode(b64,validate=True)
            print("  Decoded Base64 bytes:",len(decoded),"| matches archive:",decoded==local)
        else: print("  Base64 unavailable")
    except Exception as e: print("  Base64 request failed:",type(e).__name__)
    try:
        raw=reader.get(path+"/$value",binary=True)
        print("  Fresh raw bytes:",len(raw),"| matches archive:",raw==local)
    except Exception as e: print("  Raw request failed:",type(e).__name__)
    print("  Both API methods equal archive:",raw is not None and decoded is not None and raw==decoded==local)

def main():
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true",help="Optional independent Graph read-only comparison")
    args=p.parse_args();root=m.root_dir();m.configure(root);folder=root/m.SOURCE
    if not folder.is_dir() or m.linked(folder) or folder.resolve()!=folder.absolute():raise m.Stop("Invalid archive folder")
    manifest=m.safe_file(folder,"sha256.txt")
    hashes={}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected,sep,name=line.partition("  ")
        if not sep or not re.fullmatch(r"[0-9a-f]{64}",expected) or name in hashes or m.sha(m.safe_file(folder,name))!=expected:raise m.Stop("Archive manifest mismatch")
        hashes[name]=expected
    if "microsoft_attachments.jsonl" not in hashes:raise m.Stop("Attachment index not covered by manifest")
    rows=m.lines(folder,"microsoft_attachments.jsonl"); checked=[]
    for row in rows:
        name=row.get("file")
        if not isinstance(name,str) or not re.fullmatch(r"attachment_\d{8}\.bin",name) or name not in hashes:raise m.Stop("Missing or invalid archive attachment")
        path=m.safe_file(folder,name)
        if path.stat().st_size>inv.MAX_BYTES:raise m.Stop("Attachment exceeds local diagnostic size limit")
        data=path.read_bytes()
        if digest(data)!=row.get("sha256") or len(data)!=row.get("bytes"):raise m.Stop("Attachment bytes mismatch")
        checked.append((row,data))
    reader=None
    if args.live and checked:
        print("Graph Explorer: confirm correct account, Tasks.Read only plus sign-in, clipboard sync off.")
        if input("Proceed with attachment GETs [y/N]: ").strip().lower()!="y":return
        token=graph.read_token();reader=inv.Reader(inv.MS_HOST,lambda:token,lambda *a:None)
    print("Archived attachments:",len(checked))
    for row,data in checked:inspect(row,data,reader)
    print("Finished. No file or cloud writes. Manually save originals if discrepancies remain.")

if __name__=="__main__":
    try:main()
    except KeyboardInterrupt: print("Cancelled.");sys.exit(1)
    except m.Stop as e:print("STOP:",e);sys.exit(1)
    except Exception as e:print("STOP:",type(e).__name__);sys.exit(1)
