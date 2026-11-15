"""Prospective candidate architecture; scores and broad comparison roles stay exact."""
import copy,csv,json
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import les_report as report
import les_final as final
import les_runtime as runtime
from plume_wind import gating
from test_les_report import Split,item


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))


def ref(path,root):return {'path':path.relative_to(root).as_posix(),**runtime.file_record(path)}


def authority(root,*,option=False):
    best=root/'outputs/les/detectors/artificial/best.pt';best.parent.mkdir(parents=True)
    best.write_bytes(b'explicitly artificial; not a learned model')
    completion=best.with_name('completion.json');save(completion,{'fixture_only':True})
    params=gating.parameters()
    policy={'mode':'fixed_step'}
    if option:
        evidence=root/'verification/completed_m2.json';save(evidence,{'fixture_only':True,'status':'complete','no_gain':True})
        policy={'mode':'grid_option_if_M2_no_gain','options_fixed_before_downstream_training':True,'evidence':[ref(evidence,root)]}
    sealpath=root/'outputs/les/detector/selection_seal.json'
    seal={'schema':'plume_wind_les_detector_seal_v1','status':'frozen','protocol_uid':'artificial',
          'addendum_sha256':runtime.ADDENDUM_SHA256,'checkpoint':ref(best,root),'completion':ref(completion,root),
          'gate_parameters':params,'gate_parameter_sha256':gating.parameter_sha256(params),'gate_policy':policy}
    save(sealpath,seal)
    return sealpath,seal


def candidate(root,sealpath,seal,*,tag='gated',mode='gated',split='les_val_rb',successes=400,sectional=False):
    key=(tag+'|sec|strict|none|detected|-|sec_slab') if sectional else (tag+'|median|strict|none|detected|fb0|ime')
    value=item(split,successes,key=key)
    pipeline={'mode':mode,'detection_enabled':mode!='bypass','gate_enabled':mode=='gated','diagnostic_only':False,
              'detector':{'seal':ref(sealpath,root),'checkpoint':seal['checkpoint'],'completion':seal['completion']},
              'gate_parameters':seal['gate_parameters'],'gate_parameter_sha256':seal['gate_parameter_sha256']}
    profile={'protocol_uid':'artificial','diagnostic_only':False,'input_pipeline':pipeline,'specification':{'mode':mode}}
    path=root/'outputs/les/pipeline/profiles'/(tag+'.json');sha=runtime.digest_json(profile)
    save(path,{'profile':profile,'profile_sha256':sha})
    signature={'key':key,'pipeline_profile_sha256':sha}
    value.update(family='les_pipeline_emission',method={'profile':ref(path,root),'pipeline_profile_sha256':sha})
    value['record'].update(method_signature=signature,method_binding_sha256=runtime.digest_json(signature))
    return value


def test_perfect_A_B_or_bypass_comparison_cannot_win_over_required_detector_pipeline(tmp_path):
    path,seal=authority(tmp_path)
    gated=candidate(tmp_path,path,seal)
    transfer=item('les_val_rb',600,key='perfect_transfer|median|strict|none|thresh|fb0|ime')
    transfer.update(family='les_emission_grid',stage='A')
    bypass=candidate(tmp_path,path,seal,tag='perfect_bypass',mode='bypass',successes=600)
    values=[transfer,bypass,gated];scores=copy.deepcopy([v['record'] for v in values])
    assert report.choose_general(values,'les_val_rb')['record']['subsets']['all']['success']['20']==600
    assert report.choose_general(values,'les_val_rb',primary=True,project=tmp_path) is gated
    assert [v['record'] for v in values]==scores
    assert all(v['eligible'] for v in values)


@pytest.mark.parametrize('sectional',[False,True])
def test_gated_global_and_sectional_pipeline_can_be_primary(tmp_path,sectional):
    path,seal=authority(tmp_path);value=candidate(tmp_path,path,seal,sectional=sectional)
    assert report.primary_choice(value,tmp_path)['eligible'] is True


