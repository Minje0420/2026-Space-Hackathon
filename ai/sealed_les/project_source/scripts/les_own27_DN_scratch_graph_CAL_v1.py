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

SPEC=P/'configs/les_pipeline/own_c16_CAL_v1/m3_s27_gated_reference_DN_scratch.json'
GOLD=P/'outputs/les/results/own_c16_CAL_banks_v1/m3_s27_gated_reference_DN_scratch'
OUT=P/'outputs/les/results/own_DN_scratch_graph_CAL_v1/m3_s27'
RECEIPT=C/'OWN_DN_SCRATCH_GRAPH_CAL_actual_v1/seed27/proof'
SPEC_SHA='11b4e692986201d31fb057f4e71ff45dbb73bacc7f2a63715b506be543ed0bc9'
PROFILE_SHA='e967dd3c724ffa7f047dc4841828c26d13be19eb4cf0e8d4b644c94f9f25fc17'
BANK_SHA='94c3f58086ceab6cd3f74c60b6d3822da17b9b73acff0dc49ae2800c1bde2835'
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
    need(sha(C/'OWN8_CAL_PARITY_MAP_v2.json')=='a95f7006e970c0ec5f42c9cbf5041c4b564ea100dcd2a23f753d321943985220','Actual own17 CAL readiness changed')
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
        models=graph_END['models'];need(len(models)==7,'Expected actual DN3+RG3 graph instances must be exercised')
        for role,channels,cls in [('denoise',3,'plume_wind.nets.UNet'),('regress',6,'plume_wind.nets.Regressor')]:
            rows=[x for x in models if x['role']==role];need(len(rows)==(4 if role=='denoise' else 3),'Expected flowDN plus DN3/RG3 graph instances')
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
        write(RECEIPT/'END_VERIFIED.json',{'schema':'plume_wind_own_DN_scratch_graph_CAL_qualification_v1',
              'status':'complete_own27_DN_scratch_graph_CAL300_existing_Gold_qualification',
              'result':result,'graph_context':graph_END,'byte_session':context['byte_session'].report(),
              'semantic_END':ref(Path(context['semantic_END']['path'])),'execution_binding':ref(RECEIPT/'EXECUTION_BINDING.json'),
              'original_manifest':ref(GOLD/'run_manifest.json'),'candidate_manifest':ref(OUT/'run_manifest.json'),
              'original_profile_key_bank_unchanged':True,'bank':ref(bank),'fit_calls':0,'new_control_forward':False,
              'graph_models_exercised':7,'M1_RAFT_VEL_legacy_graphs':0,'VAL_TVAL_bridge_still_required':True,
              'protected_or_winner_activation':False})
    except BaseException as exc:
        write(RECEIPT/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),
              'graph_context':graph_END,'byte_session':None if context is None else context['byte_session'].report(),'automatic_retry':False})
        raise

if __name__=='__main__':main()
