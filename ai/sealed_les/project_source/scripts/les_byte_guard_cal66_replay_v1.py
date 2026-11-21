"""Candidate: one ordinary guarded CAL300 wave compared with authenticated Gold.

Gold is reference output only. The new wave performs the unchanged constructor,
all semantic/model proofs, inference and validation. No state/proof is reused.
"""
from __future__ import annotations
import argparse
import importlib
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les')
PROJECT = ROOT/'plume_wind'
ENTRY = 'les_byte_guard_cal66_replay_v1.py'
UID = '48705daf7345b53cce6b1c245b12bb8b56efb4e846c1181ddfa3e832080fbf0f'
OWNER_UID = 1018
LEGACY_REL = 'data/v2_cohort8000/train_001.npz'
LEGACY_EXPECTED = {'sha256':'1501681a6c872bc39d3fd49ce9759dcbe71d9c8472544c8df28500c2d0ca12e3','bytes':414808624}
LEGACY_INVENTORY_SHA = 'a682683141b6121293c0a106a42747625f57129722595e5fc2beb2ee4222f217'
EB9_RELATIVE = 'control/prepare_m3_cgrid_metadata_v1.py'
EB9_SHA = 'eb9d45f3d69c58a12151fd4f036e133500d0c605f2a18f4245994211fb183e59'
GO_SCHEMA = 'plume_wind_eval_byte_CAL66_replay_GO_v1'
END_SCHEMA = 'plume_wind_eval_byte_CAL66_replay_END_v1'
END_STATUS = 'complete_exact_full_CAL_RB300_guard66_replay'
BASE_GO = {'path':str(ROOT/'control/M3_PRIMARY7_BYTE_CAL_PARITY_ROOT_GO_v1.json'),
 'sha256':'a94e8021c5aafb79f1cdc2c33e0422862d02645a4433854c8eada2dc49fa9f1d','bytes':18787}
BASE_REQUEST = {'path':str(ROOT/'control/M3_PRIMARY7_BYTE_CAL_PARITY_REQUEST_ROOT_GO_v1.json'),
 'sha256':'2e18618a51c56e184fc71a9cebf1fd0078f6708b174b18df7bf1112e0a937313','bytes':301386}
