"""Once-only observed AVIRIS3 diagnostic, separate from synthetic LES roles.

The native event has no verified 2025 source coordinate. Its honest production
path saves detector probabilities, then stops before gate and downstream models.
No image peak, coordinate swap, old campaign GPS, or release-rate label is used
to invent the missing input. An explicit inferred-campaign location assumption
has a separate proof/status and never becomes verified same-event geolocation.
Every source authority must precede the selection seal and real prediction.
"""
from __future__ import annotations
import argparse
import copy
import csv
import json
import math
import os
from pathlib import Path, PurePosixPath
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
import numpy as np
import les_runtime as runtime
from v3_velocity import digest_json, file_lock, safe_tag

REQUEST_SCHEMA = 'plume_wind_les_real_plan_v1'
FAMILY = 'les_real_pipeline'
SPLIT = 'aviris3_real'
MANIFEST_SCHEMA = 'plume_wind_les_real_result_v1'
SHAPE = (3, 650, 340)
FIXED_FILES = {
    'data/real/native_2p5m/frames.npy': 'e30bbc8671b52ad7b8e52483e3bce27c570301c5b77e1b8d7b1b802a6ecc1c16',
    'data/real/native_2p5m/metadata.json': '93e5d3a4ac78809f8d2117877eefe528ed75ce79505d5c2a9e27d8547d254556'}
PRIMARY_FILES = {
    'verification/real_source_authority_2025/real_source_literature_audit.json': '8c7bbf8246ffc87592ce68689d75ef4155332c83a802b950cc409a8b9d83b8d0',
    'verification/real_source_authority_2025/SERVER_PRIMARY_METADATA_AUDIT.json': 'ffb8457fa6d5bdfc9ca0d33babf58c1f6b43507b1e348ac1c5fcaf0afc9b8dc5',
    'verification/real_source_authority_2025/raw_archive_README.txt': '42b3b90d6cebc4299fd22408ef17a08155337795cb0a7ea11f65c0f345dbfb30',
    'verification/real_source_authority_2025/step1_track_plume.github.py': '80494daedd01bce1c6bf0b574d99107a5de6d3c7b6201cd1c3ae674f4644236b'}
SOURCES = ('scripts/les_real.py', 'scripts/les_final.py', 'scripts/les_runtime.py',
           'src/plume_wind/detector.py', 'src/plume_wind/gating.py', 'src/plume_wind/nets.py',
           'src/plume_wind/input_pipeline.py', 'src/plume_wind/pipeline_estimation.py',
           'scripts/les_pipeline.py', 'src/plume_wind/v3.py')
INFERRED_STATUS = 'inferred_campaign_2025_source'
INFERRED_SCHEMA = 'plume_wind_inferred_campaign_2025_source_v1'
INFERRED_AUDIT_SHA = '7835e8bb3f6160da164fbb3e3d095e37e45394939d333d4f8cd5c6629aa1e261'
INFERRED_REVIEW_SHA = '6887a27de618bca236ede5b970730af6ae8b7aba1f943e0358eb86b47d806bc9'
INFERRED_SUMMARY_SHAS = {
    '01262025_EN': '1ad99cf6ee6185cea6fac9b1cd4168afcaed4ef92052853d7065df8041f41339',
    '01262025_LS8': '115b916b2ef3531b3acf2df299900683d65ab05a9f50ba9a28e117ae131d5f44',
    '01262025_S2C': '063053f4f3f5db4009dc2e711b23b88d2546466921bdefbd519cafbe60cc180d'}
INFERRED_LIMITATIONS = [
    'Campaign linkage is inferred; an explicit AVIRIS flight-ID to stack-GPS record is absent.',
    'The thesis latitude conflicts with operational GPS; it is not silently repaired or proven to be a typo.',
    'Absolute stack survey and raster geolocation accuracy are unquantified.',
    'The release-rate window does not cover these frames; neither397 nor nominal150kg/h is independent exact Q truth.',
    'Plume height/parallax and real Q/flow accuracy remain unvalidated.',
    'One development-observed event is a qualitative diagnostic, not satellite performance.']


