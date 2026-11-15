"""Artificial metadata/stage fixtures only; no observed image or actual NN call."""
import copy
import json
from pathlib import Path
import types

import numpy as np
import pytest

from test_les_real import prepared, fake_detector, save
import les_real as real
import les_runtime as runtime


@pytest.fixture
def inferred(prepared,monkeypatch):
    p=prepared['root'];folder=p/'verification/inferred_fixture';folder.mkdir(parents=True)
    def text(name,content):
        path=folder/name;path.write_text(content);return real.reference(path,p)
    gps={'latitude':32.821749,'longitude':-111.785795};rc=[2.,3.]
    summaries={}
    for release in ('01262025_EN','01262025_LS8','01262025_S2C'):
        summaries[release]=text('stanford_'+release+'_summary.csv',
            'release_ID,date,location,lat,lon\n'+release+',2025-01-26,Casa Grande,32.821749,-111.785795\n')
    monkeypatch.setattr(real,'INFERRED_SUMMARY_SHAS',{k:v['sha256'] for k,v in summaries.items()})
    readme=p/'verification/real_source_authority_2025/raw_archive_README.txt'
    readme.write_text('Artificial fixture:26January2025; no real image content.')
    monkeypatch.setattr(real,'PRIMARY_FILES',{**real.PRIMARY_FILES,readme.relative_to(p).as_posix():runtime.file_record(readme)['sha256']})
    audit={'schema':'plume_wind_2025_source_units_research_v3','original_files_unchanged':True,
        'no_model_inference':True,'no_peak_based_selection':True,
        'event_linkage':{'raw_flight_id':'AV320250126t183602',
            'same_event_flight_ID_explicitly_named_in_operational_summary_or_thesis':False},
        'independently_published_coordinate_transforms':[{'label':'Stanford_operational_2025_01_26_stack',
            'wgs84_lat_lon':[gps['latitude'],gps['longitude']],'native_pixel_center_rc':rc,'within_native':True}]}
    path=folder/'SOURCE_COORDINATE_AND_UNITS_AUDIT.json';save(path,audit)
    refs={'operational_summaries':summaries,
        'coordinate_variables':text('stanford_gas_release_variables.txt','Artificial location:release stack;lat/lon coordinates.'),
        'fixed_stack_thesis_pdf':text('stanford_thesis_2025.pdf','Artificial PDF fixture bytes, no document content.'),
        'fixed_stack_thesis_text':text('stanford_thesis_2025.pdftotext.txt','Artificial fixed-stack/January flight/conflicting latitude context.'),
        'official_event_readme':real.reference(readme,p),'source_coordinate_units_audit':real.reference(path,p),
        'source_proposal':text('RESEARCH_AND_SOURCE_PROPOSAL.md','Artificial inferred campaign only, not verified same-event or Q truth.')}
    leaves={name:{k:r[k] for k in ('sha256','bytes')} for name,r in
        [('stanford_gas_release_variables.txt',refs['coordinate_variables']),('stanford_thesis_2025.pdf',refs['fixed_stack_thesis_pdf']),
         ('stanford_thesis_2025.pdftotext.txt',refs['fixed_stack_thesis_text']),
         ('SOURCE_COORDINATE_AND_UNITS_AUDIT.json',refs['source_coordinate_units_audit']),
         ('RESEARCH_AND_SOURCE_PROPOSAL.md',refs['source_proposal'])]}
    leaves.update({'stanford_'+key+'_summary.csv':{k:r[k] for k in ('sha256','bytes')} for key,r in summaries.items()})
    path=folder/'RESEARCH_PACKET_MANIFEST.json';save(path,{'files':leaves});refs['research_packet_manifest']=real.reference(path,p)
    review={'schema':'plume_wind_Root_real_campaign_source_review_v1',
        'status':'accepted_for_explicitly_inferred_campaign_location_diagnostic_only',
        'required_source_status':real.INFERRED_STATUS,'event_frames_sha256':real.FIXED_FILES['data/real/native_2p5m/frames.npy'],
        'server_coordinate_and_units_audit_sha256':refs['source_coordinate_units_audit']['sha256'],
        'research_packet_manifest_sha256':refs['research_packet_manifest']['sha256'],'proposal_sha256':refs['source_proposal']['sha256'],
        'adopted_independent_ground_coordinate':gps,'native_pixel_center_row_col_from_server_audit':rc,
        'campaign_link_inferred':True,'thesis_coordinate_conflict_disclosed':True,
        'source_coordinate_and_raster_absolute_accuracy':'unknown'}
    for key in ('direct_event_flight_id_link_documented','verified_same_event_source_label_authorized',
        'emission_truth_available_for_three_frames','EN_397kgph_window_substitution_authorized',
        'PNAS_nominal_150kgph_as_independent_exact_truth_authorized','parallax_or_height_resolved',
        'real_Q_accuracy_claim_authorized','real_flow_accuracy_claim_authorized',
        'actual_source_or_metadata_mutation_by_review','actual_real_inference_authorized_now'):review[key]=False
    path=folder/'ROOT_REVIEW.json';save(path,review);review_ref=real.reference(path,p)
    monkeypatch.setattr(real,'INFERRED_AUDIT_SHA',refs['source_coordinate_units_audit']['sha256'])
    monkeypatch.setattr(real,'INFERRED_REVIEW_SHA',review_ref['sha256'])
    proof={'schema':real.INFERRED_SCHEMA,'status':'inferred_campaign_diagnostic','test_only':False,
        'campaign_year':2025,'source_status':real.INFERRED_STATUS,'event_flight_id':'AV320250126t183602',
        'event_date':'2025-01-26','event_frames_sha256':real.FIXED_FILES['data/real/native_2p5m/frames.npy'],
        'event_metadata_sha256':real.FIXED_FILES['data/real/native_2p5m/metadata.json'],
        'coordinate_frame':'native_650x340_row_col_pixel_centers','gps':gps,'source_rc':rc,
        'campaign_link_inferred':True,'thesis_coordinate_conflict_disclosed':True,
        'source_coordinate_and_raster_absolute_accuracy':'unknown','limitations':list(real.INFERRED_LIMITATIONS),
        'primary_evidence':refs,'root_review':review_ref}
    for key in ('direct_event_flight_id_link_documented','image_peak_used','image_candidate_comparison_used',
        'source_is_2022_trailer_gps','blind_author_tuple_swap','emission_truth_available',
        'real_Q_accuracy_verified','real_flow_accuracy_verified','parallax_or_height_resolved'):proof[key]=False
    proof_path=folder/'source_assumption.json';save(proof_path,proof)
    def authority():return {'status':real.INFERRED_STATUS,'evidence':real.reference(proof_path,p)}
    return {'prepared':prepared,'proof':proof,'proof_path':proof_path,'authority':authority,
            'review':review,'review_path':p/review_ref['path'],'refs':refs,'monkeypatch':monkeypatch}


