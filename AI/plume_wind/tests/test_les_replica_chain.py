"""SERVER CPU artificial full-chain guards; actual production scope remains absent.

Only heavy strict artifact/result loaders are stubbed in temporary fake projects.
Cross-seed graph, chronology, cohort, role/options and byte-binding code is real.
No model forward, protected data, or production publication is performed.
"""
import copy,json,sys,shutil
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import les_replica_chain as chain
import les_final as final
import les_pipeline as pipeline


def save(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v));return p


@pytest.fixture
def campaign(tmp_path,monkeypatch):
 project=tmp_path/'project';project.mkdir();source=project/'scripts/les_replica_chain.py';source.parent.mkdir();shutil.copyfile(chain.__file__,source)
 trainer=project/'scripts/train_les_pipeline_aux.py';shutil.copyfile(Path(chain.__file__).parent/'train_les_pipeline_aux.py',trainer)
 def ref(p):return chain.reference(p,project)
 def file(rel,text='ARTIFICIAL_NOT_MODEL'):p=project/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text);return p
 def doc(rel,value):return save(project/rel,value)
 for n in ('aux_train_001.npz','aux_train_001.meta.jsonl','aux_train_rb_001.npz','aux_train_rb_001.meta.jsonl'):file('data/les/'+n,n)
 plain=doc('data/les/generation/aux_train_001.json',{'status':'complete','samples':8000,'role':'train','test_only':False,'runs':{f'train_{i}':{} for i in range(12)}})
 rb=doc('data/les/generation/aux_train_rb_001.json',{'status':'complete','paired_plain':{'name':'aux_train_001','npz_sha256':chain.record(project/'data/les/aux_train_001.npz')['sha256'],'meta_sha256':chain.record(project/'data/les/aux_train_001.meta.jsonl')['sha256']}})
 trainfiles={n:chain.record(project/n) for n in ('data/les/aux_train_001.npz','data/les/aux_train_001.meta.jsonl','data/les/generation/aux_train_001.json','data/les/aux_train_rb_001.npz','data/les/aux_train_rb_001.meta.jsonl','data/les/generation/aux_train_rb_001.json')}
 choice=doc('outputs/les/detector/primary_class_selection.json',{'status':'fixed_before_replica_training','primary_context':'three'})
 seals={};profiles={};models={};banks={};events=[];cachemap={};resultmap={}
 for seed in chain.SEEDS:
  weight=file(f'outputs/les/detectors/s{seed}/best.pt',f'FAKE_DETECTOR_{seed}');completion=doc(f'outputs/les/detectors/s{seed}/completion.json',{'status':'complete'})
  path=chain.PRIMARY_SEAL if seed==7 else f'outputs/les/detector/replicas/seed{seed}/selection_seal.json'
  seal=doc(path,{'schema':'plume_wind_les_detector_seal_v1','status':'frozen','protocol_uid':'artificial','seed':seed,'checkpoint':ref(weight),'completion':ref(completion),'frozen_utc':f'2026-11-14T00:0{5 if seed==7 else 6}:00+00:00','validation_not_used_for_selection':seed!=7,'validation_metrics':None})
  seals[seed]=ref(seal)
 pub=doc(chain.PUBLICATION,{'status':'complete','protocol_uid':'artificial','producer_project':str(project),'primary_detector_seal':seals[7],'primary_class_choice':ref(choice)})
 lockpath=doc('verification/options_fixed.json',{'schema':chain.LOCK,'status':'fixed_before_replica_downstream_training','protocol_uid':'artificial','created_utc':'2026-11-14T00:10:00+00:00','replica_validation_used_for_selection':False})
 def append(e):
  e={'seq':len(events),'previous_sha256':events[-1]['event_sha256'] if events else '0'*64,**e};e['event_sha256']=chain.digest(e);events.append(e)
 def ledger_refresh():
  values=[]
  for original in events:
   e={k:v for k,v in original.items() if k not in ('event_sha256','previous_sha256','seq')};e={'seq':len(values),'previous_sha256':values[-1]['event_sha256'] if values else '0'*64,**e};e['event_sha256']=chain.digest(e);values.append(e)
  events[:]=values;live=project.parent/'control/LES_GPU_LEDGER.jsonl';live.parent.mkdir(exist_ok=True);live.write_text(''.join(json.dumps(e,sort_keys=True)+'\n' for e in events));doc('verification/ledger_prefix.json',{'schema':'plume_wind_les_gpu_ledger_prefix_v1','status':'verified_prefix','events':events})
 for seed in chain.SEEDS:
  input_profile={'schema':'plume_wind_les_input_pipeline_profile_v1','mode':'gated','diagnostic_only':False,'detector':{'seal':seals[seed],'checkpoint':chain.read(project/seals[seed]['path'])['checkpoint']},'area_policy':'expanded common support','denoise_support_policy':'hard support once','gate_parameter_sha256':str(seed),'gate_parameters':{'threshold':.2 if seed==17 else .4},'source_files':{}}
  profiles[seed]=input_profile;cache_refs=[]
  for role,name,count in (('train','aux_train_001',8000),('train','aux_train_rb_001',8000),('cal','les_cal_rb',300)):
   path=f'outputs/les/pipeline/cache/s{seed}_{name}';m={'status':'complete','samples':count,'input':{'name':name,'role':role,'source':'les','files':trainfiles if role=='train' else {},'fingerprint':'same_cohort'},'pipeline_profiles':{'gated':input_profile},'sample_order_sha256':'same_order'}
   manifest=doc(path+'/manifest.json',m);r={'path':path,'manifest_sha256':chain.record(manifest)['sha256'],'input':m['input'],'samples':count,'sample_order_sha256':'same_order'};cache_refs.append(r);cachemap[path]=m
  for task,short in (('denoise','dn'),('vel','vel'),('regress','rg')):
   folder=f'outputs/les/pipeline_aux/{short}_s{seed}';w=file(folder+'/best.pt',f'FAKE_{short}_{seed}');dependencies={}
   if task!='denoise':
    depname='dn';deppath=f'outputs/les/pipeline_aux/{depname}_s{seed}/best.pt';dependencies['denoiser']={'path':deppath,'task':'denoise','record':{'sha256':chain.record(project/deppath)['sha256']}}
   if task=='regress':
    deppath=f'outputs/les/pipeline_aux/vel_s{seed}/best.pt';dependencies['velocity']={'path':deppath,'task':'vel','record':{'sha256':chain.record(project/deppath)['sha256']}}
   effective={'seed':seed,'task':task,'branch':'gated','recipe':'finetune','model':{'arch':'unet','width':32},'sampling':{'les':1.,'old':0.},'presence_policy':'same original detection','q_velocity_labels':'no truth wind input','imperfect_training_gates':True,
     'optimizer':{'name':'AdamW','requested_steps':5000,'batch_size':32,'lr':.0001,'max_train_seconds':2100},'selection':{'split':'les_cal_rb','samples':300},'protocol_uid':'artificial','calibration_fingerprint':'same_cal','source_files':{'scripts/train_les_pipeline_aux.py':chain.record(trainer)},'addendum_sha256':'fixed'}
   argproof={'name':f'{short}_s{seed}','task':task,'branch':'gated','recipe':'finetune','seed':seed}
   p={'args':argproof,'task':task,'branch':'gated','recipe':'finetune','protocol_uid':'artificial','pipeline_profile':input_profile,'pipeline_profile_sha256':chain.digest(input_profile),'effective_protocol':effective,'training_files':copy.deepcopy(trainfiles),'calibration_files':{},'initialization':{'kind':'verified_old_aux_checkpoint','path':'same_frozen_'+short,'state_sha256':'same_frozen_state'},'training_caches':cache_refs[:2],'calibration_cache':cache_refs[2],'dependencies':dependencies,'job_id':f'{short}_job_s{seed}'}
   doc(folder+'/train.provenance.json',p);doc(folder+'/completion.json',{'status':'complete','test_only':False,'diagnostic_only':False})
   models[(seed,task)]={'path':w,'provenance':p}
   inputs={str(project/r['path']):r['sha256'] for r in (seals[seed],seals[7],ref(choice))}
   inputs.update({str(project/r['path']/'manifest.json'):r['manifest_sha256'] for r in [*cache_refs[:2],cache_refs[2]]})
   if seed!=7:inputs.update({str(project/r['path']):r['sha256'] for r in (ref(lockpath),ref(pub))})
   minute=7 if seed==7 else 11 if seed==17 else 12
   append({'event':'ADMIT','job_id':p['job_id'],'kind':'training','utc':f'2026-11-14T00:{minute:02d}:00+00:00','input_files':inputs,'source_files':{str(trainer):chain.record(trainer)['sha256']}})
   append({'event':'START','job_id':p['job_id'],'utc':f'2026-11-14T00:{minute:02d}:01+00:00'})
   append({'event':'PROCESS_START','job_id':p['job_id'],'expected_exec_argv':[str(project.parent/'.venv/bin/python'),'-B','-u',str(trainer),'--name',argproof['name'],'--task',task,'--branch','gated','--recipe','finetune','--seed',str(seed)]})
   append({'event':'PROCESS_END','job_id':p['job_id'],'returncode':0})
   append({'event':'END','job_id':p['job_id'],'utc':f'2026-11-14T00:{minute:02d}:30+00:00','command_returncode':0})
 requests=[]
 for seed in chain.SEEDS:
  modelrecords={role:{'path':models[(seed,task)]['path'].relative_to(project).as_posix(),'sha256':chain.record(models[(seed,task)]['path'])['sha256']} for role,task in (('flow_denoiser','denoise'),('mass:dn','denoise'),('flow','vel'),('regress:rg','regress'))}
  spec={'tag':f'pipeline_s{seed}','mode':'gated','detector_seal':seals[seed]['path'],'flow':{'method':'velnet','checkpoint':modelrecords['flow']['path'],'denoiser':modelrecords['flow_denoiser']['path'],'speed_policy':'none','bin':'none'},'mass_denoisers':{'dn':modelrecords['mass:dn']['path']},'regressors':{'rg':modelrecords['regress:rg']['path']},'sectional':True}
  profile={'protocol_uid':'artificial','diagnostic_only':False,'input_pipeline':profiles[seed],'input_pipeline_profile_sha256':chain.digest(profiles[seed]),'models':modelrecords,'specification':spec,'source_files':{},'speed_policy':{'name':'none'},'calibration_domain':'les_cal_rb','final_emission_area':'common support','gate_ablation':'same presence/area','spec':ref(doc(f'configs/fake_s{seed}.json',spec))}
  key=f'pipeline_s{seed}|wmedian|strict|dn|detected|fb0|learned:rg_cal';binding=chain.digest({'key':key,'profile':profile})
  bank=doc(f'outputs/les/pipeline/calibration/{chain.digest(profile)}.json',{'fit_split':'les_cal_rb','samples':300,'pipeline_profile_sha256':chain.digest(profile)});banks[chain.digest(profile)]=bank
  results=[]
  for split in ('les_cal_rb','les_val_rb',*chain.TARGETS):
   wave=f'outputs/les/results/{split}/fake_s{seed}';row={'key':key,'method_binding_sha256':binding,'diagnostic_only':False,'all':{'n':600 if split=='les_val_rb' else 300}}
   f=doc(wave+'/results.json',row);resultmap[wave]={'item':{'family':'les_pipeline_emission','split':split,'record':row},'profile':profile,'file':f}
   results.append({'wave':wave,'key':key,'method_binding_sha256':binding})
  training_roles={'dn':['training:flow/denoiser','training:regress:rg/denoiser','training:regress:rg/velocity/denoiser'],'vel':['training:regress:rg/velocity'],'rg':[]}
  components={name:{'used':True,'training_required':bool(training_roles[name]),'models':[{'checkpoint':ref(models[(seed,task)]['path']),'roles':roles,'training_roles':training_roles[name]}]} for name,task,roles in (('dn','denoise',['flow_denoiser','mass:dn']),('vel','vel',['flow']),('rg','regress',['regress:rg']))}
  requests.append({'seed':seed,'detector_seal':seals[seed],'components':components,'results':results,'calibration_bank':ref(bank)})
 primary={'key':requests[0]['results'][0]['key'],'method_binding_sha256':requests[0]['results'][0]['method_binding_sha256']}
 lock=chain.read(lockpath);lock['selections']={'general':primary,'target':primary};save(lockpath,lock)
 # Requests must have held the actual final lock bytes before launch.
 for e in events:
  if e['event']=='ADMIT' and not e['job_id'].endswith('_s7'):e['input_files'][str(project/ref(lockpath)['path'])]=ref(lockpath)['sha256']
 ledger_refresh()
 request={'schema':chain.REQUEST,'protocol_uid':'artificial','selection_lock':ref(lockpath),'ledger_prefix':ref(project/'verification/ledger_prefix.json'),'detector_publication':ref(pub),
  'protocols':[{'primary':primary,'roles':['general','target'],'seeds':requests}]}
 def detectors(r,p,held):
  assert Path(p)==project;chain.check(r,p,held)
  for value in seals.values():chain.check(value,p,held)
  return chain.read(pub),seals
 def select(r,p,held):
  v=chain.read(chain.check(r,p,held));assert v['replica_validation_used_for_selection']is False;return v
 def result(r,p,held,facts):
  value=resultmap[r['wave']];v=chain.read(value['file']);chain.need(v['key']==r['key'] and v['method_binding_sha256']==r['method_binding_sha256'],'Actual result identity differs');chain.check(ref(value['file']),p,held)
  item=copy.deepcopy(value['item']);item['record']=v;return item,value['profile']
 def strict(path,p):
  provenance=chain.read(path.parent/'train.provenance.json');completion=chain.read(path.parent/'completion.json');chain.need(completion['status']=='complete' and not completion['test_only'],'Incomplete model')
  return {'_protocol_verified':True,'_checkpoint_sha256':chain.record(path)['sha256'],'pipeline_profile_sha256':provenance['pipeline_profile_sha256']},{'held_files':{ref(f)['path']:chain.record(f) for f in (path,path.parent/'train.provenance.json',path.parent/'completion.json')}}
 def cache(r,branch,p,held):
  manifest=chain.read(project/r['path']/'manifest.json');chain.check(ref(project/r['path']/'manifest.json'),p,held);return manifest,manifest['pipeline_profiles'][branch]
 monkeypatch.setattr(chain,'_training_arguments',lambda argv,p:{argv[i][2:].replace('-','_'):int(argv[i+1]) if argv[i]=='--seed' else argv[i+1] for i in range(4,len(argv),2)})
 monkeypatch.setattr(chain,'_detectors',detectors);monkeypatch.setattr(chain,'_selection_lock',select);monkeypatch.setattr(chain,'_load_result',result);monkeypatch.setattr(chain,'_strict_model',strict);monkeypatch.setattr(chain,'_cache',cache)
 monkeypatch.setattr(pipeline,'load_bank',lambda h,p:chain.read(banks[h]));monkeypatch.setattr(pipeline,'bank_path',lambda h,p:banks[h])
 def flush(seed,task):save(models[(seed,task)]['path'].parent/'train.provenance.json',models[(seed,task)]['provenance'])
 return {'project':project,'request':request,'models':models,'flush':flush,'results':resultmap,'profiles':profiles,'events':events,'ledger_refresh':ledger_refresh,'ref':ref,'seals':seals,'lock':lockpath,'banks':banks,'ledger_input_refresh':ledger_refresh}


