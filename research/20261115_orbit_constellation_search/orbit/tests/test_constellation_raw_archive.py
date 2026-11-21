import hashlib, importlib.util, io, json, pathlib, shutil, tarfile, unittest, uuid
from contextlib import contextmanager

HERE = pathlib.Path(__file__).resolve()
TEST_TEMP = HERE.parents[1] / '.test_temp'
spec = importlib.util.spec_from_file_location('raw_archive', HERE.parents[1] / 'tools/constellation_raw_archive.py')
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)

@contextmanager
def workspace_directory():
    TEST_TEMP.mkdir(exist_ok=True)
    path = TEST_TEMP / ('archive_test_' + uuid.uuid4().hex)
    path.mkdir(mode=0o777)
    if not path.resolve().is_relative_to(TEST_TEMP.resolve()):
        raise ValueError('Temporary test files must remain within this working orbit')
    try:
        yield path
    finally:
        if not path.resolve().is_relative_to(TEST_TEMP.resolve()):
            raise ValueError('Refuse recursive cleanup outside the explicit test workspace')
        shutil.rmtree(path)

class RawArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = workspace_directory()
        self.root = self.temp.__enter__()
        self.files = []
        for name, data in [('cases/one/windows.csv', b'a,b\n1,2\n'), ('cases/two/state.txt', b'\x00exact\xff\n')]:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self.files.append(path)
    def tearDown(self): self.temp.__exit__(None, None, None)
    def pack(self):
        return archive.pack(self.root, self.files, self.root / 'raw/all.tgz', self.root / 'raw/all.json', scope='test only')
    def rewrite_archive(self, transform):
        path = self.root / 'raw/all.tgz'
        with tarfile.open(path, 'r:gz') as handle:
            members = [(m, handle.extractfile(m).read()) for m in handle]
        with tarfile.open(path, 'w:gz') as handle:
            for member, data in transform(members):
                handle.addfile(member, io.BytesIO(data) if member.isfile() else None)
        descriptor_path = self.root / 'raw/all.json'
        descriptor = json.loads(descriptor_path.read_text())
        descriptor['sha256'] = archive.sha(path)
        descriptor_path.write_text(json.dumps(descriptor))
    def test_stream_verify_preserves_exact_original_bytes(self):
        before = {p: p.read_bytes() for p in self.files}
        self.pack()
        result = archive.verify(self.root, self.root / 'raw/all.json', output=self.root / 'receipt.json')
        self.assertEqual(result['verified_members'], 2)
        self.assertEqual(result['storage'], 'verified_archive_members')
        self.assertEqual(result['extracted_members'], 0)
        self.assertEqual(before, {p: p.read_bytes() for p in self.files})
    def test_selected_extraction_is_byte_exact(self):
        self.pack()
        result = archive.verify(self.root, self.root / 'raw/all.json', extract=self.root / 'new', prefixes=['cases/one'])
        self.assertEqual(result['extracted_members'], 1)
        self.assertEqual((self.root / 'new/cases/one/windows.csv').read_bytes(), self.files[0].read_bytes())
        self.assertFalse((self.root / 'new/cases/two/state.txt').exists())
    def test_corrupted_archive_is_rejected(self):
        self.pack()
        path = self.root / 'raw/all.tgz'
        data = bytearray(path.read_bytes()); data[len(data)//2] ^= 1; path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'transfer SHA'):
            archive.verify(self.root, self.root / 'raw/all.json')
    def test_modified_manifest_sidecar_is_rejected(self):
        result = self.pack()
        (self.root / result['manifest_gzip']).write_bytes(b'broken')
        with self.assertRaisesRegex(ValueError, 'transfer SHA'):
            archive.verify(self.root, self.root / 'raw/all.json')
    def test_member_hash_detects_damage_even_with_updated_archive_hash(self):
        self.pack()
        def damage(members):
            member, data = members[0]
            members[0] = member, bytes([data[0] ^ 1]) + data[1:]
            return members
        self.rewrite_archive(damage)
        with self.assertRaisesRegex(ValueError, 'member byte SHA'):
            archive.verify(self.root, self.root / 'raw/all.json')
    def test_missing_member_is_rejected(self):
        self.pack()
        self.rewrite_archive(lambda members: members[1:])
        with self.assertRaisesRegex(ValueError, 'Missing raw member'):
            archive.verify(self.root, self.root / 'raw/all.json')
    def test_link_member_is_rejected(self):
        self.pack()
        def link(members):
            member, data = members[0]
            member.type = tarfile.SYMTYPE; member.linkname = '../outside'; member.size = 0
            members[0] = member, b''
            return members
        self.rewrite_archive(link)
        with self.assertRaisesRegex(ValueError, 'only regular files'):
            archive.verify(self.root, self.root / 'raw/all.json')
    def test_never_overwrites_existing_output(self):
        self.pack()
        with self.assertRaises(FileExistsError): self.pack()
        (self.root / 'old').mkdir()
        with self.assertRaises(FileExistsError):
            archive.verify(self.root, self.root / 'raw/all.json', extract=self.root / 'old')
    def test_parent_and_windows_path_traversal_are_rejected(self):
        for name in ['../outside', '/absolute', 'C:/outside', 'cases\\outside', 'a/../b', 'a//b', './a']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                archive.safe_relative(name)
    def test_external_source_or_output_is_rejected(self):
        with workspace_directory() as other:
            external = other / 'file'; external.write_bytes(b'x')
            with self.assertRaises(ValueError):
                archive.pack(self.root, [external], self.root / 'x.tgz', self.root / 'x.json', scope='bad')
            with self.assertRaises(ValueError):
                archive.pack(self.root, self.files, pathlib.Path(other) / 'x.tgz', self.root / 'x.json', scope='bad')

if __name__ == '__main__': unittest.main()
