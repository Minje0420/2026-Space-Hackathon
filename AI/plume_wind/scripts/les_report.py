"""Verify explicit complete LES waves and report unchanged whole-population scores.

Primary selection uses the declared RB validation roles and the required frozen
detector architecture. The target objective remains an equal-weight four-noise macro.
Protected checks and the reused old val600 never participate in selection.
Reports are plain statements and machine-readable CSV/JSON, without Markdown tables.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
import copy
import re
import datetime as dt
from pathlib import Path, PurePosixPath
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
import numpy as np
import les_runtime as runtime
import les_velocity as velocity
import les_grid as grid
from v3_velocity import digest_json, file_lock

TOLS = ('10', '15', '20', '25', '30', '40', '50')
SUBSETS = ('all', 'gsd_ge10', 'snr_ge4', 'gsd_ge10_snr_ge4')
TARGETS = tuple(f'les_tval_n{level:03d}' for level in (25, 50, 100, 200))
RB_TARGETS = tuple(f'les_tval_rb_n{level:03d}' for level in (25, 50, 100, 200))
RULE = {'schema': 'plume_wind_les_selection_rule_v1', 'general': {'split': 'les_val', 'objective': 'max_within20_count',
    'ties': ['min_wrong_over50_count', 'min_median_absolute_relative_error_reported', 'lexicographic_key']},
    'target': {'splits': list(TARGETS), 'objective': 'max_equal_weight_mean_of_four_within20_rates',
    'ties': ['min_equal_weight_mean_wrong_over50_rates', 'min_mean_median_absolute_relative_error_reported', 'lexicographic_key'],
    'complete_all_four_required': True}, 'exclude': ['oracle_velocity', 'oracle_mask', 'hypothesis', 'calibration',
    'protected_final_roles', 'reused_legacy_validation'], 'all_rates': 'unchanged_v3_success_record_full_population_failures_in_denominator'}
MASK_RULE = copy.deepcopy(RULE)
MASK_RULE.update(schema='plume_wind_les_selection_rule_mask_add1_v1', addendum_sha256=runtime.ADDENDUM_SHA256)
MASK_RULE['general']['split'] = 'les_val_rb'
MASK_RULE['target']['splits'] = list(RB_TARGETS)
MASK_RULE['exclude'] += ['plain_validation_from_primary_ranking', 'empty_false_alarm_from_positive_Q_scoring']
MASK_RULE['general']['ties'].append('lexicographic_method_binding_sha256')
MASK_RULE['target']['ties'].append('lexicographic_method_binding_sha256')
PRIMARY_ARCHITECTURE = {'schema':'plume_wind_les_primary_architecture_v1',
    'family':'les_pipeline_emission','source':'mask_add1_required_detection_first',
    'detector_seal':'outputs/les/detector/selection_seal.json','require_canonical_primary_detector':True,
    'required_detections':'source_connected_presence_no_plume_means_no_output',
    'fixed_step_modes':['gated'],'evidenced_grid_option_modes':['gated','ungated'],
    'exclude':['transfer_A_B','complete_detection_gate_bypass','oracle','child_seed_replica'],
    'comparison_scores_and_role_eligibility_unchanged':True}
MASK_RULE['primary_candidate_architecture'] = copy.deepcopy(PRIMARY_ARCHITECTURE)


def selection_policy(fallback=None, *, project=ROOT):
    """Addendum policy is fixed before outcomes; plain fallback needs build-failure proof."""
    rule = copy.deepcopy(MASK_RULE)
    if fallback is None:
        return {'general_split': 'les_val_rb', 'targets': RB_TARGETS, 'general_basis': 'les_val_rb_only',
                'target_basis': 'equal_weight_four_rb_target_validation_noise_levels', 'rule': rule,
                'rule_filename': 'selection_rule_mask_add1.json', 'rb_fallback': None}
    path = bound(project, fallback)
    proof = runtime.read_json(path)
    registry=runtime.read_json(Path(project)/'data/les/les_fixed_manifest.json')
    catalog=Path(project)/'data/backgrounds/background_catalog.json'
    need(not any('_rb' in name for name in registry.get('entries',{}))
         and not (catalog.exists() and runtime.read_json(catalog).get('status')=='complete'),
         'Real-background inputs are available; do not replace RB ranking with a plain-data fallback')
    need(proof.get('schema') == 'plume_wind_les_rb_fallback_v1'
         and proof.get('status') == 'build_failed_explained' and proof.get('addendum_sha256') == runtime.ADDENDUM_SHA256
         and proof.get('protocol_uid') == registry['protocol_uid']
         and proof.get('attempts_complete') is True and isinstance(proof.get('reason'), str)
         and len(proof['reason'].strip()) >= 50 and proof.get('evidence'),
         'Plain fallback requires completed RB build-failure evidence, never an unbuilt/pending shortcut')
    need(not any(word in proof['reason'].lower() for word in ('not yet', 'todo', 'pending', 'will build')),
         'Pending RB preparation is not a build-failure fallback')
    for ref in proof['evidence']:
        need(isinstance(ref, dict) and runtime.file_record(bound(project, ref.get('path'))) ==
             {key: ref.get(key) for key in ('sha256', 'bytes')}, 'RB build-failure evidence changed')
    evidence = {'path': path.relative_to(project).as_posix(), **runtime.file_record(path)}
    rule['general']['split'] = 'les_val'; rule['target']['splits'] = list(TARGETS)
    rule['rb_fallback'] = evidence
    return {'general_split': 'les_val', 'targets': TARGETS, 'general_basis': 'les_val_only',
            'target_basis': 'equal_weight_four_target_validation_noise_levels', 'rule': rule,
            'rule_filename': 'selection_rule_mask_add1_fallback.json',
            'rb_fallback': {'status': 'build_failed_explained', 'reason': proof['reason'], 'evidence': evidence}}

def need(ok, message):
    if not ok:
        raise ValueError(message)

def bound(root, relative):
    need(isinstance(relative, str) and relative and '\\' not in relative and not Path(relative).is_absolute(), 'Use a portable relative evidence path')
    need(all(part not in ('', '.', '..') for part in relative.split('/')), 'Unsafe evidence path')
    path = Path(root).joinpath(*PurePosixPath(relative).parts)
    need(path.resolve().is_relative_to(Path(root).resolve()) and not any(parent.is_symlink() for parent in (path, *path.parents)), 'Evidence escapes through a link')
    return path

class Facts:
    def __init__(self, split):
        self.name, self.meta, self.truth, self.binding = split.name, split.meta, split.truth, split.binding
        self.subsets, self.held = split.subsets, split.held
        self.subset_n = {key: int(mask.sum()) for key, mask in self.subsets.items()}
        self.gsd_n = dict(Counter(f"{float(row['gsd_m']):g}" for row in self.meta))
    def __len__(self):
        return len(self.meta)

def split_facts(name):
    return Facts((runtime.EmptySplit if name in runtime.EMPTY_SPLITS else runtime.FrozenSplit)(name))

def empty_item(item):
    return item['split'] in runtime.EMPTY_SPLITS

def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)

def validate_counts(row, n):
    need(type(row.get('n')) is int and row['n'] == n, 'A full population/subset/GSD denominator was altered')
    got, wrong = row.get('reported'), row.get('wrong_over_50pct')
    need(type(got) is int and 0 <= got <= n and type(wrong) is int and 0 <= wrong <= got, 'Invalid output/gross-error count')
    success = row.get('success', {})
    need(set(success) == set(TOLS), 'Missing or extra tolerance')
    values = [success[key] for key in TOLS]
    need(all(type(value) is int and 0 <= value <= got for value in values) and values == sorted(values), 'Success counts must be monotone and cannot omit abstentions')
    need(wrong == got - success['50'], 'Wrong-over50 count differs from the unchanged success definition')
    for key in ('median_abs_rel_error_reported', 'p90_abs_rel_error_reported', 'median_signed_rel_error_reported'):
        value = row.get(key)
        need((value is None) if got == 0 else finite_number(value), 'Reported error summary is missing/nonfinite')
    if got:
        need(0 <= row['median_abs_rel_error_reported'] <= row['p90_abs_rel_error_reported'], 'Invalid median/p90 absolute error')

def validate_record(row, facts):
    need(set(row.get('subsets', {})) == set(SUBSETS), 'All four fixed subsets are required')
    for name in SUBSETS:
        validate_counts(row['subsets'][name], facts.subset_n[name])
    groups = row.get('per_pixel_size', {})
    need(set(groups) == set(facts.gsd_n), 'Pixel-size report discarded or invented a sensor group')
    for name, n in facts.gsd_n.items():
        validate_counts(groups[name], n)
        need(groups[name].get('no_output') == n - groups[name]['reported'], 'Per-GSD no-output count differs')
    all_ = row['subsets']['all']
    for field in ('n', 'reported', 'wrong_over_50pct'):
        need(sum(value[field] for value in groups.values()) == all_[field], 'GSD partitions do not cover the whole population')
    for tolerance in TOLS:
        need(sum(value['success'][tolerance] for value in groups.values()) == all_['success'][tolerance], 'Per-GSD successes differ from the full score')
    need(row.get('method_binding_sha256') == digest_json(row.get('method_signature')), 'Method signature/hash differs')

def raw_signature(row):
    value = row['method_signature']
    return value.get('raw_method', value)

def eligible(row, table, facts):
    sig = raw_signature(row)
    oracle = grid.diagnostic(grid.raw_key(row['key']), table)
    need(sig.get('diagnostic_only') is oracle and row.get('diagnostic_only') is oracle, 'Oracle lineage was hidden by an eligible flag')
    value = facts.binding['role'] == 'val' and not oracle
    need(row.get('eligible_for_selection') is value, 'Result selection role contradicts its frozen dataset/lineage')
    return value

def freeze_rule(project=ROOT, *, rule=None, filename='selection_rule.json'):
    rule = RULE if rule is None else rule
    need(filename in ('selection_rule.json', 'selection_rule_mask_add1.json', 'selection_rule_mask_add1_fallback.json'), 'Unknown immutable selection rule namespace')
    path = Path(project) / 'outputs/les/report' / filename
    with file_lock(str(path) + '.lock'):
        if path.exists():
            need(runtime.read_json(path) == rule, 'Frozen selection rule cannot change after looking at results')
        else:
            grid.new_json(path, rule)
    return {'path': path.relative_to(project).as_posix(), **runtime.file_record(path)}

def median_for_order(row):
    value = row['subsets']['all']['median_abs_rel_error_reported']
    return float(value) if value is not None else math.inf

def general_order(item):
    row = item['record']
    all_ = row['subsets']['all']
    return (-all_['success']['20'], all_['wrong_over_50pct'], median_for_order(row), row['key'], row['method_binding_sha256'])

def primary_choice(item, project=ROOT):
    """Prospective architecture gate only; never change any numerical score."""
    def excluded(reason):return {'eligible':False,'reason':reason}
    if not item.get('eligible') or item['record'].get('diagnostic_only'):
        return excluded('not_ordinary_validation')
    if all(stage in ('A','B') for stage in item.get('stages',[item.get('stage')])):
        return excluded('transfer_recalibration_stage_is_comparison_only')
    if item.get('family')!='les_pipeline_emission':return excluded('comparison_only_without_required_detector_pipeline')
    root=Path(project).resolve();sealpath=root/PRIMARY_ARCHITECTURE['detector_seal']
    if not sealpath.exists():return excluded('canonical_primary_detector_not_frozen')
    need(sealpath.is_file() and not sealpath.is_symlink(),'Canonical primary detector seal is not an ordinary file')
    seal=runtime.read_json(sealpath)
    need(seal.get('schema')=='plume_wind_les_detector_seal_v1' and seal.get('status')=='frozen'
         and seal.get('addendum_sha256')==runtime.ADDENDUM_SHA256
         and not seal.get('replica_of') and seal.get('seal_role')!='full_pipeline_replica',
         'The canonical primary M1 seal must be an actual frozen primary detector')
    descriptor=item.get('method',{});ref=descriptor.get('profile',{})
    profilepath=bound(root,ref.get('path'))
    need(runtime.file_record(profilepath)=={k:ref.get(k) for k in ('sha256','bytes')},'Primary candidate profile bytes changed')
    document=runtime.read_json(profilepath);profile=document['profile'];sha=digest_json(profile)
    need(document.get('profile_sha256')==sha==descriptor.get('pipeline_profile_sha256')
         and raw_signature(item['record']).get('pipeline_profile_sha256')==sha,'Primary candidate changed its scored pipeline profile')
    pipeline=profile['input_pipeline'];mode=pipeline.get('mode')
    if (profile.get('diagnostic_only') or pipeline.get('diagnostic_only') or
            mode not in ('gated','ungated') or pipeline.get('detection_enabled') is not True):
        return excluded('detection_required_bypass_or_oracle_is_comparison_only')
    need(profile.get('specification',{}).get('mode')==mode and
         pipeline.get('gate_enabled') is (mode=='gated'),'Primary pipeline mode/detection/gate flags contradict its actual specification')
    detector=pipeline.get('detector',{})
    canonical={'path':PRIMARY_ARCHITECTURE['detector_seal'],**runtime.file_record(sealpath)}
    if detector.get('seal')!=canonical:return excluded('noncanonical_or_replica_detector')
    need(profile.get('protocol_uid')==seal.get('protocol_uid')==item['input_binding']['protocol_uid']
         and detector.get('checkpoint')==seal.get('checkpoint') and detector.get('completion')==seal.get('completion'),
         'Primary candidate changed the frozen detector protocol/weights/completion')
    for key in ('checkpoint','completion'):
        value=seal[key];need(runtime.file_record(bound(root,value['path']))=={k:value[k] for k in ('sha256','bytes')},
                             'The canonical detector weight/completion changed')
    from plume_wind.gating import parameter_sha256
    need(pipeline.get('gate_parameter_sha256')==seal.get('gate_parameter_sha256')==parameter_sha256(seal['gate_parameters'])
         and pipeline.get('gate_parameters')==seal['gate_parameters'],'Primary candidate changed the frozen CAL-selected common gate')
    policy=seal.get('gate_policy',{});kind=policy.get('mode')
    need(kind in ('fixed_step','grid_option_if_M2_no_gain'),'The frozen detector must declare the allowed gate policy')
    if kind=='grid_option_if_M2_no_gain':
        need(policy.get('options_fixed_before_downstream_training') is True and policy.get('evidence'),
             'An optional gate requires predeclared completed M2 evidence in the canonical detector freeze')
        for proof in policy['evidence']:
            need(runtime.file_record(bound(root,proof.get('path')))=={k:proof.get(k) for k in ('sha256','bytes')},
                 'Frozen M2 gate-option evidence changed or does not exist')
    if kind=='fixed_step' and mode!='gated':return excluded('fixed_step_requires_early_gate')
    return {'eligible':True,'reason':'canonical_detector_pipeline_'+mode,'detector_seal':canonical,'gate_policy':kind}


def choose_general(items, split='les_val', *, primary=False, project=ROOT):
    need(split in ('les_val', 'les_val_rb'), 'Only predeclared plain/RB general validation can rank methods')
    candidates = [item for item in items if item['split'] == split and item['eligible']
                  and (not primary or primary_choice(item,project)['eligible'])]
    return min(candidates, key=general_order) if candidates else None

def choose_target(items, targets=TARGETS, *, primary=False, project=ROOT):
    targets = tuple(targets)
    need(targets in (TARGETS, RB_TARGETS), 'Target ranking requires all four predeclared plain or RB noise regimes')
    groups = {}
    for item in items:
        if item['split'] in targets and item['eligible'] and (not primary or primary_choice(item,project)['eligible']):
            key = (item['record']['key'], item['record']['method_binding_sha256'])
            slot = groups.setdefault(key, {})
            need(item['split'] not in slot, 'Duplicate target method/noise result after deduplication')
            slot[item['split']] = item
    candidates, incomplete = [], []
    for (key, method), group in groups.items():
        if set(group) != set(targets):
            incomplete.append({'key': key, 'method_binding_sha256': method, 'missing_splits': sorted(set(targets) - set(group))})
            continue
        rows = [group[name]['record'] for name in targets]
        rates = [row['subsets']['all']['success']['20'] / row['subsets']['all']['n'] for row in rows]
        gross = [row['subsets']['all']['wrong_over_50pct'] / row['subsets']['all']['n'] for row in rows]
        median_average = sum(map(median_for_order, rows)) / 4
        candidates.append({'key': key, 'method_binding_sha256': method, 'macro_within20': sum(rates) / 4,
                           'macro_wrong_over50': sum(gross) / 4, 'mean_median_absolute_relative_error': median_average if math.isfinite(median_average) else None,
                           'noise_results': {name: group[name]['reference'] for name in targets}, 'noise_within20_rates': dict(zip(targets, rates))})
    best = min(candidates, key=lambda row: (-row['macro_within20'], row['macro_wrong_over50'],
        row['mean_median_absolute_relative_error'] if row['mean_median_absolute_relative_error'] is not None else math.inf, row['key'], row['method_binding_sha256'])) if candidates else None
    return best, incomplete

def _check_csv(path, row, facts):
    with path.open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    need(len(rows) == len(facts) and [int(value['index']) for value in rows] == list(range(len(facts))), 'Exact prediction CSV is truncated/reordered')
    for index, value in enumerate(rows):
        need(float(value['emission_true_kgph']) == float(facts.truth[index]) and float(value['gsd_m']) == float(facts.meta[index]['gsd_m']) and
             float(value['snr']) == float(facts.meta[index]['snr']), 'Prediction CSV changed the fixed case metadata/truth')
    values = np.asarray([float(value['emission_estimate_kgph']) for value in rows], dtype=np.float64)
    actual = runtime.make_record(row['key'], values, facts)
    need(actual['subsets'] == row['subsets'] and runtime.per_pixel_size(values, facts) == row['per_pixel_size'], 'Saved CSV does not reproduce the unchanged original scorer')

def validate_grid_method(row, doc, facts, table, bank):
    raw = raw_signature(row)
    need(raw.get('key') == grid.raw_key(row['key']) and raw.get('velocity_profile_sha256') == table['profile_sha256'] and
         raw.get('variant') == grid.variant_binding(table, '|'.join(row['key'].split('|')[1:3])) and
         raw.get('protocol_uid') == facts.binding['protocol_uid'], 'Method does not bind its actual frozen velocity/protocol')
    parts = grid.raw_key(row['key']).split('|')
    relevant = {name: doc['aux'][name] for name in (parts[3], parts[4], parts[6]) if name in doc['aux']}
    need(raw.get('auxiliary') == relevant and raw.get('runtime') == doc.get('runtime'), 'Method changed its actual auxiliary/runtime binding')
    if row.get('calibration_applied'):
        need(bank is not None and grid.corrected(row['key']), 'Corrected method lacks a full-les_cal bank')
        entry = grid.entry_for(bank, grid.raw_key(row['key']), raw, required=True)
        need(row['method_signature'] == grid.calibrated_signature(row['key'], raw, entry) and
             row.get('calibration_entry_sha256') == digest_json(entry), 'Scalar factor/method/entry changed')
    else:
        need(not grid.corrected(row['key']) and row.get('calibration_entry_sha256') is None, 'Raw method silently changed its scalar')
    return eligible(row, table, facts)

def load_wave(directory, facts_cache, project=ROOT):
    project, directory = Path(project).resolve(), Path(directory).resolve()
    need(directory.is_relative_to(project / 'outputs/les/results'), 'Explicit result wave escapes outputs/les/results')
    manifest_path = directory / 'run_manifest.json'
    manifest = runtime.read_json(manifest_path)
    family = manifest.get('family')
    need(manifest.get('schema') == grid.MANIFEST_SCHEMA and manifest.get('status') == 'complete' and family in ('les_emission_grid', 'les_sectional','les_pipeline_emission'), 'Explicit wave is incomplete or uses an unrecognized producer')
    if family == 'les_pipeline_emission':
        split=manifest.get('split')
        need(split in runtime.COUNTS and manifest.get('stage') in grid.STAGES and isinstance(manifest.get('mask_stage'),str)
             and manifest['mask_stage'],'Pipeline wave needs explicit complete split/stage/mask-stage provenance')
        if split not in facts_cache:facts_cache[split]=split_facts(split)
        facts=facts_cache[split]
        need(manifest.get('input_binding')==facts.binding and manifest.get('samples')==len(facts)
             and manifest.get('protocol_uid')==facts.binding['protocol_uid'],'Pipeline wave differs from its whole frozen population')
        held=runtime.file_record(manifest_path)
        try:import les_pipeline_validation as pipeline_validation
        except ImportError as exc:raise ValueError('Pipeline producer validator must be integrated before its results can be reported') from exc
        values=pipeline_validation.validate_wave(directory,facts,project)
        need(isinstance(values,list) and values and len(values)==manifest.get('combinations'),
             'Pipeline validator returned an empty/truncated/extra combination wave')
        identities=set()
        for item in values:
            row=item.get('record',{})
            need(item.get('split')==split and item.get('stage')==manifest['stage'] and item.get('family')==family
                 and item.get('input_binding')==facts.binding and row.get('method_binding_sha256')==digest_json(row.get('method_signature'))
                 and type(row.get('diagnostic_only')) is bool,'Pipeline item family/source/method binding differs')
            expected_eligible=facts.binding['role']=='val' and split not in runtime.EMPTY_SPLITS and not row['diagnostic_only']
            need(item.get('eligible') is expected_eligible,'Pipeline oracle/empty/protected role cannot be eligible for method selection')
            if split in runtime.EMPTY_SPLITS:
                need(row.get('family')=='les_empty_false_alarm' and row.get('positive_q_success_applicable') is False
                     and row.get('all',{}).get('n')==len(facts) and 'subsets' not in row and row['diagnostic_only'] is False,
                     'Empty pipeline output must retain separate false-alarm metrics, never positive-Q success')
            else:validate_record(row,facts)
            descriptor=item.get('method',{})
            need(descriptor.get('family')==family and descriptor.get('key')==row.get('key')
                 and descriptor.get('method_signature')==row['method_signature']
                 and descriptor.get('method_binding_sha256')==row['method_binding_sha256']
                 and descriptor.get('calibration_entry_sha256')==row.get('calibration_entry_sha256'),
                 'Pipeline method descriptor does not preserve its actual scored method')
            ref=item.get('reference',{})
            if 'wave' in ref:
                need(ref.get('wave')==directory.relative_to(project).as_posix() and ref.get('file')=='results.json'
                     and ref.get('key')==row.get('key'),'Pipeline reference metadata points to another wave or method')
                item['pipeline_reference']=copy.deepcopy(ref)
            if 'path' not in ref:
                need(ref.get('wave')==directory.relative_to(project).as_posix() and ref.get('file')=='results.json'
                     and ref.get('key')==row.get('key'),'Pipeline reference points to another wave/result/method')
                p=directory/'results.json'
                ref={'path':p.relative_to(project).as_posix(),**runtime.file_record(p),'key':row['key']}
                item['reference']=ref
            else:p=bound(project,ref.get('path'))
            need(runtime.file_record(p)=={k:ref.get(k) for k in ('sha256','bytes')},'Pipeline actual result reference changed')
            identity=(row.get('key'),row['method_binding_sha256'])
            need(isinstance(identity[0],str) and len(identity[0].split('|'))==7 and identity not in identities,
                 'Pipeline method key is invalid or duplicated')
            identities.add(identity)
            need(item.get('mask_stage',manifest['mask_stage'])==manifest['mask_stage'],'Pipeline mask-stage was relabeled')
            item['mask_stage']=manifest['mask_stage']
        need(runtime.file_record(manifest_path)==held,'Pipeline manifest changed during its independent validation')
        runtime.assert_held(facts.held)
        return values,{'path':manifest_path.relative_to(project).as_posix(),**held}
    section = None
    if family == 'les_sectional':
        import les_local as section
        need(manifest.get('stage') == 'S', 'Sectional methods must retain their explicit family/stage')
    split = manifest.get('split')
    need(manifest.get('stage') in grid.STAGES, 'Unknown experiment stage')
    if split == 'val600':
        need((manifest['stage'] == 'comparison' or family == 'les_sectional') and manifest.get('only'), 'Old validation can only report the selected exact cross-domain comparison')
    if split not in facts_cache:
        facts_cache[split] = split_facts(split)
    facts = facts_cache[split]
    need(manifest.get('input_binding') == facts.binding and manifest.get('samples') == len(facts) and
         manifest.get('protocol_uid') == facts.binding['protocol_uid'] and manifest.get('hypothesis') is False and manifest.get('noise_scale') == 1.0,
         'Wave binding differs from the actual whole registered population')
    files = manifest.get('files', {})
    need(files and 'run_manifest.json' not in files and manifest.get('records_files') and len(set(manifest['records_files'])) == len(manifest['records_files']), 'Wave member inventory is empty/duplicated')
    actual = {path.relative_to(directory).as_posix() for path in directory.rglob('*') if path.is_file() and path.name != '.grid.lock' and path != manifest_path}
    need(actual == set(files), 'Wave contains omitted/extra files or an incomplete publication')
    for relative, expected in files.items():
        need(runtime.file_record(bound(directory, relative)) == expected, 'Wave member SHA/size mismatch: ' + relative)
    held = {str(manifest_path): runtime.file_record(manifest_path)}
    mandatory_sources = {'scripts/les_grid.py', 'scripts/les_runtime.py', 'scripts/les_velocity.py', 'scripts/v3_grid.py',
                         'scripts/v3_velocity.py', 'scripts/verify_les_inputs.py', 'src/plume_wind/v3.py', 'src/plume_wind/nets.py', 'configs/v2.json'}
    if section:
        mandatory_sources |= {'scripts/les_local.py', 'scripts/v3_local.py', 'src/plume_wind/localflux.py'}
    need(mandatory_sources <= set(manifest.get('source_files', {})), 'Actual producer/loader/physics source snapshot is incomplete')
    for relative, expected in manifest.get('source_files', {}).items():
        snapshot = bound(directory, 'source_snapshot/' + relative)
        need(runtime.file_record(snapshot) == expected, 'Actual source snapshot differs')
    need(manifest['source_files'].get('src/plume_wind/v3.py', {}).get('sha256') == 'e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382', 'Original physics/scoring source was replaced')
    for record in manifest.get('aux', {}).values():
        path = bound(project, record['path'])
        need(runtime.file_record(path)['sha256'] == record['sha256'] and runtime.file_record(path.parent / 'completion.json')['sha256'] == record['completion_sha256'], 'Used auxiliary weight/proof changed')
        completion = runtime.read_json(path.parent / 'completion.json')
        domain = record.get('training_domain')
        expected_schema = 'plume_wind_les_aux_completion_v1' if domain == 'les_training' else 'plume_wind_aux_completion_v1'
        expected_split = 'les_cal' if domain == 'les_training' else 'cal300'
        need(domain in ('les_training', 'frozen_v3_transfer') and completion.get('schema') == expected_schema and
             completion.get('status') == 'complete' and completion.get('smoke') is False and
             completion.get('task') == record.get('task') and completion.get('checkpoint_sha256') == record['sha256'] and
             completion.get('val_split', completion.get('selection_split')) == expected_split and
             completion.get('val_count', completion.get('selection_count')) == 300, 'Auxiliary completion domain/task/full calibration proof differs')
        for relative, expected in record.get('runtime_dependencies', {}).items():
            need(runtime.file_record(bound(project, relative)) == expected, 'Used vendor/runtime dependency changed')
    snapshot = manifest.get('calibration_snapshot')
    bank = None
    if snapshot:
        path = bound(project, snapshot['path'])
        need(runtime.file_record(path) == {key: snapshot[key] for key in ('sha256', 'bytes')}, 'Immutable calibration snapshot changed')
        bank = grid.load_bank(path, facts.binding['protocol_uid'], section.CAL_SCHEMA if section else grid.CAL_SCHEMA)
        need(bank['version'] == manifest['calibration_version'], 'Calibration snapshot/version differs')
        need(bank.get('calibration_split', 'les_cal') == manifest.get('calibration_domain', 'les_cal'), 'Wave calibration domain differs from its actual bank')
    items = []
    for relative in manifest['records_files']:
        need(relative in files, 'Result file is absent from the member inventory')
        doc = runtime.read_json(bound(directory, relative))
        for field in ('schema', 'family', 'stage', 'split', 'samples', 'source_kind', 'input_binding', 'protocol_uid', 'source_files',
                      'aux', 'runtime', 'calibration_version', 'calibration_snapshot', 'final', 'only', 'final_operation'):
            expected = runtime.RESULT_SCHEMA if field == 'schema' else manifest[field]
            need(doc.get(field) == expected, 'Result document disagrees with its complete wave manifest: ' + field)
        need(doc.get('calibration_domain') == manifest.get('calibration_domain'), 'Result calibration domain disagrees with its manifest')
        if section:
            for field in ('tag', 'frame_inputs', 'emission_config'):
                need(doc.get(field) == manifest.get(field), 'Sectional method metadata differs from its wave')
            profile_sha = section.validate_document(doc, facts, project)
            table = None
        else:
            velocity_record = doc.get('velocity', {})
            path = bound(project, velocity_record['path'])
            need(runtime.file_record(path) == {key: velocity_record[key] for key in ('sha256', 'bytes')}, 'Used velocity table changed')
            table_data = runtime.read_json(path)
            table = velocity.validate_table(table_data, facts.binding, table_data['tag'], project, allow_diagnostic=not runtime.protected(split))
            need(table['profile_sha256'] == velocity_record['profile_sha256'], 'Used velocity profile differs')
            profile_sha = table['profile_sha256']
        records = doc.get('records', [])
        need(records and len({row.get('key') for row in records}) == len(records), 'Result file is empty/duplicates method keys')
        for row in records:
            validate_record(row, facts)
            selection_eligible = section.validate_method(row, doc, facts, profile_sha, bank) if section else validate_grid_method(row, doc, facts, table, bank)
            if runtime.protected(split):
                need(doc.get('final') is True and doc.get('only') == row['key'] and len(records) == 1 and not row['diagnostic_only'], 'Protected result contains an unsealed/extra/oracle method')
                operation = doc.get('final_operation', {})
                marker = runtime.read_json(bound(project, operation['marker_path']))
                seal_path = project / 'outputs/les/selection_seal.json'
                seal = runtime.read_json(seal_path)
                need(marker.get('selection_seal_sha256') == runtime.file_record(seal_path)['sha256'] and
                     seal.get('status') == 'sealed' and seal.get('basis') in ('les_val_only', 'les_val_rb_only') and
                     (seal.get('basis') != 'les_val_rb_only' or seal.get('addendum_sha256') == runtime.ADDENDUM_SHA256)
                     and seal.get('protocol_uid') == facts.binding['protocol_uid'], 'Final result uses a changed or ineligible selection seal')
                need(marker.get('status') == 'complete' and marker.get('operation_id') == operation['operation_id'] and
                     marker.get('signature') == (section.final_signature if section else grid.final_signature)(row['key'], facts.binding, row['method_binding_sha256'], row['calibration_entry_sha256']), 'Final operation is incomplete or differs from its pre-inference signature')
                allowed = seal.get('allowed_final_operations', {}).get(operation['operation_id'], {})
                need(allowed.get('split') == split and allowed.get('signature_sha256') == digest_json(marker['signature']), 'Final operation was not authorized by the actual selection seal')
                start_time, output_time = dt.datetime.fromisoformat(marker['utc']), dt.datetime.fromisoformat(doc['utc'])
                need(start_time.tzinfo is not None and output_time.tzinfo is not None and start_time <= output_time, 'Final journal was created after prediction output')
                expected_paths = [manifest_path, *[directory / name for name in files]]
                evidence = marker.get('evidence', {})
                for output in expected_paths:
                    relative_output = output.relative_to(project).as_posix()
                    need(evidence.get(relative_output, evidence.get(str(output))) == runtime.file_record(output), 'Final journal does not bind an actual output')
            if doc.get('only'):
                need(doc['only'] == row['key'] and len(records) == 1 and 'final_per_sample.csv' in files, 'Exact wave emitted extra/missing methods or CSV')
                _check_csv(directory / 'final_per_sample.csv', row, facts)
            item = {'split': split, 'stage': doc['stage'], 'eligible': selection_eligible, 'record': row,
                    'reference': {'path': (directory / relative).relative_to(project).as_posix(), **runtime.file_record(directory / relative), 'key': row['key']},
                    'input_binding': facts.binding, 'velocity_profile_sha256': profile_sha, 'family': family}
            items.append(item)
    need(len(items) == manifest.get('combinations'), 'Wave count does not match its actual records')
    runtime.assert_held(held)
    return items, {'path': manifest_path.relative_to(project).as_posix(), **held[str(manifest_path)]}

def deduplicate(items):
    found, duplicates = {}, 0
    for item in items:
        pair = (item['split'], item['record']['key'], item['record']['method_binding_sha256'])
        old = found.get(pair)
        if old is not None:
            need(old['record'] == item['record'] and old['input_binding'] == item['input_binding'], 'A reused method key changed its weights, coefficient, output or score; use a new alias')
            duplicates += 1
            old['stages'] = sorted(set(old.get('stages', [old['stage']])) | set(item.get('stages', [item['stage']])))
            continue
        item['stages'] = [item['stage']]
        found[pair] = item
    return list(found.values()), duplicates

def public_item(item):
    if item is None:
        return None
    value={'key': item['record']['key'], 'stage': item['stage'], 'split': item['split'],
            'method_binding_sha256': item['record']['method_binding_sha256'],
            'per_pixel_size': item['record']['per_pixel_size'], 'reference': item['reference']}
    if empty_item(item):value.update(positive_q_success_applicable=False,false_alarm_metrics=item['record']['all'])
    else:value['subsets']=item['record']['subsets']
    if item.get('family')=='les_pipeline_emission':
        value.update(family=item['family'],mask_stage=item.get('mask_stage'),method=copy.deepcopy(item['method']))
        if item.get('pipeline_reference'):value['pipeline_reference']=copy.deepcopy(item['pipeline_reference'])
    return value

def noise_level(split):
    return int(split.rsplit('_n', 1)[1]) if re.fullmatch(r'les_t(?:val|test)_(?:rb_)?n(?:025|050|100|200)', split) else None

def write_csv(path, rows, fields):
    with Path(path).open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--results-dirs', nargs='+', required=True, help='explicit complete wave directories, no recursive auto-discovery')
    ap.add_argument('--output-dir', required=True, help='fresh directory below outputs/les/report')
    ap.add_argument('--rb-fallback-proof', help='explicit completed RB build-failure proof; otherwise RB validation governs selection')
    args = ap.parse_args(argv)
    runtime.assert_scoring_unchanged()
    from les_pipeline_validation import validation_source_files
    validation_sources = validation_source_files(ROOT)
    policy = selection_policy(args.rb_fallback_proof,project=ROOT)
    rule = freeze_rule(ROOT,rule=policy['rule'], filename=policy['rule_filename'])
    out = Path(args.output_dir)
    out = (out if out.is_absolute() else ROOT / out).resolve()
    need(out.is_relative_to(ROOT / 'outputs/les/report') and out != ROOT / 'outputs/les/report', 'Use a fresh named report directory')
    directories = [(Path(value) if Path(value).is_absolute() else ROOT / value).resolve() for value in args.results_dirs]
    need(len(set(directories)) == len(directories), 'Explicit report wave list is duplicated')
    with file_lock(out / '.report.lock', nonblocking=True):
        need(not any(path.name != '.report.lock' for path in out.iterdir()), 'Report namespace already has an attempt; never overwrite')
        facts, items, sources = {}, [], []
        for directory in directories:
            values, source = load_wave(directory, facts)
            items.extend(values)
            sources.append(source)
        items, duplicates = deduplicate(items)
        need(items, 'Refuse an empty aggregate')
        primary_decisions={id(item):primary_choice(item,ROOT) for item in items}
        general = choose_general(items, policy['general_split'],primary=True,project=ROOT)
        target, incomplete = choose_target(items, policy['targets'],primary=True,project=ROOT)
        stages = {}
        for stage in grid.STAGES:
            candidates = [item for item in items if stage in item.get('stages', [item['stage']]) and (stage != 'B' or item['record']['calibration_applied'])]
            winner = choose_general(candidates, policy['general_split'])
            if winner:
                stages[stage] = {**public_item(winner), 'stage': stage}
        diagnostic_best = {}
        sectional_best = {}
        for item in items:
            if item.get('family') == 'les_sectional' and item['split'] == policy['general_split'] and item['eligible']:
                parts = grid.raw_key(item['record']['key']).split('|')
                label = parts[6] + ('_without_optical_flow' if parts[0] == 'none' else '')
                previous = sectional_best.get(label)
                if previous is None or general_order(item) < general_order(previous):
                    sectional_best[label] = item
            if item['split'] != policy['general_split'] or not item['record']['diagnostic_only']:
                continue
            signature = raw_signature(item['record'])
            true_velocity = signature.get('variant',{}).get('key_variant') == 'truth|truth'
            true_mask = (item.get('family')=='les_pipeline_emission' or grid.raw_key(item['record']['key']).split('|')[4] == 'oracle')
            label = 'true_velocity_and_mask' if true_velocity and true_mask else 'true_velocity' if true_velocity else 'true_mask'
            old = diagnostic_best.get(label)
            if old is None or general_order(item) < general_order(old):
                diagnostic_best[label] = item
        summary = {'schema': 'plume_wind_les_report_v1', 'status': 'complete', 'utc': runtime.now(),
                   'protocol_uid': next(iter(facts.values())).binding['protocol_uid'], 'selection_rule': rule,
                   'general_basis': policy['general_basis'], 'target_basis': policy['target_basis'],
                   'addendum_sha256': runtime.ADDENDUM_SHA256, 'rb_fallback': policy['rb_fallback'],
                   'general_best': public_item(general), 'target_best': target, 'target_incomplete_candidates': incomplete,
                   'primary_candidate_architecture':copy.deepcopy(PRIMARY_ARCHITECTURE),
                   'primary_choice_status':'selected' if general and target else 'pending_complete_required_detector_pipeline',
                   'primary_exclusion_counts':dict(Counter(value['reason'] for value in primary_decisions.values() if not value['eligible'])),
                   'stage_best': stages, 'combinations': len(items), 'identical_duplicates_deduplicated': duplicates,
                   'diagnostic_best': {name: public_item(item) for name, item in diagnostic_best.items()},
                   'sectional_best_by_estimator': {name: public_item(item) for name, item in sectional_best.items()},
                   'diagnostic_rows': sum(item['record']['diagnostic_only'] for item in items),
                   'empty_false_alarm_results':[{'key':item['record']['key'],'method_binding_sha256':item['record']['method_binding_sha256'],
                        'split':item['split'],'mask_stage':item.get('mask_stage'),'metrics':item['record']['all'],'reference':item['reference']}
                        for item in items if empty_item(item)],
                   'sources': sources, 'validation_source_files': validation_sources,
                   'simulation_only': True, 'satellite_performance_claim': False}
        need(len({value.binding['protocol_uid'] for value in facts.values()}) == 1, 'Cannot rank different frozen LES experiments together')
        all_rows, pixels, empty_rows = [], [], []
        display_keys = {grid.FROZEN_KEY, grid.FROZEN_KEY + '_cal', grid.E05_KEY, grid.E05_KEY + '_cal', grid.LK_KEY, grid.LK_KEY + '_cal'}
        display_keys.update(value['key'] for value in stages.values())
        display_keys.update(item['record']['key'] for item in sectional_best.values())
        if target:
            display_keys.add(target['key'])
        diagnostic_ids = {(item['record']['key'], item['record']['method_binding_sha256']) for item in diagnostic_best.values()}
        for item in sorted(items, key=lambda value: (value['split'], value['record']['key'])):
            row = item['record']
            base = {'split': item['split'], 'stage': item['stage'], 'noise_ppm_m': noise_level(item['split']), 'key': row['key'],
                    'eligible_for_selection': item['eligible'], 'diagnostic_only': row['diagnostic_only'], 'method_sha256': row['method_binding_sha256'],
                    'eligible_for_primary_choice':primary_decisions[id(item)]['eligible'],
                    'primary_choice_reason':primary_decisions[id(item)]['reason']}
            if empty_item(item):
                for gsd,score in [('all',row['all']),*sorted(row['per_pixel_size'].items())]:
                    empty_rows.append({**base,'mask_stage':item.get('mask_stage'),'gsd_m':gsd,**score})
                continue
            for subset in SUBSETS:
                score = row['subsets'][subset]
                all_rows.append({**base, 'subset': subset, **{key: score[key] for key in ('n', 'reported', 'wrong_over_50pct')},
                                 'no_output': score['n'] - score['reported'], **{f'success_{t}': score['success'][t] for t in TOLS},
                                 **{f'rate_{t}': score['success'][t] / score['n'] if score['n'] else None for t in TOLS}})
            for gsd, score in row['per_pixel_size'].items():
                pixels.append({**base, 'gsd_m': gsd, **{key: score[key] for key in ('n', 'reported', 'no_output', 'wrong_over_50pct')},
                               **{f'success_{t}': score['success'][t] for t in TOLS}, **{f'rate_{t}': score['success'][t] / score['n'] if score['n'] else None for t in TOLS}})
        fields = ['split', 'stage', 'noise_ppm_m', 'key', 'eligible_for_selection', 'diagnostic_only', 'method_sha256',
                  'eligible_for_primary_choice','primary_choice_reason']
        scores = ['n', 'reported', 'no_output', 'wrong_over_50pct', *['success_' + t for t in TOLS], *['rate_' + t for t in TOLS]]
        write_csv(out / 'ALL_COMBINATIONS.csv', all_rows, fields + ['subset'] + scores)
        write_csv(out / 'PER_NOISE_PER_GSD.csv', pixels, fields + ['gsd_m'] + scores)
        if empty_rows:
            write_csv(out/'EMPTY_FALSE_ALARMS.csv',empty_rows,fields+['mask_stage','gsd_m','n','detector_false_alarms',
                'detector_false_alarms_per100','detector_correct_rejections','pipeline_outputs','pipeline_false_alarms_per100','pipeline_correct_rejections'])
        grid.new_json(out / 'summary.json', summary)
        statements = ['Every number in this report is from simulation; none is satellite performance.',
                      'Success uses the unchanged V3 score and the full denominator, including no-output failures.',
                      'General method: '+policy['general_split']+' only; target method: equal-weight macro of '+','.join(policy['targets'])+'.',
                      'Calibration and checkpoint choice use their explicit full calibration domain, never validation or protected outcomes.',
                      'Tolerance order is +/-10,15,20,25,30,40,50 percent.']
        statements.append('Primary choices require the canonical frozen detector/presence pipeline; transfer and detector/gate-bypass rows remain comparison baselines.')
        if not general or not target:
            statements.append('A complete primary general/target choice is not available yet under the required detector architecture; comparison scores are retained.')
        for stage, best in stages.items():
            statements.append('Stage ' + stage + ' best on '+policy['general_split']+': ' + best['key'])
        if target:
            statements.append(f'Target method: {target["key"]}; four-noise equal-weight within20 macro={100*target["macro_within20"]:.4f}%.')
        elif incomplete:
            statements.append('No target candidate has all four full target-validation noise results yet; incomplete candidates are not ranked.')
        for item in sorted(items, key=lambda value: (value['split'], value['record']['key'])):
            if not (empty_item(item) or item['record']['key'] in display_keys or runtime.protected(item['split']) or
                    (item['record']['key'], item['record']['method_binding_sha256']) in diagnostic_ids):
                continue
            row = item['record']
            if empty_item(item):
                score=row['all']
                statements.append(f"{item['split']} mask-stage{item.get('mask_stage')} {row['key']}: empty N={score['n']}, detector false alarms/100={score['detector_false_alarms_per100']}, pipeline false alarms/100={score['pipeline_false_alarms_per100']}. No relative-Q success applies.")
                continue
            for subset in SUBSETS:
                score = row['subsets'][subset]
                rates = ', '.join(f"{100*score['success'][t]/score['n']:.2f}%" if score['n'] else 'n/a' for t in TOLS)
                statements.append(f"{item['split']} stage{item['stage']} {row['key']} subset{subset}: {rates}; N={score['n']}, output={score['reported']}, no-output={score['n']-score['reported']}, wrong>50%={score['wrong_over_50pct']}; diagnostic={row['diagnostic_only']}.")
        statements.append('Per-noise/per-pixel-size seven-tolerance counts, rates and no-output counts are in PER_NOISE_PER_GSD.csv; complete historical waves and exact final per-case CSVs remain bound in summary sources.')
        with (out / 'REPORT.txt').open('x', encoding='utf-8') as stream:
            stream.write('\n'.join(statements) + '\n')
        for value in facts.values():
            runtime.assert_held(value.held)
        for source in sources:
            need(runtime.file_record(ROOT / source['path']) == {key: source[key] for key in ('sha256', 'bytes')}, 'Source wave changed during report generation')
        need(validation_source_files(ROOT) == validation_sources, 'Report validator/helper source changed during report generation')
        print(json.dumps({'status': 'complete', 'combinations': len(items), 'general_key': general['record']['key'] if general else None,
                          'target_key': target['key'] if target else None, 'output_dir': str(out)}), flush=True)

if __name__ == '__main__':
    main()