def test_all_actual_chains_required_and_scope_roundtrips_through_final(campaign):
 c=campaign;scope=chain.build_scope(c['request'],c['project']);path=c['project']/'verification/full_chain.json';save(path,scope)
 selected=[{'record':c['request']['protocols'][0]['primary']}]*2;held={}
 result=final.checked_reproduction({'reproducibility':c['ref'](path)},selected,'artificial',held,c['project'])
 assert result['checked_seeds']==[7,17,27] and result['protocols_checked']==1 and len(result['replica_methods'])==4
 assert scope['model_forward_calls']==0 and not scope['protected_predictions_executed'] and 'scripts/les_replica_chain.py' in held


@pytest.mark.parametrize('kind',['detector','cache','DN_dependency','VEL_dependency','shared_DN','recipe','domain','budget','initializer','dataset','missing_cal','fake_cal','incomplete','C_before_M1','replica_before_lock','replica_VAL_choice','target_combo','unused_fake','missing_stat_cache','borrowed_job'])
def test_wrong_full_chain_cannot_be_rescued_by_three_seed_integers(campaign,kind):
 c=campaign;r=c['request'];row=r['protocols'][0]['seeds'][1];p=c['models'][(17,'regress')]['provenance']
 if kind=='detector':row['detector_seal']=c['seals'][7]
 elif kind=='unused_fake':row['components']['dn']={'used':False,'reason':'Claiming this selected denoiser is absent does not make it unused'}
 elif kind=='cache':
  ref=p['training_caches'][0];m=chain.read(c['project']/ref['path']/'manifest.json');m['pipeline_profiles']['gated']=c['profiles'][7];save(c['project']/ref['path']/'manifest.json',m)
 elif kind in ('DN_dependency','VEL_dependency'):
  task='denoise' if kind=='DN_dependency' else 'vel';key='denoiser' if task=='denoise' else 'velocity';path=c['models'][(7,task)]['path'];p['dependencies'][key]={'path':path.relative_to(c['project']).as_posix(),'task':task,'record':{'sha256':chain.record(path)['sha256']}};c['flush'](17,'regress')
 elif kind=='borrowed_job':p['job_id']='dn_job_s17';c['flush'](17,'regress')
 elif kind=='missing_stat_cache':p['training_caches']=p['training_caches'][1:];c['flush'](17,'regress')
 elif kind=='shared_DN':row['components']['dn']['models'][0]['checkpoint']=c['ref'](c['models'][(7,'denoise')]['path'])
 elif kind in ('recipe','domain','budget','initializer','dataset'):
  if kind=='recipe':p['effective_protocol']['recipe']='mixed'
  elif kind=='domain':p['branch']='oracle'
  elif kind=='budget':p['effective_protocol']['optimizer']['batch_size']=64
  elif kind=='initializer':p['initialization']['state_sha256']='different'
  else:p['training_files']={'data/les/aux_train_rb_000.npz':{'sha256':'a'*64,'bytes':10}}
  c['flush'](17,'regress')
 elif kind in ('missing_cal','fake_cal'):
  if kind=='missing_cal':(c['project']/row['calibration_bank']['path']).unlink()
  else:p['calibration_cache']=p['training_caches'][0];c['flush'](17,'regress')
 elif kind=='incomplete':save(c['models'][(17,'regress')]['path'].parent/'completion.json',{'status':'running','test_only':False})
 elif kind in ('C_before_M1','replica_before_lock'):
  event=next(x for x in c['events'] if x['event']=='ADMIT' and x['job_id']=='rg_job_s17');event['utc']='2026-11-14T00:04:00+00:00' if kind=='C_before_M1' else '2026-11-14T00:09:00+00:00';c['ledger_refresh']();r['ledger_prefix']=c['ref'](c['project']/'verification/ledger_prefix.json')
 elif kind=='replica_VAL_choice':
  lock=chain.read(c['lock']);lock['replica_validation_used_for_selection']=True;save(c['lock'],lock);r['selection_lock']=c['ref'](c['lock'])
 elif kind=='target_combo':
  value=c['results'][row['results'][-1]['wave']];ref=row['results'][-1];ref['key']=ref['key'].replace('wmedian','median');value['item']['record']['key']=ref['key'];save(value['file'],value['item']['record'])
 with pytest.raises((ValueError,AssertionError,FileNotFoundError,KeyError)):chain.build_scope(r,c['project'])


