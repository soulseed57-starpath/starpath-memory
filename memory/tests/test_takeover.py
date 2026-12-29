import sys,sqlite3,tempfile,unittest
from pathlib import Path
from contextlib import closing
base=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(base/'plus'),str(base/'plus/core')]
import takeover as t

class TestAdoption(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.db=self.root/'data.db'
        self.file=self.root/'AGENTS.md'
        self.raw=('## 工作规则\r\n必须核对来源\r\n'*600).encode()
        self.file.write_bytes(self.raw)

    def test_roundtrip(self):
        doc=self.root/'docs/a.md'
        doc.parent.mkdir()
        doc.write_text('汇报时列出待确认决策\n待核对：待核对项目\npassword=example','utf8')
        t.sync(self.db,self.root,True)
        first=self.file.read_bytes()
        self.assertIn('待核对项目', first.decode())
        self.assertNotIn('汇报时',first.decode())
        t.sync(self.db,self.root,True)
        self.assertEqual(first,self.file.read_bytes())
        doc.write_text('新版本','utf8')
        t.sync(self.db,self.root)
        self.assertNotEqual(first,self.file.read_bytes())
        with closing(sqlite3.connect(self.db)) as c:
            self.assertEqual(t.search(c)['total'],2)
            self.assertEqual(t.search(c,archive=True)['total'],3)
            self.assertEqual(t.search(c,'待核对项目')['total'],0)
            self.assertEqual(t.search(c,'example',archive=True)['total'],0)
            t.verify(c,self.raw)
        t.sync(self.db,self.root,restore=True)
        t.sync(self.db,self.root)
        self.assertEqual(self.file.read_bytes(),self.raw)

    def test_generated_dashboard_upgrade(self):
        old=b'<!-- persistent-memory:managed -->\nGenerated dashboard'
        self.file.write_bytes(old)
        receipt=self.root/'brief.sha256'
        receipt.write_text(t.digest(old),'ascii')
        self.file.write_bytes(old+b' edited')
        with self.assertRaises(RuntimeError):t.sync(self.db,self.root,True)
        self.assertEqual(self.file.read_bytes(),old+b' edited')
        self.file.write_bytes(old)
        t.sync(self.db,self.root,True)
        with closing(sqlite3.connect(self.db)) as c:
            self.assertEqual(t.search(c,item_id=1)['total'],0)
        t.sync(self.db,self.root,restore=True)
        self.assertEqual(self.file.read_bytes(),old)
        t.sync(self.db,self.root,True)
        self.assertTrue(self.file.read_bytes().startswith(t.MARK.encode()))

    def test_external_changes(self):
        t.sync(self.db,self.root,True)
        self.file.write_bytes(b'edited')
        with self.assertRaises(RuntimeError):t.sync(self.db,self.root)
        self.assertEqual(self.file.read_bytes(),b'edited')

    def test_private(self):
        self.file.write_bytes(b'password=example')
        with self.assertRaises(ValueError):t.sync(self.db,self.root,True)
        self.assertEqual(self.file.read_bytes(),b'password=example')

    def test_sensitive_lines(self):
        self.assertEqual(t.safe('示例\n<账号> demo\n凭据示例'),
                         '示例\n〔敏感行已隔离〕\n〔敏感行已隔离〕')

    def test_file_links_are_not_secrets(self):
        reply='已改 [example_module.py](file:///c:/example/%E7%A4%BA%E4%BE%8B/src/packages/sample_app/components/example_module.py#L20-L25) 并通过测试'
        self.assertIsNone(t.PRIVATE.search(reply))
        for secret in ('password=example','api_key=123','sk-' + 'x'*16,
                       'A'*48):
            self.assertIsNotNone(t.PRIVATE.search(secret))

if __name__=='__main__':unittest.main()

