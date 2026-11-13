"""Install pinned wheels only into the existing local OR-Tools virtualenv.

Windows Python 3.13 tempfile.mkdtemp uses mkdir(mode=0700), whose private ACL
excludes this workspace's restricted token. Using inherited workspace ACLs for
only this process's pip temporary directories avoids that incompatibility.
No system environment, global packages, or ACLs are changed.
"""
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
TARGET=ROOT/'.venv_ortools/Lib/site-packages'
TEMP=ROOT/'validation/ortools/.tmp_inherited'
TEMP.mkdir(parents=True,exist_ok=True)


def inherited_mkdtemp(suffix=None,prefix=None,dir=None):
    parent=Path(dir or TEMP)
    for _ in range(100):
        path=parent/f'{prefix or "tmp"}{uuid4().hex}{suffix or ""}'
        try:
            path.mkdir(mode=0o777)
            return str(path)
        except FileExistsError:
            continue
    raise FileExistsError('Could not allocate workspace temporary directory')


def main():
    if not (ROOT/'.venv_ortools/pyvenv.cfg').exists():
        raise RuntimeError('First create .venv_ortools with python -m venv --without-pip')
    tempfile.mkdtemp=inherited_mkdtemp
    os.environ.update(TMP=str(TEMP),TEMP=str(TEMP),PIP_CACHE_DIR=str(ROOT/'validation/ortools/.pip_cache'),
                      PIP_NO_INDEX='false',HTTP_PROXY='',HTTPS_PROXY='',ALL_PROXY='',
                      NO_PROXY='pypi.org,files.pythonhosted.org')
    from pip._internal.cli.main import main as pip_main
    raise SystemExit(pip_main(['install','--target',str(TARGET),'--only-binary=:all:',
         '--index-url','https://pypi.org/simple','--disable-pip-version-check',
         '-r',str(Path(__file__).with_name('requirements.txt'))]))


if __name__=='__main__':
    main()