def test_detector_not_frozen_means_pending_primary_not_a_bypass_winner(tmp_path):
    row=item('les_val_rb',600);row['family']='les_pipeline_emission'
    assert report.primary_choice(row,tmp_path)['reason']=='canonical_primary_detector_not_frozen'
    assert report.choose_general([row],'les_val_rb',primary=True,project=tmp_path) is None


@pytest.mark.parametrize('stage',['A','B'])
def test_transfer_and_scalar_comparison_stages_are_not_primary_candidates(tmp_path,stage):
    path,seal=authority(tmp_path);value=candidate(tmp_path,path,seal)
    value['stage']=stage
    assert report.primary_choice(value,tmp_path)['reason']=='transfer_recalibration_stage_is_comparison_only'


def test_fixed_step_policy_excludes_ungated_even_if_its_score_is_higher(tmp_path):
    path,seal=authority(tmp_path)
    gated=candidate(tmp_path,path,seal,successes=400)
    ungated=candidate(tmp_path,path,seal,tag='ungated',mode='ungated',successes=600)
    assert report.primary_choice(ungated,tmp_path)['reason']=='fixed_step_requires_early_gate'
    assert report.choose_general([gated,ungated],'les_val_rb',primary=True,project=tmp_path) is gated


def test_completed_frozen_gate_option_allows_both_branches_without_changing_scores(tmp_path):
    path,seal=authority(tmp_path,option=True)
    gated=candidate(tmp_path,path,seal,successes=400)
    ungated=candidate(tmp_path,path,seal,tag='ungated',mode='ungated',successes=500)
    assert report.primary_choice(gated,tmp_path)['eligible'] and report.primary_choice(ungated,tmp_path)['eligible']
    assert report.choose_general([gated,ungated],'les_val_rb',primary=True,project=tmp_path) is ungated


def test_child_seed_detector_is_only_a_replica_never_primary(tmp_path):
    path,seal=authority(tmp_path);child=tmp_path/'outputs/les/detector/replicas/seed17/selection_seal.json'
    save(child,{**seal,'seal_role':'full_pipeline_replica','replica_of':ref(path,tmp_path)})
    value=candidate(tmp_path,child,seal)
    assert report.primary_choice(value,tmp_path)['reason']=='noncanonical_or_replica_detector'


@pytest.mark.parametrize('changed',['weight','completion','gate','profile','uid'])
def test_primary_cannot_use_changed_actual_weight_completion_gate_profile_or_protocol(tmp_path,changed):
    path,seal=authority(tmp_path);value=candidate(tmp_path,path,seal)
    if changed in ('weight','completion'):
        key='checkpoint' if changed=='weight' else 'completion'
        (tmp_path/seal[key]['path']).write_bytes(b'changed artifact')
    else:
        p=tmp_path/value['method']['profile']['path'];doc=runtime.read_json(p)
        if changed=='gate':doc['profile']['input_pipeline']['gate_parameters']['threshold']=.99
        elif changed=='uid':doc['profile']['protocol_uid']='different'
        else:doc['profile']['specification']['mode']='bypass'
        doc['profile_sha256']=runtime.digest_json(doc['profile']);save(p,doc)
        value['method'].update(profile=ref(p,tmp_path),pipeline_profile_sha256=doc['profile_sha256'])
        value['record']['method_signature']['pipeline_profile_sha256']=doc['profile_sha256']
    with pytest.raises(ValueError):report.primary_choice(value,tmp_path)


def test_optional_gate_without_actual_predeclared_evidence_is_not_allowed(tmp_path):
    path,seal=authority(tmp_path,option=True)
    proof=tmp_path/seal['gate_policy']['evidence'][0]['path'];proof.unlink()
    value=candidate(tmp_path,path,seal,mode='ungated')
    with pytest.raises(ValueError):report.primary_choice(value,tmp_path)