def test_missing_chain_or_seed_union_or_wrong_target_selection_rejected_before_publish(campaign):
 c=campaign
 with pytest.raises(ValueError,match='Mandatory'):final.checked_reproduction({},[],'artificial',{},c['project'])
 fake=save(c['project']/'verification/old_union.json',{'schema':'plume_wind_les_reproducibility_v1','checked_seeds':[7,17,27],'status':'complete'})
 with pytest.raises(ValueError,match='full-chain'):chain.verify_scope(c['ref'](fake),c['project'])
 selections=[{'record':{'key':'another target','method_binding_sha256':'0'*64}}]*2
 with pytest.raises(ValueError,match='actual final'):chain.build_scope(c['request'],c['project'],selections=selections)
 c['request']['protocols'][0]['seeds'].pop()
 with pytest.raises(ValueError,match='Exact7/17/27'):chain.build_scope(c['request'],c['project'])


def test_scope_actual_bytes_and_ledger_prefix_never_rebased_as_repair(campaign):
 c=campaign;scope=chain.build_scope(c['request'],c['project']);f=save(c['project']/'verification/full_chain.json',scope)
 c['models'][(27,'denoise')]['path'].write_text('CHANGED')
 with pytest.raises(ValueError):chain.verify_scope(c['ref'](f),c['project'])
 d=chain.read(c['project']/c['request']['ledger_prefix']['path']);d['events'][0]['utc']='2099-01-01T00:00:00+00:00';save(c['project']/c['request']['ledger_prefix']['path'],d);c['request']['ledger_prefix']=c['ref'](c['project']/c['request']['ledger_prefix']['path'])
 with pytest.raises(ValueError,match='hash chain'):chain.ledger_events(c['request']['ledger_prefix'],c['project'],{})


