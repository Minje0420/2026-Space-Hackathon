"""Execute fixed true-gap corners in an isolated cache host, never a search round."""
from pathlib import Path
from copy import deepcopy
from datetime import datetime,timezone
import argparse,hashlib,json,os,shutil,sys,time

NAME='20261115_orbit_constellation_search'
METHOD='1ded665120a6222bd179cbd92c0116fd9ae3d70eb45c3ce6edc410057e369a68'
ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/'tools'));sys.path.insert(0,str(ORBIT))

def sha(p):
    with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def load(p):return json.loads(Path(p).read_text(encoding='utf8'))
def now():return datetime.now(timezone.utc).isoformat()
def save(p,value):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists():
        if load(p)!=value:raise ValueError('Immutable supplement record changed: '+str(p))
        return
    with p.open('x',encoding='utf8')as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
def check_root(root):
    root=Path(root).resolve()
    if root.name!=NAME or any(p in {'methane_project','20261114_orbit_proposal_check'}for p in root.parts):raise ValueError('Only new study root')
    return root
def source_specs(frozen):
    result=[deepcopy(frozen['original_spec'])]+[deepcopy(r['spec'])for r in frozen['selected']]
    if len(result)>4 or len({r['case_id']for r in result})!=len(result) or any(r['candidate_class']not in {'A_original','A','B'}for r in result):raise ValueError('Original plus up to three distinct frozen A/B designs')
    return result
def copy_inputs(root,host):
    records=[]
    names=['mission_original_readonly.json','control/INITIAL_COPY_MANIFEST.json','control/CONSTELLATION_DEFINITIONS.json','control/CONSTELLATION_DEFINITIONS.sha256',
           'control/DEFINITIONS.json','control/DEFINITIONS.sha256','control/PREVIOUS_DEFINITIONS.json','control/FINALISTS_FROZEN_2025.json','control/FINALISTS_FROZEN_2025.sha256',
           'control/TRUE_GAP_SPACING_SUPPLEMENT_METHOD.json','control/TRUE_GAP_SPACING_SUPPLEMENT_METHOD.sha256']
    names+=sorted(p.relative_to(root).as_posix()for p in (root/'research_sites').glob('*.json'))
    for name in names:
        src=root/name;target=host/name;target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():
            if sha(target)!=sha(src):raise ValueError('Copied fixed input changed: '+name)
        else:
            with target.open('xb')as f:f.write(src.read_bytes())
        records.append({'source':name,'path':target.relative_to(root).as_posix(),'sha256':sha(target),'copy_only':True})
    # Install the actual all-site 2025 observer-only proof for this new host;
    # the ambiguous historical FIRST file in the study is left untouched.
    src=root/'stage1/prefix_all_sites_v1/initial_kst_day_solar_2025.json';proof=load(src)
    if proof['year']!=2025 or proof['epoch_utc']!='2025-01-01T00:00:00Z' or proof['status']!='passed' or len(proof['sites'])!=260 or not all(s['no_sun_ge_30'] and s['continuous_upper_bound_deg']<30 for s in proof['sites']):raise ValueError('Strict all-site first-KST-day proof required')
    target=host/'control/FIRST_KST_9H_2025.json'
    if target.exists() and sha(target)!=sha(src):raise ValueError('Host prefix proof changed')
    if not target.exists():
        with target.open('xb')as f:f.write(src.read_bytes())
    records.append({'source':src.relative_to(root).as_posix(),'path':target.relative_to(root).as_posix(),'sha256':sha(target),'role':'new-host strict observer certificate; no historical rewrite'})
    return records
def reference_data(root,frozen):
    expected={r['path']:r['sha256']for r in frozen['input_artifacts']};proofs=[]
    name='control/SEARCH_REFERENCES_NOMINAL.json';p=root/name
    if sha(p)!=expected[name]:raise ValueError('Frozen original nominal/SSO reference changed')
    nominal=load(p);values=nominal['measurements'];SSO=[v for v in values if v['candidate_class']=='SSO_reference']
    data={frozen['original_spec']['case_id']:{'measurement':frozen['baseline']['nominal'],'SSO':SSO}}
    proofs.append({'path':name,'sha256':sha(p)})
    byid={r['case_id']:r for r in frozen['eligible']}
    for selected in frozen['selected']:
        row=byid[selected['case_id']];artifact=row['phase30_measurements_artifact'];p=root/artifact['path']
        if sha(p)!=artifact['sha256']:raise ValueError('Frozen 2025 candidate measurement source changed')
        value=load(p);data[row['case_id']]={'measurement':value['nominal'],'SSO':value['same_altitude_SSO']};proofs.append(artifact)
    for sid,row in data.items():
        if len(row['SSO'])!=4 or any(r['year']!=2025 for r in row['SSO'])or row['measurement']['year']!=2025:raise ValueError('Exactly four immutable 2025 nominal SSO denominators required')
    return data,proofs

