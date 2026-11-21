"""Immutable detector probability caches, CAL-only gate search, VAL score and freeze.

No protected split is inferred by this entrypoint. It calls the unchanged
detector's probability_maps on observed noisy frames only. CPU gate fitting
uses cached float32 probabilities, separately from GPU inference.
"""
from __future__ import annotations
import argparse,csv,datetime,hashlib,inspect,itertools,json,math,os,sys
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
import les_runtime as runtime
from plume_wind import detector,gating
from v3_velocity import digest_json

CACHE_SCHEMA='plume_wind_les_detector_probability_cache_v1'
TUNE_SCHEMA='plume_wind_les_detector_gate_calibration_v1'
SCORE_SCHEMA='plume_wind_les_detector_evaluation_v1'
RULE={'schema':'plume_wind_les_detector_evaluation_rule_v1','addendum_sha256':runtime.ADDENDUM_SHA256,
      'gate_fit':['les_cal_rb','les_cal_empty'],'model_choice':['les_val_rb','les_val_empty'],
      'gate_objective':'lexicographic_root_gate_metrics_selection_key',
      'model_objective':'prefer_cal_and_val_criteria_then_lexicographic_validation_key_then_model_profile_sha256',
      'thresholds':[.2,.3,.4,.5],'widen_px':[4,6,10,14,20],'feather_sigma_px':[1.,2.,3.],
      'min_source_connected_pixels':[4,12],'source_radius_px':6.,'starting_parameters':gating.parameters(),
      'protected_inference_allowed':False,'positive_and_empty_full_population':True}
SOURCE_NAMES=('scripts/les_detector_eval.py','scripts/les_runtime.py','scripts/verify_les_inputs.py',
              'src/plume_wind/detector.py','src/plume_wind/gating.py','src/plume_wind/nets.py',
              'src/plume_wind/data.py','src/plume_wind/v3.py','configs/v2.json')

def need(ok,message):
    if not ok:raise ValueError(message)
def inside(project,name):
    need(isinstance(name,str) and name and '\\' not in name and not Path(name).is_absolute()
         and all(p not in ('','.','..') for p in name.split('/')),'Use a portable project-relative scientific path')
    p=Path(project)/name
    need(p.resolve().is_relative_to(Path(project).resolve()) and not any(x.is_symlink() for x in (p,*p.parents)),
         'Scientific input/output escapes through a link')
    return p
def reference(path,project=ROOT):
    path=Path(path).resolve();need(path.is_relative_to(Path(project).resolve()),'Evidence lies outside project')
    return {'path':path.relative_to(project).as_posix(),**runtime.file_record(path)}
def argument_path(value,project=ROOT):
    p=Path(value)
    return p if p.is_absolute() else inside(project,p.as_posix())
def checked(ref,project=ROOT):
    need(isinstance(ref,dict),'An actual evidence reference is required')
    p=inside(project,ref.get('path'))
    need(runtime.file_record(p)=={k:ref.get(k) for k in ('sha256','bytes')},'Frozen evidence SHA/size changed')
    return p
