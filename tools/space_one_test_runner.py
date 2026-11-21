"""Run unchanged tests using ordinary, scoped Windows sandbox temp directories.

Python's private (0700) mkdtemp directories are unreadable in this managed host.
Only the test process gets this inherited-ACL temp factory; model code is intact.
"""
from pathlib import Path
import argparse, json, os, sys, tempfile, unittest, uuid

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser();p.add_argument('--module',required=True,choices=['power','scheduling','adcs','orbit','orbit-research','methane','root','integration'])
    a=p.parse_args();base=ROOT/'.runtime'/'test_tmp'/a.module;base.mkdir(parents=True,exist_ok=True)
    original=tempfile.mkdtemp;used=[]
    def mkdtemp(suffix=None,prefix=None,dir=None):
        parent=Path(dir) if dir else base
        if not parent.resolve().is_relative_to(ROOT):return original(suffix=suffix,prefix=prefix,dir=dir)
        path=parent/((prefix or 'tmp')+uuid.uuid4().hex+(suffix or ''))
        path.mkdir(mode=0o777);used.append(str(path));return str(path)
    tempfile.mkdtemp=mkdtemp
    envbase=ROOT/'.runtime';os.environ['TEMP']=str(base);os.environ['TMP']=str(base)
    os.environ['PYTHONDONTWRITEBYTECODE']='1';os.environ['OPENBLAS_NUM_THREADS']='1'
    cwd=ROOT if a.module in ('root','integration') else ROOT/'research/20261115_orbit_constellation_search/orbit' if a.module=='orbit-research' else ROOT/a.module
    os.chdir(cwd);sys.path[:0]=[str(cwd),str(ROOT)]
    if a.module=='adcs':
        import pytest
        code=pytest.main(['tests','-q','-p','no:cacheprovider']);summary={'returncode':int(code)}
    else:
        folder='space_one_tests' if a.module=='integration' else 'tests'
        suite=unittest.defaultTestLoader.discover(str(cwd/folder))
        result=unittest.TextTestRunner(verbosity=1).run(suite)
        code=0 if result.wasSuccessful() else 1
        summary={'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),'returncode':code}
    summary.update(module=a.module,temp_factory='ordinary_inherited_ACL_test_directories',temporary_directories=len(used))
    out=ROOT/'verification'/'test_results';out.mkdir(parents=True,exist_ok=True)
    (out/f'{a.module}.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary));return code

if __name__=='__main__':raise SystemExit(main())
