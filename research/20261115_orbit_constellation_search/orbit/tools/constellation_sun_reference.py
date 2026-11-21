"""Explicit25/20degree reference only; never a searchcandidate orheadline."""
from pathlib import Path
from datetime import datetime,timezone
from copy import deepcopy
import argparse,json,math,os,sys,time
import numpy as np
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import access_job,assemble_case,read_windows,sha,write_json
from constellation_case_engine import frozen,source_sites,write_study_csv
from constellation_metrics import analyze_constellation
from proposal_metrics import analyze_period
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash,contract_hash

def containment(baseline,relaxed,tolerance_s=.002):
 bykey={}
 for w in relaxed:bykey.setdefault((w['satellite_id'],w['facility_id']),[]).append(w)
 missed=[]
 for w in baseline:
  if not any(v['start_s']<=w['start_s']+tolerance_s and v['end_s']>=w['end_s']-tolerance_s for v in bykey.get((w['satellite_id'],w['facility_id']),[])):missed.append(w['window_id'])
 return {'status':'passed' if not missed else 'failed','tested_baseline_windows':len(baseline),'not_contained':missed,
  'tolerance_s':tolerance_s,'scope':'Rawaccess timecontainment; mergedP/passcount neednotmonotonicallyincrease whennewwindowsbridgegroups.'}

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--output',required=True);a=p.parse_args()
 root=Path(a.root).resolve();out=Path(a.output).resolve();frozen(root)
 if not out.is_relative_to(root) or out.exists():raise ValueError('FreshNEWreferenceonlyoutputrequired')
 reference=json.loads((root/'control/SEARCH_REFERENCES_NOMINAL.json').read_text());case=next(c for c in reference['cases'] if c['candidate_class']=='A_original')
 source_path=Path(case['request_path']);source=json.loads(source_path.read_text());folder=Path(case['folder']);receipt=json.loads((folder/'GEOMETRY_COMPLETED.json').read_text())
 if sha(source_path)!=receipt['request_sha256'] or sha(folder/'windows.csv')!=receipt['windows_sha256']:raise ValueError('OriginalparentSHA')
 trajectory=Path(receipt['physics_cache']);frame=Path(receipt['frame_cache']);meta=json.loads((trajectory/'metadata.json').read_text())
 physical_key=canonical_hash({'epoch':source['mission']['epoch_utc'],'satellites':source['mission']['satellites'],'force':'j2','numerics':[1e-10,1e-5,120.]})[:24]
 if trajectory.name!=physical_key or case['physical_key']!=physical_key:raise ValueError('Readonlyphysicalkey differs')
 if meta['epoch_utc']!=source['mission']['epoch_utc'] or meta['duration_s']<444*86400.:raise ValueError('Originaltrajectoryhorizon')
 for part in meta['parts']:
  if sha(trajectory/(part['satellite_id']+'.npy'))!=part['state_sha256']:raise ValueError('OriginalreadonlystateSHA')
 frame_meta=json.loads((frame/'metadata.json').read_text())
 if frame_meta['epoch_utc']!=source['mission']['epoch_utc'] or frame_meta['duration_s']<444*86400.:raise ValueError('Frameepoch/horizon')
 for name,digest in frame_meta['files'].items():
  if sha(frame/name)!=digest:raise ValueError('ReadonlyframefileSHA')
 baseline=read_windows(folder/'windows.csv');sets,_=source_sites(root);out.mkdir(parents=True);results=[]
 certpath=root/'stage1/prefix_all_sites_v1/initial_kst_day_solar_2025.json';cert=json.loads(certpath.read_text())
 if cert['year']!=2025 or cert['epoch_utc']!='2025-01-01T00:00:00Z' or cert['continuous_upper_bound_max_deg']>=20.:raise ValueError('PrefixproofSun20')
 write_json(out/'METHOD.json',{'status':'frozen_before_reference_execution','thresholds_deg':[25.,20.],
  'off_nadir_deg':30.,'satellites':3,'mass_kg_each':50.,'epoch_utc':'2025-01-01T00:00:00Z','duration_days':444,
  'source_request_sha256':sha(source_path),'source_windows_sha256':sha(folder/'windows.csv'),
  'source_trajectory_metadata_sha256':sha(trajectory/'metadata.json'),'source_state_sha256':{x['satellite_id']:x['state_sha256'] for x in meta['parts']},
  'source_frame_metadata_sha256':sha(frame/'metadata.json'),'prefix_allsite_proof_sha256':sha(certpath),
  'containment_tolerance_s':.002,'source_sha256':sha(Path(__file__)),
  'role':'Illumination-limitreferenceONLY; methane/sensorfield decision. Nocandidate, noadoption, not counted/search-targets unchangedSun30.'})
 for threshold in [25.,20.]:
  label=f'sun{threshold:g}_reference_only';dest=out/label;dest.mkdir();request=deepcopy(source)
  request['run_id']='constellation-illumination-'+label+'-2025';request['mission']['mission_id']=request['run_id']
  request['mission']['constraints']['min_sun_elevation_deg']=threshold
  rp=dest/'request.json';write_json(rp,request);load_inputs(request,rp);parts=[];jobs=[]
  for sat in request['mission']['satellites']:
   for block,start in enumerate(np.arange(0.,444*86400.,30*86400.)):
    for batch,offset in enumerate(range(0,len(request['mission']['facilities']),8)):
     path=dest/'parts'/f"{sat['satellite_id']}_{block:02d}_{batch:02d}.csv";parts.append(path)
     jobs.append({'output':str(path),'request':request,'start_s':float(start),'end_s':min(444*86400.,float(start)+30*86400.),
      'facilities':request['mission']['facilities'][offset:offset+8],'satellite_id':sat['satellite_id'],'trajectory_folder':str(trajectory),'frame_folder':str(frame)})
  # One reserved worker; directfrozenjobs keep progress separatefromsearch.
  for index,job in enumerate(jobs,1):
   access_job(job)
   if index%50==0 or index==len(jobs):
    progress={'role':'reference_only_not_candidate','sun_limit_deg':threshold,'jobs_completed':index,'jobs_total':len(jobs)}
    write_json(out/'PROGRESS.json',progress);print(json.dumps(progress),flush=True)
  windows=assemble_case(dest,parts);check=containment(baseline,windows);write_json(dest/'MONOTONICITY_CHECK.json',check)
  if check['status']!='passed':raise ValueError('RelaxedSun failed rawaccesscontainment; do notclaimimprovement')
  stats={}
  for view in ['K68_origin_lat0.0_lon0.0','N8_sites']:
   result=analyze_constellation(windows,sets[view],source['mission']['epoch_utc'],0.,365*86400.,calendar_year=2025,
    available_end_s=444*86400.,run_id=request['run_id'],site_set=view,candidate_class='historical_reference_outside_search',
    known_no_access_intervals=[(-32400.,0.)])
   for kind,key in [('passes','pass_rows'),('visits','visit_rows'),('daily','daily_rows'),('latency','latency_rows')]:write_study_csv(dest/view/(kind+'.csv'),result[key])
   point=analyze_period(windows,sets[view],source['mission']['epoch_utc'],0.,365*86400.,local_calendar_year=2025,
    denominator_days=365,available_end_s=444*86400.)
   write_study_csv(dest/view/'point_daily.csv',point.pop('daily_rows'));stats[view]={'constellation':result['statistics'],'point':point}
  write_json(dest/'STATISTICS.json',stats)
  result={'status':'passed','scope':'Sunlimitreferenceonly, neverSun30missionresult','sun_limit_deg':threshold,
   'request_sha256':sha(rp),'mission_sha256':canonical_hash(request['mission']),'contract_sha256':contract_hash(),
   'run_id':request['run_id'],'windows_sha256':sha(dest/'windows.csv'),'statistics_sha256':sha(dest/'STATISTICS.json'),
   'raw_containment':check,'native_propagation':'None. Verifiedunchangedoriginal444dayJ2statearraysreusedreadonly; freshaccesscalculationwithdifferentdeclaredSunconstraint.',
   'source_sha256':sha(Path(__file__))}
  write_json(dest/'REFERENCE_COMPLETED.json',result);results.append(result)
 write_json(out/'SUMMARY.json',{'status':'passed','role':'Sun25/20referenceonly_not_candidate_not_missionheadline','cases':results,
  'limits':'Clear-skyassumption andsynthetic/approximatepoints. Adoptingaweakerlightingthresholdbelongs tosensor/methaneassessment.'})
 print(json.dumps({'status':'passed','cases':len(results),'role':'reference_only'}),flush=True)
if __name__=='__main__':main()