def test_unused_means_selected_Q_not_zero_NN_calls_and_numeric_keys_cannot_change(campaign):
 c=campaign;profile=copy.deepcopy(next(iter(c['results'].values()))['profile']);key=c['request']['protocols'][0]['primary']['key']
 stripe=key.split('|');stripe[1]='sec';stripe[2]='shape';stripe[3]='none';stripe[6]='stripe_cons'
 roles,flow=chain.used_roles(profile,'|'.join(stripe));assert roles=={} and not flow
 other=copy.deepcopy(profile);other['specification']['flow']['bin']='to20m'
 assert chain.logical_options(profile,key)!=chain.logical_options(other,key)


def test_final_checked_scope_checks_uid_and_exact_three_seeds(campaign,monkeypatch):
 c=campaign;f=save(c['project']/'verification/dummy_scope.json',{})
 monkeypatch.setattr(chain,'verify_scope',lambda *a,**kw:{'status':'complete','protocol_uid':'OTHER','checked_seeds':[7,17,27],'scope':'full_detector_and_all_selected_trained_components_7_17_27'})
 with pytest.raises(ValueError):final.checked_reproduction({'reproducibility':c['ref'](f)},[],'artificial',{},c['project'])


def test_M1_initial000_is_not_retroactively_invalidated_by_C_full001_rule(campaign,monkeypatch):
 c=campaign
 # The M1 publisher independently enforces exact frozen primary/child cohorts;
 # this full-chain checker imposes001 only on used downstream C model inputs.
 monkeypatch.setattr(chain,'_primary_winners',lambda refs,p,held:('artificial',{'general':c['request']['protocols'][0]['primary'],'target':c['request']['protocols'][0]['primary']}))
 lock=chain.build_options_lock([],c['project'])
 assert lock['status']=='fixed_before_replica_downstream_training' and lock['replica_validation_used_for_selection'] is False
 assert 'scripts/les_replica_chain.py' in lock['holds']
 for ref in c['seals'].values():
  seal=chain.read(c['project']/ref['path'])
  assert 'full001_required' not in seal
 scope=chain.build_scope(c['request'],c['project'])
 assert len(scope['protocols'][0]['seeds'])==3


