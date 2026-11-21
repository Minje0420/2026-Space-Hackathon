"""Actual own17 fullCAL300 graph qualification against existing Gold; fit=False."""
from pathlib import Path
import hashlib,json,os,sys,traceback
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control'
sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import les_own8_cal_parity_v1 as accepted_compare
import les_immutable_own8_verifier_entry_v2 as own_scope
import les_final_guarded_user_v2 as shared
import les_selected_b1_graph_runtime_v1 as graph
from readonly_input_verification_v1 import write

SPEC=P/'configs/les_pipeline/own_reference_raw_CAL_v1/m3_s17_gated_reference_raw.json'
GOLD=P/'outputs/les/results/own_reference_raw_CAL_policy_v1/seed17/original'
OUT=P/'outputs/les/results/selected_graph_own17_CAL_qualification_v1'
RECEIPT=C/'SELECTED_GRAPH_OWN17_CAL_QUAL_actual_v1'
SPEC_SHA='733e79806d4dd2fdfc8b131ed00fccffbf094b287cf38126f7ee07dcabed1baf'
PROFILE_SHA='0d4fa27c73c954a91239c5a6120d6e93dbe70b018c78fd182e65c4e3f3ca6ad3'
BANK_SHA='9ccbaf78f7db0e71ff0629e442961f38ffcdc0f44a5aceec4046ec8367f7dd35'
def need(ok,message):
    if not ok:raise RuntimeError(message)
def read(p):return json.loads(Path(p).read_text())
def sha(p):
    with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(p):return {'path':str(p),'sha256':sha(p),'bytes':Path(p).stat().st_size}

def main():
    job=os.environ.get('PLUME_WIND_LES_JOB_ID');need(job,'Original registered pool job required')
    job_record=read(C/'gpu_jobs'/job/'job.json');pool=read(job_record['pool_authority']['path'])
    authority=pool['requests'][job];need(sha(authority['path'])==authority['sha256'],'Actual request changed')
    q=read(authority['path']);need(q['approved']is True and q['kind']=='evaluation'and q['training']is False,'Actual evaluation authority required')
    need(sha(SPEC)==SPEC_SHA and not OUT.exists()and not(RECEIPT/'START.json').exists(),'Exact spec and fresh attempt required')
    gold=read(GOLD/'results.json');need(gold['pipeline_profile_sha256']==PROFILE_SHA and len(gold['records'])==1280,'Existing complete Gold required')
    bank=producer.bank_path(PROFILE_SHA,P);need(sha(bank)==BANK_SHA,'Existing own CAL bank changed')
    need(sha(C/'OWN8_CAL_PARITY_SEED17_READY_v1.json')=='8e4c4dd62d41048fafeffe822cb2da7679d7311b08baeedcf80e0c22fc2b3ddf','Actual own17 CAL readiness changed')
    RECEIPT.mkdir(parents=True,exist_ok=True)
    write(RECEIPT/'START.json',{'pid':os.getpid(),'request':authority,'spec':ref(SPEC),'Gold':ref(GOLD/'run_manifest.json'),
        'profile_sha256':PROFILE_SHA,'bank':ref(bank),'full_N':300,'fit':False,'new_control_run':False,'training_VAL_protected':False})
    context=None;graph_END=None
    try:
        # Accepted public metadata scope authenticates exact c6/8 actual normal
        # cache ENDs/manifests/ownM1 and original66+own32 permission entries.
        whitelist=own_scope.scope(Path(__file__).resolve(),sha(Path(__file__)))
        binding=graph.execution_binding(P,[gold['profile']])
        write(RECEIPT/'EXECUTION_BINDING.json',binding)
        argv=[str(R/'.venv/bin/python'),'-B','-u',str(P/'scripts/les_pipeline.py'),
              '--spec',str(SPEC),'--split','les_cal_rb','--output-dir',str(OUT),
              '--device','cuda','--stage','C','--mask-stage','M3_own17_graph_qualification']
        with shared.verified_input_byte_context(P,whitelist,RECEIPT/'original_input_audit',authority)as context:
            with graph.selected_graph_context(P,binding,authority,argv)as graph_END:
                producer.main(argv[4:])
        need(graph_END['status']=='verified'and graph_END['aliases_restored']and graph_END['instance_forwards_restored'],'Graph original identity/END failed')
        models=graph_END['models'];need(len(models)==6,'Expected actual DN3+RG3 graph instances must be exercised')
        for role,channels,cls in [('denoise',3,'plume_wind.nets.UNet'),('regress',6,'plume_wind.nets.Regressor')]:
            rows=[x for x in models if x['role']==role];need(len(rows)==3,'Expected three actual '+role+' graph instances')
            for item in rows:
                need(item['module_class']==cls and item['graph_captures']==1 and item['actual_copy_replays']>0
                     and item['dummy_zero_warmup_forwards']==3 and item['dummy_zero_capture_forwards']==1
                     and item['actual_warmup_or_capture_inputs']==0 and item['eager_fallback_calls']==0,
                     'Qualification must exercise accepted graph, not an all-eager fallback')
                need(len(item['signatures'])==1 and item['signatures'][0]['inputs'][0]['shape']==[1,channels,128,128],
                     'Actual graph shape differs from proven B1 signature')
        need(sha(bank)==BANK_SHA and read(OUT/'results.json')['pipeline_profile_sha256']==PROFILE_SHA,'Original profile/bank changed')
        result=accepted_compare.compare(GOLD,OUT)
        need(result['samples']==300 and result['methods']==1280 and result['observed_arrays']==2700
             and result['CSV_byte_identical']==1280 and result['maximum_CSV_absolute_difference']==0,
             'Full existing-Gold all1280 CSV byte equality and all2700 fields required')
        write(RECEIPT/'END_VERIFIED.json',{'schema':'plume_wind_selected_graph_own17_CAL_qualification_v1',
              'status':'complete_own17_selected_graph_CAL300_existing_Gold_qualification',
              'result':result,'graph_context':graph_END,'byte_session':context['byte_session'].report(),
              'semantic_END':ref(Path(context['semantic_END']['path'])),'execution_binding':ref(RECEIPT/'EXECUTION_BINDING.json'),
              'original_manifest':ref(GOLD/'run_manifest.json'),'candidate_manifest':ref(OUT/'run_manifest.json'),
              'original_profile_key_bank_unchanged':True,'bank':ref(bank),'fit_calls':0,'new_control_forward':False,
              'graph_models_exercised':6,'M1_RAFT_VEL_legacy_graphs':0,'VAL_TVAL_bridge_still_required':True,
              'protected_or_winner_activation':False})
    except BaseException as exc:
        write(RECEIPT/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),
              'graph_context':graph_END,'byte_session':None if context is None else context['byte_session'].report(),'automatic_retry':False})
        raise

if __name__=='__main__':main()
