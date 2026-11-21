from pathlib import Path
import argparse,csv,json,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'power'),str(ROOT)]
from space_one.common import read,write,sha256,require,fresh,IntegrationError

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--request',required=True);ap.add_argument('--output',required=True);args=ap.parse_args()
    try:
        path=Path(args.request).resolve();spec=read(path)
        require(spec.get('schema')=='space_one_handoff_power_v1','SCHEMA_MISMATCH','space_one_handoff_power_v1 요청이 필요합니다.')
        manifest_path=(path.parent/spec['handoff']).resolve();manifest=read(manifest_path)
        require(manifest.get('schema')=='space_one_attitude_power_v1','SCHEMA_MISMATCH','자세→전력 전달 규격이 다릅니다.')
        timeline=manifest_path.parent/manifest['timeline']
        require(sha256(timeline)==manifest['sha256'],'INPUT_HASH_MISMATCH','자세·부하 시계열이 변경됐습니다.')
        from src.handoff import read_timeline,simulate
        rows=read_timeline(timeline)
        # beta, SOC, panel generation and eclipse are explicit, never inferred
        # from a different module's old defaults.
        kwargs=spec['parameters']
        for key in ('soc0','full_w','beta_deg','policy'):require(key in kwargs,'DECISION_REQUIRED',f'{key}를 명시하세요.')
        require(spec.get('sunlit_assumption')=='all_sunlit','ECLIPSE_REQUIRED','이 진단은 all_sunlit 명시가 필요합니다. 전체 일정 전력 검증은 power.verify를 사용하세요.')
        result,trace=simulate(rows,**kwargs)
        out=fresh(args.output);out.mkdir(parents=True)
        with (out/'power_timeline.csv').open('w',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(trace[0]));w.writeheader();w.writerows(trace)
        write(out/'result.json',{'schema':'space_one_handoff_power_result_v1','source_handoff_sha256':sha256(manifest_path),
            'assessment':result,'parameters':kwargs,'sunlit_assumption':spec['sunlit_assumption'],
            'scientific_status':'not_assessed','scope':'지정 통과의 자세·부하를 기존 패널·SOC 모델에 전달한 진단. 전체 임무 전력 인증과 구분.'})
        print(json.dumps(result,ensure_ascii=False));return 0
    except (IntegrationError,ValueError,KeyError,OSError) as e:
        print(json.dumps({'status':'blocked','code':getattr(e,'code','POWER_INPUT_ERROR'),'message':str(e)},ensure_ascii=False),file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())