def seal_inferred(f):
    from real_baseline_fixture import prepare_baselines
    prepare_baselines(f)
    q=f['prepared'];p=q['root'];request=runtime.read_json(q['request']);request['source_authority']=f['authority']();save(q['request'],request)
    result=real.final_real_operations(q['methods'],real.reference(q['request'],p),p);node=result['operations'][0]
    plan=runtime.read_json(q['plan']);plan.update(holds=result['held_files'],operations=[node]);save(q['plan'],plan)
    seal=runtime.read_json(q['seal']);seal.update(plan=real.reference(q['plan'],p),holds=plan['holds'],
        allowed_final_operations={node['id']:{'split':real.SPLIT,'signature_sha256':node['signature_sha256']}});save(q['seal'],seal)
    q['node']=node;return q


def test_distinct_inferred_proof_holds_all_source_docs_and_never_claims_exact_event(inferred):
    p=inferred['prepared']['root'];held={};value=real.source_authority(inferred['authority'](),p,held)
    assert value['status']==real.INFERRED_STATUS and value['source_rc']==[2.,3.]
    assert value['campaign_link_inferred'] and value['direct_event_flight_id_link_documented'] is False
    assert value['geolocation_accuracy']=='unknown' and value['real_Q_accuracy_verified'] is False
    assert value['real_flow_accuracy_verified'] is False and value['limitations']==real.INFERRED_LIMITATIONS
    assert inferred['authority']()['evidence']['path'] in held and inferred['proof']['root_review']['path'] in held
    assert all(ref['path'] in held for ref in inferred['refs']['operational_summaries'].values())


