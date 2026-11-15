"""Pure final-admission fixtures; no protected data or model is inferred."""
import copy
import json
from pathlib import Path
import sys
import shutil,types
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import pytest
import les_final as final
import les_grid as grid
import les_report as report
import les_runtime as runtime


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value));return final.reference(path,path.parents[2])


def test_future_or_nonportable_scientific_references_are_rejected(tmp_path):
    for path in ('../outside','/absolute/path','a\\b','a/../b'):
        with pytest.raises(ValueError):final.relative_path(tmp_path,path)
    with pytest.raises(ValueError):final.check_reference({'path':'future/best.pt','sha256':'a'*64,'bytes':1},tmp_path)


def test_held_scientific_bytes_may_not_be_rehashed_as_repair(tmp_path):
    path=tmp_path/'best.pt';path.write_bytes(b'artificial-not-a-model')
    held={};ref=final.reference(path,tmp_path);final.check_reference(ref,tmp_path,held)
    path.write_bytes(b'changed')
    with pytest.raises(ValueError):final.verify_holds(held,tmp_path)
    with pytest.raises(ValueError):final.check_reference(ref,tmp_path,held)


@pytest.mark.parametrize('split',['les_test_rb','les_test_empty','les_ttest_rb_native','gf5','test'])
def test_protected_manifest_rejected_before_any_result_open(tmp_path,monkeypatch,split):
    rule=tmp_path/'outputs/les/report/selection_rule.json';rule.parent.mkdir(parents=True);rule.write_text(json.dumps(report.RULE))
    manifest=tmp_path/'outputs/les/results'/split/'fixture/run_manifest.json';manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({'split':split}))
    doc={'schema':'plume_wind_les_report_v1','status':'complete','simulation_only':True,'satellite_performance_claim':False,
         'general_basis':'les_val_only','target_basis':'equal_weight_four_target_validation_noise_levels',
         'selection_rule':final.reference(rule,tmp_path),'sources':[final.reference(manifest,tmp_path)],'combinations':1}
    summary=tmp_path/'outputs/les/report/summary.json';summary.write_text(json.dumps(doc))
    opened=[]
    monkeypatch.setattr(report,'load_wave',lambda *_a,**_kw:opened.append(True))
    with pytest.raises(ValueError,match='cannot be opened'):
        final.load_selection_reports([final.reference(summary,tmp_path)],tmp_path)
    assert not opened


def test_no_detector_freeze_means_no_final_plan_even_if_a_winner_exists(tmp_path):
    with pytest.raises(ValueError,match='must be frozen'):
        final.detector_freeze({},'artificial',{},tmp_path)


def test_pending_mask_work_is_never_a_final_readiness_waiver(tmp_path):
    req={'M0_gap','M2_oracle_gate','M3_gated_training','M4_gate_background_matrix','M5_gated_sectional','empty_false_alarms'}
    source=tmp_path/'controller.py';source.write_text('# artificial controller')
    evidence=tmp_path/'verification/error.json';evidence.parent.mkdir();evidence.write_text('{}')
    row={'checks_complete':True,'status':'ineligible_explained','attempts_complete':True,
         'reason':'This work is pending and will train later after data collection completes. '*2,
         'evidence':[final.reference(evidence,tmp_path)]}
    value={'schema':'plume_wind_les_mask_final_readiness_v1','status':'complete','test_only':False,
           'protocol_uid':'artificial','addendum_sha256':runtime.ADDENDUM_SHA256,'detector_seal_sha256':'a'*64,
           'controller_source':final.reference(source,tmp_path),'requirements':{k:copy.deepcopy(row) for k in req}}
    path=tmp_path/'verification/readiness.json';path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='not a completed'):
        final.mask_readiness({'mask_readiness':final.reference(path,tmp_path)},'artificial',{'reference':{'sha256':'a'*64}}, {},tmp_path)


