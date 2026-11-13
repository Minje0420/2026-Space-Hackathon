"""Reproduce local preparation graphs without claiming a Basilisk execution.

python -m validation.basilisk.render_saved --output outputs/external_basilisk_20261113
"""
import argparse,csv,json
from pathlib import Path
import numpy as np
from src.dynamics import quat_conjugate,quat_log,quat_multiply
from .artifacts import plot_local_sampling,read_trace,sha,write_json


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); root=Path(__file__).resolve().parents[2]
    output=args.output.resolve()
    if not output.is_relative_to(root): raise ValueError('Output must stay in ADCS')
    for summary_path in sorted(output.glob('*/validation_summary.json')):
        summary=json.loads(summary_path.read_text(encoding='utf8'))
        for scenario in summary['scenarios']:
            folder=summary_path.parent/scenario['case_id']
            if (folder/'local_native_midpoint_trace.csv').exists():
                plot_local_sampling(folder,scenario['case_id'])
        summary['artifacts']={p.relative_to(summary_path.parent).as_posix():{'sha256':sha(p),'bytes':p.stat().st_size}
            for p in summary_path.parent.rglob('*') if p.is_file() and p!=summary_path}
        write_json(summary_path,summary)
    case_path=root/'validation/basilisk/cases/v4_650km.json'
    case=json.loads(case_path.read_text(encoding='utf8')); comparisons=[]
    for scenario in case['scenarios']:
        path=case_path.parent/scenario['frozen_reference_trace']
        with path.open(encoding='utf8',newline='') as f: frozen=list(csv.DictReader(f))
        current=read_trace(output/'v4_650km'/scenario['case_id']/'local_native_midpoint_trace.csv')
        fq=np.array([[float(r[k]) for k in ('q_w','q_x','q_y','q_z')] for r in frozen])
        fw=np.array([[float(r[k]) for k in ('omega_x_rad_s','omega_y_rad_s','omega_z_rad_s')] for r in frozen])
        fh=np.array([[float(r[f'wheel_{i}_momentum_nms']) for i in range(1,5)] for r in frozen])
        fu=np.array([[float(r[f'wheel_{i}_torque_nm']) for i in range(1,5)] for r in frozen])
        if len(fq)!=len(current['q']): raise ValueError('Frozen/current sample grid differs')
        comparisons.append({'case_id':scenario['case_id'],'frozen_trace_sha256':sha(path),
            'samples':len(frozen),'time_max_difference_s':float(np.max(np.abs(current['time_s']-[float(r['time_s']) for r in frozen]))),
            'attitude_max_difference_rad':max(float(np.linalg.norm(quat_log(quat_multiply(quat_conjugate(a),b)))) for a,b in zip(fq,current['q'])),
            'body_rate_max_difference_rad_s':float(np.max(np.abs(fw-current['w']))),
            'wheel_momentum_max_difference_nms':float(np.max(np.abs(fh-current['h']))),
            'wheel_torque_max_difference_nm':float(np.max(np.abs(fu-current['u']))),
            'scope':'Current local native midpoint against frozen v4 traces; no external dynamics involved'})
    write_json(output/'frozen_v4_local_replay_comparison.json',comparisons)
    print(json.dumps(comparisons,indent=2))


if __name__=='__main__':
    main()