def new_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as f:
        json.dump(value,f,sort_keys=True,indent=1,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
def new_directory(path,project=ROOT):
    path=Path(path);path=path if path.is_absolute() else Path(project)/path
    need(path.resolve().is_relative_to(Path(project).resolve()/'outputs/les'),'Use a fresh output below outputs/les')
    need(not path.is_symlink(),'Output link forbidden');path.mkdir(parents=True,exist_ok=False)
    return path
def source_records(project=ROOT):return {name:runtime.file_record(inside(project,name)) for name in SOURCE_NAMES}
def snapshot_sources(out,records,project=ROOT):
    for name,row in records.items():
        src=inside(project,name);p=Path(out)/'source_snapshot'/name;p.parent.mkdir(parents=True,exist_ok=True)
        need(runtime.file_record(src)==row,'Actual detector source changed')
        with p.open('xb') as f:f.write(src.read_bytes())
        need(runtime.file_record(p)==row,'Source snapshot bytecopy differs')
def hold_sources(records,project=ROOT):
    for name,row in records.items():need(runtime.file_record(inside(project,name))==row,'Actual scientific source changed during operation')
def freeze_rule(project=ROOT):
    p=Path(project)/'outputs/les/detector/evaluation_rule.json'
    p.parent.mkdir(parents=True,exist_ok=True)
    from v3_velocity import file_lock
    with file_lock(str(p)+'.lock'):
        if p.exists():need(runtime.read_json(p)==RULE,'Detector rule was changed after inspecting outcomes')
        else:new_json(p,RULE)
    return reference(p,project)
def gate_grid():
    return [gating.parameters({'threshold':t,'widen_px':w,'feather_sigma_px':f,
             'min_source_connected_pixels':m,'source_radius_px':6.})
            for t,w,f,m in itertools.product(RULE['thresholds'],RULE['widen_px'],RULE['feather_sigma_px'],RULE['min_source_connected_pixels'])]
def validate_prediction_split(name):
    need(name in runtime.COUNTS and runtime.ROLES[name] in ('cal','val') and not runtime.protected(name),
         'Detector prediction accepts complete nonprotected CAL/VAL only; TEST/GF5/legacy inference is forbidden here')
def load_split(name,project=ROOT):
    validate_prediction_split(name)
    return (runtime.EmptySplit if name in runtime.EMPTY_SPLITS else runtime.FrozenSplit)(name,project)
def model_profile(path,ck,project=ROOT):
    provenance=runtime.read_json(Path(path).parent/'train.provenance.json')
    effective=provenance['effective_protocol']
    weight,completion=reference(path,project),reference(Path(path).parent/'completion.json',project)
    need(weight['sha256']==ck.get('_checkpoint_sha256') and completion['sha256']==ck.get('_completion_sha256'),
         'Model weight/completion changed while deriving inference profile')
    return {'schema':'plume_wind_les_detector_inference_profile_v1','protocol_uid':provenance['protocol_uid'],
            'checkpoint':weight,'completion':completion,
            'protocol_fingerprint':ck['protocol_fingerprint'],'context':ck['context'],
            'recipe':effective['recipe'],'domain':effective['domain'],
            'inference_input':'observed_noisy_only','clean_truth_input':False,
            'probability_maps_source_sha256':digest_json(inspect.getsource(detector.probability_maps)),
            'prediction_source_sha256':digest_json([inspect.getsource(predict),inspect.getsource(write_probability_array)]),
            'model_source':{n:runtime.file_record(Path(project)/n) for n in ('src/plume_wind/detector.py','src/plume_wind/nets.py')}}
def members(out):
    return {p.relative_to(out).as_posix():runtime.file_record(p) for p in sorted(Path(out).rglob('*')) if p.is_file() and p.name!='manifest.json'}
def validate_members(folder,doc):
    expected=doc.get('files',{});actual=members(folder)
    need(expected and actual==expected,'Immutable detector cache/report has changed or omitted/extra members')
    for rel,row in doc.get('source_files',{}).items():
        need(runtime.file_record(inside(folder,'source_snapshot/'+rel))==row,'Historical detector source snapshot differs')
def write_probability_array(model,split,ck,array,device):
    for i in range(len(split)):
        value=detector.probability_maps(model,split.noisy_frames(i),context=ck['context'],device=device)
        need(value.dtype==np.float32 and value.shape==array.shape[1:] and np.isfinite(value).all() and
             np.all((value>=0)&(value<=1)),'Detector produced invalid/non-float32 probability maps')
        array[i]=value
def predict(checkpoint,split_name,output,*,device='cuda',project=ROOT):
    validate_prediction_split(split_name)  # Before loading weights or any per-case input.
    if device=='cuda':need(bool(os.environ.get('PLUME_WIND_LES_JOB_ID')),'CUDA predictions require the shared GPU evaluation job controller')
    rule=freeze_rule(project);split=load_split(split_name,project)
    path=argument_path(checkpoint,project).resolve();before=reference(path,project)
    model,ck=detector.load_detector(path,device=device,project=project)
    need(ck.get('_protocol_verified') is True and ck.get('_checkpoint_sha256')==before['sha256'],'Incomplete/unverified detector')
    profile=model_profile(path,ck,project);sources=source_records(project)
    need(profile['protocol_uid']==split.binding['protocol_uid'],'Detector and prediction split use different frozen LES experiments')
    out=new_directory(output,project);new_json(out/'attempt.json',{'status':'started','utc':runtime.now(),'input_binding':split.binding})
    snapshot_sources(out,sources,project)
    array=np.lib.format.open_memmap(out/'probabilities.npy',mode='w+',dtype=np.float32,shape=(len(split),3,128,128))
    try:
        write_probability_array(model,split,ck,array,device)
        array.flush();del array;del model
        split.verify_held();hold_sources(sources,project)
        need(reference(path,project)==before and reference(path.parent/'completion.json',project)==profile['completion'],'Detector weights/proof changed during prediction')
        info={'schema':CACHE_SCHEMA,'status':'complete','test_only':False,'utc':runtime.now(),'split':split_name,'samples':len(split),
              'input_binding':split.binding,'profile':profile,'profile_sha256':digest_json(profile),'source_files':sources,
              'rule':rule,'probability_dtype':'float32','probability_shape':[len(split),3,128,128],
              'probabilities':reference(out/'probabilities.npy',project),'files':members(out),'clean_truth_input':False}
        new_json(out/'manifest.json',info);return reference(out/'manifest.json',project)
    except BaseException as exc:
        new_json(out/'failure.json',{'status':'failed','error':repr(exc),'policy':'preserve partial cache; never overwrite/retry in this namespace'});raise
def load_cache(directory,*,project=ROOT,expected_split=None):
    directory=argument_path(directory,project).resolve();need(directory.is_relative_to(Path(project).resolve()/'outputs/les'),'Cache must be in project outputs/les')
    doc=runtime.read_json(directory/'manifest.json')
    need(doc.get('schema')==CACHE_SCHEMA and doc.get('status')=='complete' and doc.get('test_only') is False,'Incomplete/artificial probability cache')
    validate_prediction_split(doc['split'])
    if expected_split is not None:need(doc['split']==expected_split,'Cache role differs from the fixed fit/evaluation pair')
    split=load_split(doc['split'],project);validate_members(directory,doc)
    need(doc.get('input_binding')==split.binding and doc.get('samples')==len(split),'Probability cache lost full population/order/binding')
    path=checked(doc['profile']['checkpoint'],project);checked(doc['profile']['completion'],project)
    model,ck=detector.load_detector(path,device='cpu',project=project);del model
    need(doc['profile']==model_profile(path,ck,project) and doc['profile_sha256']==digest_json(doc['profile'])
         and doc['profile']['protocol_uid']==split.binding['protocol_uid'],
         'Cached inference profile does not match actual completed detector/preprocessing')
    p=checked(doc['probabilities'],project);need(p==directory/'probabilities.npy','Cache probabilities path differs')
    array=np.load(p,mmap_mode='r',allow_pickle=False)
    need(array.dtype==np.float32 and array.shape==(len(split),3,128,128) and doc.get('probability_dtype')=='float32'
         and doc.get('probability_shape')==list(array.shape) and np.isfinite(array).all() and np.all((array>=0)&(array<=1)),
         'Cache must preserve all unquantized float32 probability maps')
    return split,array,doc
def paired_caches(positive,empty,*,calibration,project=ROOT):
    names=('les_cal_rb','les_cal_empty') if calibration else ('les_val_rb','les_val_empty')
    p,pp,pd=load_cache(positive,project=project,expected_split=names[0]);e,ep,ed=load_cache(empty,project=project,expected_split=names[1])
    need(pd['profile']==ed['profile'] and pd['profile_sha256']==ed['profile_sha256'],'Positive/empty caches used different detector models')
    need(len(p)==(300 if calibration else 600) and len(e)==300,'Detector fitting/evaluation must use the complete fixed populations')
    return p,pp,pd,e,ep,ed
def metric_row(params,payload):
    p,clean,meta,ep,emeta=payload
    metrics=detector.gate_metrics(p,clean,meta,ep,emeta,params)
    return {'parameters':params,'parameter_sha256':gating.parameter_sha256(params),'metrics':metrics}
_PAYLOAD=None
def _metric_worker(params):return metric_row(params,_PAYLOAD)
def evaluate_grid(payload,*,workers=4):
    global _PAYLOAD
    need(type(workers) is int and 1<=workers<=8,'Use one to eight CPU gate workers')
    params=gate_grid()
    if workers==1:rows=[metric_row(p,payload) for p in params]
    else:
        import multiprocessing
        need(sys.platform.startswith('linux'),'Parallel gate search is a SERVER Linux operation')
        _PAYLOAD=payload
        with multiprocessing.get_context('fork').Pool(workers) as pool:rows=pool.map(_metric_worker,params)
        _PAYLOAD=None
    need(len(rows)==120,'Incomplete fixed calibration grid')
    best=min(range(len(rows)),key=lambda i:tuple(rows[i]['metrics']['selection_key']))
    return rows,best
def tune(positive,empty,output,*,workers=4,project=ROOT):
    positive,empty=argument_path(positive,project),argument_path(empty,project)
    rule=freeze_rule(project);p,pp,pd,e,ep,ed=paired_caches(positive,empty,calibration=True,project=project)
    runtime.require_gate_tuning_split(p.name);runtime.require_gate_tuning_split(e.name)
    cache_refs=[reference(Path(positive)/'manifest.json',project),reference(Path(empty)/'manifest.json',project)]
    sources=source_records(project);out=new_directory(output,project);snapshot_sources(out,sources,project)
    new_json(out/'attempt.json',{'status':'started','utc':runtime.now(),'calibration_splits':[p.name,e.name]})
    rows,best=evaluate_grid((pp,p.clean,p.meta,ep,e.meta),workers=workers)
    p.verify_held();e.verify_held();hold_sources(sources,project)
    for ref,folder,doc in zip(cache_refs,(positive,empty),(pd,ed)):
        checked(ref,project);validate_members(Path(folder),doc);checked(doc['profile']['checkpoint'],project);checked(doc['profile']['completion'],project)
    info={'schema':TUNE_SCHEMA,'status':'complete','test_only':False,'utc':runtime.now(),'protocol_uid':p.binding['protocol_uid'],
          'rule':rule,'profile':pd['profile'],'profile_sha256':pd['profile_sha256'],
          'positive_binding':p.binding,'empty_binding':e.binding,
          'probability_caches':cache_refs,
          'starting_parameters':gating.parameters(),'gate_grid':gate_grid(),'all_results':rows,'selected_index':best,
          'gate_parameters':rows[best]['parameters'],'gate_parameter_sha256':rows[best]['parameter_sha256'],
          'metrics':rows[best]['metrics'],'selection_basis':'full_les_cal_rb_plus_les_cal_empty_only',
          'validation_used_for_gate_tuning':False,'source_files':sources,'files':members(out)}
    new_json(out/'manifest.json',info);return reference(out/'manifest.json',project)
def validate_metrics(metrics,n_positive,n_empty,params):
    need(metrics.get('n_positive')==n_positive and metrics.get('n_empty')==n_empty and metrics.get('gate_parameters')==params
         and metrics.get('mass_loss_full_positive_denominator') is True and metrics.get('missed_positive_mass_loss1') is True,
         'Detector summary omitted cases or changed its actual gate parameters')
    found,missed,alarms=metrics.get('found'),metrics.get('missed'),metrics.get('false_alarms')
    need(all(type(x) is int for x in (found,missed,alarms)) and 0<=found<=n_positive and found+missed==n_positive and 0<=alarms<=n_empty,
         'Invalid full-population detection/false-alarm counts')
    def close(a,b):return type(a) in (int,float) and math.isfinite(a) and math.isclose(a,b,rel_tol=0,abs_tol=1e-12)
    need(close(metrics.get('recall'),found/n_positive) and close(metrics.get('false_alarms_per100'),100*alarms/n_empty),
         'Detection or false-alarm rate changed its full denominator')
    losses=np.asarray(metrics.get('mass_loss_fractions',[]),dtype=np.float64)
    need(losses.shape==(n_positive,) and np.isfinite(losses).all() and np.all((losses>=0)&(losses<=1))
         and close(metrics.get('mass_loss_median'),float(np.median(losses))) and close(metrics.get('mass_loss_p95'),float(np.percentile(losses,95))),
         'Soft gas mass loss must retain every positive, including misses')
    s=metrics.get('snr_ge4',{});n,f=s.get('n'),s.get('found')
    need(type(n) is int and type(f) is int and 0<=f<=n<=n_positive,'Invalid SNR>=4 recall counts')
    recall=f/n if n else None
    need(s.get('recall')==recall,'SNR>=4 recall changed its denominator')
    iou,area=metrics.get('mean_area_iou_at_probability05'),metrics.get('mean_soft_gate_area_fraction')
    need(all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=1 for v in (iou,area)),'Invalid area/IoU summary')
    violations=[max(0.,(.9-recall)/.9) if recall is not None else 1.,max(0.,(alarms/n_empty-.05)/.05),
                max(0.,(metrics['mass_loss_median']-.03)/.03)]
    expected=[max(violations),sum(violations),-iou,area]
    need(len(metrics.get('selection_key',[]))==4 and all(close(a,b) for a,b in zip(metrics['selection_key'],expected)),
         'Detector selection key differs from the fixed root metric')
    criterion=recall is not None and recall>=.9 and alarms/n_empty<=.05 and metrics['mass_loss_median']<.03
    need(metrics.get('criteria_met') is criterion,'Criteria flag contradicts actual recall/false-alarm/gas-loss metrics')
