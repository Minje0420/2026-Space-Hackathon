"""Qualify three actual fresh joint-native15 nominal sources, keeping27 history.

The full original coast30 diagnostic is immutable. This separate view changes
only each candidate's nominal area/flux source and retains every failed parent.
It does not make a new GMAT run or promote execution success to access success.
"""
from pathlib import Path
from copy import deepcopy
import argparse
import traceback
import sys
import numpy as np

ORBIT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ORBIT),str(ORBIT/'tools')]
from constellation_native_analysis import sha,load,save,canonical,verify_force_case
from constellation_native_interpolation import export_native
from constellation_annual_candidate_diagnostics import validate_design,qualified_record

YEAR=365*86400.


def validate_joint_source(spec, force, request, meta, reports, design):
    validate_design(design,request)
    if spec['candidate_id']!=force['architecture']:
        raise ValueError('Fresh force architecture differs from its immutable finalist')
    if meta['output_mode']!='native' or meta['stop_mode']!='duration' or meta['max_step_s']!=15. or meta['epoch_utc']!='2025-01-01T00:00:00Z':
        raise ValueError('Fresh continuous joint-native15 first365 source required')
    model=meta['force_model']
    if model['kind']!='full' or model['mass_kg']!=50. or model['drag_area_m2']!=.25 or model['f107']!=150. or model['station_keeping']:
        raise ValueError('Only the unchanged nominal fullforce .25/F150 no-thrust source')
    wanted=set(design['initial_states'])
    if set(reports)!=wanted or len(wanted)!=3:
        raise ValueError('One actual run must contain all three design satellites')
    for sid,(times,states)in reports.items():
        if abs(float(times[0]))>.001 or abs(float(times[-1])-YEAR)>.001:
            raise ValueError('Actual native first365 incomplete; no extrapolation or padding')
        if not np.array_equal(np.asarray(meta['expected_post_burn_states'][sid]),np.asarray(design['initial_states'][sid])):
            raise ValueError('Fresh actual Cartesian state differs from the frozen candidate')


