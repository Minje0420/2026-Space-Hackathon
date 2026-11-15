"""Normalize completed producer evidence into frozen audit input receipts.

No producer/science result is edited. A receipt reports actual server execution
and preserves its complete raw inventory; current transport/storage is checked
by the completion auditor/ArchiveEvidence separately.
"""
from pathlib import Path
import argparse,hashlib,json,os

def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb')as f:
        for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
    return h.hexdigest()
def require(test,message):
    if not test:raise ValueError(message)
def load(p):return json.loads(Path(p).read_text(encoding='utf8'))
def checked(root,reference):
    p=(root/reference['path']).resolve();require(p.is_relative_to(root)and p.is_file(),'Actual extracted evidence JSON required');require(sha(p)==reference['sha256'],'Evidence JSON changed');return load(p),p
def artifact_rows(root,records,destination):
    seen={}
    for row in records:
        name=row.get('pc_path',row['path'])if os.name=='nt'else row['path'];p=(root/name).resolve();require(p.is_relative_to(root),'Evidence inventory escapes new root');relative=p.relative_to(root).as_posix()
        if relative in seen:require(seen[relative]==row['sha256'],'Conflicting original raw inventory bytes')
        seen[relative]=row['sha256']
    return [{'path':os.path.relpath(root/name,destination.parent).replace('\\','/'),'original_path':name,'sha256':digest}for name,digest in sorted(seen.items())]
def stage3_receipts(root,config,output):
    root=Path(root).resolve();output=Path(output).resolve();require(root.name=='20261115_orbit_constellation_search'and output.is_relative_to(root)and not output.exists(),'Fresh output under new study required')
    values={};paths={}
    for key in ['server_raw_audit','return_manifest','return_receipt','maintenance_summary','coast_summary']:values[key],paths[key]=checked(root,config[key])
    actual=values['server_raw_audit'];manifest=values['return_manifest'];returned=values['return_receipt'];maintenance=values['maintenance_summary'];coast=values['coast_summary']
    require(actual['status']=='passed'and actual['read_only_audit']and actual['actual_propagation_reruns']==0 and actual['initial242_source_files_unchanged'],'Actual independent raw audit did not pass')
    require(actual['maintenance_scenarios']==9 and actual['logical_EOL_satellite_cases']==27,'Actual9x3 physical grid incomplete')
    require(returned['status']=='passed'and returned['different_existing_files_overwritten']==0 and returned['manifest_sha256']==config['return_manifest']['sha256'],'Returned original inventory identity differs')
    require(returned['individually_verified_files']==len(manifest['files'])and returned['source_actual_exec_audit']==actual['actual_GMAT_executions_checked']and returned['source_raw_byte_audit']==actual['raw_byte_checks'],'Actual server execution and return receipts do not describe same scope')
    require(maintenance.get('execution_status',maintenance['status'])=='passed'and maintenance['days']==365 and maintenance['actual_completed_force_scenarios']==9 and len(maintenance['cases'])==9,'Annual maintenance execution incomplete')
    require({(r['area_m2'],r['flux_sfu'])for r in maintenance['cases']}=={(a,f)for a in [.15,.25,.5]for f in [100,150,200]},'Upkeep force grid changed')
    require(coast['status']=='passed'and coast['actual_complete_satellite_cases']==27 and len(coast['cases'])==27,'Actual lifetime executions incomplete')
    require(len({(r['area_m2'],r['flux_sfu'],r['satellite_id'])for r in coast['cases']})==27,'Duplicate lifetime satellite/scenario')
    maintain_records=[r for r in actual['records']if r['kind']=='maintenance'];coast_records=[r for r in actual['records']if r['kind']=='coast']
    require(len(maintain_records)==9 and len(coast_records)==actual['actual_EOL_GMAT_executions']and all(r['status']=='passed'for r in actual['records']),'Actual per-case raw audit records incomplete')
    expected={r['summary_path']:r['summary_sha256']for r in maintenance['cases']};summary_paths=set();extra=[];executions=0;raw_checks=0
    for record in maintain_records:
        detail,p=checked(root,record);require(detail['status']=='passed','Actual scenario raw audit failed');summary_paths.add(detail['summary_path'])
        require(expected.get(detail['summary_path'])==detail['summary_sha256'],'Raw audit refers to another maintenance summary')
        require(detail['actual_GMAT_executions']==len(detail['executions'])==record['actual_executions']and detail['raw_output_byte_checks']==record['raw_checks'],'Actual segment count mismatch')
        for case in detail['executions']:extra.append({'path':case['path'],'sha256':case['sha256']})
        extra.append({'path':p.relative_to(root).as_posix(),'sha256':record['sha256']});executions+=record['actual_executions'];raw_checks+=record['raw_checks']
    require(summary_paths==set(expected),'Not all nine scenarios independently audited')
    for record in coast_records:extra.append({'path':record['case_path'],'sha256':record['case_sha256']});executions+=record['actual_executions'];raw_checks+=record['raw_checks']
    require(executions==actual['actual_GMAT_executions_checked']and raw_checks==actual['raw_byte_checks'],'Actual complete execution/raw totals mismatch')
    audited_coast={r['case_path']for r in coast_records}
    for row in coast['cases']:require(row['case_id']+'/CASE_COMPLETED.json'in audited_coast,'A logical lifetime lacks its actual initial execution')
    common=[*manifest['files'],*extra,*({'path':p.relative_to(root).as_posix(),'sha256':config[key]['sha256']}for key,p in paths.items())]
    output.mkdir(parents=True)
    meta={'adapter_schema_version':'1.0','status':'passed','scope':'Completed actual server parser/parent/raw-byte audit plus exact original return inventory; not new propagation or PC numerical reanalysis.',
        'server_source':config['server_raw_audit'],'actual_GMAT_executions_checked':executions,'raw_byte_checks':raw_checks,
        'current_raw_storage_validation':'Required by downstream artifact audit; no archived path is asserted extracted here.','no_science_or_guard_changes':True}
    result={}
    for name,more in [('maintenance',{'actual_force_scenarios':9,'actual_days_per_scenario':365,'scientific_guard_status':maintenance['status']}),('coast',{'actual_satellite_cases':27,'scientific_25year_guard_passed':coast['all9_25year_guard_passed'],'scientific_5year_benchmark_passed':coast['all9_5year_benchmark_passed']})]:
        destination=output/(name+'.json');value=dict(meta,**more,artifacts=artifact_rows(root,common,destination))
        with destination.open('x',encoding='utf8')as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
        result[name]={'path':destination.relative_to(root).as_posix(),'sha256':sha(destination),'original_inventory_files':len(value['artifacts'])}
    return {'status':'completed_evidence_adapter_only','receipts':result,'actual_propagation_reruns':0}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--input',required=True);p.add_argument('--output',required=True);a=p.parse_args();root=Path(a.root).resolve();print(json.dumps(stage3_receipts(root,load(root/a.input),root/a.output)))
if __name__=='__main__':main()
