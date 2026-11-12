"""Package only this independent module, including selected recorded evidence."""
from pathlib import Path
import hashlib
import json
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def package():
    target=ROOT/'dist'/'adcs_model_v1.1.0.zip'
    if target.exists():
        raise FileExistsError('Existing ZIP preserved; choose a new delivery name before packaging again')
    selected=[]
    for name in ('src','tests','scripts','docs','examples','_interface'):
        selected.extend(p for p in (ROOT/name).rglob('*') if p.is_file()
                        and '__pycache__' not in p.parts and p.suffix not in ('.pyc','.pyo'))
    selected.extend(ROOT/name for name in ('README.md','requirements.txt','run.py','.gitignore'))
    for directory in (ROOT/'outputs').iterdir():
        if directory.is_dir() and (directory.name=='validation_20261112_v1'
                or directory.name=='fixture_validation_20261112'
                or directory.name.endswith('_final_20261112')):
            selected.extend(p for p in directory.rglob('*') if p.is_file())
    target.parent.mkdir(exist_ok=True)
    manifest={p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(set(selected))}
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=7) as archive:
        for relative in manifest:
            archive.write(ROOT/relative,'adcs/'+relative)
        archive.writestr('adcs/BUNDLE_MANIFEST.json',json.dumps({
            'schema_version':'1.1.0','description':'ADCS independent model and numerical validation evidence',
            'files_sha256':manifest},ensure_ascii=False,indent=2)+'\n')
    digest=hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix('.zip.sha256').write_text(digest+'  '+target.name+'\n',encoding='utf8')
    print(json.dumps({'zip':str(target),'bytes':target.stat().st_size,'files':len(manifest),
                      'sha256':digest},indent=2))


if __name__=='__main__':
    package()