def load_tuning(path,project=ROOT):
    path=argument_path(path,project);doc=runtime.read_json(path)
    need(path.name=='manifest.json' and doc.get('schema')==TUNE_SCHEMA and doc.get('status')=='complete' and doc.get('test_only') is False,
         'Use an actual complete CAL-only gate report')
    validate_members(path.parent,doc)
    need(doc.get('gate_grid')==gate_grid() and doc.get('starting_parameters')==gating.parameters()
         and doc.get('selection_basis')=='full_les_cal_rb_plus_les_cal_empty_only' and doc.get('validation_used_for_gate_tuning') is False,
         'Gate choices or fitting roles changed')
    rows=doc.get('all_results',[]);need(len(rows)==120,'Every fixed gate choice must be reported')
    for params,row in zip(gate_grid(),rows):
        need(row.get('parameters')==params and row.get('parameter_sha256')==gating.parameter_sha256(params)
             and len(row.get('metrics',{}).get('selection_key',[]))==4
             and all(type(x) in (int,float) and math.isfinite(x) for x in row['metrics']['selection_key']),
             'Gate-grid ordering/score/parameters are incomplete')
        validate_metrics(row['metrics'],300,300,params)
    i=min(range(len(rows)),key=lambda j:tuple(rows[j]['metrics']['selection_key']))
    need(doc.get('selected_index')==i and doc.get('gate_parameters')==rows[i]['parameters']
         and doc.get('gate_parameter_sha256')==rows[i]['parameter_sha256'] and doc.get('metrics')==rows[i]['metrics'],
         'Selected gate is not the fixed lexicographic full-CAL winner')
    caches=[checked(ref,project).parent for ref in doc['probability_caches']]
    p,_,pd,e,_,ed=paired_caches(*caches,calibration=True,project=project)
    need(doc['positive_binding']==p.binding and doc['empty_binding']==e.binding and doc['profile']==pd['profile']
         and doc['profile_sha256']==pd['profile_sha256'],'Gate report actual calibration/model binding differs')
    return doc
