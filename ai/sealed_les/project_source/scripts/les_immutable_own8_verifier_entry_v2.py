"""Candidate: future nonprotected evaluation with exact completed own8 byte scope.

No use before a real complete nonprotected CAL parity. Existing jobs and v1
files remain unchanged. No arrays, models, tensors or scores are reused here.
"""
import argparse,hashlib,importlib,json,os,sys
from pathlib import Path
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control'
sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
from readonly_input_verification_v1 import ImmutableVerificationSession,need,write
import les_eval_byte_guard_own8_v2 as guard

ORIGINAL_GUARD='43df42645a4eae055848c122ca37ee3f8de1ef7067e153dbb1afc2af9bf0ee2f'
ORIGINAL_HELPER='b7de8ff976c668ce9ca61cb85cde02c102c39af445754c87f803a7bce5c66c82'
PRIMARY66='5c279dae778016a077eb5caded63f71f42b39eacea5eb7af9f35a5390955fb6b'
OWN_AUTH='c6c62a605457e2929f99d20f67a1d9eee12e5d931276f03efb55e23ebea2beb8'
NORMAL={17:'4bd7aac7a28a80eed8e1068d4c4cce19cab40f238174fb7f2505f981f27a133d',
 27:'547a03af79452ffdc23a7ae03aecbd604c0841e5a018afa93819be88ad8c28f6'}
MANIFESTS={
 (17,'stat'):'b64f91e2ae58c8d7c17292c9409e7aa84178b43762a727610e20c50523a6667c',
 (17,'rb'):'ff8443788ef9397f3b742d38b0f79a3577fe7a7c008f01e8aa8fa9976ca96e91',
 (17,'cal'):'3321078c9529df34b992aa3b51f2b18b38a3b65fdb19a896e75df4411a2115f1',
 (17,'old'):'03ca740dc342af54156a0253d0c6a43dfc44f4bd5202ef02fd4f699ad884e97c',
 (27,'stat'):'383f6deb2c0d729b76c3f7848b5bb0e4cf9c3fd424457f9d641be6befbd71668',
 (27,'rb'):'04050ab97baf92ea872cb59c7028de24e7b80abea0111f56c58f2efe56f8b813',
 (27,'cal'):'54631bc045064b8c570af563de0bf62272176b10f4e9d19c228e8d645b1afe89',
 (27,'old'):'53c34a2d474a7dc0fc7ebafef086940293be53d28351a248be1af80154a5d342'}
ARRAYS=('raw.npy','probabilities.npy','gate.npy','detected.npy')

def read(path):return json.loads(Path(path).read_text())
def sha(path):
 with Path(path).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def authenticated(path,digest,inputs=None):
 path=Path(path)
 need(path.is_absolute()and path.resolve()==path and not path.is_symlink()and path.is_file(),
  'Exact ordinary metadata path required: '+str(path))
 need(sha(path)==digest,'Original fixed metadata changed: '+str(path))
 if inputs is not None:need(inputs.get(str(path))==digest,'Metadata must be held by actual evaluation request: '+str(path))
 return read(path)

