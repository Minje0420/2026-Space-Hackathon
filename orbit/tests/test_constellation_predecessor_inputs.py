from pathlib import Path
from contextlib import contextmanager
import shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_predecessor_inputs as portable

@contextmanager
def workspace():
    base=ORBIT/('portable_unit_temp_'+uuid.uuid4().hex);root=base/portable.NEW_NAME;root.mkdir(parents=True)
    try:yield root,base
    finally:
        if not base.resolve().is_relative_to(ORBIT.resolve()):raise RuntimeError('Unsafe unit cleanup')
        shutil.rmtree(base)

class PortableInputTests(unittest.TestCase):
    def test_exact_bytes_and_source_remain_unchanged(self):
        with workspace() as (root,base):
            source=base/'synthetic_original.json';original=b'{"run_id":"historical-run"}\r\n';source.write_bytes(original)
            target=root/portable.PREFIX/'synthetic.json';digest,size=portable.copy_exact(root,source,target)
            self.assertEqual(source.read_bytes(),original);self.assertEqual(target.read_bytes(),original)
            self.assertEqual(digest,portable.sha(source));self.assertEqual(size,len(original))
            target.write_bytes(b'different preexisting data')
            with self.assertRaisesRegex(ValueError,'differ'):portable.copy_exact(root,source,target)
            self.assertEqual(target.read_bytes(),b'different preexisting data')
    def test_alias_requires_manifest_and_real_bytes_and_expected_hash(self):
        with workspace() as (root,base):
            target=root/portable.PREFIX/'synthetic.csv';target.parent.mkdir(parents=True);target.write_bytes(b'start_s,end_s\r\n0,1\r\n')
            digest=portable.sha(target);relative=target.relative_to(root).as_posix();alias=portable.OLD_SERVER+'/synthetic.csv'
            manifest={'files':[{'path':relative,'sha256':digest}],'derived_copy_checks':[],
                      'aliases':{alias:{'path':relative,'sha256':digest}},'original_file_count':1,'copied_original_bytes':target.stat().st_size,'cases':[{'synthetic':True}]}
            path=root/portable.PREFIX/'PORTABLE_PREDECESSOR_INPUTS.json';portable.save_new(root,path,manifest);path.with_suffix('.sha256').write_text(portable.sha(path))
            self.assertEqual(portable.resolve_alias(root,alias,digest),target)
            with self.assertRaisesRegex(ValueError,'expected'):portable.resolve_alias(root,alias,'wrong')
            with self.assertRaises(KeyError):portable.resolve_alias(root,portable.OLD_SERVER+'/uncopied.npy')
            target.write_bytes(b'corrupted')
            with self.assertRaisesRegex(ValueError,'bytes changed'):portable.resolve_alias(root,alias,digest)
    def test_no_writes_to_original_or_escaping_output(self):
        with workspace() as (root,base):
            with self.assertRaises(ValueError):portable.root_path(base/portable.OLD_NAME)
            source=base/'synthetic.bin';source.write_bytes(b'original')
            with self.assertRaises(ValueError):portable.copy_exact(root,source,base/'escape.bin')
            self.assertFalse((base/'escape.bin').exists())

if __name__=='__main__':unittest.main()
