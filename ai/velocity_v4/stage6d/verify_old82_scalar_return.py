"""One independent recount of already-completed OLD82 scalar results.

Standard library only. No array/model reads, NN, GPU, scientific evaluation,
calibration, selection, server queries, or mutation of any existing artifact.
Original OLD82 JSON stores all + five pixel groups, not the Stage4 four subsets.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import sys
import time

TOL=(10,15,20,25,30,40,50)
GSD=('2.5','5','10','25','32.5')
SOURCES=('stageD','sealed_target','sealed_general')
VARIANTS=('old','new_original','new_recalibrated','selected')
METHODS=tuple(source+'_'+variant for source in SOURCES for variant in VARIANTS)
HEADER=['index','gsd_m','emission_true_kgph',*METHODS,
 *[source+'_select_new' for source in SOURCES],*[source+'_noise_hat' for source in SOURCES]]
INTERVALS=(2,4,6,8,12,16,20,24,30,40,50)
EXPECTED={'les_val_rb',*[f'les_tval_rb_n{n:03d}'for n in(25,50,100,200)]}
EXPECTED|={f'les_dt{arm}_{family}_{level}_i{interval:02d}'for interval in INTERVALS
 for arm,family,level in [('A','val_rb','base'),*[('A','tval_rb',f'n{n:03d}')for n in(25,50,100,200)],*[('B','tval_rb',f'r{n:03d}')for n in(50,200)]]}
CAL_FILES={source+suffix for source in SOURCES for suffix in('.json','_calibration_results.json')}
RECEIPT='stage6d/OLD82_SCALAR_RETURN_VERIFIED_20261117.json'
CAL_AGGREGATE='485e03724b036593106fac5973d09de3b54755dde49ba5318cf7805e4a91038d'
MASS_AGGREGATE='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'


def need(value,message):
 if not value:raise ValueError(message)


def sha(raw):return hashlib.sha256(raw).hexdigest()
def f32(value):return struct.unpack('f',struct.pack('f',value))[0]
def same(left,right):return left==right or(math.isnan(left)and math.isnan(right))
def counter():return{'n':0,'reported':0,'no_output':0,'success':{str(k):0 for k in TOL}}


def recount(raw,label):
 """Use the source writer's FP32-rounded truth and FP64 success arithmetic."""
 reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig'),newline=''))
 need(reader.fieldnames==HEADER,label+': original OLD82 CSV header differs')
 result={m:{group:counter()for group in('all',*GSD)}for m in METHODS}
 raw_truth_success={m:{group:{str(k):0 for k in TOL}for group in('all',*GSD)}for m in METHODS}
 chosen={source:0 for source in SOURCES};rows=0
 for index,row in enumerate(reader):
  need(None not in row and all(value is not None for value in row.values()),label+': malformed CSV row')
  need(int(row['index'])==index,label+': dense row index/order differs')
  gsd=float(row['gsd_m']);group=f'{gsd:g}';need(group in GSD,label+': unexpected pixel size')
  original_truth=float(row['emission_true_kgph']);truth=f32(original_truth)
  need(math.isfinite(original_truth)and original_truth>0 and math.isfinite(truth)and truth>0,label+': invalid scalar emission truth')
  values={m:float(row[m])for m in METHODS}
  for source in SOURCES:
   route=int(row[source+'_select_new']);need(route in(0,1),label+': nonbinary recorded route')
   chosen[source]+=route
   expected=values[source+('_new_recalibrated'if route else'_old')]
   need(same(values[source+'_selected'],expected),label+': saved selected output disagrees with saved route')
  for method,prediction in values.items():
   error=abs(prediction-truth)/truth;original_error=abs(prediction-original_truth)/original_truth
   finite=math.isfinite(error)
   for subset in('all',group):
    record=result[method][subset];record['n']+=1;record['reported']+=int(finite);record['no_output']+=int(not finite)
    for k in TOL:
     record['success'][str(k)]+=int(error<=k/100)
     raw_truth_success[method][subset][str(k)]+=int(original_error<=k/100)
  rows+=1
 return result,chosen,rows,raw_truth_success


