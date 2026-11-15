"""Publication must preserve floating point boundaries and parent lineage."""
import json
from pathlib import Path
import sys
from contextlib import contextmanager
import shutil
import uuid
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from proposal_return_artifacts import json_windows_to_csv,save_new


@contextmanager
def publication_scratch():
    # Python3.13's Windows TemporaryDirectory uses a private ACL which excludes
    # this managed workspace identity. Inherit the authorized test-tree ACL.
    parent=Path(__file__).resolve().parent
    path=parent/('publication_test_'+uuid.uuid4().hex);path.mkdir()
    try:yield path
    finally:
        if path.resolve().parent!=parent:raise RuntimeError('Unexpected scratch location')
        shutil.rmtree(path)


class PublicationTests(unittest.TestCase):
    def test_csv_preserves_boundaries_and_parent(self):
        with publication_scratch() as name:
            root=Path(name);source=root/'windows.json';target=root/'windows.csv'
            source.write_text(json.dumps([{'window_id':'child','start_s':14783740.858710082,
                'end_s':14783827.979112044,'parent_window_id':'parent','parent_input_sha256':'a'*64}]))
            self.assertEqual(json_windows_to_csv(source,target),1)
            self.assertIn('parent_input_sha256',target.read_text())
            self.assertEqual(json_windows_to_csv(source,target),1)

    def test_refuses_relabeling_existing_publication(self):
        with publication_scratch() as name:
            target=Path(name)/'request.json';save_new(target,{'source_run_id':'old'})
            with self.assertRaises(RuntimeError):save_new(target,{'source_run_id':'new'})