def test_two_distinct_selected_methods_cannot_be_claimed_by_one_scope(campaign):
 c=campaign;lock=chain.read(c['lock']);lock['selections']['target']={'key':'other|median|strict|none|detected|fb0|ime','method_binding_sha256':'b'*64};save(c['lock'],lock);c['request']['selection_lock']=c['ref'](c['lock'])
 with pytest.raises(ValueError,match='per distinct'):chain.build_scope(c['request'],c['project'])


def test_fixed_legacy_RAFT_is_explicit_not_claimed_as_new_three_seed_training(campaign,monkeypatch):
 c=campaign;profile=copy.deepcopy(next(iter(c['results'].values()))['profile']);profile['specification']['flow']['method']='raft'
 monkeypatch.setattr(pipeline,'construct',lambda *a,**kw:{'profile':profile,'held':{}})
 info=chain._flow_provider(profile,True,17,c['project'],{})
 assert info['fixed_external_provider'] is True and 'not newly trained' in info['scope']


def test_hash_valid_self_declared_ledger_prefix_is_not_actual_training_evidence(campaign):
 c=campaign;path=c['project']/c['request']['ledger_prefix']['path'];v=chain.read(path)
 for original in v['events']:
  if 'utc' in original:original['utc']=original['utc'].replace('00:11:','00:13:')
 previous='0'*64
 for i,original in enumerate(v['events']):
  original.pop('event_sha256');original['previous_sha256']=previous;original['event_sha256']=chain.digest(original);previous=original['event_sha256']
 save(path,v);c['request']['ledger_prefix']=c['ref'](path)
 with pytest.raises(ValueError,match='actual live ledger prefix'):chain.build_scope(c['request'],c['project'])


