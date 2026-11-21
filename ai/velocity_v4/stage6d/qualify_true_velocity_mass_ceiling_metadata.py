"""PC-only zero-payload fixture for supplemental83-reporting-set closure."""
from pathlib import Path
import ast,builtins,copy,csv,hashlib,importlib.util,io,json,shutil,sys,time

ROOT=Path(__file__).resolve().parents[1]
FILES=['stage6d/true_velocity_mass_ceiling.py','model/report_interval_partB.py','scripts/audit_v4_completion.py','scripts/write_report_v4.py']
for relative in FILES:ast.parse((ROOT/relative).read_text(encoding='utf-8'))
spec=importlib.util.spec_from_file_location('ceiling_metadata_fixture',ROOT/FILES[0]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
sys.path.insert(0,str(ROOT/'scripts'));import audit_v4_completion as audit
assert len(m.expected_names())==len(set(m.expected_names()))==83 and len(m.new_interval_names())==77
fixture=(ROOT/'stage6d/ceiling_metadata_fixture_20261117').resolve()
assert fixture.parent==(ROOT/'stage6d').resolve()and fixture.name=='ceiling_metadata_fixture_20261117'
fixture.mkdir(exist_ok=True)
def put(path,obj):
 path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(obj)+'\n',encoding='utf-8')
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
proof={'schema':'v4_true_velocity_mass_ceiling_metadata_qualification_v1','time_unix':time.time(),'syntax_pass':True,
 'synthetic_metadata_only':True,'actual_validation_test_or_model_payloads_read':False,'GPU_started':False}
