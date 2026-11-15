"""Separate raw parent declines from lost original-relative advantages.

Fixed interpretation a64a... clarifies an overbroad raw diagnostic flag without
rewriting that flag, running source, guard, criterion, or selected design.
"""
from pathlib import Path
import argparse,csv,hashlib,json,math
METHOD='1ded665120a6222bd179cbd92c0116fd9ae3d70eb45c3ce6edc410057e369a68'
INTERPRETATION='a64a0265aeec31a498bae2ced2daa8cc6ba28ae2dcb5844f287536b8b043c85c'
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def load(p):return json.loads(Path(p).read_text(encoding='utf8'))
def finite(x):return isinstance(x,(int,float))and math.isfinite(x)
def compare_components(original,parent,tested):
    drops=[];lost=[];unknown=[];records=[]
    for key,old in parent.items():
        baseline=original.get(key);value=tested.get(key);eps=.01 if'latency'in key else 1e-12
        known=all(finite(v)for v in [baseline,old,value])
        if not known:unknown.append(key)
        parent_drop=finite(old)and finite(value)and value<old-eps
        lost_advantage=known and old>baseline+eps and value<=baseline+eps
        if parent_drop:drops.append(key)
        if lost_advantage:lost.append(key)
        records.append({'metric':key,'original':baseline,'parent_nominal':old,'tested_nominal':value,'epsilon':eps,'parent_nominal_decrease':parent_drop,'original_relative_advantage_lost':lost_advantage,'known':known})
    return {'parent_nominal_drop_components':drops,'lost_original_relative_advantage_components':lost,'unidentified_components':unknown,'component_rows':records}
def publish(root,summary_path,output):
    root=Path(root).resolve();summary_path=Path(summary_path).resolve();output=Path(output).resolve()
    if root.name!='20261115_orbit_constellation_search'or not summary_path.is_relative_to(root)or not output.is_relative_to(root)or output.exists():raise ValueError('Fresh review output inside new root')
    interpret=root/'control/TRUE_GAP_REVIEW_INTERPRETATION_V1.json';fpath=root/'control/FINALISTS_FROZEN_2025.json'
    if not interpret.with_suffix('.sha256').is_file()or sha(interpret)!=INTERPRETATION or interpret.with_suffix('.sha256').read_text().split()[0]!=INTERPRETATION:raise ValueError('Fixed interpretation changed')
    frozen=load(fpath);summary=load(summary_path)
    if sha(fpath)!=fpath.with_suffix('.sha256').read_text().split()[0]or summary['frozen_finalists_sha256']!=sha(fpath)or summary['status']!='completed'or summary['method_sha256']!=METHOD:raise ValueError('Completed fixed-method supplement and immutable choices required')
    parents=[frozen['original_spec']['case_id']]+[r['case_id']for r in frozen['selected']]
    if summary['actual_cases']!=6*len(parents)or len(summary['cases'])!=6*len(parents):raise ValueError('Six actual corners per immutable design required')
    baseline=frozen['baseline']['targets']['components'];cases=[];rows=[];by=[]
    for raw in summary['cases']:
        comparison=compare_components(baseline,raw['parent_targets']['components'],raw['targets']['components']);guard_failed=raw['guard']['status']!='passed'
        item={'source_case_id':raw['source_case_id'],'candidate_class':raw['candidate_class'],'parent_candidate_class':raw['parent_candidate_class'],'case_id':raw['case']['case_id'],'node_offsets_deg':raw['node_offsets_deg'],
            'circular_gap_deviations_deg':raw['circular_gap_deviations_deg'],'raw_conservative_downgrade_flag_preserved':raw['downgrade_recommended'],**comparison,
            'nominal_preservation_guard_status':raw['guard']['status'],'nominal_preservation_guard_failed':guard_failed,
            'nominal_advantage_loss_or_guard_failure':True if guard_failed or comparison['lost_original_relative_advantage_components']else None if comparison['unidentified_components']else False,
            'perturbed_phase30_objective_retested':False,'continuous_region_proof':False,'adoptable':False}
        cases.append(item)
        for value in comparison['component_rows']:rows.append(dict(value,source_case_id=raw['source_case_id'],candidate_class=raw['candidate_class'],case_id=raw['case']['case_id']))
    for parent in parents:
        group=[r for r in cases if r['source_case_id']==parent]
        if len(group)!=6 or len({tuple(r['node_offsets_deg'])for r in group})!=6:raise ValueError('Missing or duplicate actual corner')
        by.append({'source_case_id':parent,'candidate_class':group[0]['parent_candidate_class'],'tested_corners':6,'nominal_guard_passed':sum(r['nominal_preservation_guard_status']=='passed'for r in group),
            'corners_with_parent_nominal_drop':sum(bool(r['parent_nominal_drop_components'])for r in group),'corners_with_original_relative_advantage_loss':sum(bool(r['lost_original_relative_advantage_components'])for r in group),
            'corners_with_unidentified_components':sum(bool(r['unidentified_components'])for r in group),'corners_with_nominal_advantage_loss_or_guard_failure':sum(r['nominal_advantage_loss_or_guard_failure']is True for r in group)})
    output.mkdir(parents=True);result={'status':'completed_nominal_sensitivity_review_not_adoption','method_sha256':METHOD,'interpretation_sha256':INTERPRETATION,'source_summary_sha256':sha(summary_path),'frozen_finalists_sha256':sha(fpath),
        'by_design':by,'cases':cases,'scope':'Nominal corners only; parent-decrease diagnostic differs from disappearance of an original-relative advantage. Perturbed30-phase banks and continuous-region robustness are not invented.','search_rounds_added':0}
    with(output/'REVIEW.json').open('x',encoding='utf8')as f:json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    with(output/'COMPONENT_COMPARISONS.csv').open('x',encoding='utf8',newline='')as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    return result
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--input',required=True);p.add_argument('--output',required=True);a=p.parse_args();root=Path(a.root).resolve();result=publish(root,root/a.input,root/a.output);print(json.dumps({'status':result['status'],'designs':len(result['by_design'])}))
if __name__=='__main__':main()
