"""Fresh-process boundary around an unchanged, hash-anchored inference capsule."""
from pathlib import Path
import argparse, importlib.util, json, math, sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from space_one.common import read, write, require, sha256, IntegrationError
from space_one.observations import validate_triplet_file

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--request',required=True);p.add_argument('--output',required=True)
    p.add_argument('--device',default='cpu',choices=['cpu','cuda'])
    p.add_argument('--capsule-root',type=Path,default=ROOT/'ai/sealed_les/capsules')
    args=p.parse_args();request=read(args.request)
    try:
        for name in ('numpy','torch','torchvision'):
            require(importlib.util.find_spec(name) is not None,'DEPENDENCY_MISSING',f'AI 실행 환경에 {name}이 없습니다. --python-map으로 별도 AI 환경을 지정하세요.')
        import numpy as np
        registry=read(ROOT/'provenance/CAPSULES.json')
        chosen=[x for x in registry if x['id']==request['capsule_id']]
        require(len(chosen)==1,'MODEL_MISSING','등록되지 않은 모델입니다.')
        selected=chosen[0]; capsule=args.capsule_root/selected['id']
        require(sha256(request['maps_path'])==request['sha256'],'INPUT_HASH_MISMATCH','지도 파일이 실행 전에 변경됐습니다.')
        maps=validate_triplet_file(request['maps_path'])
        spec=importlib.util.spec_from_file_location('space_one_portable_capsule',capsule/'portable_capsule.py')
        module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
        verified=module.verify_capsule(capsule,selected['manifest_sha256'])
        known={k:request[k] for k in ('source_rc','gsd_m','frame_times_s')}
        models=module.load_models(verified,args.device)
        emission,detected,trace,velocities=module.predict_case(verified,models,maps,known,args.device)
        output=Path(args.output);output.mkdir(parents=True,exist_ok=False)
        np.savez_compressed(output/'diagnostics.npz',**trace)
        value=float(emission)
        result={'schema':'space_one_ai_result_v1','backend':'sealed_les','capsule_id':selected['id'],
            'method':selected['method'],'seed':selected['seed'],'purpose':selected['purpose'],
            'emission_kg_h':value if math.isfinite(value) else None,'reported':math.isfinite(value),
            'detected':bool(detected),'observation_id':request.get('observation_id'),
            'source_kind':request.get('source_kind'),'manifest_sha256':selected['manifest_sha256'],
            'scientific_status':'not_assessed','note':'기존 봉인 모델의 관측 추론입니다. 재학습·재선택·재보정하지 않았습니다.'}
        write(output/'result.json',result)
        print(json.dumps(result,ensure_ascii=False,allow_nan=False));return 0
    except (IntegrationError,ValueError,ImportError) as e:
        print(json.dumps({'status':'blocked','code':getattr(e,'code','AI_REJECTED'),'message':str(e)},ensure_ascii=False),file=sys.stderr)
        return 2

if __name__=='__main__':raise SystemExit(main())