SOURCES = {
 'control/les_eval_byte_guard_v1.py':'43df42645a4eae055848c122ca37ee3f8de1ef7067e153dbb1afc2af9bf0ee2f',
 'control/prepare_m3_cgrid_shared_requests_v1.py':'67bc706d6487e9f7df83b3d6dd4e7085a21413ab4a5bbeb5ed49f15898070996',
 'control/run_les_gpu_job.py':'4a77b3ed66a4348f3eaf340cf23b18486bf2e4ef50a9cb628ef4edba13149128',
 'plume_wind/scripts/les_byte_guard_cal_parity_v1.py':'f64da7e0c0af9300dff96f87495d17dc725657b00296703fe47f620a12ccf0b3',
}
# Immutable original registered entry fingerprints and own NPZ references.
# Each tuple is (fullN, bytes, original expected NPZ SHA, full-entry fingerprint).
NEW12 = {
 'les_test':(250,90707643,'1c4438e8bcd7a607bbee1fe6931d947d77264f9c63121b163e851ec83cef4b2f','79c286d5d1a6b52e2d2c099e7253eb55848da880e68b6b699a70595c8c1b7762'),
 'les_test_rb':(250,90714419,'6b5718810639406d00583ef2d78d186cc66e8b981e50cd4eb3d775e6877a2fee','7bfe9c30bee8f8a31cf9baaa99218a0cc0418e9f6aaf3112d78d01a867309668'),
 'les_test_rb_native':(250,90706122,'b30e1e5397ee9a50794990ef8c76c548714fbfad7dfd3f98160c373e3bd97023','6c07920d78555bac148893f95bc85ada8a2a2c59329e1d9fa23694b5ec4e810c'),
 'les_ttest_n025':(300,109247785,'44734beafcd4a99a5403f34cc76da9d1081978f1a27045899153e0c02cd4e705','7e9f8a5111becd2970eeebbada5d21b9c59fa12e0895f2836d26d3b469f2a413'),
 'les_ttest_n050':(300,109071097,'9b0d08ca63d7b898d1ee381111b44d11ffe2e65ba76954c50fecf0e4093c3021','584ebb4e56b93f2d5e201d8acf7448dfd2db1a80558c3470b8e5e0cc36b156fe'),
 'les_ttest_n100':(300,109142332,'78b6cccd860d617e71cd8390b24e7cb1c6136beaacec396e63ddbe396c9e07e7','f7e69706307c4c55a3d7b574972d725ea263bbd7e09ca3918ec8c0053480ead1'),
 'les_ttest_n200':(300,108976059,'5e4b08b8adf42de561bcf092775ae335053deac8e5e39e51bddb57474d5d0ebb','a3eebdbaba23f30cec7639db3f8e2335c2c20668dbc2d0c123175f028daf8281'),
 'les_ttest_rb_n025':(300,109248434,'7b3447902f740e55c733dffeade011e875672fa80a33596b2f624c064330b82b','42f1048dc4beac720d65851fc32fb4657728e6bffd0d670a38dac94b69c08e42'),
 'les_ttest_rb_n050':(300,109089467,'84f6a2a0def4a93865c5408fadea615d5d05d1dbaf034591ead1b7f36a826c99','67d7bc1c24ae69694a1b1d709cb49dcc044e1edd63b1761acf2f2c6e20c3f5a6'),
 'les_ttest_rb_n100':(300,109145735,'48b7329661f4bcbcfd61d12e148252e285fb7b64b9da62998929f27efef8549e','cb2018ccf159c28c5e7f472dacf87c207a6dc19dea749c52d7b29b4ed2ef90f2'),
 'les_ttest_rb_n200':(300,108999635,'467e8f6de4ad4ad1b21b17d939be43870cf189d5a8b41ce57c182cc276bd0834','254b4286f991b9d4f55ce17bd31d884e35c28f15d998efcc29ce8c174f1be7a9'),
 'les_ttest_rb_native':(300,109033372,'070cc30484157e21bf6dd2459391fe944c5f5ba66774ea461ed2c5947b59bca5','06a11876efb1e47734bc2f99646e5340c7cf87190cb3e9f90a3acaae74bf0bc7'),
}

def need(ok,message):
 if not ok:raise RuntimeError(message)

def originals():
 # Pin every imported original before import; none calls gather/construct here.
 import hashlib,importlib.util
 for relative,digest in SOURCES.items():
  p=ROOT/relative
  need(p.resolve()==p and all(not q.is_symlink()for q in (p,*p.parents)),'Ordinary original source required')
  need(hashlib.sha256(p.read_bytes()).hexdigest()==digest,'Reviewed original source changed: '+relative)
 sys.path[:0]=[str(ROOT/'control'),str(PROJECT/'scripts'),str(PROJECT/'src')]
 old=importlib.import_module('prepare_m3_cgrid_shared_requests_v1')
 base=importlib.import_module('les_byte_guard_cal_parity_v1')
 need(Path(old.__file__)==ROOT/'control/prepare_m3_cgrid_shared_requests_v1.py'
  and Path(base.__file__)==PROJECT/'scripts/les_byte_guard_cal_parity_v1.py','Wrong original import')
 helper,backend=old.load_modules(ROOT)
 # Pinned original67bc checks exact eb9 bytes before importing it. Preserve the
 # original backend input role instead of declaring the same path as source.
 return old,base,base.load_helper(),helper,backend

