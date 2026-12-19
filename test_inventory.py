import csv
import json
from pathlib import Path
import tempfile
import unittest
from inventory import Archive, Reader, SafeError, MS_HOST, GO_HOST, validate_url, segment, csv_safe

class Fake:
    def pages(self,path,params=None):
        if path == '/v1.0/me/todo/lists': return iter([{'id':'list','displayName':'<script>bad</script>','isShared':True,'isOwner':False}])
        if path.endswith('/checklistItems'): return iter([{'id':'step','isChecked':True}])
        if path.endswith('/linkedResources'): return iter([{'id':'link','webUrl':'https://example.invalid'}])
        if path.endswith('/attachments'): return iter([{'id':'attachment','name':'../../unwanted.exe','size':3}])
        if path == '/v1.0/me/todo/lists/list/tasks': return iter([{'id':'task','status':'completed','title':'example'}])
        if path == '/tasks/v1/users/@me/lists': return iter([{'id':'g','title':'=1+1'}])
        if path == '/tasks/v1/lists/g/tasks':
            assert params['showCompleted'] == params['showHidden'] == params['showDeleted'] == 'true'
            return iter([{'id':'a','status':'completed'},{'id':'b','parent':'a'},{'id':'c','deleted':True}])
        raise AssertionError(path)
    def get(self,path,binary=False):
        assert binary and path.endswith('/attachments/attachment/$value')
        return b'abc'

class Tests(unittest.TestCase):
    def test_url(self):
        path='/v1.0/me/todo/lists/a%3D/tasks'
        validate_url('https://graph.microsoft.com'+path+'?$skiptoken=x',MS_HOST,path)
        for bad in ['https://evil.invalid'+path,'http://graph.microsoft.com'+path,'https://graph.microsoft.com/v1.0/me/drive/root','https://graph.microsoft.com@evil.invalid'+path,'https://graph.microsoft.com'+path+'/other']:
            with self.assertRaises(SafeError): validate_url(bad,MS_HOST,path)
        self.assertEqual(segment('a/b'), 'a%2Fb')
        with self.assertRaises(SafeError): segment('..')
    def test_paging(self):
        reader=Reader(GO_HOST,lambda:'fake',lambda *a:None)
        replies=iter([{'items':[{'id':'a'}],'nextPageToken':'more'},{'items':[{'id':'b'}]}])
        urls=[]
        def get(path,url):
            urls.append(url)
            return next(replies)
        reader.get=get
        self.assertEqual([x['id'] for x in reader.pages('/tasks/v1/users/@me/lists',{'maxResults':100})],['a','b'])
        self.assertIn('pageToken=more',urls[1])
        self.assertIn('maxResults=100',urls[1])
    def test_ms_paging(self):
        r=Reader(MS_HOST,lambda:'fake',lambda *a:None)
        p='/v1.0/me/todo/lists'
        replies=iter([{'value':[{'id':'1'}],'@odata.nextLink':'https://graph.microsoft.com'+p+'?$skiptoken=more'},{'value':[{'id':'2'}]}])
        r.get=lambda path,url:next(replies)
        self.assertEqual(len(list(r.pages(p))),2)
    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            a=Archive(p); a.microsoft(Fake()); a.google(Fake()); a.finish('complete')
            s=json.loads((p/'summary.json').read_text())
            self.assertEqual(s['lists'][0]['completed'],1)
            self.assertEqual(s['lists'][0]['attachments'],1)
            self.assertEqual(s['lists'][1]['total'],2)
            self.assertEqual(s['lists'][1]['deleted'],1)
            self.assertEqual((p/'attachment_00000001.bin').read_bytes(),b'abc')
            self.assertFalse((p/'unwanted.exe').exists())
            self.assertIn('&lt;script&gt;', (p/'inventory.html').read_text())
            self.assertIn("'=1+1", (p/'inventory.csv').read_text(encoding='utf-8-sig'))
            self.assertIn('attachment_00000001.bin',(p/'sha256.txt').read_text())
    def test_partial(self):
        class Broken:
            def pages(self,*a):
                yield {'id':'1'}
                raise SafeError('HTTP 403')
        with tempfile.TemporaryDirectory() as tmp:
            a=Archive(Path(tmp)); self.assertEqual(a.collect(Broken(),'/x','Microsoft'),[{'id':'1'}]); self.assertEqual(len(a.errors),1); a.finish('incomplete')
    def test_csv(self): self.assertEqual(csv_safe(' =1'),"' =1")

if __name__=='__main__': unittest.main()