def scope(target,target_sha256):
 """Only original metadata reads; actual array bytes use unchanged first/END guard."""
 import les_gpu_ledger as ledger
 import run_les_gpu_job as original
 job=os.environ.get('PLUME_WIND_LES_JOB_ID');need(job,'Own8 is registered evaluation only')
 info=read(C/'gpu_jobs'/job/'job.json');pool_ref=info['pool_authority']
 auth=authenticated(pool_ref['path'],pool_ref['sha256'])
 qref=auth['requests'][job];q=authenticated(qref['path'],qref['sha256'])
 need(q['kind']=='evaluation'and q['approved']is True and q['test_only']is False,
  'Own8 may not wrap training or an unapproved operation')
 inputs=q['input_files'];sources=q['source_files']
 need(sources.get(str(target))==target_sha256,'Actual request must bind its exact original target source')
 for path,digest in ((C/'les_eval_byte_guard_v1.py',ORIGINAL_GUARD),
  (C/'readonly_input_verification_v1.py',ORIGINAL_HELPER)):
  need(sources.get(str(path))==digest and sha(path)==digest,'Original byte/input verifier source changed')
 for path in (Path(__file__).resolve(),Path(guard.__file__).resolve()):
  need(sources.get(str(path))==sha(path),'Explicit additive entry/policy source required')
 primary_path=C/'M3_PRIMARY7_BYTE_CAL66_REPLAY_ROOT_GO_v1.json'
 primary=authenticated(primary_path,PRIMARY66,inputs)
 whitelist=dict(primary['whitelist']);need(len(whitelist)==66,'Preserve complete original66 byte roster')
 own_path=C/'user_full_recipe_ownseed_actual_v1/USER_PREAUTHORIZED_FULL_RECIPE.json'
 own=authenticated(own_path,OWN_AUTH,inputs)
 need(own['approved']is True and own['protocol_uid'],'Fixed original own-recipe authority required')
 book=ledger.BudgetLedger(C/'LES_GPU_LEDGER.jsonl')
 with book.locked():events=book._read()
 for seed in (17,27):
  proof_path=C/'user_full_ownseed_training_actual_v1'/f'seed{seed}.FOUR_CACHE_NORMAL_END.json'
  proof=authenticated(proof_path,NORMAL[seed],inputs)
  need(set(proof)=={'stat','rb','cal','old'},'Exactly four completed original caches per seed')
  for role in ('stat','rb','cal','old'):
   name=f'm3_user_full_own_v1_s{seed}_{role}_base_v1'
   need(own['cache_names'][str(seed)][role]==name,'Literal cache path differs from fixed c6 authority')
   row=proof[role]
   pool=authenticated(row['POOL_COMPLETE']['path'],row['POOL_COMPLETE']['sha256'],inputs)
   state=authenticated(row['backend_state']['path'],row['backend_state']['sha256'],inputs)
   need(pool['status']=='complete'and pool['source_and_input_START_END_verified']is True and
    state['status']=='complete','Original cache controller must have normal verified completion')
   ends=[event for event in events if event.get('job_id')==name and event['event']=='END']
   need(ends==[row['normal_END']]and ends[0]['reason']=='ml_command_complete'and
    ends[0]['command_returncode']==0,'Actual original normal cache END differs')
   directory=C/'gpu_jobs'/name;owner=read(directory/'job.json')['owner']
   need(not ledger.alive(owner)and all(original.registered_identity(path)is None
    for path in directory.glob('*.process.json')),'Original cache owners/children must remain dead')
   manifest_path=P/'outputs/les/input_cache'/name/'manifest.json'
   manifest=authenticated(manifest_path,MANIFESTS[seed,role],inputs)
   need(manifest['status']=='complete'and manifest['test_only']is False and
    manifest['protocol_uid']==own['protocol_uid'],'Exact completed ordinary cache manifest required')
   seal=manifest['pipeline_profiles']['gated']['detector']['seal']
   need(seal['sha256']==own['own_detector_seals'][str(seed)]['seal']['sha256'],
    'Cache must derive the actual own M1 seal')
   for array in ARRAYS:
    relative=f'outputs/les/input_cache/{name}/{array}';expected=manifest['files'][array]
    need(relative not in whitelist and set(expected)=={'sha256','bytes'},'No policy collisions or extra fields')
    whitelist[relative]=dict(expected)
 need(len(whitelist)==98,'Exact original66 plus own32 byte scope required')
 for relative,expected in whitelist.items():
  need(inputs.get(str(P/relative))==expected['sha256'],'Every original byte expectation must be held by actual request')
 return whitelist

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--target',required=True);parser.add_argument('--target-sha256',required=True)
 parser.add_argument('--verification-receipt',required=True);parser.add_argument('target_args',nargs=argparse.REMAINDER)
 args=parser.parse_args();target=Path(args.target).resolve()
 need(target.parent==P/'scripts'and target.name in
  ('les_pipeline_batch.py','les_pipeline_nonfit_validation_continuation_v2.py'),
  'Only original nonprotected validation batch or frozen-bank continuation may use own8')
 need(sha(target)==args.target_sha256,'Original target source changed')
 whitelist=scope(target,args.target_sha256);receipt=Path(args.verification_receipt);oldargv=sys.argv
 module=importlib.import_module(target.stem)
 need(Path(module.__file__).resolve()==target,'Original target module differs')
 arguments=args.target_args[1:]if args.target_args[:1]==['--']else args.target_args
 byte=guard.ByteSession(P,whitelist);byte.__enter__()
 try:
  with ImmutableVerificationSession(P,receipt):
   sys.argv=[str(target),*arguments];module.main()
  need(scope(target,args.target_sha256)==whitelist and sha(target)==args.target_sha256,'Original immutable scope changed at END')
 finally:
  sys.argv=oldargv
  try:byte.__exit__(*sys.exc_info())
  finally:write(receipt/'BYTE_SESSION_END.json',byte.report())

if __name__=='__main__':main()