def score(positive,empty,calibration_report,output,*,project=ROOT):
    positive,empty,calibration_report=(argument_path(x,project) for x in (positive,empty,calibration_report))
    cal_ref=reference(calibration_report,project);cal=load_tuning(calibration_report,project)
    p,pp,pd,e,ep,ed=paired_caches(positive,empty,calibration=False,project=project)
    need(pd['profile']==cal['profile'],'Validation detector differs from the CAL-only selected model')
    cache_refs=[reference(Path(positive)/'manifest.json',project),reference(Path(empty)/'manifest.json',project)]
    sources=source_records(project);out=new_directory(output,project);snapshot_sources(out,sources,project)
    new_json(out/'attempt.json',{'status':'started','utc':runtime.now(),'gate_parameters_source':reference(calibration_report,project)})
    metrics=detector.gate_metrics(pp,p.clean,p.meta,ep,e.meta,cal['gate_parameters'])
    for name,split,array in (('positive',p,pp),('empty',e,ep)):
        with (out/(name+'_per_sample.csv')).open('x',newline='') as f:
            writer=csv.writer(f);writer.writerow(['index','gsd_m','plume_detected','mass_loss_fraction'])
            for i,m in enumerate(split.meta):
                found=gating.build_gate(array[i],(m['source_row'],m['source_col']),cal['gate_parameters'])['detected']
                writer.writerow([i,m['gsd_m'],found,metrics['mass_loss_fractions'][i] if name=='positive' else ''])
    p.verify_held();e.verify_held();hold_sources(sources,project)
    checked(cal_ref,project)
    for ref,folder,doc in zip(cache_refs,(positive,empty),(pd,ed)):
        checked(ref,project);validate_members(Path(folder),doc);checked(doc['profile']['checkpoint'],project);checked(doc['profile']['completion'],project)
    info={'schema':SCORE_SCHEMA,'status':'complete','test_only':False,'utc':runtime.now(),'protocol_uid':p.binding['protocol_uid'],
          'profile':pd['profile'],'profile_sha256':pd['profile_sha256'],'positive_binding':p.binding,'empty_binding':e.binding,
          'calibration_report':cal_ref,'gate_parameters':cal['gate_parameters'],
          'gate_parameter_sha256':cal['gate_parameter_sha256'],'metrics':metrics,'gate_tuning_on_validation':False,
          'probability_caches':cache_refs,
          'source_files':sources,'files':members(out)}
    new_json(out/'manifest.json',info);return reference(out/'manifest.json',project)