def new12_metadata(old):
 registry=old.read(old.ordinary(PROJECT/'data/les/les_fixed_manifest.json',ROOT))
 need(registry.get('schema')=='plume_wind_les_fixed_inputs_v1'and registry.get('protocol_uid')==UID,'Frozen LES namespace changed')
 additions={};evidence={}
 for name,(n,size,digest,fingerprint)in NEW12.items():
  e=registry['entries'].get(name,{})
  need(e.get('name')==name and e.get('role')=='test'and e.get('samples')==n and e.get('test_only')is False
   and e.get('fingerprint')==fingerprint==old.digest({k:v for k,v in e.items()if k!='fingerprint'}),'Frozen TEST entry differs: '+name)
  npz=f'data/les/{name}_seq.npz';meta=f'data/les/{name}_seq.meta.jsonl';generation=f'data/les/generation/{name}.json'
  expected={'sha256':digest,'bytes':size}
  need(e['files'].get(npz)==expected,'Immutable NPZ authority changed')
  path=old.ordinary(PROJECT/npz,ROOT);info=path.stat()
  need(info.st_uid==OWNER_UID==os.getuid()and info.st_nlink==1 and info.st_size==size,'Initial frozen-owner single-link expected-size NPZ required')
  refs={rel:{'path':str(PROJECT/rel),**e['files'][rel]}for rel in(meta,generation)}
  for value in refs.values():old.checked(value,ROOT)
  rows=[json.loads(line)for line in(PROJECT/meta).read_text().splitlines()if line]
  receipt=old.read(PROJECT/generation)
  need(len(rows)==n and[row.get('index')for row in rows]==list(range(n)),'Original full TEST metadata order differs')
  need(receipt.get('schema')=='plume_wind_les_generation_v1'and receipt.get('status')=='complete'
   and receipt.get('name')==name and receipt.get('samples')==n and receipt.get('test_only')is False
   and receipt.get('protocol_uid')==UID,'Original TEST generation receipt differs')
  need(all(receipt['files'].get(Path(rel).name)==e['files'][rel]['sha256']for rel in(npz,meta)),'Generation NPZ/meta references differ')
  additions[npz]=expected
  evidence[name]={'fingerprint':fingerprint,'npz':{'path':str(path),**expected},'metadata':refs[meta],'generation':refs[generation],'samples':n,'role':'test'}
 need(len(additions)==12 and sum(v['bytes']for v in additions.values())==1254082100,'Exact12 whitelist extension required')
 return registry,additions,evidence

def legacy_train_metadata(go,old):
 inventory=go['legacy_training_inventory']
 need(inventory['sha256']==LEGACY_INVENTORY_SHA and inventory['bytes']==372911,'Original immutable V3 archive inventory required')
 path=old.checked(inventory,ROOT);need(path.parent==ROOT/'control','Ordinary CONTROL copy of original inventory required')
 original=old.read(path)['files'][LEGACY_REL]
 need({k:original[k]for k in('sha256','bytes')}==LEGACY_EXPECTED,'Original legacy TRAIN authority differs')
 target=old.ordinary(PROJECT/LEGACY_REL,ROOT);info=target.stat()
 need(info.st_uid==OWNER_UID==os.getuid()and info.st_nlink==1 and info.st_size==LEGACY_EXPECTED['bytes'],'Initial immutable legacy TRAIN identity differs')
 return {'inventory':inventory,'file':{'path':str(target),**LEGACY_EXPECTED}}

def augmented_sources(sources,request_ref,handover_ref):
 result=dict(sources)
 for value in(request_ref,handover_ref):
  path,digest=value['path'],value['sha256']
  need(path not in result or result[path]==digest,'Conflicting original backend source extension')
  result[path]=digest
 return result

def inherited_handover(go,request,old,helper):
 path=old.checked(go['base_backend_job'],ROOT)
 need(path==ROOT/'control/gpu_jobs'/request['job_id']/'job.json','Exact completed original backend job reference required')
 job=old.read(path);handover_path=ROOT/'control/LES_GPU_HANDOVER.json'
 expected=job['source_files'].get(str(handover_path))
 need(isinstance(expected,str)and len(expected)==64,'Original backend handover expectation is absent')
 handover=old.ref(old.ordinary(handover_path,ROOT))
 need(handover['sha256']==expected,'Handover bytes differ from immutable completed original backend expectation')
 sources=augmented_sources(request['source_files'],BASE_REQUEST,handover)
 ads=[e for e in helper.ledger_rows(ROOT)if e.get('job_id')==request['job_id']and e.get('event')=='ADMIT']
 need(job['source_files']==sources and len(ads)==1 and ads[0]['request_sha256']==BASE_REQUEST['sha256']
  and ads[0]['source_files']==sources and not helper.is_alive(job['owner']),'Completed original backend augmented source proof differs')
 return handover