def inferred_campaign_authority(value, project, held):
    """Location assumption only; never promote it to verified same-event evidence."""
    need(set(value) == {'status', 'evidence'}, 'Inferred source needs exactly its distinct proof reference')
    proof = runtime.read_json(checked_ref(value.get('evidence'), project, held))
    need(proof.get('schema') == INFERRED_SCHEMA and proof.get('status') == 'inferred_campaign_diagnostic'
         and proof.get('test_only') is False
         and proof.get('campaign_year') == 2025 and proof.get('source_status') == INFERRED_STATUS
         and proof.get('event_flight_id') == 'AV320250126t183602' and proof.get('event_date') == '2025-01-26'
         and proof.get('event_frames_sha256') == FIXED_FILES['data/real/native_2p5m/frames.npy']
         and proof.get('event_metadata_sha256') == FIXED_FILES['data/real/native_2p5m/metadata.json']
         and proof.get('coordinate_frame') == 'native_650x340_row_col_pixel_centers',
         'A separate actual inferred-campaign event proof is required')
    false_fields = ('direct_event_flight_id_link_documented', 'image_peak_used', 'image_candidate_comparison_used',
                    'source_is_2022_trailer_gps', 'blind_author_tuple_swap', 'emission_truth_available',
                    'real_Q_accuracy_verified', 'real_flow_accuracy_verified', 'parallax_or_height_resolved')
    need(all(proof.get(k) is False for k in false_fields) and proof.get('campaign_link_inferred') is True
         and proof.get('thesis_coordinate_conflict_disclosed') is True
         and proof.get('source_coordinate_and_raster_absolute_accuracy') == 'unknown'
         and proof.get('limitations') == INFERRED_LIMITATIONS,
         'Inferred linkage/unknown accuracy/no-real-Q-truth limitations may not be relabeled')
    refs = proof.get('primary_evidence')
    names = {'operational_summaries', 'coordinate_variables', 'fixed_stack_thesis_pdf', 'fixed_stack_thesis_text',
             'official_event_readme', 'source_coordinate_units_audit', 'research_packet_manifest', 'source_proposal'}
    need(isinstance(refs, dict) and set(refs) == names, 'Hold all actual official source documents and units/coordinate audit')
    summaries = refs['operational_summaries']
    need(isinstance(summaries, dict) and set(summaries) == set(INFERRED_SUMMARY_SHAS),
         'All three exact same-date operational summaries are required')
    gps = proof.get('gps')
    need(isinstance(gps, dict) and set(gps) == {'latitude', 'longitude'} and
         all(type(gps[k]) in (int, float) and math.isfinite(gps[k]) for k in gps), 'Actual operational GPS is required')
    for release_id, ref in summaries.items():
        path = checked_ref(ref, project, held)
        need(ref['sha256'] == INFERRED_SUMMARY_SHAS[release_id], 'The independently reviewed operational CSV changed')
        with path.open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        need(len(rows) == 1 and rows[0].get('release_ID') == release_id and rows[0].get('date') == '2025-01-26'
             and rows[0].get('location') == 'Casa Grande'
             and float(rows[0]['lat']) == gps['latitude'] and float(rows[0]['lon']) == gps['longitude'],
             'The actual operational summaries disagree with the chosen ground GPS')
    for name in names - {'operational_summaries'}:
        checked_ref(refs[name], project, held)
    need(refs['source_coordinate_units_audit']['sha256'] == INFERRED_AUDIT_SHA,
         'The unchanged independent source/units audit is required')
    audit = runtime.read_json(inside(project, refs['source_coordinate_units_audit']['path']))
    linkage = audit.get('event_linkage', {})
    need(audit.get('schema') == 'plume_wind_2025_source_units_research_v3'
         and audit.get('original_files_unchanged') is True and audit.get('no_model_inference') is True
         and audit.get('no_peak_based_selection') is True and linkage.get('raw_flight_id') == proof['event_flight_id']
         and linkage.get('same_event_flight_ID_explicitly_named_in_operational_summary_or_thesis') is False,
         'The research audit cannot establish an explicit flight link')
    candidates = [row for row in audit.get('independently_published_coordinate_transforms', [])
                  if row.get('label') == 'Stanford_operational_2025_01_26_stack']
    need(len(candidates) == 1, 'Use the pre-reviewed operational point, never a peak/swap/old-GPS candidate search')
    candidate = candidates[0]; rc = proof.get('source_rc')
    need(candidate.get('wgs84_lat_lon') == [gps['latitude'], gps['longitude']]
         and candidate.get('native_pixel_center_rc') == rc and candidate.get('within_native') is True
         and isinstance(rc, list) and len(rc) == 2 and all(type(x) in (int, float) and math.isfinite(x) for x in rc)
         and 0 <= rc[0] < SHAPE[1] and 0 <= rc[1] < SHAPE[2], 'Operational GPS-to-grid mapping differs from the fixed audit')
    review_ref = proof.get('root_review'); review_path = checked_ref(review_ref, project, held)
    need(review_ref['sha256'] == INFERRED_REVIEW_SHA, 'Actual Root-reviewed narrow campaign chain is required')
    review = runtime.read_json(review_path)
    need(review.get('schema') == 'plume_wind_Root_real_campaign_source_review_v1'
         and review.get('status') == 'accepted_for_explicitly_inferred_campaign_location_diagnostic_only'
         and review.get('required_source_status') == INFERRED_STATUS
         and review.get('event_frames_sha256') == proof['event_frames_sha256']
         and review.get('server_coordinate_and_units_audit_sha256') == refs['source_coordinate_units_audit']['sha256']
         and review.get('research_packet_manifest_sha256') == refs['research_packet_manifest']['sha256']
         and review.get('proposal_sha256') == refs['source_proposal']['sha256']
         and review.get('adopted_independent_ground_coordinate') == gps
         and review.get('native_pixel_center_row_col_from_server_audit') == rc,
         'The inferred proof differs from the actual Root-reviewed evidence/coordinate')
    packet = runtime.read_json(inside(project, refs['research_packet_manifest']['path']))
    leaves = {'coordinate_variables': 'stanford_gas_release_variables.txt',
              'fixed_stack_thesis_pdf': 'stanford_thesis_2025.pdf',
              'fixed_stack_thesis_text': 'stanford_thesis_2025.pdftotext.txt',
              'source_coordinate_units_audit': 'SOURCE_COORDINATE_AND_UNITS_AUDIT.json',
              'source_proposal': 'RESEARCH_AND_SOURCE_PROPOSAL.md'}
    for name, filename in leaves.items():
        need(packet.get('files', {}).get(filename) == {k: refs[name][k] for k in ('sha256', 'bytes')},
             'A primary document differs from the unchanged Root-reviewed packet')
    for release_id, ref in summaries.items():
        need(packet.get('files', {}).get('stanford_' + release_id + '_summary.csv') ==
             {k: ref[k] for k in ('sha256', 'bytes')}, 'Operational summary differs from reviewed packet')
    need(refs['official_event_readme']['sha256'] ==
         PRIMARY_FILES['verification/real_source_authority_2025/raw_archive_README.txt'],
         'Use the unchanged official raw-event date README')
    required_false = ('direct_event_flight_id_link_documented', 'verified_same_event_source_label_authorized',
        'emission_truth_available_for_three_frames', 'EN_397kgph_window_substitution_authorized',
        'PNAS_nominal_150kgph_as_independent_exact_truth_authorized', 'parallax_or_height_resolved',
        'real_Q_accuracy_claim_authorized', 'real_flow_accuracy_claim_authorized',
        'actual_source_or_metadata_mutation_by_review', 'actual_real_inference_authorized_now')
    need(all(review.get(k) is False for k in required_false) and review.get('campaign_link_inferred') is True
         and review.get('thesis_coordinate_conflict_disclosed') is True
         and review.get('source_coordinate_and_raster_absolute_accuracy') == 'unknown',
         'Root accepted only the explicit inference assumption, not real accuracy or current execution')
    return {'status': INFERRED_STATUS, 'source_rc': list(map(float, rc)), 'evidence': value['evidence'],
            'root_review': review_ref, 'gps': gps, 'campaign_link_inferred': True,
            'direct_event_flight_id_link_documented': False, 'geolocation_accuracy': 'unknown',
            'thesis_coordinate_conflict_disclosed': True, 'real_Q_accuracy_verified': False,
            'real_flow_accuracy_verified': False, 'emission_truth_available': False,
            'arbitrary_swap_or_2022_gps_or_image_peak_used': False, 'limitations': list(INFERRED_LIMITATIONS)}


