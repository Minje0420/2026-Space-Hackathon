"""Normalize already completed validation evidence for the final index.

This module reads hashes/JSON only. It does not propagate, calculate access,
change a producer result or convert a missed performance target into success.
"""
from pathlib import Path
from copy import deepcopy
from datetime import datetime,timezone
import argparse,hashlib,json,os

DAY=86400.
SSO={'sso_three_1030','sso_one_1030','sso_one_1200','sso_one_1330'}
SETS={'K68_origin_lat0.0_lon0.0','N8_sites'}
def sha(p):
    with Path(p).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def canonical(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def load(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def require(test,message):
    if not test:raise ValueError(message)
def save(p,data):
    with Path(p).open('x',encoding='utf-8')as stream:json.dump(data,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
def ref(root,path):
    path=Path(path).resolve();require(path.is_relative_to(root)and path.is_file(),'Actual extracted metadata required')
    return {'path':path.relative_to(root).as_posix(),'sha256':sha(path)}
def rebase(root,parent,items,destination):
    rows=[];seen={}
    for item in items:
        path=(parent/item['path']).resolve();require(path.is_relative_to(root),'Raw evidence escapes the new root')
        name=path.relative_to(root).as_posix();require(name not in seen or seen[name]==item['sha256'],'Conflicting raw source identity')
        if name in seen:continue
        seen[name]=item['sha256'];rows.append({'path':os.path.relpath(path,destination.parent).replace('\\','/'),'original_path':name,'sha256':item['sha256']})
    return rows

def select_native_cases(catalog,architecture,altitude):
    require(catalog['status']=='passed','Native access producer is not completed')
    rows=[deepcopy(x)for x in catalog['cases']if float(x['altitude_nominal_m'])==float(altitude)and(x['architecture']==architecture or x['architecture']in SSO)]
    expected={(name,season)for name in {architecture,*SSO}for season in ['2025-06-21','2025-12-21']}
    require(len(rows)==10 and {(x['architecture'],x['season'])for x in rows}==expected,'Exact two seasons x (self+allfourSSO) required')
    require(len({x['run_id']for x in rows})==10 and len({x['case_id']for x in rows})==10,'Do not duplicate an actual run')
    require(len({x['force_model_sha256']for x in rows})==1,'Force models differ within matched comparison')
    for x in rows:
        require(x['status']=='passed'and x['shared_geometry']is True and x['independent_geometry']is False,'Native shared geometry scope changed')
        require(set(x['statistics'])==SETS and set(x['matched_J2_statistics'])==SETS,'Native K63/N8 model scopes incomplete')
    return rows

def selected_comparisons(catalog,cases,architecture):
    ids={x['case_id']for x in cases if x['architecture']==architecture}
    rows=[deepcopy(x)for x in catalog['force_matched_comparisons']if x['candidate_case_id']in ids]
    require(bool(rows)and{x['candidate_case_id']for x in rows}==ids,'Both seasonal force-matched comparisons required')
    for x in rows:
        require(set(x['all_four_SSO_counts'])==SSO,'Do not weaken the SSO denominator')
        best=max(x['all_four_SSO_counts'].values());require(x['best_SSO_count']==best,'StrongestSSO denominator differs')
        require(x['candidate_over_best_SSO']is None if best==0 else abs(x['candidate_over_best_SSO']-x['candidate_count']/best)<1e-12,'Count ratio differs')
    return rows

def build(root,output):
    root,output=Path(root).resolve(),Path(output).resolve()
    require(root.name=='20261115_orbit_constellation_search'and output.is_relative_to(root)and not output.exists(),'Fresh evidence output in new root required')
    selection_path=root/'control/FINALISTS_FROZEN_2025.json';selection=load(selection_path)
    require(sha(selection_path)==selection_path.with_suffix('.sha256').read_text().split()[0],'Immutable selection changed')
    mapping_path=root/'control/CLASSIFICATION_REPORTING_MAP_2025_V1.json';mapping={x['case_id']:x for x in load(mapping_path)['finalists']}
    sources={'original':root/'stage4/native_analysis_original_andSSO500_v1/SUMMARY.json',
        'finalists':root/'stage4/native_analysis_frozen_finalists_v2/SUMMARY.json'}
    catalogs={key:load(path)for key,path in sources.items()}
    initial={p:sha(p)for p in [selection_path,mapping_path,*sources.values()]}
    designs=[('original','reference_inc40_2025','original',500000.,'A_original','A_original')]
    for spec in selection['selected']:
        cid=spec['case_id'];require(mapping[cid]['source_class']==spec['candidate_class'],'Classification must preserve source execution class')
        source_cases=catalogs['finalists']['cases'];own=[x for x in source_cases if x['architecture']==cid]
        require(len(own)==2,'Selected finalist seasonal source absent')
        designs.append((cid,cid,cid,own[0]['altitude_nominal_m'],spec['candidate_class'],mapping[cid]['reported_class']))
    output.mkdir(parents=True);index={'index_schema_version':'1.0','status':'completed_evidence_views_only_not_global_completion',
        'designs':{},'delivery':{'figures':{}},'additional_sources':{},'raw_storage_semantics':'Original relative locations remain unchanged. CSV/native bytes may be verified archive members; numerical JSON here is actually extracted. No science is rerun.'}
    all_runs=set()
    for name,cid,architecture,altitude,source_class,reported_class in designs:
        catalog_key='original'if name=='original'else'finalists';catalog=catalogs[catalog_key];parent=sources[catalog_key].parent
        cases=select_native_cases(catalog,architecture,altitude);comparisons=selected_comparisons(catalog,cases,architecture)
        target=output/name;target.mkdir();selected_ids={x['case_id']for x in cases};prefixes=[]
        for item in catalog['artifacts']:
            if item['path'].endswith('/CASE_ANALYSIS_COMPLETED.json'):
                path=parent/item['path'];require(path.is_file()and sha(path)==item['sha256'],'Actual native case JSON missing/changed')
                if load(path)['case_id']in selected_ids:prefixes.append(item['path'].rsplit('/',1)[0]+'/')
        require(len(prefixes)==10,'Every selected analysis needs its exact original raw inventory')
        raw=[x for x in catalog['artifacts']if any(x['path'].startswith(prefix)for prefix in prefixes)]
        analysis_path=target/'fullforce_analysis.json'
        adapter={'status':'passed','adapter_schema_version':'1.0','actual_analyzed_force_cases':10,'cases':cases,
            'force_matched_comparisons':comparisons,'source_case_id':cid,'source_class':source_class,'reported_class':reported_class,
            'parent_catalog':ref(root,sources[catalog_key]),'classification_map':ref(root,mapping_path),
            'scope':'Exact existing two-season self+samealtallfourSSO view. Shared500SSO eight runs are reused byte-for-byte across designs, not new executions.',
            'actual_propagation_reruns':0,'actual_access_reruns':0,'artifacts':rebase(root,parent,raw,analysis_path)}
        save(analysis_path,adapter)
        prop=[];prop_artifacts=[]
        for case in cases:
            force_path=root/Path(case['case_id']).parent/'FORCE_CASE_COMPLETED.json';force=load(force_path)
            require(force['status']=='passed'and force['case_id']==case['case_id']and force['run_id']==case['run_id'],'Actual FORCE/native case-run lineage mismatch')
            require(force['architecture']==case['architecture']and force['season']==case['season']and force['mission']['duration_s']==90*DAY,'Actual seasonal propagation scope differs')
            config_path=force_path.parent/force['configuration_path'];config=load(config_path)
            require(canonical(config['force_model'])==case['force_model_sha256'],'Actual propagation forces differ from native analysis')
            require(all(x['mass_kg']==50 for x in force['mission']['satellites']),'Fixed mass changed')
            initial[force_path]=sha(force_path);initial[config_path]=sha(config_path)
            prop.append(deepcopy(force));all_runs.add(case['run_id'])
            prop_artifacts.append({'path':str(force_path.relative_to(root)),'sha256':sha(force_path)})
        propagation_path=target/'fullforce_propagation.json'
        save(propagation_path,{'status':'passed','adapter_schema_version':'1.0','actual_GMAT_cases':10,'cases':prop,
            'source_case_id':cid,'source_class':source_class,'reported_class':reported_class,
            'actual_propagation_reruns':0,'scope':'Locator view of ten existing actual GMAT runs; same500SSO sources intentionally reused across original/500km candidates.',
            'artifacts':rebase(root,root,prop_artifacts,propagation_path)})
        independent=root/('stage4/independent_original_v2/SUMMARY.json'if name=='original'else'stage4/independent_finalists_v2/'+cid+'/SUMMARY.json')
        evidence=load(independent);require(evidence['status']=='passed'and evidence['case_id']==cid and len(evidence['results'])==142,'Actual per-design independent geometry incomplete')
        require(evidence['independent_geometry']and not evidence['independent_propagation']and not any(x['mismatches']for x in evidence['results']),'Independent geometry scope/count mismatch')
        index['designs'][name]={'source_case_id':cid,'source_class':source_class,'reported_class':reported_class,
            'fullforce_propagation':ref(root,propagation_path),'fullforce_analysis':ref(root,analysis_path),'independent':ref(root,independent)}
        initial[independent]=sha(independent)
    require(len(all_runs)==24,'The four design views must reference24 unique actualGMAT seasonal runs, not40')
    # Preserve actual annual8 raw comparisons without inferring the failed ninth.
    annual_path=root/'stage3/annual_native_qualified8_analysis_v3/SUMMARY.json';annual=load(annual_path)
    require(annual['status']=='passed'and len(annual['cases'])==8,'Actual qualified original8 annual access absent')
    require(all(abs(x['actual_native_horizon_s']-365*DAY)<=.001 for x in annual['cases']),'Annual native horizon differs beyond frozen timing tolerance')
    annual_view=output/'original/no_control_access.json'
    save(annual_view,{'status':'completed','adapter_schema_version':'1.0','actual_source_duration_days':min(x['actual_native_horizon_s']for x in annual['cases'])/DAY,
        'completed_nominal_source_duration_days':365.,'completed_within_frozen_horizon_tolerance_s':.001,
        'actual_native_horizon_s_by_case':{x['analysis_id']:x['actual_native_horizon_s']for x in annual['cases']},
        'shared_geometry':True,'performance_guard_interpretation':'completed_period_guard_comparisons',
        'cases':[{'analysis_id':x['analysis_id'],'area_m2':x['area_m2'],'flux_sfu':x['flux_sfu'],'actual_native_horizon_s':x['actual_native_horizon_s'],
            'measurements':deepcopy(x['measurements']),'preservation_guard':deepcopy(x['preservation_guard'])}for x in annual['cases']],
        'parent_completed_access':ref(root,annual_path),'actual_access_reruns':0,
        'scope':'Eight actually qualified annual native scenarios only; failed ninth remains not_run. Actual endpoints, censored latency and original sampled guards are unchanged.',
        'artifacts':rebase(root,annual_path.parent,annual['artifacts'],annual_view)})
    index['designs']['original']['no_control_access']=ref(root,annual_view);initial[annual_path]=sha(annual_path)
    for role,filename in [('monthly_passes','01_monthly_passes.png'),('daily_histogram','02_daily_pass_histogram.png'),('latency','03_uniform_time_latency.png'),('winter_bound','04_winter_bound_vs_achieved.png'),('guards','05_guard_comparison.png')]:
        path=root/'stage4/final_figures_2025_v4'/filename
        index['delivery']['figures'][role]={**ref(root,path),'regenerator':ref(root,root/'work/orbit/tools/constellation_figures.py'),
            'request':ref(root,root/'analysis_requests/figure_finalists_2025_v4.json'),
            'visual_review':{'status':'passed','korean_labels_checked':True,'axes_units_and_scope_checked':True,
                'source_review':ref(root,root/'control/FIGURE_REPORT_LABEL_AUDIT_V4.json')}}
    for name in ['NATIVE_SEASONAL_RAW_COUNT_AUDIT_V2.json','INDEPENDENT_FINALISTS_RAW_AUDIT_V2.json','NATIVE_FINALISTS_SCIENCE_PC_VERIFY_V2.json','NATIVE_FINALISTS_STATES_PC_VERIFY_V2.json','ANNUAL_QUALIFIED8_STATE_PC_VERIFY_V3.json','ANNUAL_QUALIFIED8_COUNT_AUDIT_V3.json','FIGURE_REPORT_LABEL_AUDIT_V4.json']:
        index['additional_sources'][name[:-5]]=ref(root,root/'control'/name)
    index.update(unique_actual_seasonal_GMAT_runs=24,design_views_each_cases=10,actual_science_reruns=0,
        source_index_frozen_selection=ref(root,selection_path),classification_map=ref(root,mapping_path),
        S32_finalists='pending_original27_and_fresh3_gate_actualobserver_height_PCreturn; not inferred completed from propagation')
    require(all(sha(p)==digest for p,digest in initial.items()),'Source changed while evidence view was built')
    save(output/'INDEX_FRAGMENT.json',index)
    return index

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();r=build(a.root,a.output);print(json.dumps({'status':r['status'],'designs':len(r['designs']),'unique_actual_GMAT_runs':24,'actual_science_reruns':0}))
