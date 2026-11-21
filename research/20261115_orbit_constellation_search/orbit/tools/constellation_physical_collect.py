"""Collect completed physical experiments without running or altering dynamics."""
from pathlib import Path
import argparse,json,sys,time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_stage3_summary import run as maintenance_summary


def save_frozen(path,value):
    path=Path(path)
    if path.exists():
        if g.canonical(json.loads(path.read_text()))!=g.canonical(value):raise ValueError('Completed physical summary changed: '+str(path))
    else:g.save_json(path,value)


def stage4(root):
    base=root/'stage4/frozen_finalists';plan=json.loads((base/'PLAN.json').read_text());entries=[];missing=[];failed=[]
    for index,job in enumerate(plan['jobs']):
        completion=base/'completed'/(str(index)+'.json')
        if not completion.exists():missing.append(index);continue
        record=json.loads(completion.read_text())
        if record['status']!='passed':failed.append(record);continue
        path=root/record['force_completed_path']
        if g.sha256(path)!=record['force_completed_sha256']:raise ValueError('Completed Stage4 envelope SHA mismatch')
        envelope=json.loads(path.read_text())
        for artifact in envelope['artifacts']:
            if g.sha256(path.parent/artifact['path'])!=artifact['sha256']:raise ValueError('Actual Stage4 artifact changed')
        entries.append(record)
    if missing or failed:return {'status':'failed' if failed else 'not_run','missing':missing,'failed':failed,'available':len(entries)}
    manifest={'status':'passed','actual_new_GMAT_runs':14,'frozen_selection_sha256':plan['frozen_selection_sha256'],'cases':entries,
              'scope':'Completed actual new seasonal propagations only; representation/geometry qualification is a separate frozen adapter.'}
    save_frozen(root/'control/FINALIST_STAGE4_FORCE_MANIFEST.json',manifest);return manifest


def stage3(root):
    plan=json.loads((root/'control/FINALIST_PHYSICS_PLAN.json').read_text());entries=[];missing=[]
    for design in plan['designs']:
        cid=design['design'];base=root/'stage3'/cid;coast=[]
        for job in plan['jobs']:
            if job['kind']!='coast' or job['design']!=cid:continue
            path=Path(job['payload']['folder']).parent/'COAST_COMPLETED.json'
            if not path.exists():missing.append(str(path.relative_to(root)));continue
            record=json.loads(path.read_text());record['elapsed_s_from_deployment']=record['elapsed_s'];record['original_epoch_utc']=record['initial_epoch_utc'];coast.append(record)
        if len(coast)==27:
            result={'status':'passed' if all(v['status']=='passed' for v in coast) else 'failed','execution_scope':'Direct actual all9-grid GMAT no-thrust lifetime,3satellites per combination.',
                    'design':cid,'cases':coast,'expected_satellite_cases':27,'actual_complete_satellite_cases':27,'missing':[],
                    'all9_25year_guard_passed':all(v['lifetime_guard_25y'] for v in coast),'all9_5year_benchmark_passed':all(v['secondary_5y_comparison'] for v in coast),
                    'frozen_selection_sha256':plan['selection_sha256'],
                    'limitations':['Representative deployment no-thrust states; not an actual five-year maintained terminal-state disposal run.',
                                   'Fixed future space-weather/EOP assumptions; five/25year benchmarks are not legal certification.']}
            save_frozen(base/'COAST_FULL_GRID_SUMMARY.json',result)
        paths=list((base/'maintenance/365d').glob('*/MAINTENANCE_COMPLETED.json'))
        if len(paths)==9 and len(coast)==27:
            summary=maintenance_summary(root,cid);mp=base/'MAINTENANCE_FULL_GRID_SUMMARY.json';cp=base/'COAST_FULL_GRID_SUMMARY.json';combined=base/'STAGE3_COMBINED_SUMMARY.json'
            entries.append({'case_id':cid,'execution_status':summary['execution_status'],'maintenance_summary_path':mp.relative_to(root).as_posix(),'maintenance_summary_sha256':g.sha256(mp),
                            'coast_summary_path':cp.relative_to(root).as_posix(),'coast_summary_sha256':g.sha256(cp),
                            'combined_summary_path':combined.relative_to(root).as_posix(),'combined_summary_sha256':g.sha256(combined),
                            'engineering_status':json.loads(combined.read_text())['status']})
    if len(entries)!=3:return {'status':'not_run','completed_designs':len(entries),'remaining_coast_files':len(missing)}
    result={'status':'passed' if all(v['execution_status']=='passed' for v in entries) else 'failed','frozen_selection_sha256':plan['selection_sha256'],'cases':entries,
            'scope':'Actual physical execution completion; guard failures and engineering/adoption status remain separate fields.'}
    save_frozen(root/'control/FINALIST_STAGE3_PHYSICAL_MANIFEST.json',result);return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('operation',choices=['stage3-watch','stage4-watch']);a=p.parse_args();root=g.verify_gates(a.root);g.configure_environment(root);function=stage3 if a.operation=='stage3-watch' else stage4
    while True:
        result=function(root)
        if result['status']!='not_run':print(json.dumps(result),flush=True);raise SystemExit(0 if result['status']=='passed' else 1)
        time.sleep(30)