@pytest.mark.parametrize('field,value',[('direct_event_flight_id_link_documented',True),('image_peak_used',True),
    ('image_candidate_comparison_used',True),('blind_author_tuple_swap',True),('source_is_2022_trailer_gps',True),
    ('real_Q_accuracy_verified',True),('real_flow_accuracy_verified',True),('emission_truth_available',True),
    ('thesis_coordinate_conflict_disclosed',False),('source_coordinate_and_raster_absolute_accuracy','exact'),
    ('limitations',[]),('test_only',True)])
def test_inferred_assumption_cannot_be_relabelled_as_truth_or_peak_selection(inferred,field,value):
    inferred['proof'][field]=value;save(inferred['proof_path'],inferred['proof'])
    with pytest.raises(ValueError):real.source_authority(inferred['authority'](),inferred['prepared']['root'],{})


def test_inferred_proof_cannot_enter_original_verified_status(inferred):
    source=inferred['authority']();source['status']='verified_independent_2025_source'
    with pytest.raises(ValueError,match='independent same-event'):
        real.source_authority(source,inferred['prepared']['root'],{})


@pytest.mark.parametrize('which',['event_frames_sha256','event_metadata_sha256'])
def test_fixed_event_identity_cannot_change(inferred,which):
    inferred['proof'][which]='b'*64;save(inferred['proof_path'],inferred['proof'])
    with pytest.raises(ValueError,match='event proof'):real.source_authority(inferred['authority'](),inferred['prepared']['root'],{})


@pytest.mark.parametrize('missing',['root_review','source_coordinate_units_audit','fixed_stack_thesis_pdf','operational_summaries'])
def test_missing_primary_proof_fails_closed(inferred,missing):
    if missing=='root_review':inferred['proof'].pop(missing)
    else:inferred['proof']['primary_evidence'].pop(missing)
    save(inferred['proof_path'],inferred['proof'])
    with pytest.raises((ValueError,KeyError)):real.source_authority(inferred['authority'](),inferred['prepared']['root'],{})


def test_source_coordinate_change_cannot_rebase_the_independent_audit(inferred):
    inferred['proof']['source_rc']=[1.,1.];save(inferred['proof_path'],inferred['proof'])
    with pytest.raises(ValueError,match='GPS-to-grid'):real.source_authority(inferred['authority'](),inferred['prepared']['root'],{})


def test_primary_document_change_is_detected(inferred):
    ref=inferred['refs']['fixed_stack_thesis_text'];p=inferred['prepared']['root']/ref['path'];p.write_text('changed thesis')
    with pytest.raises(ValueError,match='bytes changed'):real.source_authority(inferred['authority'](),inferred['prepared']['root'],{})


def test_root_review_cannot_authorize_Q_truth_under_this_schema(inferred,monkeypatch):
    inferred['review']['real_Q_accuracy_claim_authorized']=True;save(inferred['review_path'],inferred['review'])
    ref=real.reference(inferred['review_path'],inferred['prepared']['root']);inferred['proof']['root_review']=ref
    monkeypatch.setattr(real,'INFERRED_REVIEW_SHA',ref['sha256']);save(inferred['proof_path'],inferred['proof'])
    with pytest.raises(ValueError,match='Root accepted only'):real.source_authority(inferred['authority'](),inferred['prepared']['root'],{})