def need(value, message):
    if not value:
        raise ValueError(message)


def inside(root, name):
    need(isinstance(name, str) and name and '\\' not in name and not Path(name).is_absolute()
         and all(p not in ('', '.', '..') for p in name.split('/')), 'Use a portable real-evidence path')
    root = Path(root).resolve()
    path = root.joinpath(*PurePosixPath(name).parts)
    need(path.resolve().is_relative_to(root) and not any(p.is_symlink() for p in (path, *path.parents)),
         'Real evidence must not escape the project through links')
    return path


def reference(path, project=ROOT):
    path = Path(path)
    return {'path': path.relative_to(project).as_posix(), **runtime.file_record(path)}


def checked_ref(value, project=ROOT, held=None):
    need(isinstance(value, dict) and type(value.get('bytes')) is int and value['bytes'] >= 0,
         'Real evidence needs existing SHA256 and size; no future placeholders')
    path = inside(project, value.get('path'))
    record = runtime.file_record(path)
    need(record == {k: value.get(k) for k in ('sha256', 'bytes')}, 'Real evidence bytes changed: ' + value['path'])
    if held is not None:
        need(value['path'] not in held or held[value['path']] == record, 'Conflicting real evidence identity')
        held[value['path']] = record
    return path


def hold(path, project, held):
    ref = reference(path, project)
    checked_ref(ref, project, held)
    return ref


def verify_holds(held, project=ROOT):
    for name, expected in held.items():
        checked_ref({'path': name, **expected}, project)


def source_authority(value, project, held):
    need(isinstance(value, dict) and value.get('status') in ('unknown', 'verified_independent_2025_source', INFERRED_STATUS),
         'Declare the independent real-source authority before inference')
    for name, expected in PRIMARY_FILES.items():
        ref = hold(inside(project, name), project, held)
        need(ref['sha256'] == expected, 'The original primary-source audit may only be copied byte-identically')
    if value['status'] == 'unknown':
        need(set(value) == {'status'} and 'source_rc' not in value, 'Unknown source must not contain a guessed coordinate')
        return {'status': 'unknown', 'source_rc': None,
                'reason': '2025 author source coordinate convention unresolved; no independently verified release position',
                'arbitrary_swap_or_2022_gps_or_image_peak_used': False}
    if value['status'] == INFERRED_STATUS:
        return inferred_campaign_authority(value, project, held)
    # This extension never converts the current ambiguous tuple into a source.
    # New evidence must be a separate, pre-sealed 2025 event geolocation proof.
    path = checked_ref(value.get('evidence'), project, held)
    proof = runtime.read_json(path)
    need(proof.get('schema') == 'plume_wind_independent_2025_source_v1'
         and proof.get('status') == 'verified' and proof.get('campaign_year') == 2025
         and proof.get('coordinate_frame') == 'native_650x340_row_col_pixel_centers'
         and proof.get('event_frames_sha256') == FIXED_FILES['data/real/native_2p5m/frames.npy']
         and proof.get('independent_geolocation') is True and proof.get('image_peak_used') is False
         and proof.get('image_candidate_comparison_used') is False
         and proof.get('source_is_2022_trailer_gps') is False and proof.get('blind_author_tuple_swap') is False,
         'Only independent same-event 2025 source evidence can unblock the real pipeline')
    refs = proof.get('primary_evidence')
    need(isinstance(refs, list) and refs, 'A source assertion without actual primary evidence is not geolocation')
    for ref in refs:
        checked_ref(ref, project, held)
    rc = proof.get('source_rc')
    need(isinstance(rc, list) and len(rc) == 2 and all(type(v) in (int, float) and math.isfinite(v) for v in rc)
         and 0 <= rc[0] < SHAPE[1] and 0 <= rc[1] < SHAPE[2], 'Verified source must lie within the fixed native grid')
    return {'status': 'verified_independent_2025_source', 'source_rc': list(map(float, rc)), 'evidence': value['evidence'],
            'arbitrary_swap_or_2022_gps_or_image_peak_used': False}