def prepare(root, diagnostic_path, manifest_path, output):
    root=Path(root).resolve();diagnostic_path=Path(diagnostic_path).resolve();manifest_path=Path(manifest_path).resolve();output=Path(output).resolve()
    if root.name!='20261115_orbit_constellation_search' or not all(p.is_relative_to(root)for p in (diagnostic_path,manifest_path,output))or output.exists():
        raise ValueError('Fresh isolated refinement view required')
    method_path=root/'control/FINALIST_ANNUAL_FRESH15_METHOD_V1.json';method=load(method_path)
    if sha(method_path)!=method_path.with_suffix('.sha256').read_text().split()[0]or method['source_sha256']!=sha(__file__):
        raise ValueError('Fresh15 qualification method changed')
    for name,digest in method['frozen_helpers_sha256'].items():
        if sha(ORBIT/'tools'/name)!=digest:raise ValueError('Frozen helper changed: '+name)
    diagnostic,manifest=load(diagnostic_path),load(manifest_path)
    if diagnostic['status']!='completed'or len(diagnostic['records'])!=27 or manifest['status']!='passed':
        raise ValueError('All27 original diagnostics and actual fresh manifest must complete')
    selection_path=root/'control/FINALISTS_FROZEN_2025.json';map_path=root/'control/CLASSIFICATION_REPORTING_MAP_2025_V1.json'
    if sha(selection_path)!=selection_path.with_suffix('.sha256').read_text().split()[0]or sha(selection_path)!=method['frozen_selection_sha256']:
        raise ValueError('Immutable finalist selection changed')
    if sha(map_path)!=method['classification_map_sha256']or sha(root/'control/CONSTELLATION_DEFINITIONS.json')!=method['frozen_definitions_sha256']:
        raise ValueError('Reported map or frozen definitions changed')
    selected=load(selection_path)['selected'];ids={x['case_id']for x in selected}
    if len(manifest['cases'])!=3 or {x['candidate_id']for x in manifest['cases']}!=ids:
        raise ValueError('Exactly one nominal actual fresh source per immutable finalist')
    records=deepcopy(diagnostic['records']);bykey={(x['candidate_id'],x['area_m2'],x['flux_sfu']):i for i,x in enumerate(records)}
    if len(bykey)!=27 or set(bykey)!={(cid,a,f)for cid in ids for a in (.15,.25,.5)for f in (100.,150.,200.)}:
        raise ValueError('Original completed diagnostic force grid is incomplete')
    if any(row['map_sha256']!=sha(map_path)for row in records):raise ValueError('Original diagnostic uses a different reporting map')
    inputs={p:sha(p)for p in (diagnostic_path,manifest_path,method_path,selection_path,map_path,root/'control/CONSTELLATION_DEFINITIONS.json')}
    output.mkdir(parents=True)
    for spec in manifest['cases']:
        index=bykey[spec['candidate_id'],.25,150.];old=records[index]
        if old['status']!='failed':raise ValueError('Keep a previously qualified source; never replace it silently')
        source_result=diagnostic_path.parent/'groups'/spec['candidate_id']/'A0.25_F150/EXPORT_RESULT.json'
        if load(source_result)!=old:raise ValueError('Superseded source record differs from immutable27 summary')
        inputs[source_result]=sha(source_result)
        record=deepcopy(old);record.update(status='failed',source_validation_status='not_run',export_status='not_run',annual_access_status='not_run')
        for key in ('source_exception','export_exception','metadata_sha256','validation_sha256','export_folder','checks','criteria'):
            record.pop(key,None)
        record['superseded_source_parent_group']=record.pop('source_parent_group')
        force_path=(root/spec['force_completed_path']).resolve()
        if not force_path.is_relative_to(root):raise ValueError('Actual source escapes the isolated root')
        record['source_parent_group']={'path':force_path.relative_to(root).as_posix(),'sha256':spec['force_completed_sha256']}
        try:
            force,request,meta,reports,evidence=verify_force_case(force_path,spec['force_completed_sha256'])
            design_path=root/record['design']['path']
            if sha(design_path)!=record['design']['sha256']:raise ValueError('Frozen design changed')
            inputs[design_path]=sha(design_path);inputs[force_path]=spec['force_completed_sha256']
            design=load(design_path);validate_joint_source(spec,force,request,meta,reports,design)
            if canonical(meta['force_model'])!=canonical(old['source_artifacts']['force_model']):
                raise ValueError('Fresh actual force configuration differs from its superseded source')
            parent=dict(evidence,actual_run_id=evidence['source_run_id'],actual_case_id=evidence['source_case_id'],satellite_ids=sorted(reports),
                force_completed_path=force_path.relative_to(root).as_posix(),actual_native_horizon_s_by_satellite={sid:float(t[-1])for sid,(t,y)in reports.items()})
            source={'source_kind':'fresh_joint_native15s','aggregation_kind':'One actual fresh continuous GMAT execution with three satellites; not three external runs.',
                'actual_parent_runs':[parent],'force_model':meta['force_model'],'design_sha256':record['design']['sha256'],
                'superseded_source':{'path':source_result.relative_to(root).as_posix(),'sha256':sha(source_result)},
                'original27_diagnostic':{'path':diagnostic_path.relative_to(root).as_posix(),'sha256':sha(diagnostic_path)},
                'source_candidate_class':record['source_class'],'reported_candidate_class':record['reported_class'],
                'report_classification_map_sha256':record['map_sha256']}
            record.update(source_validation_status='passed',source_artifacts=source,actual_parent_run_ids=[force['run_id']],
                logical_analysis_run_id='annual-fresh-native15-'+spec['candidate_id'],
                actual_native_horizon_s_by_satellite=parent['actual_native_horizon_s_by_satellite'])
            export=output/'exports'/spec['candidate_id']
            try:export_native(root,reports,export,epoch_utc=meta['epoch_utc'],source_artifacts=source,duration_s=YEAR)
            except Exception:record['export_exception']=traceback.format_exc()
            if(export/'INTERPOLATION_VALIDATION.json').is_file():
                v=load(export/'INTERPOLATION_VALIDATION.json');record.update(export_status=v['status'],checks=v['checks'],criteria=v['criteria'],
                    export_folder=export.relative_to(root).as_posix(),metadata_sha256=sha(export/'metadata.json'),validation_sha256=sha(export/'INTERPOLATION_VALIDATION.json'))
            else:record['export_status']='failed_execution'
        except Exception:record.update(source_validation_status='failed',export_status='not_run_source_invalid',source_exception=traceback.format_exc())
        record['status']='passed'if qualified_record(record)else'failed'
        record['annual_access_status']='qualified_not_run'if qualified_record(record)else'not_run'
        record['refinement_scope']='Only nominal .25/F150 fresh15 representation retry; original coast30 failure and remaining24 conditions remain unchanged.'
        records[index]=record;save(output/(spec['candidate_id']+'_EXPORT_RESULT.json'),record)
    qualified=[x for x in records if qualified_record(x)]
    result={'status':'completed','diagnostic_schema_version':'1.0','records':records,'qualified':qualified,'qualified_count':len(qualified),
        'planned_logical_groups':27,'source_replacements':3,'actual_new_joint_runs':3,
        'original27_diagnostic':{'path':diagnostic_path.relative_to(root).as_posix(),'sha256':sha(diagnostic_path)},
        'fresh_source_manifest':{'path':manifest_path.relative_to(root).as_posix(),'sha256':sha(manifest_path)},
        'method_sha256':sha(method_path),'source_sha256':sha(__file__),
        'input_hashes':{p.relative_to(root).as_posix():digest for p,digest in inputs.items()},
        'annual_access_status':'not_run_no_qualified_sources'if not qualified else'qualified_sources_ready_for_separate_observer',
        'limitations':['This is a source qualification view, not completed access or adoption.','Only nominal source retries; it does not establish every9 engineering condition or absolute1m propagation accuracy.','Original27 coast30 records remain immutable, including failed raw diagnostics.']}
    for name,digest in method['frozen_helpers_sha256'].items():
        if sha(ORBIT/'tools'/name)!=digest:raise ValueError('Frozen helper changed during qualification')
    if any(sha(path)!=digest for path,digest in inputs.items()):raise ValueError('Immutable qualification input changed during execution')
    save(output/'SUMMARY.json',result);return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--input',required=True);p.add_argument('--manifest',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();r=prepare(a.root,a.input,a.manifest,a.output);print({'status':r['status'],'qualified':r['qualified_count']})
