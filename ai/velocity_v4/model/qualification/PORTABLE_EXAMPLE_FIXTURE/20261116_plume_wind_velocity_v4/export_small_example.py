"""Export one as-run25m validation example and replay mass without neural weights."""
from pathlib import Path
import argparse,csv,hashlib,importlib.util,json,os,sys,time
import numpy as np
import torch

def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--device',default='cuda');a=p.parse_args();r=a.root.resolve()
 assert r.name=='20261116_plume_wind_velocity_v4'
 name='tval2_n200';info=json.loads((r/'data/evaluation'/name/'DATASET.json').read_text())
 assert info['role']=='val'and info['source_origin']=='v4'
 meta=[json.loads(x)for x in(r/info['metadata']).read_text().splitlines()]
 index=next(i for i,row in enumerate(meta)if float(row['gsd_m'])==25.)
 validation=json.loads((r/'stage4/VALIDATION_COMPLETE.json').read_text())
 assert validation['N_sets']==11 and validation['CSV_recount_verified']is True
 result=json.loads((r/'stage4/results'/name/'RESULTS.json').read_text())
 assert result['FP32']is True and result['source_role']=='val'and len(result['records'])==16
 capture=json.loads((r/'example_preparation/CAPTURE.json').read_text())
 assert capture['complete']is True and capture['dataset']==name and capture['role']=='val'and capture['index']==index and capture['gsd_m']==25
 assert capture['batch_size']==8 and capture['batch_begin']==index//8*8 and capture['batch_stop']==min(index//8*8+8,len(meta))
 assert capture['checkpoint_sources']==result['checkpoint_sources']and not capture['test_data']
 cache=(r/capture['capture']).resolve();assert cache.is_relative_to(r/'example_preparation')
 with np.load(cache,allow_pickle=False)as saved:maps={key:np.array(saved[key],copy=True)for key in saved.files}
 required={'prepared_gate','prepared_detected','prepared_area','prepared_gated','prepared_mass_general','prepared_source','prepared_gsd',
  'mass_emission_config_json','mass_scalar_factors_json',*[f'predicted_velocity_seed{s}'for s in(7,17,27)]}
 assert required<=set(maps)and float(maps['gsd_m'])==25.
 factors=json.loads(str(maps['mass_scalar_factors_json'].item()))
 records=[{'seed':x['seed'],'source_checkpoint':x['checkpoint'],'sha256':x['sha256'],'optimizer_steps':x['optimizer_steps']}for x in capture['checkpoint_sources']]
 assert{row['seed']for row in records}=={7,17,27}and all(row['optimizer_steps']>=20000 for row in records)
 out=r/'example';out.mkdir(exist_ok=False)
 predictions=[]
 for method,record in result['records'].items():
  with(r/'stage4/results'/name/record['prediction_csv']).open(newline='')as stream:
   row=list(csv.DictReader(stream))[index];assert int(row['index'])==index
   predictions.append({'method':method,**row})
 with(out/'predictions.csv').open('x',newline='',encoding='utf-8')as stream:
  writer=csv.DictWriter(stream,fieldnames=list(predictions[0]));writer.writeheader();writer.writerows(predictions)
 with(out/'complete_25m_example.npz').open('xb')as stream:np.savez_compressed(stream,**maps)
 (out/'metadata.json').write_text(json.dumps({'set':name,'index':index,'selection_rule':capture['selection_rule'],'metadata':meta[index],
  'models':records,'units':{'noisy':'ppm*m','clean':'ppm*m','column':'kg/m2','velocity':'east/north m/s at middle frame','gsd_m':'m/pixel','dt_s':'seconds'},
  'mass_replay':{'capture_source':capture['capture'],'prepared_from':capture['prepared_from'],'batch_begin':capture['batch_begin'],'batch_stop':capture['batch_stop'],
   'scalar_factors':factors,'production_functions':['model/evaluate_stage4.py:new_emission_predictions','interval/scripts/gpu_mass.py:emissions','model/emission_paths.py:observed_bulk_velocity,direct_flux'],
   'neural_inference_during_export':False,'old_helper_weights_required_for_replay':False,'true_arrays_used_for_mass':False,'one_npz_only':True},
  'source_role':'val','simulation_only':True,'parallax_modelled':False,'registration_error_modelled':False,'satellite_performance':False},indent=2)+'\n')
 for filename in('replay_mass_paths.py','README_KO.txt'):
  (out/filename).write_text((r/'example_templates'/filename).read_text(encoding='utf-8'),encoding='utf-8')
 spec=importlib.util.spec_from_file_location('exported_mass_replay',out/'replay_mass_paths.py');helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
 device=torch.device(a.device);physical=None
 if device.type=='cuda':
  physical=str(torch.cuda.get_device_properties(device).uuid)
  if not physical.startswith('GPU-'):physical='GPU-'+physical
 def event(kind):
  if physical:
   with(r/'control/gpu_jobs.jsonl').open('a')as stream:stream.write(json.dumps({'event':kind,'time_unix':time.time(),'pid':os.getpid(),'stage':'eval','device':physical,'job_id':'small_complete_example_mass_replay'})+'\n')
 event('start')
 try:replayed=helper.replay(r,out/'complete_25m_example.npz',out/'predictions.csv',device=a.device)
 finally:event('end')
 with(out/'replayed_mass_paths.csv').open('x',newline='',encoding='utf-8')as stream:
  writer=csv.DictWriter(stream,fieldnames=list(replayed[0]));writer.writeheader();writer.writerows(replayed)
 (out/'MASS_REPLAY_VERIFIED.json').write_text(json.dumps({'passed':True,'method_rows':len(replayed),'device':a.device,'neural_weights_loaded_for_replay':False,
  'true_arrays_used_for_mass':False,'all7_flags_and_no_output_patterns_identical':True,
  'maximum_finite_relative_difference':max((x['relative_difference']for x in replayed if x['relative_difference']is not None),default=None)},indent=2)+'\n')
 files={}
 for path in sorted(out.iterdir()):
  with path.open('rb')as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
  files[str(path.relative_to(r))]={'sha256':digest,'bytes':path.stat().st_size}
 (out/'COMPLETE.json').write_text(json.dumps({'complete':True,'dataset':name,'index':index,'gsd_m':25,'one_small_example_only':True,'files':files,'models':records,'no_test_data':True,
  'new_mass_replay_without_old_helper_weights':True,'as_run_capture':True,'neural_inference_during_export':False,
  'mass_replay_proof':'example/MASS_REPLAY_VERIFIED.json'},indent=2)+'\n')
 print(json.dumps({'complete':True,'example':str(out),'index':index,'gsd_m':25,'as_run_capture':True}))

if __name__=='__main__':main()