def detector_descriptor(ref, uid, project, held):
    path = checked_ref(ref, project, held)
    need(path == Path(project) / 'outputs/les/detector/selection_seal.json', 'Use the actual canonical frozen detector')
    seal = runtime.read_json(path)
    need(seal.get('schema') == 'plume_wind_les_detector_seal_v1' and seal.get('status') == 'frozen'
         and seal.get('protocol_uid') == uid and seal.get('addendum_sha256') == runtime.ADDENDUM_SHA256,
         'Freeze the actual LES detector before declaring real inference')
    checkpoint = checked_ref(seal.get('checkpoint'), project, held)
    checked_ref(seal.get('completion'), project, held)
    # Bind all existing proof/source files used by the strict loader, not just best.pt.
    for item in sorted(checkpoint.parent.rglob('*')):
        if item.is_file() and '__pycache__' not in item.parts:
            hold(item, project, held)
    return {'seal': ref, 'checkpoint': seal['checkpoint'], 'completion': seal['completion'],
            'gate_parameters': seal['gate_parameters'], 'gate_parameter_sha256': seal['gate_parameter_sha256']}


def real_spec(methods, plan_ref, project=ROOT):
    project = Path(project).resolve()
    held = {}
    req = runtime.read_json(checked_ref(plan_ref, project, held))
    need(req.get('schema') == REQUEST_SCHEMA and req.get('status') == 'ready', 'A concrete pre-sealed real diagnostic request is required')
    uid = req.get('protocol_uid')
    need(isinstance(uid, str) and uid, 'Real plan must bind the frozen physical protocol')
    files = {}
    for name, expected in FIXED_FILES.items():
        ref = hold(inside(project, name), project, held)
        need(ref['sha256'] == expected, 'Do not replace or transform the fixed observed SWIR event')
        files[name] = {k: ref[k] for k in ('sha256', 'bytes')}
    source = source_authority(req.get('source_authority'), project, held)
    detector = detector_descriptor(req.get('detector_seal'), uid, project, held)
    selected = []
    for method in methods:
        roles = sorted(set(method.get('roles', ())) & {'general', 'target'})
        if not roles:
            continue
        need(method.get('key') and method.get('method_binding_sha256'), 'Real method must have an actual frozen scientific signature')
        selected.append({**copy.deepcopy(method), 'roles': roles})
        for name, row in method.get('held_files', {}).items():
            checked_ref({'path': name, **row}, project, held)
    need({role for method in selected for role in method['roles']} == {'general', 'target'},
         'Both general and target methods must be fixed before real inference')
    if source['status'] != 'unknown':
        need(all(m.get('family') == 'les_pipeline_emission' and not m.get('diagnostic_only') for m in selected),
             'Verified-source real execution requires complete ordinary pipeline providers')
    baselines = req.get('baseline_references')
    need(isinstance(baselines, list) and {r.get('role') for r in baselines} == {'e05', 'lk'} and len(baselines) == 2,
         'Bind the actual already-once-evaluated E05 and LK tracking references; do not rerun them')
    for row in baselines:
        path = checked_ref(row.get('reference'), project, held)
        need(path.is_relative_to(project / 'outputs/v3'), 'Baseline real evidence must be the preserved V3 result')
        old = runtime.read_json(path)
        need(old.get('component') == row['role']
             and old.get('frames_sha256') == FIXED_FILES['data/real/native_2p5m/frames.npy']
             and old.get('metadata_sha256') == FIXED_FILES['data/real/native_2p5m/metadata.json']
             and old.get('full_q_pipeline_validated') is False and old.get('q_estimated_kg_h') is None
             and old.get('real_emission_accuracy_claim') is False and old.get('real_flow_accuracy_claim') is False
             and [v.get('scale') for v in old.get('scales', [])] == [1, 2, 3, 4, 8],
             'Preserve all original baseline scales and their source/accuracy limitations')
    baseline_suboperations = None
    if source['status'] != 'unknown':
        import les_real_baselines as cached_baselines
        hold(inside(project, 'scripts/les_real_baselines.py'), project, held)
        baseline_suboperations = cached_baselines.describe(req.get('conditional_baselines'), source,
            FIXED_FILES, SHAPE, baselines, project, held, sys.modules[__name__])
    else:
        need(req.get('conditional_baselines') is None, 'Unknown-source real execution cannot schedule conditional Q baselines')
    for name in SOURCES:
        hold(inside(project, name), project, held)
    binding = {'schema': 'plume_wind_observed_aviris3_binding_v1', 'protocol_uid': uid,
               'files': files, 'shape': list(SHAPE), 'events': 1, 'frames': 3,
               'times_s': [0., 15., 27.], 'gsd_m': 2.5, 'input_units': 'ppm*m',
               'modality': 'SWIR methane concentration enhancement', 'development_observed': True,
               'emission_truth_available': False, 'source_authority': source,
               'primary_audit_files': {k: held[k] for k in PRIMARY_FILES}}
    result = {'schema': 'plume_wind_les_real_spec_v1', 'request': plan_ref, 'input_binding': binding,
            'detector': detector, 'methods': selected, 'baseline_references': baselines,
            'holds': held, 'all_model_and_calibration_choices_precede_real': True}
    if baseline_suboperations is not None:
        result['baseline_suboperations'] = baseline_suboperations
    return result