def test_inferred_route_records_all_actual_stage_metadata_without_real_NN(inferred,monkeypatch):
    q=seal_inferred(inferred);calls=fake_detector(q,monkeypatch);seen=[]
    def fake_known(frames,probs,spec,out,**kwargs):
        seen.append(spec['input_binding']['source_authority']['status'])
        gate=np.ones(frames.shape[1:],np.float32);np.save(out/'method_0_gate.npy',gate,allow_pickle=False)
        observed={'detected':True,'gate':gate}
        result={'downstream_called':True,'velocities':{'median|strict':(1.,0.)},'fields':None}
        method=spec['methods'][0];suffix=method['key'].split('|',1)[1]
        outcomes=real.known_stage_outcomes(observed,result,{'mass_denoisers':{},'flow_denoiser':None},
            'fixture','gated',suffix,123.,'method_0_gate.npy')
        return [{'roles':method['roles'],'key':method['key'],'method_binding_sha256':method['method_binding_sha256'],
                 'detected':True,'status':'complete','estimate_kg_h':123.,'stage_outcomes':outcomes,
                 'downstream_estimate_case_calls':1,'emission_accuracy_evaluated':False}]
    monkeypatch.setattr(real,'known_outputs',fake_known)
    import les_real_baselines as cached_baselines
    monkeypatch.setattr(cached_baselines,'compute',lambda *_a,**_k:321.)
    real.execute(q['node']['id'],project=q['root'])
    value=runtime.read_json(q['root']/q['node']['expected_outputs'][0]/'run_manifest.json')
    assert calls==['load','probability_maps'] and seen==[real.INFERRED_STATUS]
    assert value['source_status']==real.INFERRED_STATUS and value['verified_same_event_source'] is False
    assert value['real_Q_accuracy_verified'] is value['real_flow_accuracy_verified'] is False
    assert value['method_results'][0]['estimate_kg_h']==123. and value['stages'][2]['status']=='reported_per_method'
    assert all(s['source_authority_status']==real.INFERRED_STATUS for s in value['method_results'][0]['stage_outcomes'])


def test_frames_change_stops_inferred_route_before_fake_detector(inferred,monkeypatch):
    q=seal_inferred(inferred)
    import plume_wind.detector as detector
    monkeypatch.setattr(detector,'load_detector',lambda *_a,**_k:pytest.fail('Changed frames reached NN loader'))
    with q['frames'].open('ab') as f:f.write(b'changed')
    with pytest.raises(ValueError):real.execute(q['node']['id'],project=q['root'])


@pytest.mark.parametrize('mode',['gated','ungated'])
@pytest.mark.parametrize('detected',[True,False])
def test_original_pregate_raw_reaches_confidence_only_after_detection(prepared,monkeypatch,tmp_path,mode,detected):
    import les_pipeline as pipeline
    import plume_wind.input_pipeline as inputs
    import plume_wind.pipeline_estimation as estimation
    spec=copy.deepcopy(prepared['node']['signature']['real_spec'])
    spec['input_binding']['source_authority']={'status':real.INFERRED_STATUS,'source_rc':[2.,3.]}
    method=spec['methods'][0];method['pipeline_profile_sha256']='fixture-profile';method['spec']={'path':'verification/unused.json'}
    frames=np.arange(np.prod(real.SHAPE),dtype=np.float32).reshape(real.SHAPE)/10
    probabilities=np.full(real.SHAPE,.7,np.float32);gate=np.zeros(real.SHAPE[1:],np.float32);gate[:,:2]=.5
    calls=[]
    def context(original,filtered,G,times,gsd):
        assert detected and original is frames and np.array_equal(G,gate)
        assert np.array_equal(filtered,frames*gate[None] if mode=='gated' else frames)
        assert times==[0.,15.,27.] and gsd==2.5
        calls.append('context');return {},None,{'artificial':True}
    providers={'velocity_context':context,'flow_denoiser':None,'device':'cpu','mass_denoisers':{},'regressors':{},'sectional':False}
    pipe=types.SimpleNamespace(mode=mode,profile={'detector':{'seal':spec['detector']['seal']}},verify=lambda:None)
    state={'profile_sha256':'fixture-profile','pipeline':pipe,'providers':providers,'emission_config':{},
           'profile':{'specification':{'flow':{'method':'raft'}}}}
    monkeypatch.setattr(pipeline,'resolve_final_method',lambda m,p:m)
    monkeypatch.setattr(pipeline,'construct',lambda *_a,**_k:state)
    monkeypatch.setattr(inputs,'build_gate',lambda *_a,**_k:{'gate':gate if detected else gate*0,'detected':detected})
    result=real.known_outputs(frames,probabilities,spec,tmp_path,project=prepared['root'])
    assert calls==(['context'] if detected else [])
    assert result[0]['detected'] is detected and result[0]['estimate_kg_h'] is None
    assert result[0]['stage_outcomes'][1]['status']==('early_gate_applied' if mode=='gated' else 'early_gate_bypassed') if detected else result[0]['stage_outcomes'][1]['status']=='skipped_detector_rejected'
    if not detected:
        assert result[0]['downstream_estimate_case_calls']==0
        assert all(s['status']=='skipped_detector_rejected' for s in result[0]['stage_outcomes'][1:])
