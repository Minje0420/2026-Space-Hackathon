"""Ineligible tiny CPU fixtures; no real weights/cohorts or protected inference."""
import copy,json,sys
import contextlib,hashlib,types
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import les_detector_eval as evaluate
from plume_wind import gating


def tiny_payload():
    clean=np.ones((2,3,16,16),np.float32)
    probs=np.full_like(clean,.9);empty=np.zeros_like(clean)
    meta=[{'source_row':8.,'source_col':8.,'snr':5.,'emission_mean_kgph':150.,'noise_sigma_ppm_m':50.} for _ in range(2)]
    emeta=[{'source_row':8.,'source_col':8.} for _ in range(2)]
    return probs,clean,meta,empty,emeta


def test_gate_grid_is_all120_frozen_options_including_starting_parameters():
    rows=evaluate.gate_grid()
    assert len(rows)==120 and len({gating.parameter_sha256(x) for x in rows})==120
    assert gating.parameters() in rows
    assert {x['source_radius_px'] for x in rows}=={6.}


@pytest.mark.parametrize('split',['les_test','les_test_rb','les_test_empty','les_ttest_rb_n025','les_ttest_rb_native','gf5','test','val600'])
def test_protected_or_legacy_prediction_rejected_before_weights(monkeypatch,split):
    called=[]
    monkeypatch.setattr(evaluate.detector,'load_detector',lambda *a,**k:called.append(True))
    with pytest.raises(ValueError,match='forbidden'):
        evaluate.predict('missing.pt',split,'unused')
    assert not called


def test_probability_writer_sees_only_observed_noisy_triplets_and_keeps_float32(monkeypatch):
    class Tiny:
        def __len__(self):return 2
        def noisy_frames(self,i):return np.full((3,8,8),i+.25,np.float32)
        @property
        def clean(self):raise AssertionError('Clean truth must not enter neural inference')
        @property
        def truth(self):raise AssertionError('Q truth must not enter neural inference')
    seen=[]
    def maps(model,frames,*,context,device):
        seen.append((frames.copy(),context,device));return np.full_like(frames,np.float32(.123456789))
    monkeypatch.setattr(evaluate.detector,'probability_maps',maps)
    output=np.empty((2,3,8,8),np.float32)
    evaluate.write_probability_array(object(),Tiny(),{'context':'three'},output,'cpu')
    assert len(seen)==2 and np.all(seen[0][0]==.25) and np.all(seen[1][0]==1.25)
    assert np.all(output==np.float32(.123456789)) and np.float32(.123456789)!=np.float16(.123456789)


@pytest.mark.parametrize('bad',[np.ones((3,8,8),bool),np.full((3,8,8),np.nan,np.float32),np.zeros((3,7,8),np.float32)])
def test_probability_writer_does_not_silently_cast_or_truncate_bad_output(monkeypatch,bad):
    class Tiny:
        def __len__(self):return 1
        def noisy_frames(self,i):return np.ones((3,8,8),np.float32)
    monkeypatch.setattr(evaluate.detector,'probability_maps',lambda *a,**kw:bad)
    with pytest.raises(ValueError):evaluate.write_probability_array(None,Tiny(),{'context':'three'},np.empty((1,3,8,8),np.float32),'cpu')


def test_calibration_grid_records_every_result_and_selects_exact_lexicographic_minimum():
    rows,index=evaluate.evaluate_grid(tiny_payload(),workers=1)
    assert len(rows)==120 and [r['parameters'] for r in rows]==evaluate.gate_grid()
    assert index==min(range(120),key=lambda i:tuple(rows[i]['metrics']['selection_key']))
    assert all(r['metrics']['n_positive']==2 and r['metrics']['n_empty']==2 for r in rows)


@pytest.mark.parametrize('mutation',['positive_n','mass_missing','mass_nan','false_rate','selection','gate','criterion'])
def test_metric_validation_keeps_all_positive_empty_and_soft_loss_cases(mutation):
    p,c,m,e,em=tiny_payload();cfg=gating.parameters()
    metrics=evaluate.detector.gate_metrics(p,c,m,e,em,cfg)
    evaluate.validate_metrics(metrics,2,2,cfg)
    bad=copy.deepcopy(metrics)
    if mutation=='positive_n':bad['n_positive']=1
    elif mutation=='mass_missing':bad['mass_loss_fractions'].pop()
    elif mutation=='mass_nan':bad['mass_loss_fractions'][0]=float('nan')
    elif mutation=='false_rate':bad['false_alarms_per100']=100.
    elif mutation=='selection':bad['selection_key'][0]+=1
    elif mutation=='gate':bad['gate_parameters']['threshold']=.4
    else:bad['criteria_met']=not bad['criteria_met']
    with pytest.raises(ValueError):evaluate.validate_metrics(bad,2,2,cfg)


def test_cache_member_changes_or_extra_files_cannot_be_rehashed_as_repair(tmp_path):
    p=tmp_path/'probabilities.npy';np.save(p,np.ones((2,3,8,8),np.float32))
    manifest={'files':evaluate.members(tmp_path),'source_files':{}}
    evaluate.validate_members(tmp_path,manifest)
    (tmp_path/'unlisted.bin').write_bytes(b'extra')
    with pytest.raises(ValueError):evaluate.validate_members(tmp_path,manifest)


