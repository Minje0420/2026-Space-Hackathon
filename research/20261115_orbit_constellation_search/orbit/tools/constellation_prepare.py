"""Prepare original and fair500km SSO references; this is not a search round."""
import os
for _name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[_name]='1'
from pathlib import Path
import argparse,json,sys
ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/'tools'));sys.path.insert(0,str(ORBIT))
from constellation_case_engine import execute_batch
from constellation_guard_compute import complete_guards
from constellation_score import measurements
from proposal_engine import write_json,sha

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--previous-root',required=True)
    p.add_argument('--workers',type=int,default=64);args=p.parse_args();root=Path(args.root).resolve()
    definitions=json.loads((root/'control/PREVIOUS_DEFINITIONS.json').read_text())
    chosen=[a for a in definitions['architectures'] if a['id']=='inc40' or a['id'].startswith('sso_')]
    specs=[{'case_id':'reference_'+a['id']+'_2025','candidate_class':'A_original' if a['id']=='inc40' else 'SSO_reference',
            'architecture':a,'role':'read_only_physics_reuse_explicit_new_metric_evaluation'} for a in chosen]
    results=execute_batch(root,specs,workers=args.workers,previous_root=args.previous_root)
    original=next(r for r in results if r['case']['candidate_class']=='A_original')
    complete_guards(root,[original],workers=args.workers)
    flat=[]
    for result in results:
        folder=Path(result['case']['folder'])
        quality=json.loads((folder/'quality_guards.json').read_text()) if (folder/'quality_guards.json').exists() else {}
        altitude=json.loads((folder/'altitude_guards.json').read_text()) if (folder/'altitude_guards.json').exists() else {}
        flat.append(measurements(result['summary'],quality,altitude))
    base=next(v for v in flat if v['candidate_class']=='A_original')
    tests={'pass1043':base['pass_year_count']==1043,'point34418':base['point_year_count']==34418,
        'days354':base['days_one']==354,'days291':base['days_two']==291,'half500':base['half_pass_count']==500,
        'visible102_462654':abs(base['mean_pass_visible_s']-102.46265445875655)<.01,
        'peak2_114623':abs(base['peak_fixed_raw_deg_s']-2.114623069)<.0001,
        'dwell60share':abs(base['dwell60_percent']-100*23475/34418)<1e-10,
        'altitude_certificate':base['altitude_status']=='passed'}
    record={'status':'passed' if all(tests.values()) else 'failed','tests':tests,'cases':[r['case'] for r in results],
        'measurements':flat,'definitions_sha256':sha(root/'control/CONSTELLATION_DEFINITIONS.json'),
        'scope':'Reference preparation only; no hypothesis round is counted, no candidate adopted.'}
    write_json(root/'control/SEARCH_REFERENCES_NOMINAL.json',record)
    print(json.dumps({'status':record['status'],'tests':tests}),flush=True)
    if record['status']!='passed':raise SystemExit(1)

if __name__=='__main__':main()