def run(root,workers=4,chunk_size=2,output='stage4/true_gap5_supplement_v1',regenerate=None):
    root=check_root(root);host=root/'stage4/true_gap5_host'/NAME
    if not 1<=workers<=4 or not 1<=chunk_size<=2:raise ValueError('Coordinated supplement reservation is at most4workers/chunk2')
    # Thread/cache settings are process-local and isolated from running confirmation.
    for key in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[key]='1'
    for key,name in [('NUMBA_CACHE_DIR','.numba_cache'),('XDG_CACHE_HOME','.cache'),('XDG_CONFIG_HOME','.config'),('MPLCONFIGDIR','.mplconfig')]:os.environ[key]=str(host/name)
    from constellation_confirm import ConfirmationRunner
    from constellation_search import controller_lock,case_spec,exact,atomic
    from constellation_case_engine import make_case,frozen as validate_physics
    from constellation_spacing_supplement import spacing_corner_specs
    from constellation_score import preservation_guards,target_vector
    control=root/'control';fpath=control/'FINALISTS_FROZEN_2025.json';frozen=load(fpath)
    if sha(fpath)!=fpath.with_suffix('.sha256').read_text().split()[0] or frozen['selection_year']!=2025 or frozen['holdout_used_for_selection'] or not frozen['never_read2024_outcomes']:raise ValueError('Immutable2025-only finalist freeze required')
    mpath=control/'TRUE_GAP_SPACING_SUPPLEMENT_METHOD.json'
    if sha(mpath)!=METHOD or mpath.with_suffix('.sha256').read_text().split()[0]!=METHOD:raise ValueError('True-gap method changed')
    if datetime.fromisoformat(load(mpath)['recorded_at_utc'])>=datetime.fromisoformat(frozen['frozen_at_utc']):raise ValueError('Supplement method must precede finalist choices')
    host.mkdir(parents=True,exist_ok=True);copies=copy_inputs(root,host);validate_physics(host)
    source_names=['constellation_spacing_run.py','constellation_spacing_supplement.py','constellation_confirm.py','constellation_search.py','constellation_case_engine.py','constellation_guard_compute.py','constellation_score.py','constellation_metrics.py','constellation_quality.py','constellation_cache_policy.py','proposal_engine.py','proposal_metrics.py']
    sources={name:sha(ORBIT/'tools'/name)for name in source_names};out=root/output
    if not out.resolve().is_relative_to(root)or out==root:raise ValueError('New output inside study required')
    out.mkdir(parents=True,exist_ok=True);identity={'frozen_finalists_sha256':sha(fpath),'method_sha256':METHOD,'source_hashes':sources,'workers':workers,'chunk_size':chunk_size,'host':host.relative_to(root).as_posix(),'cache_policy':'Only private host/cache; no previous/global cache is used or evicted.','copies':copies,'search_rounds_added':0,'year':2025}
    save(out/'EXECUTION_IDENTITY.json',identity)
    references,reference_proofs=reference_data(root,frozen);save(out/'REFERENCE_PROVENANCE.json',{'artifacts':reference_proofs,'scope':'Immutable2025 search nominal measurements; no2024 confirmation outcome opened.'})
    class IsolatedSpacingRunner(ConfirmationRunner):
        def register(self,case):
            super().register(case)
            record=self.cache_records.get(case['physical_key'])
            if record:
                envelope=self.control/'confirmation/cache_specs'/(case['case_id']+'.json')
                record['regenerate_command']=[sys.executable,'-B',str(ORBIT/'tools/constellation_spacing_run.py'),'--root',str(root),'--workers',str(workers),'--chunk-size',str(chunk_size),'--output',output,'--regenerate-envelope',str(envelope)]
                record['private_supplement_owner']='true_gap5_v1';atomic(self.root,self.registry_path,self.cache_records)
    runner=IsolatedSpacingRunner(host,None,workers,chunk_size)
    # This is a new2025-only diagnostic gate. It neither invokes the full
    # confirmation gate nor bypasses frozen mission/contract/source checks.
    with controller_lock(host):
        if runner.registry_path.exists():
            from constellation_cache_import import import_completed_registry
            runner.cache_records,receipt=import_completed_registry(host,runner.registry_path,sha(runner.registry_path),require2025=True)
            save(out/'cache_resume'/f'{time.time_ns()}.json',receipt)
        if regenerate:
            envelope=load(regenerate);items=runner.backend.execute_chunk([envelope['spec']],2025,envelope['quality'])
            for item in items:runner.register(item['case'])
            return {'status':'cache_regenerated_only','search_rounds_added':0}
        spec_sources=source_specs(frozen);all_specs=[];plans=[]
        for parent in spec_sources:
            # The exact frozen spec constructs the unchanged nominal request;
            # no nominal outcome from automatic confirmation is read.
            nominal=make_case(host,parent,2025);specs=spacing_corner_specs(parent,nominal['request']);all_specs.extend(specs)
            plans.append({'source_case_id':parent['case_id'],'parent_class':parent['candidate_class'],'nominal_architecture':parent['architecture'],'corners':[s['spacing_supplement']for s in specs]})
        save(out/'PLAN.json',{'designs':plans,'actual_required_cases':len(all_specs),'method_sha256':METHOD,'scope':'six sampled corners per frozen design, not continuous-region proof'})
        results=[];baseline=references[spec_sources[0]['case_id']]['measurement']
        for begin in range(0,len(all_specs),chunk_size):
            if (root/'STOP_REQUESTED').exists()or(root/'control/STOP_REQUESTED').exists():raise RuntimeError('Root STOP_REQUESTED; supplement incomplete')
            items=runner.run_cases(all_specs[begin:begin+chunk_size],2025,True)
            for item in items:
                case=item['case'];parent=case['confirmation_parent_case_id'];value=item['measurement'];ref=references[parent];alt=case['architecture']['altitude_m'];guards=preservation_guards(value,baseline,nominal_altitude_m=alt);targets=target_vector(value,ref['SSO']);parent_targets=target_vector(ref['measurement'],ref['SSO']);lost=[]
                for key,old in parent_targets['components'].items():
                    current=targets['components'].get(key);eps=.01 if 'latency'in key else 1e-12
                    if isinstance(old,(int,float))and isinstance(current,(int,float))and current<old-eps:lost.append(key)
                result={'source_case_id':parent,'candidate_class':case['candidate_class'],'parent_candidate_class':case['parent_candidate_class'],'case':case,'year':2025,
                    'node_offsets_deg':case['spacing_supplement']['node_offsets_deg'],'circular_gap_deviations_deg':case['spacing_supplement']['circular_gap_deviations_deg'],
                    'nominal':value,'parent_nominal':ref['measurement'],'guard':guards,'targets':targets,'parent_targets':parent_targets,'lost_parent_nominal_components':lost,
                    'downgrade_recommended':bool(lost)or guards['status']!='passed','adoptable':False,'interior_continuum_robustness_proved':False}
                save(out/'cases'/(case['case_id']+'.json'),result);results.append(result)
            atomic(root,out/'PROGRESS.json',{'status':'running','completed_cases':len(results),'required_cases':len(all_specs),'last_case_id':results[-1]['case']['case_id'],'utc':now(),'search_rounds_added':0})
        for name,digest in sources.items():
            if sha(ORBIT/'tools'/name)!=digest:raise ValueError('Source changed during supplement: '+name)
        if len(results)!=6*len(spec_sources):raise RuntimeError('Missing true-gap corner execution')
        summary={'status':'completed','execution_status':'passed','method_sha256':METHOD,'frozen_finalists_sha256':sha(fpath),'actual_cases':len(results),'designs':len(spec_sources),'year':2025,
            'cases':results,'source_hashes':sources,'search_rounds_added':0,'interior_continuum_robustness_proved':False,'adoption_status':'not_adopted',
            'limitations':['Six sampled corners only; no continuum guarantee.','Nominal phases only; paired30phase and2024 confirmations are separate.','All-three circular gaps change by no more than5degrees; old closing-gap10degree overstress remains separate.','Guard failures and lost advantages are retained, never retuned.','Private cache, fixed frozen physics/sites/Sun30/off30/three50kg spacecraft.']}
        save(out/'SUMMARY.json',summary)
        files=[{'path':p.relative_to(root).as_posix(),'sha256':sha(p)}for p in sorted(out.rglob('*'))if p.is_file()and p.name!='ARTIFACT_MANIFEST.json']
        for item in results:
            case=item['case'];folder=Path(case['folder'])
            for p in [Path(case['request_path']),*sorted(folder.rglob('*'))]:
                if p.is_file():files.append({'path':p.relative_to(root).as_posix(),'sha256':sha(p)})
        save(out/'ARTIFACT_MANIFEST.json',{'files':files,'base':'global_new_study_root','raw_requests_windows_daily_quality_preserved':True});return summary

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--workers',type=int,default=4);p.add_argument('--chunk-size',type=int,default=2);p.add_argument('--output',default='stage4/true_gap5_supplement_v1');p.add_argument('--regenerate-envelope');args=p.parse_args()
    try:answer=run(args.root,args.workers,args.chunk_size,args.output,args.regenerate_envelope)
    except Exception as exc:
        root=check_root(args.root);out=root/args.output;out.mkdir(parents=True,exist_ok=True);save(out/('FAILED_'+str(time.time_ns())+'.json'),{'status':'not_completed','type':type(exc).__name__,'message':str(exc),'utc':now(),'search_rounds_added':0});raise
    print(json.dumps({'status':answer['status'],'actual_cases':answer.get('actual_cases'),'search_rounds_added':0}),flush=True)
if __name__=='__main__':main()