def backend_context(go_path,go_sha,go,old,helper,backend,base_request,new_evidence,handover):
 job_id=go['backend_job_id']
 need(os.environ.get('PLUME_WIND_LES_JOB_ID')==job_id,'Original shared single-card backend is required')
 events=[e for e in helper.ledger_rows(ROOT)if e.get('job_id')==job_id]
 ads=[e for e in events if e.get('event')=='ADMIT']
 need(len(ads)==1 and not any(e.get('event')=='END'for e in events),'One currently admitted replay job required')
 ad=ads[0];request_ref=old.ref(old.ordinary(ad['request'],ROOT))
 need(request_ref['sha256']==ad['request_sha256'],'Actual replay request changed')
 q=old.read(request_ref['path']);backend.validate_request(q,root=ROOT)
 eb9=str(ROOT/EB9_RELATIVE)
 need(base_request['input_files'].get(eb9)==q['input_files'].get(eb9)==EB9_SHA
  and eb9 not in go['source_files']and eb9 not in q['source_files'],'Exact original eb9 input role must remain disjoint from sources')
 need(q['input_files'].get(str(PROJECT/LEGACY_REL))==LEGACY_EXPECTED['sha256']
  and q['input_files'].get(go['legacy_training_inventory']['path'])==LEGACY_INVENTORY_SHA
  and str(PROJECT/LEGACY_REL)not in q['source_files'],'Exact legacy TRAIN and immutable inventory must be explicit inputs')
 need(q['job_id']==job_id and q['kind']=='evaluation'and q['argv']==[str(ROOT/'.venv/bin/python'),'-B','-u',str(PROJECT/'scripts'/ENTRY),'--go',str(go_path),'--sha256',go_sha],
  'Replay must use its exact reviewed project entry and GO')
 need(all(q['source_files'].get(p)==v for p,v in go['source_files'].items()),'Replay backend lacks reviewed code closure')
 need(all(q['input_files'].get(p)==v for p,v in base_request['input_files'].items()),'Original backend input closure changed')
 for item in new_evidence.values():
  for kind in('npz','metadata','generation'):
   value=item[kind]
   need(q['input_files'].get(value['path'])==value['sha256'],'Replay backend lacks new immutable input reference')
 job=old.ordinary(ROOT/'control/gpu_jobs'/job_id/'job.json',ROOT);info=old.read(job)
 expected_sources=augmented_sources(q['source_files'],request_ref,handover)
 need(info['job_id']==job_id and info['source_files']==expected_sources and ad['source_files']==expected_sources
  and helper.is_alive(info['owner']),'Replay backend owner/exact augmented source context changed')
 starts=[e for e in events if e.get('event')=='PROCESS_START'and e.get('identity',{}).get('pid')==os.getpid()]
 need(len(starts)==1 and helper.is_alive(starts[0]['identity']),'Replay child must be registered by the original backend')
 return {'job_id':job_id,'request':request_ref,'job':old.ref(job),'ADMIT':ad,'registered_child':starts[0]['identity'],
  'handover':handover,'expected_augmented_sources':expected_sources}

