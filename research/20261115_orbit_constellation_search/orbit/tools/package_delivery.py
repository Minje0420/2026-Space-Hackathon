"""Package the independent orbit folder and verify protected starter files.

Only writes inside orbit. --starter is an optional read-only source archive.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.validation import contract_hash, file_hash


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--starter',type=Path)
    parser.add_argument('--study',default='outputs/studies_20261112_final')
    parser.add_argument('--output',default='dist/orbit_model_v1.1.0_feedback_v2.zip')
    args=parser.parse_args()
    target=(ROOT/args.output).resolve()
    if not target.is_relative_to(ROOT) or target.exists():
        raise ValueError('Choose a new ZIP path inside orbit')
    protected={}
    if args.starter:
        with zipfile.ZipFile(args.starter) as starter:
            for name in starter.namelist():
                relative=Path(name).relative_to('orbit')
                norm=relative.as_posix()
                if (norm.startswith('_interface/') or norm in {'run.py','docs/INTERFACE.md','tests/test_interface.py','examples/request.json'}
                        or norm.startswith('examples/fixtures/')):
                    actual=file_hash(ROOT/relative)
                    original=hashlib.sha256(starter.read(name)).hexdigest()
                    if actual!=original:
                        raise ValueError(f'Protected starter file changed: {norm}')
                    protected[norm]=actual
    files=[]
    for folder in ['src','tests','tools','docs','examples','_interface']:
        files.extend(p for p in (ROOT/folder).rglob('*') if p.is_file()
                     and '__pycache__' not in p.parts and p.suffix not in {'.pyc','.tmp'})
    files.extend(ROOT/p for p in ['README.md','requirements.txt','run.py','.gitignore'] if (ROOT/p).exists())
    for folder in [args.study,'outputs/dynamics_validation_20261112_v2','outputs/access_validation_20261112_v2',
                   'outputs/audit_studies_20261112_final','outputs/audit_historical_feedback_v2']:
        resolved=(ROOT/folder).resolve()
        if not resolved.is_relative_to(ROOT) or not resolved.is_dir():
            raise ValueError(f'Missing/invalid evidence: {folder}')
        files.extend(p for p in resolved.rglob('*') if p.is_file() and '.mplconfig' not in p.parts)
    files=sorted(set(files))
    manifest_path=ROOT/'docs/DELIVERY_MANIFEST.json'
    files=[p for p in files if p!=manifest_path]
    manifest={'schema_version':'1.1.0','contract_sha256':contract_hash(),
              'kind':'current_source_with_explicit_historical_study_evidence',
              'historical_evidence':'outputs/studies_20261112_final is an earlier source run, NOT current-source recertification; use docs/history source snapshot and historical audit',
              'created_at_utc':datetime.now(timezone.utc).isoformat(),
              'protected_starter_files_verified':protected,
              'files':{p.relative_to(ROOT).as_posix():file_hash(p) for p in files}}
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    files.append(manifest_path)
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for path in files:
            archive.write(path, 'orbit/'+path.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise RuntimeError('ZIP CRC verification failed')
        for relative,expected in manifest['files'].items():
            if hashlib.sha256(archive.read('orbit/'+relative)).hexdigest()!=expected:
                raise RuntimeError(f'ZIP content hash mismatch: {relative}')
    print(json.dumps({'zip':str(target),'size_bytes':target.stat().st_size,'sha256':file_hash(target),
                      'files':len(files),'protected_starter_files_verified':len(protected)},indent=2))


if __name__=='__main__':
    main()
