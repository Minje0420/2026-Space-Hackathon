"""Read-only pipeline auditor: unchanged row/scoring logic, bounded bank checks.

The original producer and historical validator remain unchanged. This module is
report/final validation provenance, never part of an inference profile.
"""
from pathlib import Path
import csv
import numpy as np
import les_pipeline as producer
from les_pipeline import (ROOT,FAMILY,BANK_SCHEMA,record,inside,need,checked_ref,digest_json,
 runtime,grid,method_keys,method_signature,calibrated_signature,final_signature,
 relative,reference,bank_path)

def load_bank(*args,**kwargs):
 """Use the unchanged producer helper; never weaken its full input checks."""
 return producer.load_bank(*args,**kwargs)


def validate_wave(directory,facts,project=ROOT):
 """Recompute CSV scoring and verify actual model/profile/source/journal proofs."""
 directory=Path(directory).resolve();project=Path(project).resolve();manifest_path=directory/'run_manifest.json'
 before=record(manifest_path);manifest=runtime.read_json(manifest_path)
 need(manifest.get('schema')==grid.MANIFEST_SCHEMA and manifest.get('status')=='complete' and manifest.get('family')==FAMILY,'Invalid pipeline wave')
 need(manifest['input_binding']==facts.binding and manifest['samples']==len(facts),'Pipeline wave changed full-N/order/role')
 actual={p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file() and p!=manifest_path}
 need(actual==set(manifest['files']),'Pipeline member inventory differs')
 for name,expected in manifest['files'].items():need(record(inside(directory,name))==expected,'Pipeline member changed')
 document=runtime.read_json(directory/'results.json');profile_ref=document['profile'];registered=runtime.read_json(checked_ref(profile_ref,project))
 profile=registered['profile'];profile_sha=digest_json(profile)
 need(registered['profile_sha256']==profile_sha==manifest['pipeline_profile_sha256']==document['pipeline_profile_sha256'],'Pipeline profile fingerprint differs')
 need(document['input_binding']==facts.binding and document['family']==FAMILY,'Result cohort differs')
 need(manifest['source_files']==profile['source_files'],'Manifest source inventory differs from its actual pipeline profile')
 checked_ref(profile['spec'],project)
 for name,expected in profile['source_files'].items():need(record(inside(directory,'source_snapshot/'+name))==expected,'Pipeline source snapshot differs')
 need(profile['source_files']['src/plume_wind/v3.py']['sha256']=='e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382','Pipeline scoring source changed')
 for info in profile['models'].values():
  if info is None:continue
  path=inside(project,info['path']);need(record(path)['sha256']==info['sha256'],'Used pipeline model changed')
  if info.get('completion_sha256'):need(record(path.parent/'completion.json')['sha256']==info['completion_sha256'],'Used pipeline completion changed')
 with (directory/'detections.npy').open('rb') as stream:detected=np.load(stream,allow_pickle=False)
 need(detected.shape==(len(facts),) and detected.dtype==np.bool_,'Truncated detector decisions')
 rows=document['records'];need(rows and len({row['key'] for row in rows})==len(rows),'Empty or duplicate pipeline methods')
 bank=document['calibration_bank'];items=[];empty=facts.name in runtime.EMPTY_SPLITS
 if bank is not None:need(bank['schema']==BANK_SCHEMA and bank['fit_split']=='les_cal_rb' and bank['samples']==300 and bank['pipeline_profile_sha256']==profile_sha,'Invalid calibration lineage')
 verified_bank=None;held_bank_path=None;held_bank_record=None
 if any(grid.corrected(row['key']) for row in rows):
  held_bank_path=bank_path(profile_sha,project)
  held_bank_record=record(held_bank_path)
  verified_bank=load_bank(profile_sha,project)
  need(verified_bank is not None and record(held_bank_path)==held_bank_record,'Current scalar bank changed during full verification')
 for row in rows:
  key=row['key'];raw=grid.raw_key(key);need(raw in method_keys(profile),'Unlisted pipeline method')
  signature=method_signature(raw,profile_sha,profile['diagnostic_only']);cal_sha=None
  if grid.corrected(key):
   need(bank is not None and raw in bank['entries'],'Missing used scalar')
   entry=bank['entries'][raw];need(entry['raw_method_sha256']==digest_json(signature),'Used coefficient has another raw method')
   signature=calibrated_signature(key,signature,entry);cal_sha=digest_json(entry)
   need(record(held_bank_path)==held_bank_record,'Current scalar bank changed during row validation')
   current=verified_bank
   need(current is not None and current['binding']==bank['binding'] and current['entries'].get(raw)==entry,'Used calibration entry changed')
  need(row['method_signature']==signature and row['method_binding_sha256']==digest_json(signature) and row['calibration_entry_sha256']==cal_sha,'Method lineage changed')
  need(row['calibration_applied']==(cal_sha is not None),'Calibration application flag differs')
  need(row['diagnostic_only']==profile['diagnostic_only'],'Oracle lineage hidden')
  with inside(directory,row['prediction_csv']).open(newline='') as stream:predictions=list(csv.DictReader(stream))
  need(len(predictions)==len(facts) and [int(p['index']) for p in predictions]==list(range(len(facts))),'Prediction population/order differs')
  values=np.asarray([float(p['emission_estimate_kgph']) for p in predictions],dtype=np.float64)
  need(all(float(p['gsd_m'])==float(facts.meta[i]['gsd_m']) for i,p in enumerate(predictions)),'Prediction sensor pixel sizes changed')
  if empty:
   expected=runtime.make_empty_record(key,detected if profile['input_pipeline']['detection_enabled'] else None,facts,values)
   need(all(row[name]==expected[name] for name in ('all','per_pixel_size','positive_q_success_applicable')),'False alarm record cannot be reproduced')
  else:
   need(all(float(p['emission_true_kgph'])==float(facts.truth[i]) and float(p['snr'])==float(facts.meta[i]['snr']) for i,p in enumerate(predictions)),'Prediction truth labels/noise regimes changed')
   expected=runtime.make_record(key,values,facts)
   need(row['subsets']==expected['subsets'] and row['per_pixel_size']==runtime.per_pixel_size(values,facts),'Original full-N scoring cannot be reproduced')
  eligible=not empty and facts.binding['role']=='val' and not profile['diagnostic_only']
  need(row['eligible_for_selection']==eligible,'Pipeline selection eligibility differs')
  if runtime.protected(facts.name):
   need(document['final'] is True and document['only']==key and len(rows)==1 and not profile['diagnostic_only'],'Protected pipeline contains an unsealed/extra method')
   operation=document['final_operation'];marker=runtime.read_json(inside(project,operation['marker_path']))
   need(marker['status']=='complete' and marker['signature']==final_signature(key,facts.binding,row['method_binding_sha256'],cal_sha),'Final pipeline journal differs')
   seal=runtime.read_json(project/'outputs/les/selection_seal.json');allowed=seal['allowed_final_operations'][operation['operation_id']]
   need(marker['selection_seal_sha256']==record(project/'outputs/les/selection_seal.json')['sha256'] and allowed['signature_sha256']==digest_json(marker['signature']),'Final pipeline operation was not preauthorized')
   for path in [manifest_path,*[directory/name for name in manifest['files']]]:
    need(marker['evidence'].get(relative(path,project))==record(path),'Final pipeline journal omitted an output')
  method={'family':FAMILY,'key':key,'profile':profile_ref,'spec':profile['spec'],'pipeline_profile_sha256':profile_sha,
   'method_signature':signature,'method_binding_sha256':digest_json(signature),'calibration_entry_sha256':cal_sha}
  items.append({'split':facts.name,'stage':manifest['stage'],'mask_stage':manifest.get('mask_stage'),'eligible':eligible,
   'record':row,'reference':{'wave':relative(directory,project),'file':'results.json','key':key,**reference(directory/'results.json',project)},'input_binding':facts.binding,
   'family':FAMILY,'method':method})
 if held_bank_path is not None:
  need(record(held_bank_path)==held_bank_record,'Current scalar bank changed before terminal verification')
  terminal_bank=load_bank(profile_sha,project)
  need(record(held_bank_path)==held_bank_record and terminal_bank==verified_bank,'Current scalar bank or frozen CAL changed during terminal verification')
 runtime.assert_held(facts.held)
 runtime.assert_held({str(inside(directory,name)):expected for name,expected in manifest['files'].items()})
 need(record(manifest_path)==before,'Pipeline wave changed during verification')
 return items


VALIDATION_SOURCE_FILES=('scripts/les_report.py','scripts/les_pipeline_validation.py',
 'scripts/les_pipeline.py','scripts/les_runtime.py','scripts/les_grid.py',
 'scripts/verify_les_inputs.py','scripts/verify_v3_inputs.py','scripts/v3_velocity.py',
 'src/plume_wind/v3.py')

def validation_source_files(project=ROOT):
 """Actual auditor/helper source identity, separate from original producer refs."""
 return {name:record(inside(project,name)) for name in VALIDATION_SOURCE_FILES}