def test_rule_is_frozen_before_outcomes_and_cannot_change(tmp_path):
    ref=evaluate.freeze_rule(tmp_path)
    assert evaluate.freeze_rule(tmp_path)==ref
    p=tmp_path/ref['path'];doc=json.loads(p.read_text());doc['thresholds']=[.9];p.write_text(json.dumps(doc))
    with pytest.raises(ValueError):evaluate.freeze_rule(tmp_path)


def test_model_choice_prefers_both_cal_and_val_criteria_then_fixed_val_key():
    def candidate(cal_ok,val_ok,key,sha):
        return {'calibration':{'metrics':{'criteria_met':cal_ok}},
                'validation':{'metrics':{'criteria_met':val_ok,'selection_key':key},'profile_sha256':sha}}
    fails_cal=candidate(False,True,[0,0,-1,0],'a')
    passes=candidate(True,True,[0,0,-.5,.1],'b')
    fails_val=candidate(True,False,[1,1,-.9,.01],'c')
    assert min([fails_cal,passes,fails_val],key=evaluate.candidate_order) is passes


def test_freeze_never_overwrites_an_existing_canonical_seal(tmp_path):
    target=tmp_path/'outputs/les/detector/selection_seal.json';target.parent.mkdir(parents=True);target.write_text('old seal')
    with pytest.raises(ValueError,match='already frozen'):
        evaluate._freeze_impl({'schema':'plume_wind_les_detector_freeze_request_v1'},project=tmp_path)
    assert target.read_text()=='old seal'


def test_gate_fit_and_validation_pairs_cannot_swap_roles(monkeypatch):
    requested=[]
    def cache(path,*,project,expected_split):
        requested.append(expected_split)
        raise ValueError('fixture wrong fixed binding')
    monkeypatch.setattr(evaluate,'load_cache',cache)
    with pytest.raises(ValueError):evaluate.paired_caches('val','empty',calibration=True)
    assert requested==['les_cal_rb']


def test_undeclared_detector_candidate_or_seed_search_is_not_a_new_method():
    assert evaluate.candidate_label({'recipe':'finetune','domain':'real_stat','context':'single'})=='finetune_real_stat_single'
    with pytest.raises(ValueError):evaluate.candidate_label({'recipe':'scratch','domain':'stat','context':'single'})


def phase_fixture(tmp_path,monkeypatch,*,active=0.,spent=1.5,missing_end=False):
    project=tmp_path/'plume_wind';project.mkdir();control=tmp_path/'control';control.mkdir()
    events=[{'event':'ADMIT','job_id':'failed_training','kind':'training','experiment_family':'plume_detector'},
            {'event':'END','job_id':'failed_training','card_hours':1.,'reason':'ml_job_failed'},
            {'event':'ADMIT','job_id':'complete_training','kind':'training','experiment_family':'plume_detector'},
            {'event':'END','job_id':'complete_training','card_hours':.5,'reason':'ml_command_complete'},
            {'event':'ADMIT','job_id':'ongoing_cfd','kind':'les_simulation','experiment_family':None,'event_sha256':'a'*64}]
    if missing_end:events=[r for r in events if not(r['event']=='END' and r['job_id']=='complete_training')]
    raw=(''.join(json.dumps(r)+'\n' for r in events)).encode();(control/'LES_GPU_LEDGER.jsonl').write_bytes(raw)
    for name in ('run_les_gpu_job.py','les_gpu_ledger.py'):(control/name).write_text('# artificial fixture')
    class Ledger:
        locked_now=False
        def __init__(self,path):assert path==control/'LES_GPU_LEDGER.jsonl'
        @contextlib.contextmanager
        def locked(self):
            self.locked_now=True
            try:yield
            finally:self.locked_now=False
        def _read(self):assert self.locked_now;return events
    usage=lambda rows:{'completed_card_hours':spent,'active_reserved_card_hours':active,'committed_card_hours':spent+active,'ceiling_card_hours':6.}
    monkeypatch.setitem(sys.modules,'les_gpu_ledger',types.SimpleNamespace(BudgetLedger=Ledger))
    monkeypatch.setitem(sys.modules,'run_les_gpu_job',types.SimpleNamespace(detector_budget_usage=usage))
    return project,control,raw


def test_phase_snapshot_includes_failed_training_and_ignores_active_cfd(tmp_path,monkeypatch):
    project,control,raw=phase_fixture(tmp_path,monkeypatch)
    result=evaluate.phase_ledger_snapshot(project)
    assert result['usage']['completed_card_hours']==1.5 and set(result['admitted'])=={'failed_training','complete_training'}
    assert all(r['job_id']!='ongoing_cfd' for r in result['phase_events'])
    assert result['ledger_prefix_sha256']==hashlib.sha256(raw).hexdigest() and result['raw']==raw
    with (control/'LES_GPU_LEDGER.jsonl').open('ab') as f:f.write(b'future global CFD event\n')
    assert result['raw']==raw  # The frozen prefix is not the mutable future ledger.


@pytest.mark.parametrize('options',[{'active':.5},{'spent':6.1},{'missing_end':True}])
def test_phase_snapshot_refuses_active_overbudget_or_unclosed_training(tmp_path,monkeypatch,options):
    project,_,_=phase_fixture(tmp_path,monkeypatch,**options)
    with pytest.raises(ValueError):evaluate.phase_ledger_snapshot(project)