def load_score(path,calibration,project=ROOT):
    path,calibration=argument_path(path,project),argument_path(calibration,project);doc=runtime.read_json(path)
    need(path.name=='manifest.json' and doc.get('schema')==SCORE_SCHEMA and doc.get('status')=='complete'
         and doc.get('test_only') is False and doc.get('gate_tuning_on_validation') is False,'Not a complete fixed-gate VAL report')
    validate_members(path.parent,doc)
    need(doc['calibration_report']==reference(calibration,project),'VAL report changed its CAL-selected gate report')
    cal=load_tuning(calibration,project)
    need(doc['profile']==cal['profile'] and doc['gate_parameters']==cal['gate_parameters']
         and doc['gate_parameter_sha256']==cal['gate_parameter_sha256'],'VAL inference changed the fixed model or CAL-only gate')
    validate_metrics(doc['metrics'],600,300,cal['gate_parameters'])
    caches=[checked(ref,project).parent for ref in doc['probability_caches']]
    p,_,pd,e,_,ed=paired_caches(*caches,calibration=False,project=project)
    need(doc['positive_binding']==p.binding and doc['empty_binding']==e.binding and doc['profile']==pd['profile'],
         'VAL score differs from its actual fixed caches/data')
    return cal,doc

def candidate_label(profile):
    label=profile['recipe']+'_'+profile['domain']+'_'+profile['context']
    need(label in ('finetune_stat_three','finetune_real_stat_three','scratch_real_stat_three','mixed_real_stat_three',
                   'finetune_real_stat_single'),'Undeclared detector method/temporal ablation')
    return label

