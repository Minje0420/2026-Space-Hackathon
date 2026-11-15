"""Compute the paired30-phase ORIGINAL reference before candidate selection."""
import os
for _name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[_name]='1'
from pathlib import Path
import argparse,json,sys
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'));sys.path.insert(0,str(ORBIT))
from constellation_case_engine import execute_batch,frozen
from constellation_guard_compute import complete_guards
from constellation_score import measurements,median_measurements
from proposal_engine import write_json,sha

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--previous-root',required=True)
    p.add_argument('--workers',type=int,default=48);args=p.parse_args();root=Path(args.root).resolve();defs=frozen(root)
    architecture=next(a for a in json.loads((root/'control/PREVIOUS_DEFINITIONS.json').read_text())['architectures'] if a['id']=='inc40')
    specs=[{'case_id':f'reference_inc40_phase_{i+1:02d}_2025','candidate_class':'A_original','architecture':architecture,
        'perturbation':{'phase_offsets_deg':offset},'role':'matched_original_phase_reference','phase_index':i+1}
        for i,offset in enumerate(defs['phase_offsets_deg'])]
    monitored=['constellation_case_engine.py','constellation_guard_compute.py','constellation_quality.py','constellation_metrics.py','constellation_score.py']
    before={name:sha(ORBIT/'tools'/name) for name in monitored}
    results=execute_batch(root,specs,workers=args.workers,previous_root=args.previous_root)
    complete_guards(root,results,workers=args.workers)
    values=[]
    for item in results:
        folder=Path(item['case']['folder'])
        values.append(measurements(item['summary'],json.loads((folder/'quality_guards.json').read_text()),json.loads((folder/'altitude_guards.json').read_text())))
    after={name:sha(ORBIT/'tools'/name) for name in monitored}
    if before!=after:raise RuntimeError('Reference implementation changed during actual execution')
    write_json(root/'control/SEARCH_REFERENCES_PHASE30.json',{'status':'completed','source_hashes':before,
        'definitions_sha256':sha(root/'control/CONSTELLATION_DEFINITIONS.json'),'cases':[r['case'] for r in results],
        'measurements':values,'median':median_measurements(values),
        'scope':'Thirty explicit original-design phase offsets; no search round or candidate adoption is counted.'})
    print(json.dumps({'status':'completed','phase_cases':len(values)}),flush=True)

if __name__=='__main__':main()
