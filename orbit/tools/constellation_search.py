"""Sequential guarded2025 search controller. Production is launched by ROOT.

Completing the2025 stopping rule never means adoption or full goal completion:
holdout, lifetime/upkeep, robust pairedSSO and Stage4 stay explicit pending gates.
"""
from pathlib import Path
from datetime import datetime,timezone
from copy import deepcopy
from contextlib import contextmanager
import argparse,hashlib,json,math,os,shutil,socket,sys,time,uuid
from statistics import median

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/'tools'))
from constellation_proposals import next_proposal,coverage_mask,design_hash,starter_plan
from constellation_score import median_measurements,preservation_guards,target_vector,improves
from constellation_phase_pairing import evaluate_paired_guards,combine_guards,CRITERIA as PAIRING_CRITERIA

ROOT_NAME='20261115_orbit_constellation_search'
GiB=1024**3
def now():return datetime.now(timezone.utc).isoformat()
def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def safe(root,path):
    root=Path(root).resolve();path=Path(path).absolute()
    if not path.is_relative_to(root):raise ValueError('Search write escapes NEW root')
    for node in [path,*path.parents]:
        if node==root:break
        if node.is_symlink() or getattr(node,'is_junction',lambda:False)():raise ValueError('Linked search output path')
    if not path.resolve(strict=False).is_relative_to(root):raise ValueError('Resolved search write escapes NEW root')
    return path

def atomic(root,path,value,text=False):
    path=safe(root,path);path.parent.mkdir(parents=True,exist_ok=True)
    content=value if text else json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    temp=safe(root,path.with_name(path.name+'.tmp-'+uuid.uuid4().hex))
    with temp.open('x',encoding='utf-8',newline='\n') as stream:stream.write(content);stream.flush();os.fsync(stream.fileno())
    os.replace(temp,path)

def exact(root,path,value):
    path=safe(root,path)
    if path.exists():
        if load(path)!=value:raise ValueError('Existing immutable record differs: '+str(path))
    else:atomic(root,path,value)

def process_identity(pid):
    """Creation identity prevents treating a reused PID as this controller."""
    if sys.platform.startswith('linux'):
        try:
            content=Path(f'/proc/{pid}/stat').read_text();fields=content[content.rfind(')')+2:].split()
            return None if fields[0]=='Z' else Path('/proc/sys/kernel/random/boot_id').read_text().strip()+':'+fields[19]
        except FileNotFoundError:return None
    if sys.platform=='win32':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.restype=wintypes.HANDLE;kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.GetProcessTimes.argtypes=[wintypes.HANDLE,*([ctypes.POINTER(wintypes.FILETIME)]*4)];kernel.GetProcessTimes.restype=wintypes.BOOL
        kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
        handle=kernel.OpenProcess(0x1000,False,int(pid))
        if not handle:return None
        created=wintypes.FILETIME();exited=wintypes.FILETIME();kernel_time=wintypes.FILETIME();user_time=wintypes.FILETIME()
        try:
            if not kernel.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(kernel_time),ctypes.byref(user_time)):
                raise RuntimeError('Cannot establish process creation identity')
            return str((created.dwHighDateTime<<32)|created.dwLowDateTime)
        finally:kernel.CloseHandle(handle)
    raise RuntimeError('Process creation identity unsupported; no unsafe PID-only lock')

@contextmanager
def controller_lock(root):
    root=Path(root).resolve();path=safe(root,root/'control/search_controller.lock');path.parent.mkdir(parents=True,exist_ok=True)
    token=uuid.uuid4().hex;identity=process_identity(os.getpid())
    if identity is None:raise RuntimeError('Current process identity unavailable')
    record={'pid':os.getpid(),'process_started_identity':identity,'host':socket.gethostname(),'token':token,'started_at_utc':now()}
    try:
        with path.open('x',encoding='utf-8') as stream:json.dump(record,stream)
    except FileExistsError:
        existing=load(path);current=process_identity(existing['pid']) if existing.get('host')==socket.gethostname() else 'different_host_unverified'
        if current!=existing.get('process_started_identity'):
            raise RuntimeError('Stale/foreign controller lock: preserve and inspect control/search_controller.lock; no automatic lock deletion')
        raise RuntimeError('Another controller with matching PID/start identity is active')
    try:yield record
    finally:
        if path.exists() and load(path).get('token')==token:path.unlink()

def phase_spec(spec,offset,index):
    if len(offset)!=3:raise ValueError('Frozen3-satellite phase triple required')
    result=deepcopy(spec);result['case_id']=spec['case_id']+f'_paired_phase_{index+1:02d}'
    perturb=result.setdefault('perturbation',{});current=perturb.get('phase_offsets_deg',[0.,0.,0.])
    perturb['phase_offsets_deg']=[float(a)+float(b) for a,b in zip(current,offset)]
    for i,values in enumerate(result.get('per_satellite_overrides',[])):
        if 'argument_of_latitude_deg' in values:values['argument_of_latitude_deg']=(float(values['argument_of_latitude_deg'])+float(offset[i]))%360.
    result.update(role='paired_phase_guard_not_search_round',phase_guard_parent=spec['case_id'],phase_index=index+1,
                  frozen_phase_offset_deg=[float(x) for x in offset])
    return result