def test_rb_calibration_domain_is_explicit_in_final_calculator_command(tmp_path):
    method={'key':grid.E05_KEY+'_cal','family':'les_emission_grid','stage':'B','auxiliary':{},'calibration_domain':'les_cal_rb'}
    argv=final.method_arguments(method,'les_test_rb','artificial_once','outputs/les/results/fixture',tmp_path)
    assert argv[argv.index('--calibration-domain')+1]=='les_cal_rb'
    default={**method,'calibration_domain':'les_cal'}
    assert '--calibration-domain' not in final.method_arguments(default,'les_test','fixture','outputs/les/results/fixture',tmp_path)


def test_dry_dependency_graph_reuses_actual_profile_and_does_not_predict(tmp_path,monkeypatch):
    monkeypatch.setattr(final,'PROTECTED',('les_test_rb','gf5'))
    profile={'protocol_uid':'artificial','method':'lk','bin':'none','raft_resize':'checkpoint','velocity_aggregate':'median',
             'speed_policy':{'name':'none'},'flow_filter':'none'}
    sha=runtime.digest_json(profile)
    def method(tag,suffix,pixels):
        return {'key':f'{tag}|median|strict|none|thresh|fb0|ime','method_binding_sha256':suffix*64,
                'family':'les_emission_grid','stage':'A','auxiliary':{},'calibration_entry_sha256':None,
                'velocity':{'tag':tag,'profile':profile,'profile_sha256':sha,'pixel_required':pixels}}
    bindings={split:{'protocol_uid':'artificial','split':split,'samples':runtime.COUNTS[split]} for split in final.PROTECTED}
    nodes=final.dependency_graph([method('a','a',False),method('b','b',True)],bindings,tmp_path)
    assert len(nodes)==8
    for split in final.PROTECTED:
        part=[n for n in nodes if n['split']==split]
        assert sum(n['kind']=='velocity' for n in part)==1 and sum(n['kind']=='velocity_alias' for n in part)==1
        assert next(n for n in part if n['kind']=='velocity')['save_flow'] is True
        assert next(n for n in part if n['kind']=='velocity_alias')['requires']
    assert not (tmp_path/'outputs').exists()


def test_partial_old_or_edited_plan_cannot_seal(tmp_path):
    old={'schema':final.PLAN_SCHEMA,'status':'prepared','basis':'les_val_only','protocol_uid':'artificial','holds':{},'operations':[]}
    with pytest.raises(ValueError):final.validate_plan(old,tmp_path)
    path=tmp_path/'verification/old.json';path.parent.mkdir();path.write_text(json.dumps(old))
    with pytest.raises(ValueError):final.seal_plan(path,tmp_path)
    assert not (tmp_path/'outputs/les/selection_seal.json').exists()


def test_all_new_final_populations_are_explicit_and_no_oracle_is_an_operation():
    expected={'les_test_rb','les_test','les_test_rb_native','les_test_empty','gf5','test','les_ttest_rb_native'}
    expected|={f'les_ttest_{part}n{n:03d}' for part in ('','rb_') for n in (25,50,100,200)}
    assert set(final.PROTECTED)==expected and len(final.PROTECTED)==len(expected)
    assert all(runtime.protected(name) for name in final.PROTECTED)


