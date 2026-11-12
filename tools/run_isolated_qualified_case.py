"""Pin an execution tree so concurrent workspace edits cannot change a run."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import time
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.package_modules import source_files
from interface_sdk.runtime import write_json
from interface_sdk.validation import file_hash,load_json


def sources():
    paths=[]
    for name in ['orbit','adcs','power','scheduling','methane','interface_sdk','contracts','config','examples','tools','tests','docs']:
        paths.extend(source_files(ROOT/name))
    paths.extend(ROOT/name for name in ['README.md','requirements.txt','requirements-dev.txt','run_pipeline.py','run_demo.py'] if (ROOT/name).exists())
    return sorted(set(paths))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True)
    parser.add_argument('--reference-step-s',type=float,default=.5)
    parser.add_argument('--with-control',action='store_true')
    args=parser.parse_args()
    output=(ROOT/args.output).resolve()
    if not output.is_relative_to(ROOT) or output.exists(): raise ValueError('Choose NEW project output folder')
    output.mkdir(parents=True,exist_ok=False)
    start=time.perf_counter()
    worker=None; pinned=None
    for attempt in range(3):
        files=sources(); before={p.relative_to(ROOT).as_posix():file_hash(p) for p in files}
        candidate=output/f'execution_snapshot_{attempt+1}'/'methane_project'
        for path in files:
            target=candidate/path.relative_to(ROOT); target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(path,target)
        after={p.relative_to(ROOT).as_posix():file_hash(p) for p in sources()}
        copied={name:file_hash(candidate/name) for name in before}
        if before==after==copied:
            worker,pinned=candidate,copied; break
        write_json(output/f'copy_attempt_{attempt+1}_changed.json',{'changed':[n for n in set(before)|set(after) if before.get(n)!=after.get(n)]})
    if worker is None: raise RuntimeError('Workspace kept changing while snapshotting; no execution started')
    write_json(output/'execution_manifest.json',{'kind':'pinned_source_snapshot','created_at_utc':datetime.now(timezone.utc).isoformat(),
                'execution_root':str(worker.relative_to(ROOT)),'source_sha256':pinned})
    report={'status':'failed','scope':'Pinned numerical source; no flight hardware/image success claim','execution_root':str(worker.relative_to(ROOT)), 'cases':{}}
    def run(label,command):
        print('Executing '+label,flush=True)
        process=subprocess.run([sys.executable,'-X','utf8',*command],cwd=worker,capture_output=True,text=True,encoding='utf8',timeout=2400)
        write_json(output/'logs'/f'{label}.json',{'command':command,'returncode':process.returncode,'stdout':process.stdout,'stderr':process.stderr})
        print(process.stdout[-3500:],flush=True)
        if process.returncode: raise RuntimeError(label+' failed: '+process.stderr[-2500:])
    try:
        if args.with_control:
            run('baseline_control',['tools/run_qualified_observations.py','--output','outputs/control_500km','--altitude-km','500','--roll-reference','projected_gcrs_north','--exposure-s','80','--reference-step-s',str(args.reference_step_s),'--allow-empty-control'])
            control=load_json(worker/'outputs/control_500km/qualified_observation_result.json')
            if control['constraints_satisfied'] or control['schedule_count']!=0: raise AssertionError('Baseline control no longer reproduces rate failure')
            report['cases']['control_500km']={'status':control['status'],'constraints_satisfied':False,'schedule_count':0,'report':'outputs/control_500km/qualified_observation_result.json'}
        run('qualified_design',['tools/run_qualified_observations.py','--output','outputs/design_650km','--altitude-km','650','--raan-deg','0','1','2','--roll-reference','parallel_transport','--exposure-s','105','--reference-step-s',str(args.reference_step_s),'--balanced-tasking'])
        design=load_json(worker/'outputs/design_650km/qualified_observation_result.json')
        if min(design['facility_scheduled_distinct_accesses'].values())<2: raise AssertionError('Both synthetic targets need two separate scheduled accesses')
        run('exact_selected_replay',['tools/validate_selected_observations.py','--input','outputs/design_650km/qualified_observation_result.json','--output','outputs/exact_selected_replay'])
        exact=load_json(worker/'outputs/exact_selected_replay/selected_observation_validation.json')
        if exact['status']!='passed': raise AssertionError('Exact replay failed')
        report['cases']['design_650km']={'status':'passed','schedule_count':design['schedule_count'],'facility_distinct_accesses':design['facility_scheduled_distinct_accesses'],
          'exposure_s':105,'report':'outputs/design_650km/qualified_observation_result.json','exact_replay':'outputs/exact_selected_replay/selected_observation_validation.json'}
        changed=[name for name,digest in pinned.items() if file_hash(worker/name)!=digest]
        if changed: raise AssertionError('Pinned execution sources changed: '+str(changed))
        report['execution_sources_unchanged']=True
        report['workspace_changes_during_execution']=[name for name,digest in pinned.items() if (ROOT/name).exists() and file_hash(ROOT/name)!=digest]
        report['status']='passed'
    finally:
        report['elapsed_s']=time.perf_counter()-start
        write_json(output/'isolated_design_result.json',report)
        print({'status':report['status'],'result':str(output/'isolated_design_result.json')},flush=True)


if __name__=='__main__':
    main()