def median_target(values,SSO):
    result=target_vector(values,SSO)
    result['components']['ratio_point']=None;result['components']['ratio_pass']=None
    result.update(robust_T2_status='pending30pairedSSO_finalist_confirmation',
                  ratio_scope='No median ratio using an unpaired nominalSSO denominator is claimed.')
    return result

def paired_phase_diagnostics(values,baseline):
    if len(values)!=30 or len(baseline)!=30:raise ValueError('Exactly30 matched candidate/original phases required')
    rows=[];distributions={}
    for index,(candidate,original) in enumerate(zip(values,baseline)):
        ratios={key:candidate[key]/original[key] if original[key] else None for key in ['point_year','point_spring','point_summer','pass_year']}
        ratios.update({'N8:'+fid:candidate['N8'][fid]/denominator if denominator else None for fid,denominator in original['N8'].items()})
        rows.append({'phase_index_one_based':index+1,'candidate_case_id':candidate['case_id'],'original_case_id':original['case_id'],
                     'ratios':ratios,'raw_fixed_peak_deg_s':candidate.get('peak_fixed_raw_deg_s'),
                     'visible_mean_s':candidate.get('mean_pass_visible_s'),'altitude_status':candidate.get('altitude_status')})
    for key in rows[0]['ratios']:
        defined=[r['ratios'][key] for r in rows if r['ratios'][key] is not None]
        distributions[key]={'minimum':min(defined) if defined else None,'median':median(defined) if defined else None,
                            'maximum':max(defined) if defined else None,'defined_phase_pairs':len(defined)}
    return {'scope':'Candidate andoriginal share exact same frozen phase offset index; keep ratio-of-medians gate distinct from median-of-paired-ratios.',
            'paired_rows':rows,'paired_ratio_distributions':distributions,
            'peak_raw_worst_deg_s':max(v['peak_fixed_raw_deg_s'] for v in values if v.get('peak_fixed_raw_deg_s') is not None),
            'visible_mean_worst_s':min(v['mean_pass_visible_s'] for v in values if v.get('mean_pass_visible_s') is not None)}

def update_best(best,components):
    result=dict(best)
    for key,value in components.items():
        if isinstance(value,(int,float)) and math.isfinite(value):result[key]=max(value,result.get(key,value)) if result.get(key) is not None else value
    return result

def dominates(a,b):
    pairs=[]
    for key in a.keys()|b.keys():
        x,y=a.get(key),b.get(key)
        xf=isinstance(x,(int,float)) and math.isfinite(x);yf=isinstance(y,(int,float)) and math.isfinite(y)
        if xf and yf:pairs.append((x,y))
        elif x is None and y is None and key in {'median30:ratio_point','median30:ratio_pass'}:continue
        else:return False
    return bool(pairs) and all(x>=y for x,y in pairs) and any(x>y for x,y in pairs)

def cache_can_serve(folder,case):
    """Readonly exemption requires the real complete requested trajectory."""
    folder=Path(folder)
    if not (folder/'metadata.json').is_file():return False
    try:
        meta=load(folder/'metadata.json');mission=case['request']['mission'];satellites=[s['satellite_id'] for s in mission['satellites']]
        if meta['epoch_utc']!=mission['epoch_utc'] or meta['duration_s']<case['duration_days']*86400. or meta['satellites']!=satellites:return False
        parts={part['satellite_id']:part for part in meta['parts']}
        if set(parts)!=set(satellites):return False
        return all((folder/(sid+'.npy')).is_file() and sha(folder/(sid+'.npy'))==parts[sid]['state_sha256'] for sid in satellites)
    except (OSError,ValueError,KeyError,TypeError):return False

def archive_candidate(archive,record):
    vector={**{'nominal:'+k:v for k,v in record['targets']['components'].items()},
            **{'median30:'+k:v for k,v in record['median_targets']['components'].items()}}
    entry={'case_id':record['case_id'],'candidate_class':record['spec']['candidate_class'],'vector':vector,
           'status':'provisional_geometric_Pareto_not_adopted','physical_and_holdout_status':'pending'}
    if any(dominates(old['vector'],vector) for old in archive):return archive
    return [old for old in archive if not dominates(vector,old['vector'])]+[entry]

def stopping(state,coverage):
    return len(state['history'])>=25 and state['no_improvement_streak']>=8 and coverage['complete']