def test_equal_four_noise_primary_ranking_keeps_all_bypass_scores_but_excludes_their_candidacy(tmp_path):
    path,seal=authority(tmp_path);rows=[]
    for split in report.RB_TARGETS:
        rows.append(candidate(tmp_path,path,seal,split=split,successes=200))
        rows.append(candidate(tmp_path,path,seal,tag='bypass',mode='bypass',split=split,successes=300))
    before=copy.deepcopy([v['record'] for v in rows])
    best,_=report.choose_target(rows,report.RB_TARGETS,primary=True,project=tmp_path)
    assert best['key'].startswith('gated|') and best['macro_within20']==pytest.approx(2/3)
    assert [v['record'] for v in rows]==before


def test_rule_declares_required_architecture_and_old_numerical_objectives_are_unchanged():
    assert report.MASK_RULE['primary_candidate_architecture']==report.PRIMARY_ARCHITECTURE
    assert report.MASK_RULE['general']['objective']==report.RULE['general']['objective']
    assert report.MASK_RULE['target']['objective']==report.RULE['target']['objective']
    assert report.TOLS==('10','15','20','25','30','40','50')


def test_real_report_before_M1_keeps_comparison_CSV_and_oracle_diagnostic_without_inventing_primary(tmp_path,monkeypatch):
    from les_pipeline_validation import VALIDATION_SOURCE_FILES
    for relative in VALIDATION_SOURCE_FILES:
        path=tmp_path/relative;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes((Path(__file__).resolve().parents[1]/relative).read_bytes())
    baseline=item('les_val_rb',600);baseline['family']='les_emission_grid'
    diagnostic=copy.deepcopy(baseline);diagnostic['eligible']=False;diagnostic['family']='les_pipeline_emission'
    diagnostic['record']['key']='oracle_gate|median|strict|none|detected|fb0|ime'
    diagnostic['record']['diagnostic_only']=True
    diagnostic['record']['method_signature']={'pipeline_profile_sha256':'artificial'}
    diagnostic['record']['method_binding_sha256']=runtime.digest_json(diagnostic['record']['method_signature'])
    diagnostic['method']={'family':'les_pipeline_emission','key':diagnostic['record']['key'],'fixture_only':True}
    source=tmp_path/'outputs/les/results/artificial/run_manifest.json';save(source,{'fixture_only':True,'split':'les_val_rb'})
    source_ref=ref(source,tmp_path)
    def load_wave(folder,facts,project=tmp_path):
        facts['les_val_rb']=report.Facts(Split('les_val_rb',600))
        return [copy.deepcopy(baseline),copy.deepcopy(diagnostic)],source_ref
    monkeypatch.setattr(report,'ROOT',tmp_path);monkeypatch.setattr(report,'load_wave',load_wave)
    out=tmp_path/'outputs/les/report/pre_M1'
    report.main(['--results-dirs',str(source.parent),'--output-dir',str(out)])
    summary=runtime.read_json(out/'summary.json')
    assert summary['general_best'] is None and summary['target_best'] is None
    assert summary['stage_best']['C']['key']==baseline['record']['key']
    assert 'true_mask' in summary['diagnostic_best']
    with (out/'ALL_COMBINATIONS.csv').open() as stream:rows=list(csv.DictReader(stream))
    selected=[r for r in rows if r['key']==baseline['record']['key'] and r['subset']=='all'][0]
    assert selected['n']=='600' and selected['success_20']=='600' and selected['rate_20']=='1.0'
    assert selected['eligible_for_selection']=='True' and selected['eligible_for_primary_choice']=='False'
    assert runtime.read_json(tmp_path/'outputs/les/report/selection_rule_mask_add1.json')==report.MASK_RULE
    checked,uid,_,_=final.load_selection_reports([ref(out/'summary.json',tmp_path)],tmp_path,{})
    assert uid=='artificial' and len(checked)==2
    assert report.choose_general(checked,'les_val_rb',primary=True,project=tmp_path) is None