def final_real_operations(methods, real_plan_ref, project=ROOT):
    spec = real_spec(methods, real_plan_ref, project)
    signature = {'family': FAMILY, 'protocol_uid': spec['input_binding']['protocol_uid'],
                 'input_binding': spec['input_binding'], 'real_spec': spec}
    op = 'real_aviris3_' + digest_json(signature)[:20]
    out = 'outputs/les/real/' + op
    node = {'id': op, 'kind': 'real_pipeline', 'split': SPLIT, 'execution_backend': 'gpu_evaluation',
            'requires': [], 'signature': signature, 'signature_sha256': digest_json(signature),
            'five_stages_accounted': True, 'expected_outputs': [out],
            'argv': [str(Path(project).parent / '.venv/bin/python'), '-B', '-u',
                     str(Path(project) / 'scripts/les_real.py'), '--operation-id', op, '--device', 'cuda']}
    return {'operations': [node], 'input_bindings': {SPLIT: spec['input_binding']}, 'held_files': spec['holds']}


def begin_real(operation_id, project=ROOT):
    """Admit the concrete sealed operation before loading frames/models or forward."""
    import les_final as final
    project = Path(project).resolve()
    safe_tag(operation_id)
    seal_path = project / 'outputs/les/selection_seal.json'
    seal = runtime.read_json(seal_path)
    need(seal.get('status') == 'sealed' and seal.get('addendum_sha256') == runtime.ADDENDUM_SHA256,
         'Seal all general/target/model/calibration choices before real inference')
    plan = runtime.read_json(checked_ref(seal.get('plan'), project))
    final.validate_plan(plan, project)
    need(plan['general'] == seal.get('general') and plan['target'] == seal.get('target')
         and plan['holds'] == seal.get('holds'), 'Real inference cannot follow changed selection metadata')
    nodes = [n for n in plan['operations'] if n['id'] == operation_id]
    need(len(nodes) == 1 and nodes[0]['kind'] == 'real_pipeline' and nodes[0]['split'] == SPLIT,
         'Unknown real final operation')
    node = nodes[0]
    need(seal.get('allowed_final_operations', {}).get(operation_id) ==
         {'split': SPLIT, 'signature_sha256': digest_json(node['signature'])}, 'Real operation is absent from the immutable selection seal')
    verify_holds(node['signature']['real_spec']['holds'], project)
    need(not node.get('requires'), 'This one-event real producer must have no hidden inference dependency')
    out = inside(project, node['expected_outputs'][0])
    need(out.is_relative_to(project / 'outputs/les/real') and not out.exists(), 'Preserve every existing real inference attempt')
    directory = project / 'outputs/les/final_operations'
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / (operation_id + '.json')
    with file_lock(directory / '.admission.lock', nonblocking=True):
        need(not marker.exists(), 'Real operation already attempted; never auto-retry')
        value = {'schema': 'plume_wind_les_final_operation_v1', 'status': 'started', 'utc': runtime.now(),
                 'operation_id': operation_id, 'split': SPLIT, 'signature': node['signature'],
                 'selection_seal_sha256': runtime.file_record(seal_path)['sha256']}
        with marker.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, sort_keys=True, allow_nan=False)
            stream.flush(); os.fsync(stream.fileno())
        with (project / 'outputs/les/test_ledger.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(value, sort_keys=True, allow_nan=False) + '\n')
            stream.flush(); os.fsync(stream.fileno())
    return node, marker, out


def load_native(binding, project=ROOT):
    verify_holds(binding['files'], project)
    frames = np.load(inside(project, 'data/real/native_2p5m/frames.npy'), allow_pickle=False)
    metadata = runtime.read_json(inside(project, 'data/real/native_2p5m/metadata.json'))
    need(frames.dtype == np.float32 and frames.shape == SHAPE and np.isfinite(frames).all(), 'The observed native triplet must remain finite float32 without resizing')
    need(metadata.get('times_s') == [0., 15., 27.] and metadata.get('gsd_m') == 2.5
         and metadata.get('input_units') == 'ppm*m' and metadata.get('source_rc_status') == 'unknown_not_supplied',
         'Do not edit native metadata or add an inferred source to it')
    return frames


def unknown_stages(context):
    blocked = {'status': 'blocked_missing_verified_source', 'downstream_model_calls': 0, 'output': None}
    return [
        {'step': 1, 'name': 'detector_probability_maps', 'status': 'complete', 'model_forward_calls': 3 if context == 'single' else 1,
         'plume_presence_decision': None, 'reason': 'Probability maps are source-free; the source-connected presence rule is not'},
        {'step': 2, 'name': 'source_connected_common_gate', **blocked},
        {'step': 3, 'name': 'denoise', **blocked},
        {'step': 4, 'name': 'velocity', **blocked},
        {'step': 5, 'name': 'emission', **blocked}]


def known_stage_outcomes(observed, result, providers, flow_method, mode, suffix, value, gate_file):
    """Returned observations/configuration only; no invented neural forward counts."""
    detected = bool(observed['detected'])
    returned = bool(result['downstream_called'])
    mass_name = suffix.split('|')[2]
    flow_dn = providers.get('flow_denoiser') is not None
    mass_dn = providers.get('mass_denoisers', {}).get(mass_name) is not None
    velocities = result.get('velocities', {})
    finite = []
    for name, vector in velocities.items():
        if vector is not None and len(vector) >= 2 and all(math.isfinite(float(x)) for x in vector[:2]):
            finite.append(name)
    skipped = 'skipped_detector_rejected'
    dn_status = skipped if not detected else ('configured_route_returned_without_separate_DN_telemetry'
        if (flow_dn or mass_dn) and returned else 'not_configured_for_selected_route')
    motion_status = skipped if not detected else ('not_configured_stripe_only' if flow_method == 'none'
        else 'finite_motion_variants' if finite else 'no_finite_motion_output')
    return [
        {'step': 1, 'name': 'detector_probability_maps', 'status': 'detected' if detected else 'rejected',
         'detected': detected, 'probabilities_reused_from_shared_detector': True},
        {'step': 2, 'name': 'source_connected_common_gate',
         'status': skipped if not detected else 'early_gate_applied' if mode == 'gated' else 'early_gate_bypassed',
         'mode': mode, 'common_gate_file': gate_file, 'same_gate_for_three_frames': True},
        {'step': 3, 'name': 'denoise', 'status': dn_status,
         'flow_DN_configured': flow_dn, 'selected_mass_DN_configured': mass_dn,
         'selected_mass_option': mass_name, 'estimate_case_returned': returned,
         'separate_forward_counts_measured': False,
         'unselected_mass_DN_names': sorted(k for k, m in providers.get('mass_denoisers', {}).items()
                                            if m is not None and k != mass_name)},
        {'step': 4, 'name': 'velocity', 'status': motion_status, 'flow_provider': flow_method,
         'finite_variant_names': sorted(finite), 'pixel_fields_returned': result.get('fields') is not None,
         'separate_forward_counts_measured': False, 'flow_accuracy_evaluated': False},
        {'step': 5, 'name': 'emission', 'status': skipped if not detected else 'finite_estimate' if value is not None else 'no_output',
         'estimate_kg_h': value, 'selected_estimator': suffix.split('|')[-1], 'accuracy_evaluated': False}]


def reported_known_stages(context, results):
    stages = unknown_stages(context)
    stages[0]['plume_presence_decision'] = 'per_selected_method'
    stages[0].pop('reason', None)
    for stage in stages[1:]:
        stage.update(status='reported_per_method', output='method_results', downstream_model_calls=None,
                     exact_forward_counts_measured=False,
                     method_outcomes=[{'key': row['key'], 'roles': row['roles'],
                                       'outcome': copy.deepcopy(row['stage_outcomes'][stage['step'] - 1])}
                                      for row in results])
    return stages


def known_outputs(frames, probabilities, spec, out, *, device='cpu', project=ROOT):
    """Future independent-source path, using the exact selected pipeline helpers."""
    import les_pipeline as pipeline
    import les_grid as grid
    from plume_wind.input_pipeline import transform_probabilities
    from plume_wind.pipeline_estimation import estimate_case
    source = spec['input_binding']['source_authority']['source_rc']
    need(source is not None, 'No downstream model may run with a missing source')
    results = []
    for i, method in enumerate(spec['methods']):
        resolved = pipeline.resolve_final_method(method, project)
        state = pipeline.construct(inside(project, resolved['spec']['path']), device=device, project=project)
        need(state['profile_sha256'] == method['pipeline_profile_sha256'], 'Real pipeline differs from the preselected profile')
        model_pipeline = state['pipeline']
        need(model_pipeline.mode in ('gated', 'ungated', 'bypass'), 'No real oracle gate')
        model_pipeline.verify()
        if model_pipeline.mode == 'bypass':
            observed = model_pipeline.observe(frames, source)
        else:
            need(model_pipeline.profile['detector']['seal'] == spec['detector']['seal'], 'Real method changed the frozen detector')
            observed = transform_probabilities(frames, source, probabilities, mode=model_pipeline.mode,
                                               gate_parameters=spec['detector']['gate_parameters'])
        raw = grid.raw_key(method['key']); suffix = raw.split('|', 1)[1]
        confidence_args = {} if state['providers'].get('velocity_context') is None else {'original_raw': frames}
        result = estimate_case(observed, {'source_rc': source, 'gsd_m': 2.5, 'frame_times_s': [0., 15., 27.]},
                               state['providers'], state['emission_config'], only=suffix, **confidence_args)
        value = result['estimates'].get(suffix)
        if value is not None and math.isfinite(value) and grid.corrected(method['key']):
            bank = pipeline.load_bank(state['profile_sha256'], project)
            entry = bank['entries'][raw]
            need(digest_json(entry) == method['calibration_entry_sha256'], 'Real scalar differs from the frozen CAL-only factor')
            value *= entry['factor']
        np.save(out / f'method_{i}_gate.npy', observed['gate'], allow_pickle=False)
        if result.get('fields') is not None:
            # Arrays may be a tuple/dict, depending on the unchanged flow provider.
            fields = result['fields']
            if isinstance(fields, dict):
                for name, array in fields.items():
                    if isinstance(array, np.ndarray):
                        safe_tag(name); np.save(out / f'method_{i}_field_{name}.npy', array, allow_pickle=False)
        status = 'complete' if result['downstream_called'] else 'skipped_detector_rejected'
        value = float(value) if value is not None and math.isfinite(value) else None
        outcomes = known_stage_outcomes(observed, result, state['providers'],
            state.get('profile', {}).get('specification', {}).get('flow', {}).get('method', 'not_instrumented'),
            model_pipeline.mode, suffix, value, f'method_{i}_gate.npy')
        outcomes[4].update(calibration_configured=grid.corrected(method['key']),
                           calibration_applied_to_finite_Q=grid.corrected(method['key']) and value is not None)
        results.append({'roles': method['roles'], 'key': method['key'], 'method_binding_sha256': method['method_binding_sha256'],
                        'detected': bool(observed['detected']), 'status': status,
                        'estimate_kg_h': value, 'stage_outcomes': outcomes,
                        'downstream_estimate_case_calls': int(result['downstream_called']),
                        'emission_accuracy_evaluated': False})
        model_pipeline.verify()
    return results


def execute(operation_id, *, device='cpu', project=ROOT):
    if device == 'cuda':
        need(bool(os.environ.get('PLUME_WIND_LES_JOB_ID')), 'CUDA real inference requires the shared single-card LES job controller')
    node, marker, out = begin_real(operation_id, project)
    spec = node['signature']['real_spec']
    verify_holds(spec['holds'], project)
    frames = load_native(spec['input_binding'], project)
    baseline_results = None
    if spec.get('baseline_suboperations') is not None:
        import les_real_baselines as cached_baselines
        out.mkdir(parents=True, exist_ok=False)
        cached_baselines.reserve(spec['baseline_suboperations'], out, operation_id, project)
        baseline_results = cached_baselines.execute(frames, spec['baseline_suboperations'], out,
            device=device, project=project, verify_inputs=lambda: verify_holds(spec['holds'], project))
    # Model loading as well as every forward happens after the durable START.
    from plume_wind.detector import load_detector, probability_maps
    model, ck = load_detector(checked_ref(spec['detector']['checkpoint'], project), device=device, project=project)
    need(ck.get('_protocol_verified') is True and ck.get('_checkpoint_sha256') == spec['detector']['checkpoint']['sha256']
         and ck.get('_completion_sha256') == spec['detector']['completion']['sha256']
         and ck.get('_completion', {}).get('protocol_uid') == spec['input_binding']['protocol_uid'],
         'Real detector must be the actual completed frozen model')
    probabilities = probability_maps(model, frames, context=ck['context'], device=device)
    need(probabilities.dtype == np.float32 and probabilities.shape == frames.shape and np.isfinite(probabilities).all()
         and (probabilities >= 0).all() and (probabilities <= 1).all(), 'Save actual unquantized native detector probabilities')
    if baseline_results is None:
        out.mkdir(parents=True, exist_ok=False)
    np.save(out / 'probabilities.npy', probabilities, allow_pickle=False)
    unknown = spec['input_binding']['source_authority']['status'] == 'unknown'
    if unknown:
        stages = unknown_stages(ck['context'])
        results = [{'roles': m['roles'], 'key': m['key'], 'method_binding_sha256': m['method_binding_sha256'],
                    'status': 'blocked_missing_verified_source', 'estimate_kg_h': None,
                    'downstream_estimate_case_calls': 0, 'emission_accuracy_evaluated': False} for m in spec['methods']]
    else:
        results = known_outputs(frames, probabilities, spec, out, device=device, project=project)
        stages = reported_known_stages(ck['context'], results)
    files = {p.name: runtime.file_record(p) for p in sorted(out.iterdir()) if p.is_file()}
    manifest = {'schema': MANIFEST_SCHEMA, 'status': 'complete', 'operation_id': operation_id,
                'signature_sha256': node['signature_sha256'], 'input_binding': spec['input_binding'],
                'source_status': spec['input_binding']['source_authority']['status'], 'stages': stages,
                'method_results': results, 'baseline_references': spec['baseline_references'],
                'baseline_scope': 'preserved prior once-only detector/gate-bypass tracking diagnostics; no new baseline forward',
                'detector': spec['detector'], 'files': files,
                'all_five_stages_accounted': True, 'emission_truth_available': False,
                'real_emission_accuracy_evaluated': False, 'satellite_performance_claim': False,
                'plume_height_or_parallax_resolved': False, 'post_real_model_selection_allowed': False,
                'utc': runtime.now()}
    if baseline_results is not None:
        manifest.update(baseline_results=baseline_results, baseline_suboperations=spec['baseline_suboperations'],
            baseline_scope='Three presealed native-scale1 conditional-Q suboperations; exact prior global vectors reused, detector/gate bypassed independently of primary outcomes; five-scale tracking records unchanged')
    source = spec['input_binding']['source_authority']
    if source['status'] == INFERRED_STATUS:
        manifest.update(source_assumption=copy.deepcopy(source), inferred_campaign_location_diagnostic=True,
            verified_same_event_source=False, real_Q_accuracy_verified=False,
            real_flow_accuracy_verified=False, real_flow_accuracy_evaluated=False)
        for item in manifest['stages']:
            item['source_authority_status'] = INFERRED_STATUS
            item['campaign_link_inferred'] = True
        for item in manifest['method_results']:
            item.update(source_authority_status=INFERRED_STATUS, campaign_link_inferred=True,
                        real_Q_accuracy_verified=False, real_flow_accuracy_verified=False)
            for stage in item['stage_outcomes']:
                stage.update(source_authority_status=INFERRED_STATUS, campaign_link_inferred=True)
        for stage in manifest['stages'][1:]:
            stage['method_outcomes'] = [{'key': row['key'], 'roles': row['roles'],
                'outcome': copy.deepcopy(row['stage_outcomes'][stage['step'] - 1])}
                for row in manifest['method_results']]
    verify_holds(spec['holds'], project)
    with (out / 'run_manifest.json').open('x', encoding='utf-8') as stream:
        json.dump(manifest, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.flush(); os.fsync(stream.fileno())
    runtime.end_final(marker, sorted(out.iterdir()))
    return verify_final_real_operation(node, project)


def verify_final_real_operation(node, project=ROOT):
    need(node.get('kind') == 'real_pipeline' and node.get('split') == SPLIT
         and node.get('signature_sha256') == digest_json(node.get('signature')), 'Wrong real final operation')
    spec = node['signature']['real_spec']
    verify_holds(spec['holds'], project)
    root = Path(project)
    marker_path = root / 'outputs/les/final_operations' / (node['id'] + '.json')
    marker = runtime.read_json(marker_path)
    need(marker.get('status') == 'complete' and marker.get('signature') == node['signature']
         and marker.get('selection_seal_sha256') == runtime.file_record(root / 'outputs/les/selection_seal.json')['sha256'],
         'Incomplete/changed real attempt; never auto-repeat')
    evidence = marker.get('evidence', {})
    need(evidence, 'Real completion must contain actual saved output evidence')
    for name, expected in evidence.items():
        checked_ref({'path': name, **expected}, project)
    out = inside(project, node['expected_outputs'][0])
    value = runtime.read_json(out / 'run_manifest.json')
    need(value.get('schema') == MANIFEST_SCHEMA and value.get('status') == 'complete'
         and value.get('signature_sha256') == node['signature_sha256'] and value.get('input_binding') == spec['input_binding']
         and value.get('all_five_stages_accounted') is True and value.get('real_emission_accuracy_evaluated') is False
         and value.get('emission_truth_available') is False and value.get('satellite_performance_claim') is False,
         'Real diagnostic differs from its preselected scientific scope')
    expected_files = {str(p.relative_to(root).as_posix()): runtime.file_record(p) for p in sorted(out.iterdir()) if p.is_file()}
    need(evidence == expected_files and not any(p.is_dir() for p in out.iterdir()), 'Real output inventory is incomplete or has unregistered files')
    need({name: runtime.file_record(out / name) for name in value['files']} == value['files'], 'Real output member changed')
    probabilities = np.load(out / 'probabilities.npy', allow_pickle=False, mmap_mode='r')
    need(probabilities.dtype == np.float32 and probabilities.shape == SHAPE and np.isfinite(probabilities).all()
         and (probabilities >= 0).all() and (probabilities <= 1).all(), 'Real probabilities must remain full native float32 maps')
    need([v.get('step') for v in value.get('stages', [])] == [1, 2, 3, 4, 5], 'Every real pipeline stage must be reported')
    if spec['input_binding']['source_authority']['status'] == 'unknown':
        need(value.get('source_status') == 'unknown' and all(v.get('status') == 'blocked_missing_verified_source'
             and v.get('downstream_model_calls') == 0 and v.get('output') is None for v in value['stages'][1:]),
             'Missing-source gate/downstream inference must remain blocked')
        need(all(v.get('estimate_kg_h') is None and v.get('downstream_estimate_case_calls') == 0
                 for v in value['method_results']) and set(value['files']) == {'probabilities.npy'},
             'Unknown-source real run cannot contain a fabricated gate, velocity, or emission')
    if spec['input_binding']['source_authority']['status'] == INFERRED_STATUS:
        need(value.get('source_status') == INFERRED_STATUS
             and value.get('source_assumption') == spec['input_binding']['source_authority']
             and value.get('inferred_campaign_location_diagnostic') is True
             and all(value.get(k) is False for k in ('verified_same_event_source', 'real_Q_accuracy_verified',
                 'real_flow_accuracy_verified', 'real_flow_accuracy_evaluated')),
             'Inferred campaign diagnostics must retain unknown geolocation/accuracy and cannot become verified')
        need(all(v.get('source_authority_status') == INFERRED_STATUS and v.get('campaign_link_inferred') is True
                 for v in value['stages']) and all(v.get('source_authority_status') == INFERRED_STATUS
                 and v.get('campaign_link_inferred') is True and v.get('real_Q_accuracy_verified') is False
                 and v.get('real_flow_accuracy_verified') is False and v.get('emission_accuracy_evaluated') is False
                 for v in value['method_results']), 'Every inferred stage/Q result must retain its assumption label')
    if spec['input_binding']['source_authority']['status'] != 'unknown':
        for row in value['method_results']:
            outcomes = row.get('stage_outcomes', [])
            need([s.get('step') for s in outcomes] == [1, 2, 3, 4, 5]
                 and outcomes[0].get('detected') is row.get('detected')
                 and outcomes[4].get('estimate_kg_h') == row.get('estimate_kg_h')
                 and outcomes[4].get('accuracy_evaluated') is False
                 and outcomes[3].get('flow_accuracy_evaluated') is False,
                 'Every known-location method needs actual observed five-stage outcome metadata')
            if not row['detected']:
                need(row.get('estimate_kg_h') is None and row.get('downstream_estimate_case_calls') == 0
                     and all(s.get('status') == 'skipped_detector_rejected' for s in outcomes[1:]),
                     'Detector rejection cannot claim downstream execution')
        for stage in value['stages'][1:]:
            need(stage.get('status') == 'reported_per_method' and stage.get('method_outcomes') ==
                 [{'key': row['key'], 'roles': row['roles'],
                   'outcome': row['stage_outcomes'][stage['step'] - 1]} for row in value['method_results']],
                 'Aggregated stages must preserve the observed per-method outcomes')
    need(value.get('method_results') and [(r['roles'], r['key'], r['method_binding_sha256']) for r in value['method_results']] ==
         [(m['roles'], m['key'], m['method_binding_sha256']) for m in spec['methods']], 'Real diagnostic changed the preselected methods')
    if spec.get('baseline_suboperations') is not None:
        import les_real_baselines as cached_baselines
        need(value.get('baseline_suboperations') == spec['baseline_suboperations'], 'Real baseline choices changed after sealing')
        cached_baselines.verify_results(spec['baseline_suboperations'], value.get('baseline_results', []),
                                        out, node['id'], project)
    return reference(marker_path, root)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--operation-id', required=True)
    ap.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = ap.parse_args(argv)
    print(json.dumps(execute(args.operation_id, device=args.device), sort_keys=True))


if __name__ == '__main__':
    main()