class RealBackend:
    def __init__(self,root,previous,workers):
        from constellation_case_engine import frozen,execute_batch,make_case
        from constellation_guard_compute import complete_guards
        from constellation_score import measurements
        self.root,self.previous,self.workers=root,previous,workers
        self.frozen,self.execute,self.make_case,self.complete,self.measure= frozen,execute_batch,make_case,complete_guards,measurements
    def get_case(self,spec):return self.make_case(self.root,spec,2025)
    def execute_measure(self,specs):
        results=self.execute(self.root,specs,workers=self.workers,previous_root=self.previous,year=2025)
        self.complete(self.root,results,workers=self.workers)
        return [self.read_measure(item['case']) for item in results]
    def read_measure(self,case):
        folder=Path(case['folder']);geometry=load(folder/'GEOMETRY_COMPLETED.json');guard=load(folder/'KINEMATIC_GUARDS_COMPLETED.json')
        if sha(case['request_path'])!=geometry['request_sha256'] or sha(folder/'windows.csv')!=geometry['windows_sha256'] or sha(folder/'summary.json')!=geometry['summary_sha256']:
            raise ValueError('Corrupt completed geometry during search resume')
        if sha(folder/'quality_guards.json')!=guard['quality_sha256'] or sha(folder/'altitude_guards.json')!=guard['altitude_sha256']:raise ValueError('Corrupt completed kinematic guards')
        for marker in [geometry,guard]:
            for name,digest in marker.get('source_hashes',{}).items():
                if sha(ORBIT/'tools'/name)!=digest:raise ValueError('Completed source changed; do not disguise a fresh execution')
        request=load(case['request_path'])
        expected=self.get_case(case_spec(case))['request']
        if request!=expected:raise ValueError('Completed case request differs from current proposed input')
        value=self.measure(load(folder/'summary.json'),load(folder/'quality_guards.json'),load(folder/'altitude_guards.json'))
        value['satellite_count']=len(request['mission']['satellites'])
        return {'case':case,'measurement':value}

def case_spec(case):
    return {k:v for k,v in case.items() if k not in {'request','year','annual_days','duration_days','physical_key','folder','request_path'}}

