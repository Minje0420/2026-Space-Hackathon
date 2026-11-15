from pathlib import Path
import gzip, hashlib, importlib.util, json, sys, unittest

HERE=Path(__file__).resolve();sys.path.insert(0,str(HERE.parents[1]/'tools'))
import constellation_raw_archive as original
import constellation_raw_archive_codec as codec
from test_constellation_raw_archive import workspace_directory

class CodecTests(unittest.TestCase):
    def setUp(self):
        self.context=workspace_directory();self.root=self.context.__enter__()
        self.source=self.root/'science/native.txt.gz';self.source.parent.mkdir()
        with gzip.GzipFile(filename=str(self.source),mode='wb',mtime=0)as f:f.write(b'actual raw 0123456789\n'*50)
        original.pack(self.root,[self.source],self.root/'raw/source.tgz',self.root/'raw/source.json',scope='container test only')
    def tearDown(self):self.context.__exit__(None,None,None)
    def transcode(self):return codec.transcode(self.root,self.root/'raw/source.json',self.root/'raw/compact.tar.xz',self.root/'raw/compact.json')
    def test_xz_preserves_native_gzip_member_exactly(self):
        before=self.source.read_bytes();result=self.transcode()
        self.assertEqual(result['container_transcode']['uncompressed_tar_sha256'],result['container_transcode']['restored_tar_sha256'])
        receipt=codec.verify(self.root,self.root/'raw/compact.json',extract=self.root/'restored')
        self.assertEqual(receipt['verified_members'],1)
        self.assertEqual((self.root/'restored/science/native.txt.gz').read_bytes(),before)
        self.assertEqual(self.source.read_bytes(),before)
    def test_frozen_gzip_descriptor_still_verifies(self):
        self.assertEqual(codec.verify(self.root,self.root/'raw/source.json')['codec'],'gzip')
    def test_corrupted_original_refused(self):
        (self.root/'raw/source.tgz').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'transport changed'):self.transcode()
    def test_existing_transcode_never_overwritten(self):
        self.transcode()
        with self.assertRaises(FileExistsError):self.transcode()
    def test_corrupted_new_container_refused(self):
        self.transcode();(self.root/'raw/compact.tar.xz').write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'transfer SHA'):codec.verify(self.root,self.root/'raw/compact.json')
    def test_descriptor_cannot_relabel_raw_member_count(self):
        self.transcode();p=self.root/'raw/compact.json';v=json.loads(p.read_text());v['raw_files']=2;p.write_text(json.dumps(v))
        with self.assertRaisesRegex(ValueError,'counts differ'):codec.verify(self.root,p)
    def test_external_output_refused(self):
        with workspace_directory()as external:
            with self.assertRaises(ValueError):codec.transcode(self.root,self.root/'raw/source.json',external/'raw.tar.xz',self.root/'raw/compact.json')
    def test_unknown_codec_refused(self):
        self.transcode();p=self.root/'raw/compact.json';v=json.loads(p.read_text());v['codec']='mystery';p.write_text(json.dumps(v))
        with self.assertRaisesRegex(ValueError,'Unsupported'):codec.verify(self.root,p)
    def test_unbounded_worker_request_refused(self):
        with self.assertRaisesRegex(ValueError,'one to three'):
            codec.transcode(self.root,self.root/'raw/source.json',self.root/'raw/compact.tar.xz',self.root/'raw/compact.json',threads=0)

class CodecEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.context=workspace_directory();parent=self.context.__enter__()
        self.root=parent/'20261115_orbit_constellation_search';self.root.mkdir()
        self.source=self.root/'raw.csv';self.source.write_bytes(b't,x\n0,42\n')
        original.pack(self.root,[self.source],self.root/'source.tgz',self.root/'source.json',scope='test')
        codec.transcode(self.root,self.root/'source.json',self.root/'compact.tar.xz',self.root/'compact.json')
        codec.verify(self.root,self.root/'compact.json',output=self.root/'stream_receipt.json')
        self.source.unlink()
    def tearDown(self):self.context.__exit__(None,None,None)
    def test_adapter_reads_actual_xz_member_with_original_sha(self):
        reader=codec.archive_evidence_class()(self.root,[{'path':'stream_receipt.json','sha256':original.sha(self.root/'stream_receipt.json')}])
        self.assertFalse(reader.locate('raw.csv')['extracted'])
        with reader.open_binary('raw.csv')as stream:self.assertEqual(stream.read(),b't,x\n0,42\n')
    def test_adapter_retains_parent_archive_sha_checks(self):
        (self.root/'compact.tar.xz').write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'Archive bytes differ'):
            codec.archive_evidence_class()(self.root,[{'path':'stream_receipt.json','sha256':original.sha(self.root/'stream_receipt.json')}])
    def test_xz_cannot_use_fabricated_gzip_verification_receipt(self):
        path=self.root/'stream_receipt.json';r=json.loads(path.read_text());r.pop('codec');path.write_text(json.dumps(r))
        with self.assertRaisesRegex(ValueError,'actual XZ'):
            codec.archive_evidence_class()(self.root,[{'path':'stream_receipt.json','sha256':original.sha(path)}])

if __name__=='__main__':unittest.main()