original_io,original_builtin=io.open,builtins.open
try:
 put(fixture/'data/LES_SOURCES.json',{'sources':[{'run_id':'synthetic_val_s1','role':'val','origin':'v4','accepted':True}]})
 interval=[];docs={}
 for name in m.expected_names():
  dataset=('data/evaluation/'if name in m.VALIDATION_NAMES else'interval/partB/sets/')+name
  folder=fixture/dataset;folder.mkdir(parents=True,exist_ok=True)
  row={'index':0,'les_run_id':'synthetic_val_s1','les_role':'val','evaluation_role':'val','gsd_m':25.,'snr':4.,'emission_mean_kgph':150.,'frame_times_s':[0.,20.,40.],'source_row':64.,'source_col':64.}
  meta=folder/'metadata.jsonl';meta.write_text(json.dumps(row)+'\n',encoding='utf-8')
  arrays={};bindings={}
  for key in('noisy','velocity'):
   path=folder/(key+'.npy');path.touch();relative=path.relative_to(fixture).as_posix();arrays[key]=relative;bindings[relative]={'sha256':'0'*64,'bytes':0}
  relative=meta.relative_to(fixture).as_posix();bindings[relative]={'sha256':digest(meta),'bytes':meta.stat().st_size}
  info={'schema':'plume_wind_velocity_v4_frozen_dataset_v1','name':name,'role':'val','source_origin':'v4','samples':1,'choice_eligible':False,'training_eligible':False,'arrays':arrays,'metadata':relative,'files':bindings}
  put(folder/'DATASET.json',info);put(folder/'FROZEN_HASHES.json',{'frozen_before_scoring':True,'files':bindings});docs[name]=(dataset,info,row)
  if name not in m.VALIDATION_NAMES:interval.append({'name':name,'source_variant':'new','dataset':dataset})
 put(fixture/'interval/partB/ALL_SETS.json',{'total_sets':154,'sets':interval})
 source=fixture/'stage6d/true_velocity_mass_ceiling.py';source.parent.mkdir(parents=True);source.write_bytes((ROOT/FILES[0]).read_bytes())
 payload_open_attempts=[]
 def guarded(original):
  def opened(file,*args,**kwargs):
   if isinstance(file,(str,bytes,Path))and Path(file).suffix.lower()in('.npy','.npz','.pt','.pth'):
    payload_open_attempts.append(str(file));raise AssertionError('Payload opened by metadata fixture')
   return original(file,*args,**kwargs)
  return opened
 io.open,builtins.open=guarded(original_io),guarded(original_builtin)
 prepared=m.prepare(fixture,'all-new-reporting');assert len(prepared)==83
 proof['exact6plus77_provider_contract_pass']=True
 for field,value in [('role','test'),('choice_eligible',True)]:
  bad=copy.deepcopy(docs['val2'][1]);bad[field]=value;put(fixture/'data/evaluation/val2/DATASET.json',bad)
  try:m.prepare(fixture,'all-new-reporting');raise AssertionError('Forbidden metadata accepted')
  except ValueError:pass
  put(fixture/'data/evaluation/val2/DATASET.json',docs['val2'][1])
 proof.update(test_role_rejected_before_payload_open=True,choice_eligible_input_rejected=True)
 output=fixture/'stage6d/true_velocity_ceiling'
 def count(n):return{'n':n,'reported':n,'no_output':0,'success':{str(k):n for k in m.TOL}}
 for p in prepared:
  name=p['name'];folder=output/'per_set'/name;folder.mkdir(parents=True)
  with(folder/'predictions.csv').open('w',newline='',encoding='utf-8')as stream:
   writer=csv.writer(stream);writer.writerow(['index','gsd_m','snr','emission_true_kgph','emission_estimate_kgph','relative_error']);writer.writerow([0,25.,4.,150.,150.,0.])
  record={'method':m.METHOD,'subsets':{k:count(1)for k in('all','gsd_ge10','snr_ge4','gsd_ge10_snr_ge4')},'per_pixel_size':{g:count(int(g=='25'))for g in('2.5','5','10','25','32.5')},'prediction_csv':'predictions.csv','diagnostic_only':True,'selection_eligible':False,'calibration_refit':False}
  put(folder/'results.json',{'schema':'v4_true_velocity_frozen_mass_reporting_result_v1','complete':True,'name':name,'dataset':p['dataset'],'role':'val','source_origin':'v4','n':1,
   'descriptor_sha256':p['descriptor_sha256'],'metadata_binding':p['metadata_binding'],'array_bindings':p['array_bindings'],'mass_package_aggregate_sha256':m.PACKAGE_SHA,'script_sha256':digest(source),
   'FP32_inputs':True,'FP64_emission_scoring':True,'no_NN_weights_loaded':True,'selection_eligible':False,'calibration_refit':False,'protected_test_data_read':False,'record':record})
 summaries=m.render(fixture,output,m.expected_names())
 put(output/'COMPLETE.json',{'schema':'v4_true_velocity_frozen_mass_reporting_complete_v1','complete':True,'reporting_scope':'all-new-reporting','dataset_count':83,'datasets':list(m.expected_names()),
  'mass_package_aggregate_sha256':m.PACKAGE_SHA,'package_manifest_sha256':m.PACKAGE_MANIFEST_SHA,'script_sha256':digest(source),'method':m.METHOD,'records':summaries,'report':'stage6d/true_velocity_ceiling/REPORT_KO.txt',
  'all7_tolerances':list(m.TOL),'25m_separately':True,'no_output_counts_as_failure':True,'selection_eligible':False,'calibration_refit':False,'protected_test_data_read':False,'preregistered_methods_or_seals_changed':False})
 a=audit.Audit(fixture);a.true_velocity_mass_ceiling();assert a.facts['stage6d_true_velocity_ceiling']['complete']is True,a.checks
 proof['all83_scalar_CSV_all7_25m_metadata_gate_pass']=True
 removed=output/'per_set/val2/results.json';saved=removed.read_bytes();removed.unlink()
 a=audit.Audit(fixture);a.true_velocity_mass_ceiling();assert a.facts['stage6d_true_velocity_ceiling']['complete']is False
 removed.write_bytes(saved);proof['missing_one_required_set_rejected']=True
 (output/'per_set/val2/predictions.csv').write_text('index,gsd_m,snr,emission_true_kgph,emission_estimate_kgph,relative_error\n0,25,4,150,0,-1\n',encoding='utf-8')
 a=audit.Audit(fixture);a.true_velocity_mass_ceiling();assert a.facts['stage6d_true_velocity_ceiling']['complete']is False
 proof['wrong_scalar_CSV_success_count_rejected']=True
 assert not payload_open_attempts and'torch'not in sys.modules
 proof.update(zero_array_or_model_payload_opens=True,torch_not_imported=True)
finally:
 io.open,builtins.open=original_io,original_builtin
 assert fixture.parent==(ROOT/'stage6d').resolve()and fixture.name=='ceiling_metadata_fixture_20261117'
 shutil.rmtree(fixture)
proof['source_sha256']={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest()for p in FILES}
put(ROOT/'stage6d/TRUE_VELOCITY_CEILING_SOFTWARE_QUALIFICATION_20261117.json',proof)
print(json.dumps(proof))