def test_returned_scope_ledger_verification_never_reads_original_server_paths(campaign,tmp_path):
 c=campaign;returned=tmp_path/'offline'/'returned_project';returned.mkdir(parents=True);target=returned/'verification/prefix.json';save(target,chain.read(c['project']/c['request']['ledger_prefix']['path']))
 values=chain.ledger_events(chain.reference(target,returned),returned,{},producer_project=str(c['project']),require_live=False)
 assert len(values)==len(c['events'])
 with pytest.raises(ValueError,match='actual producer project'):
  chain.ledger_events(chain.reference(target,returned),returned,{},producer_project=str(c['project']),require_live=True)


def reconfigure_inference(c,flow_method,*,raw):
 """Change a real permitted logical option while keeping its training lineage."""
 root=c['project'];request=c['request'];fixed=root/'outputs/v2/fixed_reference/best.pt';fixed.parent.mkdir(parents=True,exist_ok=True);fixed.write_text('ARTIFICIAL_FROZEN_RAFT')
 for row in request['protocols'][0]['seeds']:
  seed=row['seed'];profile=c['results'][row['results'][0]['wave']]['profile'];spec=profile['specification'];spec['flow']['method']=flow_method
  if flow_method=='raft':
   spec['flow']['checkpoint']=fixed.relative_to(root).as_posix();profile['models']['flow']={'path':spec['flow']['checkpoint'],'sha256':chain.record(fixed)['sha256']}
  if raw:spec['flow'].pop('denoiser',None)
  save(root/profile['spec']['path'],spec);profile['spec']=c['ref'](root/profile['spec']['path'])
  old=row['results'][0]['key'];parts=old.split('|')
  if raw:parts[3]='none'
  key='|'.join(parts);binding=chain.digest({'key':key,'profile':profile})
  for result in row['results']:
   result['key']=key;result['method_binding_sha256']=binding;value=c['results'][result['wave']];value['item']['record'].update(key=key,method_binding_sha256=binding);save(value['file'],value['item']['record'])
  bank=root/f'outputs/les/pipeline/calibration/{chain.digest(profile)}.json';save(bank,{'fit_split':'les_cal_rb','samples':300,'pipeline_profile_sha256':chain.digest(profile)});c['banks'][chain.digest(profile)]=bank;row['calibration_bank']=c['ref'](bank)
  dnroles=[] if raw else ['flow_denoiser','mass:dn'];velroles=['flow'] if flow_method=='velnet' else []
  dntraining=['training:regress:rg/denoiser','training:regress:rg/velocity/denoiser']+(['training:flow/denoiser'] if flow_method=='velnet' else [])
  row['components']={
   'dn':{'used':bool(dnroles),'training_required':True,'models':[{'checkpoint':c['ref'](c['models'][(seed,'denoise')]['path']),'roles':dnroles,'training_roles':sorted(dntraining)}]},
   'vel':{'used':bool(velroles),'training_required':True,'models':[{'checkpoint':c['ref'](c['models'][(seed,'vel')]['path']),'roles':velroles,'training_roles':['training:regress:rg/velocity']}]},
   'rg':{'used':True,'training_required':False,'models':[{'checkpoint':c['ref'](c['models'][(seed,'regress')]['path']),'roles':['regress:rg'],'training_roles':[]}]}}
 primary={k:request['protocols'][0]['seeds'][0]['results'][0][k] for k in ('key','method_binding_sha256')};request['protocols'][0]['primary']=primary
 lock=chain.read(c['lock']);lock['selections']={'general':primary,'target':primary};save(c['lock'],lock);request['selection_lock']=c['ref'](c['lock'])
 for event in c['events']:
  if event['event']=='ADMIT' and not event['job_id'].endswith('_s7'):event['input_files'][str(c['lock'])]=request['selection_lock']['sha256']
 c['ledger_refresh']();request['ledger_prefix']=c['ref'](root/'verification/ledger_prefix.json')