def authority(path,expected,old,base,byte,helper,backend):
 path=old.ordinary(path,ROOT);need(path.parent==ROOT/'control'and old.record(path)['sha256']==expected,'Exact Root replay GO required')
 go=old.read(path)
 need(go.get('schema')==GO_SCHEMA and go.get('approved')is True and go.get('logical_profile')=='gated_reference_raw'
  and go.get('split')=='les_cal_rb'and go.get('samples')==300 and go.get('device')=='cuda','Exact fixed CAL300 replay authority required')
 need(all(go.get(k)is False for k in('training_allowed','fit_allowed','protected_inference_allowed','new_data_allowed')),'No other operation is authorized')
 need(go['base_GO']==BASE_GO and go['base_backend_request']==BASE_REQUEST,'Only original a94/2e Gold is eligible')
 base_go,spec=base.authority(old.checked(BASE_GO,ROOT),BASE_GO['sha256'],byte)
 need(go['spec']==base_go['spec'],'First original specification must remain unchanged')
 required={**base_go['source_files'],**{str(ROOT/k):v for k,v in SOURCES.items()}}
 entry=old.ordinary(PROJECT/'scripts'/ENTRY,ROOT);required[str(entry)]=old.record(entry)['sha256']
 need(required.items()<=go['source_files'].items(),'Original and new explicit code closure required')
 for p,digest in go['source_files'].items():
  inherited_config=p==str(PROJECT/'configs/v2.json')and base_go['source_files'].get(p)==digest
  need((Path(p).suffix=='.py'or inherited_config)and old.record(old.ordinary(p,ROOT))['sha256']==digest,'Original source/config and added-code closure changed')
 registry,additions,new_evidence=new12_metadata(old)
 legacy_train_metadata(go,old)
 need(go['whitelist']=={**base_go['whitelist'],**additions,LEGACY_REL:LEGACY_EXPECTED}and len(go['whitelist'])==66,'Only original65 plus exact immutable legacy TRAIN may be cached')
 need(not(base_go['whitelist'].keys()&additions.keys()),'New12 collided with original whitelist')
 parity_path=old.checked(go['base_parity_END'],ROOT);caller_path=old.checked(go['base_caller_END'],ROOT)
 need(parity_path==ROOT/'control/m3_primary7_byte_CAL_parity_actual_v1/END_VERIFIED.json'
  and caller_path==ROOT/'control/M3_PRIMARY7_BYTE_CAL_PARITY_original_backend_v1/END.json','Exact actual base END paths required')
 holds={};_,profile=old.parity_facts(go['base_parity_END'],BASE_REQUEST,ROOT,holds,helper,backend,go['spec'],registry['entries']['les_cal_rb'])
 end=old.read(parity_path);caller=old.read(caller_path);request=old.read(old.checked(BASE_REQUEST,ROOT))
 eb9=str(ROOT/EB9_RELATIVE)
 need(request['input_files'].get(eb9)==EB9_SHA and eb9 not in request['source_files']and eb9 not in go['source_files'],
  'Preserve original pinned eb9 as an input; never promote/drop/rebase it')
 need(caller.get('status')=='complete_original_backend_and_parity_END_verified'and caller.get('returncode')==0
  and caller.get('all_request_and_source_unchanged')is True and caller.get('registered_children_dead')is True
  and caller.get('automatic_retry')is False and caller.get('original_backend_calls')==1
  and caller.get('request')==BASE_REQUEST and caller.get('parity_END')==go['base_parity_END']
  and caller.get('source_after')==request['source_files'],'Both original parity/backend caller normal ENDs required')
 attempt_path=old.checked(go['base_caller_attempt'],ROOT);start_path=old.checked(go['base_caller_start'],ROOT)
 need(attempt_path==caller_path.with_name('ATTEMPT.json')and start_path==caller_path.with_name('START.json'),'Exact original caller lifecycle proofs required')
 attempt=old.read(attempt_path);start=old.read(start_path)
 need(attempt['request']==BASE_REQUEST and attempt['inner_GO']==BASE_GO and start['request']==BASE_REQUEST
  and attempt['caller']['sha256']=='84051741d7b6abea24cd36542b2cdc6f8982ac76d32f243b6e0295481f183506'
  and attempt['backend']['sha256']==SOURCES['control/run_les_gpu_job.py']
  and not helper.is_alive(attempt['owner'])and not helper.is_alive(start['child']),'Original caller/backend owners must both be dead')
 original=old.checked(go['original_gold_validated'],ROOT);gold=old.checked(go['original_gold_manifest'],ROOT)
 need(original==ROOT/'control/m3_primary7_byte_CAL_parity_actual_v1/ORIGINAL_WAVE_VALIDATED.json'
  and gold==Path(base_go['output_directory'])/'original/run_manifest.json','Exact original Gold evidence required')
 proof=old.read(original)
 need(proof['manifest']==go['original_gold_manifest']==end['original_manifest']and proof['full_N']==300
  and proof['profile_sha256']==end['result']['profile_sha256']==old.digest(profile)
  and proof['loaded_weight_values']==end['result']['loaded_weight_values'],'Gold actual original tensor/manifest/profile proof differs')
 handover=inherited_handover(go,request,old,helper)
 inherited={'GO':BASE_GO,'request':BASE_REQUEST,'parity_END':go['base_parity_END'],'caller_END':go['base_caller_END'],
  'caller_ATTEMPT':go['base_caller_attempt'],'caller_START':go['base_caller_start'],
  'ORIGINAL_WAVE_VALIDATED':go['original_gold_validated'],'original_manifest':go['original_gold_manifest'],
  'backend_state':caller['backend_state'],'backend_job':go['base_backend_job'],'handover':handover}
 running=backend_context(path,expected,go,old,helper,backend,request,new_evidence,handover)
 return go,spec,profile,proof,inherited,new_evidence,running