def candidate_order(candidate):
    cal,val=candidate['calibration'],candidate['validation']
    passes=cal['metrics']['criteria_met'] and val['metrics']['criteria_met']
    return (not passes,*val['metrics']['selection_key'],val['profile_sha256'])

def phase_ledger_snapshot(project=ROOT):
    control=Path(project).resolve().parent/'control'
    sys.path.insert(0,str(control))
    from les_gpu_ledger import BudgetLedger
    from run_les_gpu_job import detector_budget_usage
    path=control/'LES_GPU_LEDGER.jsonl';ledger=BudgetLedger(path)
    with ledger.locked():
        events=ledger._read();raw=path.read_bytes();usage=detector_budget_usage(events)
    need(usage['active_reserved_card_hours']==0,'Finish all admitted M1 training attempts before freezing')
    need(0<=usage['completed_card_hours']<=6+1e-6,'Audited detector training exceeds the declared six-card-hour ceiling')
    admitted={r['job_id']:r for r in events if r.get('event')=='ADMIT' and r.get('kind')=='training'
              and r.get('experiment_family')=='plume_detector'}
    ends={r['job_id']:r for r in events if r.get('event')=='END'}
    need(admitted and all(k in ends for k in admitted),'A real completed detector campaign is required')
    phase=[r for r in events if r.get('job_id') in admitted]
    return {'raw':raw,'events':events,'phase_events':phase,'admitted':admitted,'ends':ends,'usage':usage,
            'ledger_prefix_sha256':hashlib.sha256(raw).hexdigest(),
            'ledger_prefix_last_event_sha256':events[-1]['event_sha256'],
            'control_sources':{name:runtime.file_record(control/name) for name in ('run_les_gpu_job.py','les_gpu_ledger.py')}}

def freeze(request,*,project=ROOT,request_reference=None):
    from v3_velocity import file_lock
    lock=Path(project).resolve().parent/'control/LES_GPU_LEDGER.jsonl.detector_phase.lock'
    with file_lock(lock,nonblocking=True):return _freeze_impl(request,project=project,request_reference=request_reference)