def pipeline_fixture(tmp_path,monkeypatch):
    src=tmp_path/'src/plume_wind/v3.py';src.parent.mkdir(parents=True);shutil.copyfile(final.ROOT/'src/plume_wind/v3.py',src)
    script=tmp_path/'scripts/les_pipeline.py';script.parent.mkdir();script.write_text('# artificial resolver source')
    key='pipe|median|strict|none|detected|fb0|ime';sig={'key':key,'pipeline_profile_sha256':'a'*64}
    row={'key':key,'method_signature':sig,'method_binding_sha256':runtime.digest_json(sig),
         'calibration_entry_sha256':None,'diagnostic_only':False}
    doc=tmp_path/'outputs/les/results/les_val_rb/artificial/results.json';doc.parent.mkdir(parents=True)
    doc.write_text(json.dumps({'family':'les_pipeline_emission','records':[row]}))
    descriptor={'family':'les_pipeline_emission','key':key,'method_signature':sig,'method_binding_sha256':row['method_binding_sha256'],
                'calibration_entry_sha256':None,'velocity':None,'preflight_no_prediction':True,'execution_backend':'gpu_evaluation',
                'held_files':{'scripts/les_pipeline.py':runtime.file_record(script),'src/plume_wind/v3.py':runtime.file_record(src)}}
    item={'family':'les_pipeline_emission','stage':'C','mask_stage':'M4','eligible':True,'record':row,
          'input_binding':{'role':'val'},'reference':final.reference(doc,tmp_path),'method':copy.deepcopy(descriptor)}
    module=types.SimpleNamespace(resolve_final_method=lambda original,project:copy.deepcopy(descriptor),
        final_arguments=lambda method,split,operation_id,output:['--split',split,'--only',method['key'],'--final','--operation-id',operation_id,'--output-dir',output],
        final_signature=lambda key,binding,sha,cal:{'protocol_uid':binding['protocol_uid'],'input_binding':binding,'method_binding_sha256':sha,
                                                 'calibration_entry_sha256':cal,'key':key})
    monkeypatch.setitem(sys.modules,'les_pipeline',module)
    return item,descriptor,module


def test_pipeline_final_resolver_keeps_actual_method_and_existing_source_dependencies(tmp_path,monkeypatch):
    item,descriptor,module=pipeline_fixture(tmp_path,monkeypatch)
    held={};method=final.resolve_method(item,held,tmp_path)
    assert method['velocity'] is None and method['mask_stage']=='M4' and method['stage']=='C'
    assert set(descriptor['held_files'])<=set(held) and method['method_binding_sha256']==item['record']['method_binding_sha256']


@pytest.mark.parametrize('mutation',['signature','held','preflight','velocity','family'])
def test_pipeline_final_resolver_refuses_changed_or_unborn_protocol(tmp_path,monkeypatch,mutation):
    item,descriptor,module=pipeline_fixture(tmp_path,monkeypatch)
    if mutation=='signature':descriptor['method_binding_sha256']='f'*64
    elif mutation=='held':descriptor['held_files'].pop('src/plume_wind/v3.py')
    elif mutation=='preflight':descriptor['preflight_no_prediction']=False
    elif mutation=='velocity':descriptor.pop('velocity')
    else:descriptor['family']='other'
    with pytest.raises(ValueError):final.resolve_method(item,{},tmp_path)


def test_pipeline_final_arguments_cannot_change_split_key_or_fit_on_test(tmp_path,monkeypatch):
    item,descriptor,module=pipeline_fixture(tmp_path,monkeypatch)
    args=final.method_arguments(descriptor,'les_test_rb','once','outputs/les/results/final',tmp_path)
    assert '--final' in args and args[args.index('--split')+1]=='les_test_rb'
    module.final_arguments=lambda *args:['--split','les_test_rb','--only',descriptor['key'],'--final','--operation-id','once','--fit']
    with pytest.raises(ValueError):final.method_arguments(descriptor,'les_test_rb','once','outputs/les/results/final',tmp_path)


def test_pipeline_dependency_plan_is_one_started_combined_operation_per_split(tmp_path,monkeypatch):
    item,descriptor,module=pipeline_fixture(tmp_path,monkeypatch)
    monkeypatch.setattr(final,'PROTECTED',('les_test_rb','les_test_empty'))
    descriptor['stage']='C'
    bindings={s:{'protocol_uid':'artificial','split':s,'samples':runtime.COUNTS[s]} for s in final.PROTECTED}
    nodes=final.dependency_graph([descriptor],bindings,tmp_path)
    assert len(nodes)==2 and all(n['kind']=='pipeline_emission' and n['execution_backend']=='gpu_evaluation' for n in nodes)
    assert all(n['signature']['input_binding']==bindings[n['split']] for n in nodes)
    assert not (tmp_path/'outputs/les/selection_seal.json').exists()


def test_real_full_pipeline_omission_is_not_silently_sealable(tmp_path):
    with pytest.raises(ValueError,match='five-stage real-event plan'):
        final.real_dependency_plan({},[],'artificial',{},tmp_path)
