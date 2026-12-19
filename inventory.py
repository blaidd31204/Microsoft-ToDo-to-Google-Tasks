"""Phase 1 only: read-only Microsoft To Do / Google Tasks inventory.
No migration, deletion, task updates, token files, or linked-file downloads.
"""
from __future__ import annotations
import argparse
import csv
import datetime as dt
import hashlib
import html
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import uuid
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

MS_HOST = 'graph.microsoft.com'
GO_HOST = 'tasks.googleapis.com'
MS_SCOPE = 'https://graph.microsoft.com/Tasks.Read'
GO_SCOPE = 'https://www.googleapis.com/auth/tasks.readonly'
MAX_BYTES = 64 * 1024 * 1024
ID = r'[^/]+?'
MS_PATH = re.compile(r'/v1\.0/me/todo/lists(?:/' + ID + r'/tasks(?:/' + ID + r'(?:/(?:checklistItems|linkedResources|attachments)(?:/' + ID + r'(?:/\$value)?)?)?)?)?')
GO_PATH = re.compile(r'/tasks/v1/(?:users/@me/lists|lists/' + ID + r'/tasks)')

class SafeError(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SafeError('HTTP redirect blocked')


def segment(value):
    if not isinstance(value, str) or not value or value in ('.', '..') or any(ord(c) < 32 for c in value):
        raise SafeError('Invalid API identifier')
    return quote(value, safe='')


def validate_url(url, host, expected_path):
    p = urlsplit(url)
    pattern = MS_PATH if host == MS_HOST else GO_PATH if host == GO_HOST else None
    if (not pattern or p.scheme != 'https' or p.netloc != host or p.fragment
            or not pattern.fullmatch(p.path) or unquote(p.path) != unquote(expected_path)
            or any(s in ('.', '..') for s in unquote(p.path).split('/'))):
        raise SafeError('Unexpected API URL blocked')


class Reader:
    def __init__(self, host, token, audit):
        self.host, self.token, self.audit = host, token, audit
        self.opener = build_opener(NoRedirect())

    def get(self, path, url=None, binary=False):
        url = url or ('https://' + self.host + path)
        validate_url(url, self.host, path)
        for attempt in range(5):
            try:
                req = Request(url, method='GET', headers={'Authorization': 'Bearer ' + self.token(), 'Accept': '*/*' if binary else 'application/json'})
                self.audit('GET', self.host, path, 'attempt')
                with self.opener.open(req, timeout=45) as response:
                    data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise SafeError('Response exceeds 64 MiB safety limit')
                self.audit('GET', self.host, path, 'ok')
                if binary:
                    return data
                obj = json.loads(data)
                if not isinstance(obj, dict):
                    raise SafeError('Unexpected JSON response')
                return obj
            except HTTPError as exc:
                self.audit('GET', self.host, path, str(exc.code))
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 4:
                    raise SafeError(f'HTTP {exc.code}') from None
                delay = exc.headers.get('Retry-After', '')
                time.sleep(min(120, int(delay)) if delay.isdigit() else 2 ** attempt)
            except (URLError, TimeoutError):
                if attempt == 4:
                    raise SafeError('Network failure') from None
                time.sleep(2 ** attempt)
        raise SafeError('Retry limit reached')

    def pages(self, path, params=None):
        base = 'https://' + self.host + path
        query = dict(params or {})
        url = base + ('?' + urlencode(query) if query else '')
        seen = set()
        key = 'value' if self.host == MS_HOST else 'items'
        for _ in range(10000):
            if url in seen:
                raise SafeError('Repeated page token')
            seen.add(url)
            obj = self.get(path, url)
            rows = obj.get(key, [] if self.host == GO_HOST else None)
            if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
                raise SafeError('Unexpected collection response')
            yield from rows
            if self.host == MS_HOST:
                url = obj.get('@odata.nextLink')
                if not url:
                    return
            else:
                token = obj.get('nextPageToken')
                if not token:
                    return
                url = base + '?' + urlencode({**query, 'pageToken': token})
        raise SafeError('Pagination safety limit reached')


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def is_reparse(path):
    s = path.lstat()
    return path.is_symlink() or bool(getattr(s, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 1024))


def checked_root():
    if os.name != 'nt' or not os.environ.get('LOCALAPPDATA'):
        raise SafeError('Run on Windows with LOCALAPPDATA configured')
    local = Path(os.environ['LOCALAPPDATA'])
    root = Path(__file__).resolve().parent
    if root.parent != local.resolve() or not re.fullmatch(r'ToDoMigrationRun-[A-Za-z0-9_-]+',root.name):
        raise SafeError('Use a fresh folder directly under LOCALAPPDATA named ToDoMigrationRun-<label>')
    if not root.is_dir() or is_reparse(root) or root.resolve() != root.absolute():
        raise SafeError('Working directory missing, redirected, or linked')
    if Path(__file__).resolve().parent != root.resolve():
        raise SafeError('Extract directly into the dedicated run folder')
    for name, value in os.environ.items():
        if name.upper() in ('ONEDRIVE', 'ONEDRIVECONSUMER', 'ONEDRIVECOMMERCIAL') and value:
            if root.resolve().is_relative_to(Path(value).resolve()):
                raise SafeError('Working directory is within a known OneDrive root')
    return root


def read_config(root, filename):
    path = root / filename
    if not path.is_file() or is_reparse(path) or path.resolve().parent != root.resolve():
        raise SafeError(f'Missing or redirected {filename}')
    if path.stat().st_size > 65536:
        raise SafeError('Credentials file exceeds expected size')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def csv_safe(value):
    text = str(value if value is not None else '')
    # Prevent formula injection if opened in Excel. Original values remain in JSONL.
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t','\r','\n')) else text


class Archive:
    def __init__(self, run):
        self.run = run
        self.errors = []
        self.rows = []
        self.files = {}
        self.seq = 0

    def write(self, filename, obj):
        if filename not in self.files:
            self.files[filename] = (self.run / filename).open('x', encoding='utf-8', newline='\n')
        f = self.files[filename]
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')
        f.flush()

    def audit(self, method, host, path, result):
        self.write('api_log.jsonl', dict(time=now(), method=method, host=host, path=path, result=result))

    def error(self, service, context, exc):
        msg = str(exc) if isinstance(exc, SafeError) else type(exc).__name__
        row = dict(service=service, context=context, error=msg)
        self.errors.append(row)
        self.write('errors.jsonl', row)
        print('  WARNING:', service, msg)

    def collect(self, reader, path, service, params=None):
        values = []
        try:
            for item in reader.pages(path, params):
                values.append(item)
        except Exception as exc:
            self.error(service, path, exc)
        return values

    def attachment(self, reader, path, meta):
        self.seq += 1
        result = {'metadata': meta}
        try:
            data = reader.get(path + '/$value', binary=True)
            # Use an inert generated extension; never use server-supplied filenames as paths.
            filename = f'attachment_{self.seq:08d}.bin'
            with (self.run / filename).open('xb') as f:
                f.write(data)
            result.update(file=filename, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            if isinstance(meta.get('size'), int) and meta['size'] != len(data):
                self.error('Microsoft', path, SafeError('Attachment size mismatch'))
        except Exception as exc:
            self.error('Microsoft', path, exc)
            result['file'] = None
        return result

    def microsoft(self, reader):
        base = '/v1.0/me/todo/lists'
        for group in self.collect(reader, base, 'Microsoft'):
            self.write('microsoft_lists.jsonl', group)
            path = base + '/' + segment(group['id']) + '/tasks'
            row = dict(service='Microsoft', name=group.get('displayName',''), shared=group.get('isShared','unknown'), owner=group.get('isOwner','unknown'), total=0, completed=0, steps=0, attachments=0, deleted=0)
            self.rows.append(row)
            print('Microsoft list:', row['name'])
            for task in self.collect(reader, path, 'Microsoft'):
                taskpath = path + '/' + segment(task['id'])
                # Archive raw task first, even if child collections later fail.
                self.write('microsoft_tasks.jsonl', {'list_id':group['id'], 'task':task})
                row['total'] += 1
                row['completed'] += task.get('status') == 'completed'
                for relation in ('checklistItems','linkedResources','attachments'):
                    children = self.collect(reader, taskpath + '/' + relation, 'Microsoft')
                    self.write('microsoft_children.jsonl', {'list_id':group['id'], 'task_id':task['id'], 'relation':relation, 'items':children})
                    if relation == 'checklistItems':
                        row['steps'] += len(children)
                    if relation == 'attachments':
                        row['attachments'] += len(children)
                        for item in children:
                            detail = self.attachment(reader, taskpath + '/attachments/' + segment(item['id']), item)
                            self.write('microsoft_attachments.jsonl', {'list_id':group['id'], 'task_id':task['id'], **detail})

    def google(self, reader):
        for group in self.collect(reader, '/tasks/v1/users/@me/lists', 'Google', {'maxResults':100}):
            self.write('google_lists.jsonl', group)
            row = dict(service='Google', name=group.get('title',''), shared='', owner='', total=0, completed=0, steps=0, attachments='', deleted=0)
            self.rows.append(row)
            print('Google list:', row['name'])
            for task in self.collect(reader, '/tasks/v1/lists/' + segment(group['id']) + '/tasks', 'Google', {'maxResults':100,'showCompleted':'true','showHidden':'true','showDeleted':'true','showAssigned':'true'}):
                self.write('google_tasks.jsonl', {'list_id':group['id'], 'task':task})
                if task.get('deleted'):
                    row['deleted'] += 1
                else:
                    row['total'] += 1
                    row['completed'] += task.get('status') == 'completed'
                    row['steps'] += bool(task.get('parent'))

    def finish(self, status):
        if any(r['service']=='Microsoft' for r in self.rows) or not any(r['service']=='Google' for r in self.rows):
            for name in ('microsoft_lists.jsonl','microsoft_tasks.jsonl','microsoft_children.jsonl','microsoft_attachments.jsonl','errors.jsonl'):
                if name not in self.files:
                    self.files[name]=(self.run/name).open('x',encoding='utf-8',newline='\n')
        for f in self.files.values():
            f.close()
        columns = ['service','name','shared','owner','total','completed','steps','attachments','deleted']
        with (self.run / 'inventory.csv').open('x', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(columns)
            w.writerows([[csv_safe(r[c]) for c in columns] for r in self.rows])
        summary = {'status':status, 'finished':now(), 'errors':len(self.errors), 'lists':self.rows}
        with (self.run / 'summary.json').open('x', encoding='utf-8') as f:
            f.write(json.dumps(summary, ensure_ascii=False, indent=2))
        esc = lambda x: html.escape(str(x))
        table = '<tr>' + ''.join('<th>'+esc(c)+'</th>' for c in columns) + '</tr>'
        table += ''.join('<tr>'+''.join('<td>'+esc(r[c])+'</td>' for c in columns)+'</tr>' for r in self.rows)
        doc = '<!doctype html><html lang="en"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'"><title>Task inventory</title><style>body{font:16px system-ui;margin:32px;color:#20252b}table{border-collapse:collapse;width:100%}td,th{padding:8px;border:1px solid #aaa;text-align:left}th{background:#e9eef5}</style><h1>Read-only task inventory</h1><p>Status: '+esc(status)+' | Recorded errors: '+str(len(self.errors))+'</p><p>Microsoft total includes parent tasks only; Google total includes non-deleted subtasks. Deleted Google records are counted separately. Counts are API-visible only. No task writes attempted.</p><table>'+table+'</table><p>See summary.json and errors.jsonl (if present). JSONL contains private task data.</p></html>'
        with (self.run / 'inventory.html').open('x', encoding='utf-8') as f:
            f.write(doc)
        # Manifest covers only files created inside this new run directory.
        with (self.run / 'sha256.txt').open('x', encoding='utf-8') as f:
            for path in sorted(self.run.iterdir()):
                if path.name != 'sha256.txt' and path.is_file() and not is_reparse(path):
                    with path.open('rb') as source:
                        digest = hashlib.file_digest(source, 'sha256').hexdigest()
                    f.write(f'{digest}  {path.name}\n')


if __name__ == "__main__":
    print("Run graph_inventory.py instead (Microsoft Graph Explorer GET-only archive).")
    sys.exit(1)