@pytest.mark.parametrize('flow_method',['raft','velnet'])
def test_permitted_RAFT_RG_and_VELraw_RG_keep_recursive_training_only_models(campaign,monkeypatch,flow_method):
 c=campaign;reconfigure_inference(c,flow_method,raw=True)
 monkeypatch.setattr(chain,'_flow_provider',lambda profile,needed,seed,p,held:{'method':flow_method,'fixed_external_provider':flow_method=='raft'})
 scope=chain.build_scope(c['request'],c['project'])
 for row in scope['protocols'][0]['seeds']:
  nodes=row['actual_models'];dn=next(n for n in nodes.values() if n['task']=='denoise');vel=next(n for n in nodes.values() if n['task']=='vel')
  assert dn['used_for_selected_Q'] is False and dn['required_for_training_lineage'] is True
  assert vel['used_for_selected_Q'] is (flow_method=='velnet') and vel['required_for_training_lineage'] is True
  assert len(nodes)==3


def test_training_only_dependency_cannot_reuse_seed7_or_omit_CAL_or_change_recipe(campaign,monkeypatch):
 c=campaign;reconfigure_inference(c,'raft',raw=True)
 monkeypatch.setattr(chain,'_flow_provider',lambda *a,**kw:{'method':'raft','fixed_external_provider':True})
 p=c['models'][(17,'vel')]['provenance'];p['effective_protocol']['optimizer']['batch_size']=64;c['flush'](17,'vel')
 with pytest.raises(ValueError,match='recipe/cohort'):chain.build_scope(c['request'],c['project'])
 p['effective_protocol']['optimizer']['batch_size']=32;c['flush'](17,'vel')
 row=c['request']['protocols'][0]['seeds'][1];row['components']['vel']['models'][0]['checkpoint']=c['ref'](c['models'][(7,'vel')]['path'])
 with pytest.raises(ValueError):chain.build_scope(c['request'],c['project'])


