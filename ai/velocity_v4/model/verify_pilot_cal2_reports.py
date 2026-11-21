"""Recount the two newly requested velocity CSV reports, metadata only."""
from pathlib import Path
import csv,json,time
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
target=R/'model/qualification/CAL2_PILOT_REPORTS_VERIFIED.json'
if target.exists():raise FileExistsError('Preserve existing report verification')
jobs=json.loads((R/'model/orchestration/JOBS.json').read_text())
result={}
for design in ['middle_anchor','forward_pairs']:
    name='cal2_report_'+design
    job=jobs[name]
    if job['status']!='complete' or job.get('returncode')!=0:
        raise RuntimeError('Report is not terminal-successful yet: '+name)
    folder=R/'model/pilots'/design
    original=json.loads((folder/'COMPLETE.json').read_text())
    report=json.loads((folder/'cal2_report/velocity_results.json').read_text())
    with (folder/'cal2_report/velocity_cases.csv').open(newline='') as stream:rows=list(csv.DictReader(stream))
    n25=sum(float(row['gsd_m'])==25. for row in rows)
    assert len(rows)==300 and [int(row['index']) for row in rows]==list(range(300))
    assert n25>0 and n25==report['subsets']['gsd_25m']['n']
    assert report['subsets']['all']==original['best_cal2_velocity']
    assert report['FP32'] is True and original['optimizer_steps']==2000 and report['optimizer_steps']==original['selected_checkpoint_step']
    for tolerance in [10,20,30]:
        count=sum(row[f'within_{tolerance}_pct']=='True' for row in rows if float(row['gsd_m'])==25.)
        assert count==report['subsets']['gsd_25m'][f'global_speed_within_{tolerance}_pct']
    result[design]={'job':name,'pid':job['pid'],'device':job['device'],'returncode':job['returncode'],
                    'selected_checkpoint_step':original['selected_checkpoint_step'],'whole_pilot_training_steps':original['optimizer_steps'],
                    'report_directory':str((folder/'cal2_report').relative_to(R)),'n':len(rows),'n25m':n25,
                    'aggregate_matches_original_selected_cal2_exactly':True,'csv25m_counts_match_report':True,
                    'all':report['subsets']['all'],'25m':report['subsets']['gsd_25m']}
choice=json.loads((R/'model/DESIGN_CHOICE.json').read_text())
assert choice['chosen_design']=='forward_pairs' and choice['choice_set']=='cal2' and choice['choice_uses_emission'] is False
record={'schema':'plume_wind_cal2_pilot_velocity_report_verification_v1','verified_unix':time.time(),'passed':True,
        'reports':result,'chosen_design_preserved':'forward_pairs','extra_selection_or_refit':False,
        'new_neural_passes_for_verification':0,'array_or_checkpoint_payload_reads_for_verification':False,
        'one_explicit_reporting_pass_per_selected_pilot':True,'future_training_groups_field':'best_cal2_velocity_groups',
        'future_evaluation_log_groups_field':'cal2_velocity_groups'}
with target.open('x') as stream:json.dump(record,stream,indent=2);stream.write('\n')
print(json.dumps(record))