def compare(stored,recounted,label):
 need(set(stored)==set(METHODS),label+': original twelve method surface differs')
 scalar_checks=0;no_output_total=0;explicit_no_output_fields=0
 for method in METHODS:
  source=stored[method]
  need(set(source)=={'all','per_pixel_size'}and set(source['per_pixel_size'])==set(GSD),label+': original all/five-pixel JSON schema differs')
  for group in('all',*GSD):
   actual=recounted[method][group];expected=source['all']if group=='all'else source['per_pixel_size'][group]
   for key in('n','reported','success'):
    need(expected[key]==actual[key],label+'/'+method+'/'+group+': scalar CSV/JSON '+key+' differs')
   need(actual['n']-actual['reported']==actual['no_output'],label+': implicit no-output denominator differs')
   if'no_output'in expected:
    need(expected['no_output']==actual['no_output'],label+': explicit no-output differs');explicit_no_output_fields+=1
   scalar_checks+=2+len(TOL)
  no_output_total+=recounted[method]['all']['no_output']
 return scalar_checks,no_output_total,explicit_no_output_fields


def synthetic_qualification():
 rows=[]
 for index,(gsd,q)in enumerate(((25.,100.000003),(5.,50.))):
  row={'index':index,'gsd_m':gsd,'emission_true_kgph':q}
  for source in SOURCES:
   row.update({source+'_old':100. if index==0 else math.nan,
    source+'_new_original':120. if index==0 else 50.,source+'_new_recalibrated':90. if index==0 else 50.,
    source+'_selected':90. if index==0 else math.nan,source+'_select_new':int(index==0),source+'_noise_hat':100.})
  rows.append(row)
 stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=HEADER);writer.writeheader();writer.writerows(rows)
 raw=stream.getvalue().encode();counts,chosen,n,original=recount(raw,'synthetic')
 need(n==2 and chosen=={source:1 for source in SOURCES},'Synthetic scalar population/route failed')
 stored={method:{'all':{key:value for key,value in counts[method]['all'].items()if key!='no_output'},
  'per_pixel_size':{group:{key:value for key,value in counts[method][group].items()if key!='no_output'}for group in GSD}}for method in METHODS}
 checks,missed,explicit=compare(stored,counts,'synthetic')
 need(checks==648 and missed==6 and explicit==0,'Synthetic no-output/count coverage failed')
 need(counts['stageD_selected']['25']['success']['10']==1 and counts['stageD_selected']['all']['n']==2,'Synthetic inclusive7/25m failure denominator failed')
 import copy
 corrupt=copy.deepcopy(stored);corrupt['stageD_old']['all']['reported']=2
 try:compare(corrupt,counts,'synthetic corruption')
 except ValueError:pass
 else:raise AssertionError('Corrupt reported denominator accepted')
 corrupt=copy.deepcopy(stored);corrupt['stageD_old']['per_pixel_size']['25']['success']['10']=0
 try:compare(corrupt,counts,'synthetic corruption')
 except ValueError:pass
 else:raise AssertionError('Corrupt pixel/tolerance accepted')
 need(original['stageD_selected']['25']['10']!=counts['stageD_selected']['25']['success']['10'],'Synthetic source FP32-truth precision distinction absent')
 return{'passed':True,'in_memory_CSV_only':True,'rows':2,'methods':12,'groups':6,'scalar_JSON_fields_compared':checks,'NaN_failure_denominator_checked':True,
  'source_FP32_truth_rounding_checked':True,'corrupt_denominator_and_pixel_success_rejected':True,'arrays_or_NN_or_GPU':False}