def test_training_dependency_cycle_is_rejected_before_any_strict_model_load(campaign,monkeypatch):
 c=campaign;p=c['models'][(7,'denoise')]['provenance'];v=c['models'][(7,'vel')]['path'];p['dependencies']={'velocity':{'path':v.relative_to(c['project']).as_posix(),'task':'vel','record':{'sha256':chain.record(v)['sha256']}}};c['flush'](7,'denoise')
 monkeypatch.setattr(chain,'_strict_model',lambda *a:pytest.fail('Cycle must be caught before recursive strict model loading'))
 with pytest.raises(ValueError,match='cycle'):chain.build_scope(c['request'],c['project'])


@pytest.mark.parametrize('wrong',['CAL_role','own_G_cache','nested_seed7_DN'])
def test_training_only_chain_keeps_full_CAL_own_gate_and_nested_seed_guards(campaign,monkeypatch,wrong):
 c=campaign;reconfigure_inference(c,'raft',raw=True);monkeypatch.setattr(chain,'_flow_provider',lambda *a,**kw:{'method':'raft','fixed_external_provider':True})
 p=c['models'][(17,'vel')]['provenance']
 if wrong=='CAL_role':p['calibration_cache']=p['training_caches'][0];c['flush'](17,'vel')
 elif wrong=='own_G_cache':
  cache=p['training_caches'][0];path=c['project']/cache['path']/'manifest.json';m=chain.read(path);m['pipeline_profiles']['gated']=c['profiles'][7];save(path,m)
 else:
  dn=c['models'][(7,'denoise')]['path'];p['dependencies']['denoiser']={'path':dn.relative_to(c['project']).as_posix(),'task':'denoise','record':{'sha256':chain.record(dn)['sha256']}};c['flush'](17,'vel')
 with pytest.raises(ValueError):chain.build_scope(c['request'],c['project'])