def _freeze_impl(request,*,project=ROOT,request_reference=None):
    need(request.get('schema')=='plume_wind_les_detector_freeze_request_v1','Wrong detector freeze request')
    target=Path(project)/'outputs/les/detector/selection_seal.json'
    need(not target.exists(),'Detector/gate is already frozen; never rewrite or retune downstream')
    need(request_reference is not None and runtime.read_json(checked(request_reference,project))==request,
         'Freeze needs the actual immutable reviewable request JSON inside the project')
    phase=phase_ledger_snapshot(project)
    rule=freeze_rule(project);need(request.get('candidates'),'Explicit complete candidate reports are required')
    candidates=[];seen=set();holds={}
    for pair in request['candidates']:
        cp,vp=checked(pair['calibration_report'],project),checked(pair['validation_report'],project)
        cal,val=load_score(vp,cp,project);label=candidate_label(val['profile'])
        need(label not in seen,'Do not use validation for detector training-seed selection; one predeclared candidate per method')
        seen.add(label);candidates.append({'label':label,'calibration':cal,'validation':val,
            'calibration_report':pair['calibration_report'],'validation_report':pair['validation_report']})
        holds[str(cp)]=runtime.file_record(cp);holds[str(vp)]=runtime.file_record(vp)
    uids={x['validation']['protocol_uid'] for x in candidates};need(len(uids)==1,'Candidate campaigns use different frozen LES protocols')
    chosen=min(candidates,key=candidate_order);cal,val=chosen['calibration'],chosen['validation']
    passed=cal['metrics']['criteria_met'] and val['metrics']['criteria_met']
    spent=phase['usage']['completed_card_hours']
    reason=request.get('termination_reason')
    need(reason in ('criteria_met','budget_exhausted','admission_limited'),'Declare actual M1 termination, never claim an unobserved cap')
    if reason=='criteria_met':need(passed,'Cannot freeze a missed criterion as criteria_met')
    if reason=='budget_exhausted':need(spent>=6-1e-6,'A campaign below six hours has not actually exhausted six hours')
    stop_evidence=request.get('termination_evidence',[])
    if reason=='admission_limited':
        remaining=request.get('remaining_card_hours')
        need(stop_evidence and type(remaining) in (int,float) and math.isfinite(remaining)
             and math.isclose(remaining,6-spent,rel_tol=0,abs_tol=1e-12)
             and type(request.get('minimum_feasible_run_card_hours')) in (int,float)
             and request['minimum_feasible_run_card_hours']>6-spent,
             'Below-cap stopping needs actual admission refusal and predeclared minimum feasible run evidence')
    for ref in stop_evidence:checked(ref,project)
    mandatory={'finetune_stat_three','finetune_real_stat_three','scratch_real_stat_three','mixed_real_stat_three'}
    missing=mandatory-seen
    if missing:
        need(reason in ('budget_exhausted','admission_limited'),'Compare all four mandatory methods before an early criteria freeze')
        explanations=request.get('missing_candidates',{})
        need(set(explanations)==missing,'Budget-limited missing methods must be named and explained')
        for label,row in explanations.items():
            need(row.get('reason') and row.get('evidence'),'Missing candidate is not a completed/evidenced limitation')
            for ref in row['evidence']:checked(ref,project)
    for c in candidates:
        prov=runtime.read_json(checked(c['validation']['profile']['checkpoint'],project).parent/'train.provenance.json')
        need(prov.get('job_id') in phase['admitted'],'Candidate training was not accounted in the shared detector phase')
    # Recheck exact selected cached CAL/VAL metrics, with no new network calls.
    for report,iscal in ((cal,True),(val,False)):
        cache_dirs=[checked(ref,project).parent for ref in report['probability_caches']]
        p,pp,pd,e,ep,ed=paired_caches(*cache_dirs,calibration=iscal,project=project)
        actual=detector.gate_metrics(pp,p.clean,p.meta,ep,e.meta,cal['gate_parameters'])
        need(actual==report['metrics'],'Selected saved metrics do not reproduce the fixed probabilities/gate')
    policy=request.get('gate_policy',{'mode':'fixed_step'})
    need(policy.get('mode') in ('fixed_step','grid_option_if_M2_no_gain'),'Undeclared frozen gate policy')
    if policy['mode']=='grid_option_if_M2_no_gain':
        need(policy.get('evidence') and policy.get('options_fixed_before_downstream_training') is True,'Gate-option mode needs actual bounded M2 evidence')
        for ref in policy['evidence']:checked(ref,project)
    sources=source_records(project);evidence=target.parent/'freeze_evidence'
    evidence.mkdir(parents=True,exist_ok=False)
    snapshot_sources(evidence,sources,project)
    prefix=evidence/'LES_GPU_LEDGER.prefix.jsonl'
    with prefix.open('xb') as f:f.write(phase['raw']);f.flush();os.fsync(f.fileno())
    summary={'schema':'plume_wind_detector_phase_budget_evidence_v1','status':'audited',
             'ledger_prefix':reference(prefix,project),'ledger_prefix_sha256':phase['ledger_prefix_sha256'],
             'last_event_sha256':phase['ledger_prefix_last_event_sha256'],'phase_events':phase['phase_events'],
             'usage':phase['usage'],'all_failed_and_complete_training_attempts_counted':True,'active_detector_training':0}
    new_json(evidence/'budget_summary.json',summary)
    control=Path(project).resolve().parent/'control'
    for name,row in phase['control_sources'].items():
        need(runtime.file_record(control/name)==row,'Budget-controller source changed during audit')
        p=evidence/'control_source_snapshot'/name;p.parent.mkdir(exist_ok=True)
        with p.open('xb') as f:f.write((control/name).read_bytes())
    comparison={'schema':'plume_wind_detector_candidate_comparison_v1','status':'complete','rule':rule,
                'candidates':[{k:c[k] for k in ('label','calibration_report','validation_report')} for c in candidates],
                'selected_label':chosen['label'],'selected_profile_sha256':val['profile_sha256'],
                'missing_candidates':request.get('missing_candidates',{}),'selected_by':RULE['model_objective']}
    new_json(evidence/'candidate_comparison.json',comparison)
    runtime.assert_held(holds);hold_sources(sources,project)
    checked(request_reference,project)
    fingerprints={cal['positive_binding']['split']:cal['positive_binding']['split_fingerprint'],
                  cal['empty_binding']['split']:cal['empty_binding']['split_fingerprint']}
    result={'schema':'plume_wind_les_detector_seal_v1','status':'frozen','frozen_utc':runtime.now(),
            'protocol_uid':uids.pop(),'addendum_sha256':runtime.ADDENDUM_SHA256,'checkpoint':val['profile']['checkpoint'],
            'completion':val['profile']['completion'],'profile':val['profile'],'profile_sha256':val['profile_sha256'],
            'gate_parameters':cal['gate_parameters'],'gate_parameter_sha256':cal['gate_parameter_sha256'],'gate_policy':policy,
            'calibration_split':'les_cal_rb','empty_calibration_split':'les_cal_empty','calibration_fingerprints':fingerprints,
            'calibration_report':chosen['calibration_report'],'calibration_metrics':cal['metrics'],
            'validation_reports':[chosen['validation_report']],'validation_metrics':val['metrics'],
            'calibration_criteria_met':cal['metrics']['criteria_met'],'validation_criteria_met':val['metrics']['criteria_met'],
            'criteria_met':bool(passed),'candidate_comparison':reference(evidence/'candidate_comparison.json',project),
            'freeze_request':request_reference,
            'training_budget':{'limit_card_hours':6,'actual_card_hours':spent,'all_training_attempts_accounted':True,
                'termination_reason':reason,'evidence':[reference(prefix,project),reference(evidence/'budget_summary.json',project),*stop_evidence]},
            'source_files':sources,'detector_frozen_before_downstream_training':True,'satellite_performance_claim':False}
    new_json(target,result);return reference(target,project)

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);sub=ap.add_subparsers(dest='mode',required=True)
    pred=sub.add_parser('predict');pred.add_argument('--checkpoint',required=True);pred.add_argument('--split',required=True)
    pred.add_argument('--device',choices=('cuda','cpu'),default='cuda');pred.add_argument('--output-dir',required=True)
    fit=sub.add_parser('tune');fit.add_argument('--positive-cache',required=True);fit.add_argument('--empty-cache',required=True)
    fit.add_argument('--workers',type=int,default=4);fit.add_argument('--output-dir',required=True)
    val=sub.add_parser('score');val.add_argument('--positive-cache',required=True);val.add_argument('--empty-cache',required=True)
    val.add_argument('--calibration-report',required=True);val.add_argument('--output-dir',required=True)
    frozen=sub.add_parser('freeze');frozen.add_argument('--request',required=True)
    a=ap.parse_args(argv)
    if a.mode=='predict':ref=predict(a.checkpoint,a.split,a.output_dir,device=a.device)
    elif a.mode=='tune':ref=tune(a.positive_cache,a.empty_cache,a.output_dir,workers=a.workers)
    elif a.mode=='score':ref=score(a.positive_cache,a.empty_cache,a.calibration_report,a.output_dir)
    else:
        request_path=argument_path(a.request).resolve();request_ref=reference(request_path)
        ref=freeze(runtime.read_json(request_path),request_reference=request_ref)
    print(json.dumps({'status':'complete','mode':a.mode,'manifest':ref}),flush=True)
if __name__=='__main__':main()