class SearchController:
    def __init__(self,root,previous_root=None,workers=48,backend=None):
        self.root=Path(root).resolve()
        if self.root.name!=ROOT_NAME or any(p in {'methane_project','20261114_orbit_proposal_check'} for p in self.root.parts):raise ValueError('Only NEW isolated study root is writable')
        self.control=self.root/'control';self.previous=previous_root;self.workers=workers
        if not 1<=workers<=64:raise ValueError('Workers must be within1..64')
        self.backend=backend or RealBackend(self.root,previous_root,workers)
        self.state_path=self.control/'SEARCH_STATE.json';self.active_keys=set()
        self.cache_records={};self.reference_keys=set();self.round_cases={}
    def log(self,event_id,text):
        path=self.control/'SEARCH_LOG.md';before=path.read_text(encoding='utf-8') if path.exists() else '# 순차 가설 탐색 기록\n'
        marker='<!-- search_event:'+event_id+' -->'
        if marker not in before:atomic(self.root,path,before+'\n'+marker+'\n'+text+'\n',text=True)
    def log_result(self,record):
        ni=record['improved_components']['nominal'];pi=record['improved_components']['median30']
        self.log(f"{record['round_number']}:result",f"- 가설 {record['round_number']} 결과: {record['provisional_decision']}\n- 명목 guard: {record['guard']['nominal']['status']}\n- 30위상 guard: {record['guard']['median30']['status']}\n- 명목 개선 component: {ni}\n- 30위상 중앙 개선 component: {pi}\n- 채택: 없음. 수명/유지비/2024/Stage4/pairedSSO 확인 대기.\n")
    def stop_requested(self):return any(p.exists() for p in [self.root/'STOP_REQUESTED',self.control/'STOP_REQUESTED'])
    def checkpoint(self):
        self.state['updated_at_utc']=now();atomic(self.root,self.state_path,self.state)
        active=self.state.get('active');status=self.state['status']
        text=f"# 현재 탐색 상태\n\n- 상태: {status}\n- 전체 목표: not_completed, physical/holdout/Stage4 confirmations pending\n- 실제 완료 가설 수: {len(self.state['history'])}\n- 연속 무개선: {self.state['no_improvement_streak']}\n- 잠정 Pareto 후보: {[e['case_id'] for e in self.state['archive']]}\n- 채택된 설계: 없음\n- 진행 중: {active['spec']['case_id'] if active else '없음'}\n- 갱신 UTC: {self.state['updated_at_utc']}\n"
        atomic(self.root,self.control/'CURRENT_STATE.md',text,text=True)
    def wait_references(self,dry_run=False):
        paths=[self.control/'SEARCH_REFERENCES_NOMINAL.json',self.control/'SEARCH_REFERENCES_PHASE30.json']
        while not all(p.is_file() for p in paths):
            missing=[p.name for p in paths if not p.is_file()]
            if dry_run:return {'status':'not_completed','reason':'initial_reference_gate_pending','missing':missing}
            atomic(self.root,self.control/'CURRENT_STATE.md','# 현재 탐색 상태\n\n- 상태: waiting_initial_reference_gate\n- 전체 목표: not_completed\n- 대기 파일: '+', '.join(missing)+'\n- 후보 계산: not_run\n',text=True)
            if self.stop_requested():return {'status':'not_completed','reason':'stop_requested_before_reference_gate'}
            time.sleep(5.)
        nominal,phases=[load(p) for p in paths]
        if nominal['status']!='passed' or phases['status']!='completed' or len(phases['measurements'])!=30:raise RuntimeError('Reference gate failed or incomplete')
        expected=sha(self.control/'CONSTELLATION_DEFINITIONS.json')
        if nominal['definitions_sha256']!=expected or phases['definitions_sha256']!=expected:raise RuntimeError('Reference definitions differ')
        for name,digest in phases.get('source_hashes',{}).items():
            path=ORBIT/'tools'/name
            if path.is_file() and sha(path)!=digest:raise RuntimeError('Phase reference source changed')
        self.nominal,self.phase_reference=nominal,phases
        self.baseline=next(v for v in nominal['measurements'] if v['candidate_class']=='A_original')
        self.SSO=[v for v in nominal['measurements'] if v['candidate_class']=='SSO_reference']
        self.current_SSO_cases=[c for c in nominal['cases'] if c['candidate_class']=='SSO_reference']
        if len(self.SSO)!=4:raise RuntimeError('All four unweakened nominalSSO denominators required')
        self.baseline_median=median_measurements(phases['measurements'])
        self.reference_hashes={p.name:sha(p) for p in paths}
        for case in nominal['cases']:self.reference_keys.add(case['physical_key'])
        self.current_reference_keys=set()
        return None
    def initialize(self):
        self.defs=self.backend.frozen(self.root)
        pairing_path=self.control/'PHASE_GUARD_PAIRING_METHOD.json'
        self.pairing_method_sha256=sha(pairing_path)
        if self.pairing_method_sha256!=(pairing_path.with_suffix('.sha256')).read_text().split()[0] or load(pairing_path)['criteria']!=PAIRING_CRITERIA:
            raise RuntimeError('Prelaunch paired-phase preservation method/criteria changed')
        self.reference_hashes['PHASE_GUARD_PAIRING_METHOD.json']=self.pairing_method_sha256
        if len(load(self.control/'PREVIOUS_DEFINITIONS.json')['sensitivity']['phase_offsets_deg'])!=30:raise RuntimeError('Frozen30phase bank missing')
        self.phase_offsets=load(self.control/'PREVIOUS_DEFINITIONS.json')['sensitivity']['phase_offsets_deg']
        if self.defs.get('phase_offsets_deg',self.phase_offsets)!=self.phase_offsets:raise RuntimeError('Paired phase triples differ between frozen definitions')
        if len(self.phase_reference['cases'])!=30:raise RuntimeError('Phase reference case lineage incomplete')
        byid={v['case_id']:v for v in self.phase_reference['measurements']}
        ordered=sorted(self.phase_reference['cases'],key=lambda c:c['phase_index'])
        if [c['phase_index'] for c in ordered]!=list(range(1,31)):raise RuntimeError('Phase reference indices are not1..30')
        if any(c.get('perturbation',{}).get('phase_offsets_deg')!=offset for c,offset in zip(ordered,self.phase_offsets)):raise RuntimeError('Original phase reference offsets are mismatched')
        self.phase_reference['measurements']=[byid[c['case_id']] for c in ordered]
        self.source_hashes={p.name:sha(p) for p in [Path(__file__),ORBIT/'tools/constellation_proposals.py',ORBIT/'tools/constellation_score.py',ORBIT/'tools/constellation_case_engine.py',ORBIT/'tools/constellation_guard_compute.py',ORBIT/'tools/constellation_metrics.py',ORBIT/'tools/constellation_quality.py',ORBIT/'tools/constellation_cache_policy.py',ORBIT/'tools/constellation_phase_pairing.py']}
        if self.state_path.exists():
            self.state=load(self.state_path)
            if self.state['source_hashes']!=self.source_hashes or self.state['reference_hashes']!=self.reference_hashes:raise RuntimeError('Checkpoint source/reference identity changed; no disguised resume')
        else:
            self.state={'search_schema_version':'1.0','status':'not_completed','goal_status':'not_completed','history':[],
                'no_improvement_streak':0,'archive':[],'active':None,'created_at_utc':now(),
                'best_nominal':target_vector(self.baseline,self.SSO)['components'],
                'best_median30':median_target(self.baseline_median,self.SSO)['components'],
                'source_hashes':self.source_hashes,'reference_hashes':self.reference_hashes,
                'definitions_sha256':sha(self.control/'CONSTELLATION_DEFINITIONS.json'),
                'pairing_method_sha256':self.pairing_method_sha256,
                'confirmations':{'lifetime_upkeep':'pending','holdout2024':'pending','fullforce_independent_clouds':'pending','robust_T2_30pairedSSO':'pending'},
                'adopted_candidates':[]}
        if self.state['definitions_sha256']!=sha(self.control/'CONSTELLATION_DEFINITIONS.json'):raise RuntimeError('Checkpoint definitions changed')
        registry=self.control/'SEARCH_CACHE_REGISTRY.json'
        if registry.exists():self.cache_records=load(registry)
        # Completed original phase states may be evicted after their measured
        # raw guards/median are preserved. Only nominal reference states pin.
        for case in self.nominal['cases']+self.phase_reference['cases']:self.register(case)
        for record in self.state['history']:self.log_result(record)
        self.checkpoint()
    def history_for_proposer(self):
        original=next(c for c in self.nominal['cases'] if c['candidate_class']=='A_original')
        base={'case_id':original['case_id'],'spec':case_spec(original),'execution_status':'completed','year':2025,
              'guard':preservation_guards(self.baseline,self.baseline,nominal_altitude_m=500000.),'targets':target_vector(self.baseline,self.SSO)}
        return [base]+self.state['history']
    def register(self,case):
        folder=Path(case['folder']);marker=load(folder/'GEOMETRY_COMPLETED.json');cache=Path(marker['physics_cache']).resolve()
        if not cache.is_relative_to(self.root/'cache/trajectories'):return
        if cache.parent!=self.root/'cache/trajectories' or cache.name!=case['physical_key']:raise RuntimeError('Owned cache path/key identity differs')
        snapshot=self.control/'search_cache_specs'/(case['case_id']+'.json');exact(self.root,snapshot,case_spec(case))
        # A completed raw result remains valid when its reproducible state
        # cache has been evicted. It need not be propagated merely to read it.
        if not (cache/'metadata.json').is_file():return
        metadata=load(cache/'metadata.json');current_metadata_sha=sha(cache/'metadata.json')
        current_states={part['satellite_id']:part['state_sha256'] for part in metadata['parts']}
        if current_states!=marker['state_array_sha256']:raise RuntimeError('Regenerated owned cache states differ from preserved geometry provenance; no silent registry relabel')
        record=self.cache_records.setdefault(case['physical_key'],{'completed':True,'owner':'constellation_search',
            'cache_metadata_sha256':current_metadata_sha,'request_paths':[],
            'regenerate_command':f'python -B tools/constellation_search.py --root "{self.root}" --previous-root "{self.previous}" --workers {self.workers} --regenerate-spec "{snapshot}"'})
        if record.get('owner')!='constellation_search':raise RuntimeError('Foreign cache registry owner; no ownership relabel')
        if record['cache_metadata_sha256']!=current_metadata_sha:
            record.setdefault('generation_history',[]).append({'metadata_sha256':record['cache_metadata_sha256'],'superseded_at_utc':now(),
                'reason':'Owned cache regenerated with same state SHA; elapsed/metadata bytes may differ. Preserved old raw provenance is unchanged.'})
            record['cache_metadata_sha256']=current_metadata_sha
        record['latest_geometry_marker_metadata_sha256']=marker['cache_metadata_sha256']
        request=str(Path(case['request_path']).relative_to(self.root))
        if request not in record['request_paths']:record['request_paths'].append(request)
        record['last_used_unix']=time.time();atomic(self.root,self.control/'SEARCH_CACHE_REGISTRY.json',self.cache_records)
        self.round_cases[case['case_id']]=case
    def resource_gate(self,cases):
        from constellation_cache_policy import prune_trajectory_cache
        # Future new arrays are reserved before a concurrent batch; existing
        # complete caches and read-only predecessor reuse do not inflate it.
        pending={}
        for case in cases:
            key=case['physical_key'];folder=self.root/'cache/trajectories'/key
            if not cache_can_serve(folder,case):
                previous=Path(self.previous)/'cache/trajectories'/key if self.previous else None
                if previous and cache_can_serve(previous,case):continue
                count=len(case['request']['mission']['satellites']);pending[key]=(math.ceil(case['duration_days']*86400./20.)+1)*count*6*8*1.05
        reserve=sum(pending.values());high=int(35*GiB-reserve);target=int(25*GiB-reserve)
        if target<=0 or high<=target:raise RuntimeError('Batch reservation exceeds35/25GiB cache budget; not silently reducing experiment scope')
        pins=set(self.reference_keys)|set(getattr(self,'current_reference_keys',set()))
        for entry in self.state['archive']:
            path=self.root/'cases'/entry['case_id']/'case.json'
            if path.exists():pins.add(load(path)['physical_key'])
        policy=prune_trajectory_cache(self.root,self.cache_records,active_keys=self.active_keys,pinned_keys=pins,
            high_water_bytes=high,target_bytes=target)
        path=self.control/'resource_gates'/f"{time.time_ns()}.json"
        atomic(self.root,path,dict(policy,reserved_new_arrays_bytes=int(reserve),effective_high_water_bytes=high,effective_target_bytes=target,
                                   actual_cache_plus_reserved_high_water_bytes=35*GiB,actual_cache_plus_reserved_target_bytes=25*GiB))
        if policy['status'] not in {'below_high_water','pruned'} or policy.get('unsafe_paths'):raise RuntimeError('Resource gate not clear: '+str(policy))
        if shutil.disk_usage(self.root).free<reserve+2*GiB:raise RuntimeError('Insufficient disk for batch reservation plus2GiB; no original/previous cleanup allowed')
    def run_measured(self,specs):
        cases=[self.backend.get_case(s) for s in specs];self.active_keys={c['physical_key'] for c in cases}
        done=[];todo=[]
        try:
            for spec,case in zip(specs,cases):
                folder=Path(case['folder'])
                if (folder/'KINEMATIC_GUARDS_COMPLETED.json').is_file():
                    done.append(self.backend.read_measure(case));self.register(case)
                else:todo.append(spec)
            if todo:
                self.resource_gate([c for s,c in zip(specs,cases) if s in todo])
                returned=self.backend.execute_measure(todo)
                for item in returned:self.register(item['case'])
                done.extend(returned)
            byid={i['case']['case_id']:i for i in done}
            if len(byid)!=len(specs):raise RuntimeError('Measured batch result identity/count mismatch')
            return [byid[s['case_id']] for s in specs]
        finally:self.active_keys=set()
    def references_for_altitude(self,altitude):
        if altitude==500000.:
            self.current_reference_keys=set()
            self.current_SSO_cases=[c for c in self.nominal['cases'] if c['candidate_class']=='SSO_reference']
            return self.SSO
        old=load(self.control/'PREVIOUS_DEFINITIONS.json');architectures=[a for a in old['architectures'] if a['id'].startswith('sso_')]
        specs=[]
        for arch in architectures:
            arch=deepcopy(arch);arch['altitude_m']=altitude
            specs.append({'case_id':f'reference_{arch["id"]}_alt{altitude:g}_2025','candidate_class':'SSO_reference','architecture':arch,
                          'role':'same_altitude_fixed_LTAN_denominator_not_a_search_round'})
        # Geometry alone suppliesSSO targets. Guard completion is conservative
        # here and keeps a single audited batch API; denominator limits do not
        # affect/reference weaken its access definition.
        results=self.run_measured(specs)
        self.current_reference_keys={item['case']['physical_key'] for item in results}
        self.current_SSO_cases=[item['case'] for item in results]
        return [item['measurement'] for item in results]
    def finalize_record(self,record):
        eligible=record['primary_archive_eligible'];nominal=record['targets']['components'];phases=record['median_targets']['components']
        ni=improves(nominal,self.state['best_nominal']) if eligible else []
        pi=improves(phases,self.state['best_median30']) if eligible else []
        if record['improved_components']!={'nominal':ni,'median30':pi}:raise RuntimeError('Immutable result improvement differs from resumed checkpoint')
        if eligible:
            self.state['archive']=archive_candidate(self.state['archive'],record)
            self.state['best_nominal']=update_best(self.state['best_nominal'],nominal)
            self.state['best_median30']=update_best(self.state['best_median30'],phases)
        self.state['no_improvement_streak']=0 if ni or pi else self.state['no_improvement_streak']+1
        self.state['history'].append(record);self.state['active']=None;self.checkpoint()
        self.log_result(record)
    def round_proofs(self,nominal,phase_measurements,SSO_cases=()):
        items=[nominal['case']]+[load(self.root/'cases'/v['case_id']/'case.json') for v in phase_measurements]
        files=[]
        for case in items+list(SSO_cases):
            folder=Path(case['folder'])
            geometry=load(folder/'GEOMETRY_COMPLETED.json')
            if sha(case['request_path'])!=geometry['request_sha256'] or sha(folder/'summary.json')!=geometry['summary_sha256'] or sha(folder/'windows.csv')!=geometry['windows_sha256']:
                raise RuntimeError('Raw numerator/SSO dependency differs from completed geometry receipt')
            paths=[Path(case['request_path']),*[folder/name for name in ['GEOMETRY_COMPLETED.json','summary.json','windows.csv']]]
            if (folder/'KINEMATIC_GUARDS_COMPLETED.json').exists():
                guard=load(folder/'KINEMATIC_GUARDS_COMPLETED.json')
                if sha(folder/'quality_guards.json')!=guard['quality_sha256'] or sha(folder/'altitude_guards.json')!=guard['altitude_sha256']:
                    raise RuntimeError('Raw dependency kinematic receipt differs')
                paths.extend(folder/name for name in ['KINEMATIC_GUARDS_COMPLETED.json','quality_guards.json','altitude_guards.json'])
            elif case not in SSO_cases:raise RuntimeError('Completed numerator/phase guard receipt missing')
            for path in paths:
                files.append({'path':path.relative_to(self.root).as_posix(),'sha256':sha(path)})
        return files
    def step(self):
        if self.state.get('active'):
            active=self.state['active'];spec=active['spec'];number=active['round_number']
        else:
            spec=next_proposal(self.history_for_proposer(),self.defs)
            if spec is None:raise RuntimeError('Proposal neighborhood exhausted before controller stopping rule; report finite-search limit, not completion')
            number=len(self.state['history'])+1
            active={'round_number':number,'spec':spec,'stage':'hypothesis_recorded','started_at_utc':now()}
            intention=self.control/'search_rounds'/f'{number:04d}'/'INTENTION.json'
            if intention.exists():
                saved=load(intention)
                if saved['spec']!=spec or saved['round_number']!=number:raise RuntimeError('Uncheckpointed intention identity differs')
                active=saved
            else:exact(self.root,intention,active)
            self.state['active']=active;self.state['status']='running';self.checkpoint()
        self.log(f'{number}:hypothesis',f"## 가설 {number}\n\n- 부류: {spec['candidate_class']}\n- 사례: {spec['case_id']}\n- 부모: {spec['parent_case_id']}\n- 가설: {spec['hypothesis']}\n- 실행 상태: 실행 전 기록\n")
        folder=self.control/'search_rounds'/f'{number:04d}'
        if (folder/'RESULT.json').exists():
            record=load(folder/'RESULT.json')
            if record['spec']!=spec or record['source_hashes']!=self.source_hashes or record['reference_hashes']!=self.reference_hashes:raise RuntimeError('Completed result resume identity differs')
            if sha(folder/'MEASUREMENTS.json')!=record['measurements_sha256']:raise RuntimeError('Completed round measurements changed')
            for item in record['artifacts']:
                if sha(self.root/item['path'])!=item['sha256']:raise RuntimeError('Completed round raw artifact changed')
            self.finalize_record(record);return record
        nominal=self.run_measured([spec])[0];values=nominal['measurement'];alt=float(spec['perturbation'].get('altitude_m',spec['architecture'].get('altitude_m',500000.)))
        SSO=self.references_for_altitude(alt) if not spec.get('different_satellite_count') else self.SSO
        targets=target_vector(values,SSO)
        if spec.get('different_satellite_count'):
            targets['components']['ratio_point']=None;targets['components']['ratio_pass']=None;targets['status']='not_comparable_different_satellite_count'
            targets['SSO_point_denominator']=None;targets['SSO_pass_denominator']=None
        nominal_guard=preservation_guards(values,self.baseline,nominal_altitude_m=alt)
        if spec['candidate_class'] in {'A','B'} and nominal_guard['status']=='pending':raise RuntimeError('Nominal guard evidence pending; not a completed scientific rejection')
        phase_guard={'status':'not_run','reason':'nominal_guard_failed_or_pending','phase_cases':[]};median_targets={'components':{},'robust_T2_status':'pending'}
        phase_measurements=[];median_values=None;paired_diagnostics=None
        if spec['candidate_class']=='C_future':
            phase_guard={'status':'not_run','reason':'future_only_diagnostic_never_primary_archive_or_streak_reset','phase_cases':[]}
        elif nominal_guard['status']=='passed':
            active['stage']='paired_phase30_pending';active['nominal_case_id']=values['case_id'];self.checkpoint()
            phases=[phase_spec(spec,offset,index) for index,offset in enumerate(self.phase_offsets)]
            results=self.run_measured(phases);phase_measurements=[r['measurement'] for r in results]
            median_values=median_measurements(phase_measurements)
            median_value_guards=preservation_guards(median_values,self.baseline_median,nominal_altitude_m=alt,phase_median=True)
            matched_guards=evaluate_paired_guards(phase_measurements,self.phase_reference['measurements'])
            phase_guard=combine_guards(median_value_guards,matched_guards)
            if phase_guard['status']=='pending':raise RuntimeError('Phase-median guard evidence pending; not a completed scientific rejection')
            phase_guard['phase_cases']=[r['case']['case_id'] for r in results]
            median_targets=median_target(median_values,SSO)
            paired_diagnostics=paired_phase_diagnostics(phase_measurements,self.phase_reference['measurements'])
        eligible=spec['candidate_class'] in {'A','B'} and nominal_guard['status']==phase_guard['status']=='passed'
        nominal_improved=improves(targets['components'],self.state['best_nominal']) if eligible else []
        median_improved=improves(median_targets['components'],self.state['best_median30']) if eligible else []
        improved=bool(nominal_improved or median_improved)
        record={'round_number':number,'case_id':spec['case_id'],'spec':spec,'year':2025,'execution_status':'completed',
                'guard':{'status':'passed' if eligible else 'failed' if nominal_guard['status']=='failed' or phase_guard['status']=='failed' else 'pending',
                         'checks':nominal_guard['checks'],'nominal':nominal_guard,'median30':phase_guard},
                'targets':targets,'median_targets':median_targets,'improved_components':{'nominal':nominal_improved,'median30':median_improved},
                'primary_archive_eligible':eligible,'provisional_decision':'retain_geometric_Pareto_if_nondominated' if eligible else 'future_diagnostic_only' if spec['candidate_class']=='C_future' else 'reject_or_pending_guard_evidence',
                'adoption_status':'not_adopted','lifetime_holdout_Stage4':'pending','robust_T2_status':'pending30pairedSSO_finalist_confirmation',
                'paired_phase_diagnostics':paired_diagnostics,
                'phase_pairing_method_sha256':self.pairing_method_sha256,
                'started_at_utc':active['started_at_utc'],'completed_at_utc':now()}
        dependencies=[] if spec.get('different_satellite_count') else getattr(self,'current_SSO_cases',[])
        exact(self.root,folder/'MEASUREMENTS.json',{'nominal':values,'median30':median_values,'phase30':phase_measurements,
                                                 'same_altitude_SSO':[] if spec.get('different_satellite_count') else SSO})
        record.update(source_hashes=self.source_hashes,reference_hashes=self.reference_hashes,
                      measurements_sha256=sha(folder/'MEASUREMENTS.json'),SSO_dependency_case_ids=[c['case_id'] for c in dependencies],
                      artifacts=self.round_proofs(nominal,phase_measurements,dependencies))
        exact(self.root,folder/'RESULT.json',record)
        self.finalize_record(record)
        return record
    def run(self,max_rounds=None):
        if self.wait_references():return {'status':'not_completed','reason':'initial_reference_stop'}
        self.initialize();count=0
        while True:
            coverage=coverage_mask(self.history_for_proposer(),self.defs);self.state['coverage']=coverage
            if self.stop_requested():self.state['status']='not_completed_stop_requested';self.checkpoint();break
            if stopping(self.state,coverage):self.state['status']='search_stopped_by_frozen_rule_confirmations_pending';self.checkpoint();break
            if max_rounds is not None and count>=max_rounds:self.state['status']='not_completed_test_round_limit';self.checkpoint();break
            self.step();count+=1
        return {'status':self.state['status'],'goal_status':'not_completed','completed_search_rounds':len(self.state['history']),
                'no_improvement_streak':self.state['no_improvement_streak'],'coverage_complete':coverage['complete'],
                'confirmations':self.state['confirmations'],'adopted_candidates':[]}
    def record_failure(self,exc):
        failure={'time_utc':now(),'type':type(exc).__name__,'message':str(exc),
                 'execution_status':'failed_attempt_not_a_completed_scientific_round',
                 'completed_rounds_unchanged':len(self.state['history']),'no_improvement_streak_unchanged':self.state['no_improvement_streak'],
                 'active':self.state.get('active'),'source_hashes':self.source_hashes,'reference_hashes':self.reference_hashes}
        active=self.state.get('active');number=active['round_number'] if active else len(self.state['history'])+1
        atomic(self.root,self.control/'search_rounds'/f'{number:04d}'/'attempts'/f'{time.time_ns()}.json',failure)
        self.state['status']='not_completed_failed';self.state['last_failure']=failure;self.checkpoint()

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--previous-root')
    parser.add_argument('--workers',type=int,default=48);parser.add_argument('--dry-run',action='store_true');parser.add_argument('--max-rounds',type=int)
    parser.add_argument('--regenerate-spec',help='Restore owned new-run cache from preserved exact spec; never a search round.')
    args=parser.parse_args()
    if args.max_rounds is not None and args.max_rounds<0:parser.error('--max-rounds must be nonnegative')
    controller=SearchController(args.root,args.previous_root,args.workers)
    if args.dry_run:
        gate=controller.wait_references(dry_run=True)
        result=gate or {'status':'not_completed','reason':'dry_run_no_candidate_execution','proposal':next_proposal([],controller.backend.frozen(controller.root))}
        path=controller.control/f'SEARCH_DRY_RUN_{time.time_ns()}.json';atomic(controller.root,path,result);print(json.dumps(result,ensure_ascii=False));return
    with controller_lock(controller.root):
        if args.regenerate_spec:
            controller.backend.execute_measure([load(args.regenerate_spec)])
            result={'status':'not_completed','reason':'cache_regeneration_only_not_search_round','spec_sha256':sha(args.regenerate_spec)}
        else:
            try:result=controller.run(args.max_rounds)
            except Exception as exc:
                if hasattr(controller,'state'):
                    controller.record_failure(exc)
                raise
        print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