def verify(root):
 root=Path(root).resolve();base=root/'stage6d';need(root.name=='20261116_plume_wind_velocity_v4','Only own v4 project allowed')
 output=root/RECEIPT;need(not output.exists(),'One-time scalar proof already exists; do not recount again')
 qualification=synthetic_qualification();opened=[]
 def read(relative):
  path=(root/relative).resolve();need(path.is_relative_to(base),'Verifier refuses outside Stage6d path')
  need(path.suffix.lower()in('.json','.csv','.py','.md'),'Verifier refuses non-scalar/model/array payload')
  raw=path.read_bytes();opened.append({'path':relative,'bytes':len(raw),'sha256':sha(raw)});return raw
 def doc(relative):return json.loads(read(relative).decode('utf-8-sig'))
 frozen=doc('stage6d/calibration/FROZEN_CONFIG_HASHES.json');returned=doc('stage6d/RETURN_VERIFIED.json');cal=doc('stage6d/calibration/CALIBRATION_COMPLETE.json')
 need(set(frozen['files'])==CAL_FILES and frozen['selection_roles']==['cal'],'Original six-calibration freeze scope differs')
 aggregate=sha(json.dumps(frozen['files'],sort_keys=True,separators=(',',':')).encode())
 need(aggregate==frozen['aggregate_sha256']==returned['calibration_aggregate_sha256']==cal['aggregate_sha256']==CAL_AGGREGATE,'Original calibration aggregate differs')
 need(cal['mass_package_aggregate_sha256']==frozen['mass_package_aggregate_sha256']==MASS_AGGREGATE and cal['calibration_only']is True and cal['mass_v1_unchanged']is True,'Original frozen mass/cal-only policy differs')
 actual_cal=[]
 for name,binding in sorted(frozen['files'].items()):
  raw=read('stage6d/calibration/'+name);need(sha(raw)==binding['sha256']and len(raw)==binding['bytes'],'Actual calibration JSON bytes/SHA differ: '+name)
  json.loads(raw.decode('utf-8-sig'));actual_cal.append({'path':'stage6d/calibration/'+name,**binding})
 need(returned['hashes_passed']is True and returned['reporting_sets']==82 and returned['source_configs']==3 and returned['mass_v1_not_modified']is True and returned['test_or_protected_data_used']is False,'Original return verification scope differs')
 complete=doc('stage6d/REPORTING_COMPLETE.json');source_complete=doc('stage6d/EXISTING_SOURCES_COMPLETE.json')
 need(complete['sets']==82 and complete['no_test_reads']is True and source_complete['status']=='complete'and source_complete['reporting_sets']==82,'Original OLD82 completion scope differs')
 paths=sorted((base/'results').glob('*/results.json'));need({p.parent.name for p in paths}==EXPECTED and len(paths)==82,'Original OLD82 exact set inventory differs')
 total_checks=0;total_no_output=0;explicit_no_output=0;records=[];truth_boundary=[];total_rows=0;scalar_bytes=0
 for path in paths:
  name=path.parent.name;relative='stage6d/results/'+name;stored=doc(relative+'/results.json')
  need(stored['name']==name and stored['role']=='val'and stored['calibration_refit_on_reporting']is False,'Original reporting role/refit differs: '+name)
  raw=read(relative+'/predictions.csv');counts,chosen,n,raw_truth_success=recount(raw,name)
  need(n==stored['n']and chosen==stored['selected_new_counts'],name+': population/recorded route counts differ')
  checks,no_output,explicit=compare(stored['methods'],counts,name)
  for method in METHODS:
   for group in('all',*GSD):
    for k in TOL:
     a=counts[method][group]['success'][str(k)];b=raw_truth_success[method][group][str(k)]
     if a!=b:truth_boundary.append({'set':name,'method':method,'group':group,'tolerance_pct':k,'source_FP32_truth_count':a,'raw_CSV_truth_count':b})
  total_checks+=checks;total_no_output+=no_output;explicit_no_output+=explicit;total_rows+=n;scalar_bytes+=len(raw)
  records.append({'name':name,'n':n,'methods_verified':12,'groups_per_method':6,'scalar_comparisons':checks,'no_output_method_cases':no_output,
   'csv_sha256':sha(raw),'JSON_sha256':opened[-2]['sha256'],'csv_bytes':len(raw)})
 need(total_checks==82*12*6*9,'OLD82 scalar comparison coverage differs')
 for relative in('stage6d/REPORT_KO.md','stage6d/SUMMARY_KO.md','stage6d/common.py','stage6d/evaluate_existing.py','stage6d/verify_return.py'):read(relative)
 source=Path(__file__).read_bytes();need(not any(name in sys.modules for name in('numpy','scipy','torch')),'Forbidden numerical/scientific library imported')
 proof={'schema':'v4_old82_independent_scalar_return_verification_v1','verified':True,'verified_unix':time.time(),
  'purpose':'Independent verification of already-completed returned scalar results; no new scientific evaluation, inference, fitting, model/rule choice or test scoring',
  'verifier':'stage6d/verify_old82_scalar_return.py','verifier_sha256':sha(source),'software_qualification':qualification,
  'old_reporting_sets':82,'general_target_sets':5,'interval_sets':77,'velocity_sources':list(SOURCES),'saved_variants':list(VARIANTS),'method_sets_verified':984,
  'groups_per_method':['all',*GSD],'method_groups_verified':5904,'all7_tolerances_pct':list(TOL),'scalar_JSON_fields_compared':total_checks,
  '25m_separately_verified':True,'CSV_scene_rows':total_rows,'CSV_bytes_read_once':scalar_bytes,'full_denominator_includes_no_output':True,
  'no_output_method_cases':total_no_output,'explicit_JSON_no_output_fields':explicit_no_output,'no_output_verification':'Original JSON records n and reported; independent nonfinite count equals n-reported in every all/pixel group. Absent no_output fields are not invented.',
  'truth_precision':'Source evaluate_existing.py creates default FP32 truth tensor; common.summary promotes to FP64 before errors. CSV truth is rounded to FP32 once, then compared with stored FP64 predictions using inclusive percent/100.',
  'raw_CSV_truth_boundary_differences':truth_boundary,'acceptance_uses_raw_truth_instead_of_source_precision':False,
  'six_calibration_actual_SHA256_verified':actual_cal,'calibration_aggregate_sha256':aggregate,'mass_package_aggregate_sha256':MASS_AGGREGATE,
  'scope_limitations':['Original OLD82 JSON has all and five per_pixel_size groups only. Stage4/newB four subsets are outside this proof; none were created.','Historical return/calibration hash marker is retained unchanged; this separate proof independently rehashes the six already-returned calibration JSONs.'],
  'report_link':'stage6d/REPORT_KO.md','summary_link':'stage6d/SUMMARY_KO.md','original_return_proof':'stage6d/RETURN_VERIFIED.json','per_set_verification':records,'input_bindings':opened,
  'read_only_scientific_inputs':True,'existing_sources_JSON_CSV_configs_changed':False,'arrays_model_weights_opened':False,'numpy_scipy_torch_imported':False,'NN_GPU_executed':False,'server_queried':False,'new17_test_results_read_or_verified':False}
 with output.open('x',encoding='utf-8',newline='\n')as stream:json.dump(proof,stream,indent=2,ensure_ascii=False,allow_nan=False);stream.write('\n')
 return{'verified':True,'receipt':RECEIPT,'receipt_sha256':sha(output.read_bytes()),'verifier_sha256':sha(source),'method_sets_verified':984,'method_groups_verified':5904,'scalar_JSON_fields_compared':total_checks,'no_output_method_cases':total_no_output,'raw_CSV_truth_boundary_differences':len(truth_boundary),'calibration_JSONs_actual_SHA256_verified':len(actual_cal),'server_queried':False,'new17_test_results_read_or_verified':False}


def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path);parser.add_argument('--self-test',action='store_true');args=parser.parse_args()
 try:
  if args.self_test:result=synthetic_qualification()
  else:need(args.root is not None,'Explicit own v4 root required');result=verify(args.root)
  print(json.dumps(result,allow_nan=False))
 except Exception as error:
  print(json.dumps({'verified':False,'error':str(error),'scientific_inputs_modified':False,'arrays_NN_GPU_server_or_new17_tests':False}));raise SystemExit(1)


if __name__=='__main__':main()
