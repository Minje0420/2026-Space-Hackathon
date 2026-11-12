"""Package current source and explicitly scoped feedback evidence into a new ZIP."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.package_modules import source_files
from interface_sdk.validation import file_hash,contract_hash,load_json


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',default='dist/feedback_revision_20261112/methane_orbit_adcs_feedback_v2.zip')
    args=parser.parse_args()
    target=(ROOT/args.output).resolve()
    if not target.is_relative_to(ROOT) or target.exists():
        raise ValueError('Choose a NEW ZIP path within the project')
    handoff=load_json(ROOT/'outputs/orbit_handoff_feedback_v2_ref01/handoff_verification.json')
    if handoff['status']!='passed':
        raise ValueError('Current handoff must pass')
    for name,digest in handoff['source_sha256'].items():
        if file_hash(ROOT/name)!=digest:
            raise ValueError('Handoff source changed: '+name)
    files=[]
    for name in ['orbit','adcs','power','scheduling','methane','interface_sdk','contracts','config','docs','tools','tests','examples']:
        files.extend(source_files(ROOT/name))
    files.extend(ROOT/name for name in ['README.md','requirements.txt','requirements-dev.txt','run_pipeline.py','run_demo.py'] if (ROOT/name).is_file())
    evidence=[
      'outputs/orbit_handoff_feedback_v2','outputs/orbit_handoff_feedback_v2_ref01',
      'orbit/outputs/studies_20261112_final','orbit/outputs/audit_studies_20261112_final',
      'orbit/outputs/audit_historical_feedback_v2','orbit/outputs/dynamics_validation_20261112_v2',
      'orbit/outputs/access_validation_20261112_v2',
      'adcs/outputs/frame_alignment_20261112_v3','adcs/outputs/model_frame_fix_20261112_v3',
      'adcs/outputs/validation_frame_fix_20261112_v4']
    for name in evidence:
        directory=(ROOT/name).resolve()
        if not directory.is_dir() or not directory.is_relative_to(ROOT):
            raise ValueError('Missing evidence '+name)
        files.extend(p for p in directory.rglob('*') if p.is_file() and '.mplconfig' not in p.parts and '__pycache__' not in p.parts)
    files=sorted(set(files))
    manifest={'kind':'feedback_revision_current_source_and_scoped_evidence','schema_version':'1.1.0',
       'created_at_utc':datetime.now(timezone.utc).isoformat(),'contract_sha256':contract_hash(),
       'current_handoff':'outputs/orbit_handoff_feedback_v2_ref01/handoff_verification.json',
       'historical_studies':'orbit/outputs/studies_20261112_final; linked to docs/history initial source snapshot, not rerun with current source',
       'notion_updates':'docs/NOTION_FEEDBACK_UPDATES.json; targeted changes, hierarchy retained',
       'validation':{'root_unittest':{'passed':71,'elapsed_s':33.494},'orbit_unittest':{'passed':27,'elapsed_s':8.836},
                     'adcs_unittest':{'passed':25,'elapsed_s':5.858},'actual_model_steps':3,
                     'science':'not_assessed','full_six_stage_model_pipeline':'not_validated','hardware':'not_validated'},
       'files':{p.relative_to(ROOT).as_posix():file_hash(p) for p in files}}
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for path in files:
            archive.write(path,'methane_project/'+path.relative_to(ROOT).as_posix())
        archive.writestr('methane_project/FEEDBACK_RELEASE_MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    with zipfile.ZipFile(target) as archive:
        if archive.testzip():
            raise RuntimeError('ZIP CRC failed')
        for relative,digest in manifest['files'].items():
            if hashlib.sha256(archive.read('methane_project/'+relative)).hexdigest()!=digest:
                raise RuntimeError('ZIP bytes differ: '+relative)
    # A sidecar can be checked before extraction; no self-referential ZIP hash.
    sidecar={'zip':target.name,'size_bytes':target.stat().st_size,'sha256':file_hash(target),
             'file_count':len(files)+1,'contract_sha256':contract_hash(),'current_handoff_status':'passed'}
    target.with_suffix('.manifest.json').write_text(json.dumps(sidecar,indent=2)+'\n',encoding='utf8')
    print(json.dumps(sidecar,indent=2))


if __name__=='__main__':
    main()