def gold_metadata(producer,facts,folder,profile,proof):
 validated=producer.validate_wave(folder,facts)
 methods=list(producer.method_keys(profile))
 need(len(facts)==300 and facts.binding['role']=='cal'and facts.binding['split']=='les_cal_rb'
  and len(validated)==len(methods)and[row['record']['key']for row in validated]==methods,'Original all-method ordered Gold CAL300 required')
 return {'profile':profile,'profile_sha256':proof['profile_sha256'],'loaded_weight_values':proof['loaded_weight_values'],
  'binding':facts.binding,'truth':facts.truth,'methods':methods}

def main(argv=None):
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--go',required=True);parser.add_argument('--sha256',required=True);args=parser.parse_args(argv)
 old,base,byte,helper,backend=originals()
 evidence=authority(args.go,args.sha256,old,base,byte,helper,backend)
 go,spec,profile,proof,inherited,new_evidence,running=evidence
 out=old.fresh(go['output_directory'],PROJECT/'outputs/les/results');receipt=old.fresh(ROOT/go['receipt_directory'],ROOT/'control')
 need(receipt.parent==ROOT/'control'and out!=Path(inherited['original_manifest']['path']).parent,'Fresh distinct replay destinations required')
 out.mkdir(parents=True);receipt.mkdir();session=None
 base.new(receipt/'START.json',{'utc':base.utc(),'GO':old.ref(args.go),'new_entry_source':old.ref(PROJECT/'scripts'/ENTRY),
  'inherited_base':inherited,'backend_running_evidence':running,'whitelist_files':66,'full_N':300,'fit':False,'final':False,'automatic_retry':False,
  'external_operations':{'training':False,'protected':False,'data_generation':False}})
 try:
  producer=importlib.import_module('les_pipeline');need(tuple(producer.physics.THRESHOLDS)==(.10,.15,.20,.25,.30,.40,.50),'Original seven tolerances changed')
  base.need_absent_bank(producer,proof['profile_sha256'])
  session=byte.ByteSession(PROJECT,go['whitelist'])
  with session:
   facts=producer.runtime.FrozenSplit('les_cal_rb')
   gold=Path(inherited['original_manifest']['path']).parent
   left=gold_metadata(producer,facts,gold,profile,proof)
   right=base.one_wave(producer,spec,go['device'],out/'guarded')
  need(session.status=='verified'and session.restored,'Full original/FD/END and alias restoration required')
  right_manifest=old.ref(out/'guarded/run_manifest.json')
  result=base.compare_waves(gold,out/'guarded',left,right,producer.physics.calibration_factor)
  base.need_absent_bank(producer,result['profile_sha256'])
  final_evidence=authority(args.go,args.sha256,old,base,byte,helper,backend)
  need(evidence==final_evidence,'Replay authority/metadata/backend context changed')
  old.checked(right_manifest,ROOT)
  base.new(receipt/'END_VERIFIED.json',{'schema':END_SCHEMA,'utc':base.utc(),'status':END_STATUS,'GO':old.ref(args.go),
   'result':result,'byte_session':session.report(),'inherited_base':inherited,'new_entry_source':old.ref(PROJECT/'scripts'/ENTRY),
   'new12_registration':new_evidence,'legacy_train_reference':legacy_train_metadata(go,old),'backend_running_evidence':running,'backend_normal_END_verification_required':True,
   'calibration_bank_created_or_changed':False,'original_manifest':inherited['original_manifest'],'guarded_manifest':right_manifest,
   'ordinary_Gold_wave_rerun':False,'ordinary_new_strict_constructor':True,'whitelist_files':66,
   'external_operations':{'training':False,'protected':False,'data_generation':False}})
 except BaseException as exc:
  base.new(receipt/'FAILED_PRESERVED.json',{'utc':base.utc(),'error':repr(exc),'traceback':traceback.format_exc(),
   'inherited_base':inherited,'byte_session':None if session is None else session.report(),'automatic_retry':False})
  raise

if __name__=='__main__':main()
