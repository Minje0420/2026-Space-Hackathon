"""Prepare, seal and audit a concrete once-only LES final dependency plan.

Preparation performs no prediction. It validates complete existing selection,
model, calibration and reproduction evidence and preflights current builders.
Protected output hashes are deliberately absent until an operation completes;
every scientific input/model/source hash must already exist before sealing.
"""
from __future__ import annotations
import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT.parent
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
import les_runtime as runtime
import les_grid as grid
import les_local as section
import les_report as report
import les_velocity as velocity
from plume_wind.data import load_config
from v3_velocity import digest_json, file_lock

REQUEST_SCHEMA = 'plume_wind_les_final_request_v1'
PLAN_SCHEMA = 'plume_wind_les_final_plan_v1'
PROTECTED = ('les_test_rb', 'les_test', 'les_test_rb_native',
             *tuple(f'les_ttest_rb_n{n:03d}' for n in (25, 50, 100, 200)), 'les_ttest_rb_native',
             *tuple(f'les_ttest_n{n:03d}' for n in (25, 50, 100, 200)), 'les_test_empty', 'gf5', 'test')
RECIPES = ('scratch', 'finetune', 'mixed')
TASKS = ('vel', 'seg', 'denoise', 'regress')

def need(ok, message):
    if not ok:
        raise ValueError(message)

def relative_path(root, name):
    need(isinstance(name, str) and name and '\\' not in name and not Path(name).is_absolute(), 'Use an explicit portable project-relative path')
    need(all(part not in ('', '.', '..') for part in name.split('/')), 'Unsafe scientific path')
    path = Path(root).joinpath(*PurePosixPath(name).parts)
    need(path.resolve().is_relative_to(Path(root).resolve()) and not any(parent.is_symlink() for parent in (path, *path.parents)), 'Scientific path escapes through a link')
    return path

def reference(path, project=ROOT):
    path = Path(path)
    return {'path': path.relative_to(project).as_posix(), **runtime.file_record(path)}

def check_reference(value, project=ROOT, held=None):
    need(isinstance(value, dict) and re.fullmatch('[0-9a-f]{64}', value.get('sha256', '')) and
         type(value.get('bytes')) is int and value['bytes'] >= 0, 'Evidence must carry actual SHA256 and byte size; no future placeholders')
    path = relative_path(project, value.get('path'))
    expected = {key: value[key] for key in ('sha256', 'bytes')}
    need(runtime.file_record(path) == expected, 'Existing scientific evidence changed: ' + value['path'])
    if held is not None:
        need(value['path'] not in held or held[value['path']] == expected, 'Conflicting expected evidence hashes')
        held[value['path']] = expected
    return path

def verify_holds(held, project=ROOT):
    for name, expected in held.items():
        need(runtime.file_record(relative_path(project, name)) == expected, 'Frozen final input/source/weight changed: ' + name)

def add_file(held, path, project=ROOT):
    path = Path(path)
    name = path.relative_to(project).as_posix()
    value = runtime.file_record(path)
    need(name not in held or held[name] == value, 'Input has conflicting source identities')
    held[name] = value

def load_selection_reports(refs, project=ROOT, held=None):
    need(isinstance(refs, list) and refs, 'Explicit complete selection reports are required')
    held = {} if held is None else held
    facts, items, manifests, documents = {}, [], {}, []
    for ref in refs:
        path = check_reference(ref, project, held)
        doc = runtime.read_json(path)
        need(doc.get('schema') == 'plume_wind_les_report_v1' and doc.get('status') == 'complete' and
             doc.get('simulation_only') is True and doc.get('satellite_performance_claim') is False, 'Not a complete validated LES selection report')
        if doc.get('addendum_sha256') == runtime.ADDENDUM_SHA256:
            fallback = doc.get('rb_fallback')
            own_policy = report.selection_policy(fallback['evidence']['path'] if fallback else None, project=project)
        else:
            own_policy = {'general_basis': 'les_val_only', 'target_basis': 'equal_weight_four_target_validation_noise_levels',
                          'general_split': 'les_val', 'targets': report.TARGETS, 'rule': report.RULE}
        need(doc.get('general_basis') == own_policy['general_basis'] and doc.get('target_basis') == own_policy['target_basis'], 'Selection report used the wrong ranking roles')
        rule_path = check_reference(doc['selection_rule'], project, held)
        need(runtime.read_json(rule_path) == own_policy['rule'], 'Selection rule differs from the predeclared general/target policy')
        own_items = []
        for source in doc.get('sources', []):
            manifest = check_reference(source, project, held)
            need(manifest.name == 'run_manifest.json', 'Selection source is not a complete wave manifest')
            split_name = runtime.read_json(manifest).get('split')
            need(split_name in runtime.COUNTS and not runtime.protected(split_name), 'Protected outcomes cannot be opened for a selection report')
            values, actual = report.load_wave(manifest.parent, facts, project)
            need(all(not runtime.protected(item['split']) for item in values), 'Protected outcomes cannot be included in a selection report')
            need(actual == source, 'Selection source identity differs')
            own_items.extend(values)
            manifests[source['path']] = source
        own_items, _ = report.deduplicate(own_items)
        need(own_items and len(own_items) == doc['combinations'], 'Selection report is empty/incomplete')
        primary=doc.get('addendum_sha256')==runtime.ADDENDUM_SHA256
        need(report.public_item(report.choose_general(own_items, own_policy['general_split'],primary=primary,project=project)) == doc.get('general_best'), 'General winner differs from actual complete LES validation')
        target, _ = report.choose_target(own_items, own_policy['targets'],primary=primary,project=project)
        need(target == doc.get('target_best'), 'Target winner differs from all four actual target-validation sets')
        items.extend(own_items)
        documents.append(doc)
    items, _ = report.deduplicate(items)
    uid = {item['input_binding']['protocol_uid'] for item in items}
    need(len(uid) == 1, 'Cannot seal mixed frozen experiments')
    return items, uid.pop(), documents, list(manifests.values())

def ineligibility(name, request, uid, held, project=ROOT):
    ref = request.get('ineligible', {}).get(name)
    if ref is None:
        return None
    path = check_reference(ref, project, held)
    doc = runtime.read_json(path)
    reason = doc.get('reason', '')
    need(doc.get('schema') == 'plume_wind_les_ineligibility_v1' and doc.get('status') == 'ineligible_explained' and
         doc.get('protocol_uid') == uid and doc.get('requirement') == name and doc.get('attempts_complete') is True and
         isinstance(reason, str) and len(reason.strip()) >= 50 and doc.get('evidence'), 'An unmet requirement needs a specific completed-attempt ineligibility explanation')
    need(not any(word in reason.lower() for word in ('not yet', 'will train', 'todo', 'pending', 'placeholder')), 'Pending work is not an ineligibility result')
    for source in doc['evidence']:
        check_reference(source, project, held)
    return {'status': 'ineligible_explained', 'reason': reason, 'reference': ref}

def load_completed_auxiliary(path, project=ROOT):
    """Explicit new-family dispatch; original runtime/C loaders stay unchanged."""
    completion=runtime.read_json(Path(path).parent/'completion.json')
    if completion.get('schema')=='plume_wind_les_pipeline_aux_completion_v1':
        from plume_wind.pipeline_nets import load_pipeline_aux
        return load_pipeline_aux(path,device='cpu',project=project)
    return runtime.load_any_aux(path,'cpu')


def model_protocol_uid(checkpoint):
    return checkpoint.get('protocol_uid',checkpoint.get('_completion',{}).get('protocol_uid'))


def trained_model_evidence(refs, uid, held, project=ROOT):
    found = {}
    for ref in refs:
        path = check_reference(ref, project, held)
        model, checkpoint, record = load_completed_auxiliary(path, project)
        del model
        need(record.get('training_domain') in ('les_training','les_pipeline_training') and
             record.get('diagnostic_only',False) is False and checkpoint.get('_protocol_verified') is True and model_protocol_uid(checkpoint) == uid,
             'C coverage requires existing completed LES models, not toy/old/future weights')
        effective_path = path.parent / 'effective_config.json'
        effective = runtime.read_json(effective_path)
        pair = (checkpoint['task'], effective['recipe'])
        need(pair[0] in TASKS and pair[1] in RECIPES, 'Unknown C model/recipe')
        found.setdefault(pair, []).append(ref)
        for child in path.parent.rglob('*'):
            if child.is_file() and '__pycache__' not in child.parts and not child.name.endswith('.pyc'):
                add_file(held, child, project)
        provenance = runtime.read_json(path.parent / 'train.provenance.json')
        for group in ('training_files', 'selection_files', 'calibration_files'):
            for name, expected in provenance.get(group, {}).items():
                need(runtime.file_record(relative_path(project,name)) == expected, 'Used original training/calibration bytes changed')
                held[name] = expected
    return found


def detector_freeze(request, uid, held, project=ROOT):
    """Verify an actual M1 freeze and its causal boundary before downstream work."""
    from plume_wind.gating import parameter_sha256, parameters
    ref = request.get('detector_seal')
    need(ref is not None, 'M1 detector and common gate must be frozen before final planning')
    path = check_reference(ref,project,held)
    need(path == Path(project)/'outputs/les/detector/selection_seal.json', 'Use the canonical once-only M1 detector seal')
    seal = runtime.read_json(path)
    need(seal.get('schema') == 'plume_wind_les_detector_seal_v1' and seal.get('status') == 'frozen'
         and seal.get('protocol_uid') == uid and seal.get('addendum_sha256') == runtime.ADDENDUM_SHA256,
         'Not an actual addendum detector/gate freeze')
    frozen = dt.datetime.fromisoformat(seal.get('frozen_utc',''))
    need(frozen.tzinfo is not None, 'Detector freeze needs a timezone-aware causal timestamp')
    cfg = parameters(seal.get('gate_parameters'))
    need(seal.get('gate_parameter_sha256') == parameter_sha256(cfg), 'Frozen deterministic gate parameters differ')
    policy = seal.get('gate_policy',{})
    need(policy.get('mode') in ('fixed_step','grid_option_if_M2_no_gain'), 'Gate policy must be explicitly frozen')
    if policy['mode'] == 'grid_option_if_M2_no_gain':
        need(policy.get('evidence') and policy.get('options_fixed_before_downstream_training') is True,
             'Gate-option ablation requires completed bounded M2 evidence before downstream training')
        for source in policy['evidence']: check_reference(source,project,held)
    from verify_les_inputs import verify_inputs
    verified = verify_inputs(project,required_splits=('les_cal_rb','les_cal_empty'))
    expected = {name:verified['split_fingerprints'][name] for name in ('les_cal_rb','les_cal_empty')}
    need(seal.get('calibration_fingerprints') == expected and seal.get('calibration_split') == 'les_cal_rb'
         and seal.get('empty_calibration_split') == 'les_cal_empty', 'Gate selection did not use exactly the positive/empty RB calibration cohorts')
    checkpoint = check_reference(seal.get('checkpoint'),project,held)
    completion = check_reference(seal.get('completion'),project,held)
    need(completion == checkpoint.parent/'completion.json', 'Detector checkpoint/completion directories differ')
    from plume_wind.detector import load_detector
    model, ck = load_detector(checkpoint,device='cpu',project=project)
    del model
    need(ck.get('_protocol_verified') is True and ck.get('_checkpoint_sha256') == seal['checkpoint']['sha256']
         and ck.get('_completion_sha256') == seal['completion']['sha256'], 'Frozen detector differs from the completed production model')
    for child in checkpoint.parent.rglob('*'):
        if child.is_file() and '__pycache__' not in child.parts and not child.name.endswith('.pyc'):add_file(held,child,project)
    budget = seal.get('training_budget',{})
    need(budget.get('limit_card_hours') == 6 and report.finite_number(budget.get('actual_card_hours'))
         and 0 <= budget['actual_card_hours'] <= 6+1e-6 and budget.get('all_training_attempts_accounted') is True
         and budget.get('evidence') and budget.get('termination_reason'), 'M1 freeze lacks its bounded all-attempt training accounting')
    for source in budget['evidence']:check_reference(source,project,held)
    cal_report = check_reference(seal.get('calibration_report'),project,held)
    doc = runtime.read_json(cal_report)
    metrics = doc.get('metrics',doc)
    need(metrics == seal.get('calibration_metrics') and metrics.get('n_positive') == 300 and metrics.get('n_empty') == 300
         and metrics.get('mass_loss_full_positive_denominator') is True and metrics.get('missed_positive_mass_loss1') is True
         and len(metrics.get('mass_loss_fractions',[])) == 300, 'M1 calibration metrics discarded positives/empty cases or changed after freezing')
    snr4 = metrics.get('snr_ge4',{})
    need(type(snr4.get('n')) is int and type(snr4.get('found')) is int and 0<=snr4['found']<=snr4['n']<=300
         and type(metrics.get('false_alarms')) is int and 0<=metrics['false_alarms']<=300,
         'M1 recall/false-alarm count is invalid')
    expected_recall = snr4['found']/snr4['n'] if snr4['n'] else None
    need(snr4.get('recall') == expected_recall and math.isclose(metrics.get('false_alarms_per100',math.nan), 100*metrics['false_alarms']/300, rel_tol=0,abs_tol=1e-12),
         'M1 recall/false-alarm rates changed their actual denominators')
    import numpy as np
    losses=np.asarray(metrics['mass_loss_fractions'],dtype=np.float64)
    need(np.isfinite(losses).all() and np.all((losses>=0)&(losses<=1)) and
         math.isclose(metrics.get('mass_loss_median',math.nan),float(np.median(losses)),rel_tol=0,abs_tol=1e-12) and
         math.isclose(metrics.get('mass_loss_p95',math.nan),float(np.percentile(losses,95)),rel_tol=0,abs_tol=1e-12),
         'M1 mass-loss summaries must include every missed positive and soft attenuation')
    criterion = expected_recall is not None and expected_recall>=.9 and metrics['false_alarms']<=15 and metrics['mass_loss_median']<.03
    need(metrics.get('criteria_met') is criterion and seal.get('calibration_criteria_met') is criterion,
         'M1 CAL criteria flag contradicts full-population detector/mass-loss evidence')
    from les_detector_eval import validate_metrics
    validation_metrics=seal.get('validation_metrics',{})
    validate_metrics(validation_metrics,600,300,cfg)
    overall=criterion and validation_metrics['criteria_met']
    need(seal.get('validation_criteria_met') is validation_metrics['criteria_met'] and seal.get('criteria_met') is overall,
         'M1 pass must satisfy both fixed-gate CAL and independent validation criteria')
    need(seal.get('validation_reports'), 'Frozen M1 must retain actual full validation diagnostics')
    for source in seal['validation_reports']:check_reference(source,project,held)
    return {'reference':ref,'frozen_utc':seal['frozen_utc'],'checkpoint':seal['checkpoint'],
            'gate_parameter_sha256':seal['gate_parameter_sha256'],'criteria_met':overall,'gate_policy':policy}

def item_document(item, project=ROOT, held=None):
    path = check_reference(item['reference'], project, held)
    doc = runtime.read_json(path)
    matches = [row for row in doc['records'] if row['key'] == item['record']['key']]
    need(len(matches) == 1 and matches[0] == item['record'], 'Selected method reference changed')
    return doc

def retrained(item, project=ROOT):
    doc = item_document(item, project)
    raw = report.raw_signature(item['record'])
    if doc.get('family')=='les_pipeline_emission':
        profile_doc=runtime.read_json(check_reference(doc.get('profile'),project))
        profile=profile_doc['profile'];profile_sha=digest_json(profile)
        need(profile_doc.get('profile_sha256')==profile_sha==doc.get('pipeline_profile_sha256')
             and raw.get('pipeline_profile_sha256')==profile_sha,'Retrained pipeline profile differs from the actual scored method')
        parts=grid.raw_key(item['record']['key']).split('|')
        used={'mass:'+parts[3]}
        if parts[1]!='sec':used.update(('flow','flow_denoiser'))
        elif profile.get('specification',{}).get('flow',{}).get('method') in ('raft','lk'):
            used.add('flow_denoiser')
        if parts[6].startswith('learned:'):used.add('regress:'+parts[6].split(':',1)[1])
        for name,info in profile.get('models',{}).items():
            if name not in used:continue
            if not info or info.get('training_domain')!='les_pipeline_training':continue
            path=relative_path(project,info['path']);completion=runtime.read_json(path.parent/'completion.json')
            need(runtime.file_record(path)['sha256']==info.get('sha256') and
                 runtime.file_record(path.parent/'completion.json')['sha256']==info.get('completion_sha256') and
                 completion.get('schema')=='plume_wind_les_pipeline_aux_completion_v1' and completion.get('status')=='complete'
                 and completion.get('test_only') is False and completion.get('diagnostic_only') is False
                 and completion.get('protocol_uid')==profile.get('protocol_uid')
                 and completion.get('pipeline_profile_sha256')==profile.get('input_pipeline_profile_sha256'),
                 'Used retrained pipeline model lineage changed or is oracle/partial')
            return True
        return False
    if any(value.get('training_domain') == 'les_training' for value in raw.get('auxiliary', {}).values()):
        return True
    descriptor = doc.get('velocity', {})
    if descriptor.get('path'):
        table = runtime.read_json(relative_path(project, descriptor['path']))
        for record in (table['profile'].get('checkpoint'), table['profile'].get('filter_checkpoint')):
            if record and record.get('training_domain') == 'les_training':
                return True
            if record and record.get('completion', {}).get('kind') == 'les_weak_forward_flow':
                return True
    return False

def coverage(items, request, uid, held, project=ROOT):
    results = {}
    def complete(name, ok, details):
        results[name] = {'status': 'complete', 'details': details} if ok else ineligibility(name, request, uid, held, project)
        need(results[name] is not None, 'Mandatory final prerequisite is incomplete: ' + name)
    def has(split, key, stage=None):
        return any(item['split'] == split and item['record']['key'] == key and
                   (stage is None or stage in item.get('stages', [item['stage']])) for item in items)
    ordinary = (grid.FROZEN_KEY, grid.E05_KEY, grid.LK_KEY)
    complete('A.transfer', all(has('les_val', key, 'A') for key in ordinary), {'keys': list(ordinary), 'split': 'les_val'})
    diagnostic_kinds = set()
    for item in items:
        if item['split'] != 'les_val' or not item['record']['diagnostic_only']:
            continue
        raw = report.raw_signature(item['record'])
        truth_velocity = raw.get('variant', {}).get('key_variant') == 'truth|truth'
        truth_mask = grid.raw_key(item['record']['key']).split('|')[4] == 'oracle'
        diagnostic_kinds.add('both' if truth_velocity and truth_mask else 'velocity' if truth_velocity else 'mask')
    complete('A.truth_diagnostics', diagnostic_kinds >= {'velocity', 'mask', 'both'}, {'present': sorted(diagnostic_kinds)})
    complete('B.scalar', all(has('les_cal', key, 'B') and has('les_val', key + '_cal', 'B') for key in ordinary), {'keys': [key + '_cal' for key in ordinary]})
    models = trained_model_evidence(request.get('training_models', []), uid, held, project)
    for task in TASKS:
        for recipe in RECIPES:
            complete('C.' + task + '.' + recipe, (task, recipe) in models, {'models': models.get((task, recipe), [])})
    c = [item for item in items if item['split'] == 'les_val' and item['eligible'] and 'C' in item.get('stages', [item['stage']])]
    complete('C.grid', bool(c), {'complete_rows': len(c)})
    best_c = min(c, key=report.general_order) if c else None
    target_keys = set(ordinary) | {key + '_cal' for key in ordinary}
    if best_c:
        target_keys.add(best_c['record']['key'])
    complete('T.all_noise_regimes', all(has(split, key) for split in report.TARGETS for key in target_keys),
             {'splits': list(report.TARGETS), 'keys': sorted(target_keys)})
    s = [item for item in items if item['stage'] == 'S' or 'S' in item.get('stages', [])]
    required = request.get('sectional_profiles', {})
    raw_tag, denoised_tag = required.get('raw_tag'), required.get('denoised_tag')
    mass_alias = required.get('denoised_mass_alias')
    s_ok = bool(raw_tag and denoised_tag and isinstance(mass_alias, str) and mass_alias.startswith('learned:'))
    for split in ('les_cal', 'les_val', *report.TARGETS):
        for tag in (raw_tag, denoised_tag):
            for frame in ('none', mass_alias):
                for level in section.LEVELS:
                    for estimator in section.localflux.LOCAL_ESTIMATORS:
                        key = f'{tag}|sec|{level}|{frame}|thresh|-|{estimator}'
                        s_ok = s_ok and has(split, key, 'S') and (split == 'les_cal' or has(split, key + '_cal', 'S'))
        for estimator in ('stripe', 'stripe_cons'):
            key = f'none|sec|shape|none|thresh|-|{estimator}'
            s_ok = s_ok and has(split, key, 'S') and (split == 'les_cal' or has(split, key + '_cal', 'S'))
    if s_ok:
        profiles = []
        for tag in (raw_tag, denoised_tag):
            table_path = relative_path(project, f'outputs/les/velocity/les_val/{tag}.json')
            add_file(held, table_path, project)
            profiles.append(runtime.read_json(table_path)['profile'])
        common = ('method', 'checkpoint', 'bin', 'hybrid_mode', 'raft_resize', 'velocity_aggregate', 'speed_policy')
        s_ok = profiles[0]['method'] in ('raft', 'hybrid') and all(profiles[0][key] == profiles[1][key] for key in common)
        s_ok = s_ok and profiles[0]['flow_filter'] == 'none' and profiles[1]['flow_filter'] == 'learned'
        denoise_sha = (profiles[1].get('filter_checkpoint') or {}).get('sha256')
        for item in s:
            parts = grid.raw_key(item['record']['key']).split('|')
            if parts[0] in (raw_tag, denoised_tag) and parts[3] == mass_alias:
                doc = item_document(item, project, held)
                s_ok = s_ok and doc['aux'][mass_alias]['sha256'] == denoise_sha
    complete('S.sectional', s_ok, {'raw_tag': raw_tag, 'denoised_tag': denoised_tag, 'mass_input': mass_alias, 'complete_rows': len(s)})
    actual_retrained = [item for item in c if retrained(item, project)]
    best_retrained = min(actual_retrained, key=report.general_order) if actual_retrained else None
    old_ok = bool(best_retrained and any(item['split'] == 'val600' and item['record']['key'] == best_retrained['record']['key'] and
                  item['record']['method_binding_sha256'] == best_retrained['record']['method_binding_sha256'] for item in items))
    complete('C.old_val600_comparison', old_ok, {'retrained_method': report.public_item(best_retrained)})
    return results

def checked_reproduction(request, selections, uid, held, project=ROOT):
    """Explicit new policy; never reinterpret an old pre-training winner lock."""
    ref=request.get('reproducibility')
    need(ref is not None,'Mandatory completed full-pipeline7/17/27 reproduction scope is required before final planning')
    policy_ref=request.get('user_preauthorized_reproduction_policy')
    policy=runtime.read_json(check_reference(policy_ref,project,held))
    need(policy.get('schema')=='plume_wind_les_user_preauthorized_final_reproduction_policy_v1'
         and policy.get('status')=='fixed_before_protected_evaluation' and policy.get('protocol_uid')==uid
         and policy.get('full_recipe_pre_authorized_before_training')is True
         and policy.get('winner_chosen_from_primary_validation_only')is True
         and policy.get('old_f0a_pretraining_winner_lock_claimed')is False
         and policy.get('replica_validation_used_for_selection')is False,
         'Use an actual explicit user-preauthorized final policy after complete primary-only selection')
    required={'scripts/les_replica_chain_user_v1.py','scripts/les_configured_replication_user_v1.py',
              'scripts/les_final_user_v2.py','scripts/les_final_guarded_user_v2.py',
              'src/plume_wind/final_byte_guard_user_v2.py','scripts/les_user_preauthorized_jobs_v1.py',
              'scripts/les_replica_chain.py'}
    need(set(policy.get('sources',{}))==required,'Exact additive policy/source closure required')
    for name,value in policy['sources'].items():check_reference({'path':name,**value},project,held)
    need(runtime.file_record(__file__)==policy['sources']['scripts/les_final_user_v2.py'],
         'The policy must execute this explicit new final controller')
    from les_replica_chain_user_v1 import verify_scope
    import les_configured_replication_user_v1 as configured
    value=verify_scope(ref,project,selections=selections,held=held)
    need(value.get('status')=='complete' and value.get('protocol_uid')==uid and value.get('checked_seeds')==[7,17,27]
         and value.get('scope')=='full_detector_and_all_selected_trained_components_7_17_27',
         'Actual complete detector/used-DN/VEL/RG chains are required, never seed integers alone')
    scope=runtime.read_json(check_reference(ref,project,held))
    need(policy.get('selection_lock')==scope['request']['selection_lock']
         and policy.get('full_recipe_authority')==scope['request']['full_recipe_authority'],
         'Final policy must use the actual verified winner lock and pre-ADMIT recipe declaration')
    lock=runtime.read_json(check_reference(policy['selection_lock'],project,held))
    def causal_time(value):
        parsed=dt.datetime.fromisoformat(value)
        need(parsed.tzinfo is not None,'Timezone-aware final causality timestamps required')
        return parsed
    need(causal_time(policy['created_utc'])>=causal_time(lock['created_utc']),
         'The explicit final policy must follow the actual primary-only winner lock')
    configured_ref=request.get('configured_reproducibility')
    configured_value=configured.verify(configured_ref,project,held=held)
    certificate=runtime.read_json(check_reference(configured_ref,project,held))
    need(configured_value.get('status')=='complete' and configured_value.get('protocol_uid')==uid
         and certificate['selection_lock']==scope['request']['selection_lock']
         and certificate['primary_selections']==scope['primary_selections']
         and certificate['request']['full_recipe_authority']==scope['request']['full_recipe_authority'],
         'The selected/recursive scope cannot replace the actual full-configured9/stripeDN3 certificate')
    spread_ref=request.get('old_val600_replica_spread')
    spread=configured.verify_old_spread(spread_ref,project,held=held)
    need(spread.get('protocol_uid')==uid and spread.get('selection_lock')==scope['request']['selection_lock']
         and spread.get('selected_recursive_scope')==ref,'Full same-method oldVAL600 spread must bind this exact own-seed scope without fitting or selection')
    return {**value,'causality_policy':policy_ref,'configured_certificate':configured_value,'fixed_old_val600_spread':spread,
            'old_f0a_pretraining_winner_lock_claimed':False}


def mask_readiness(request, uid, detector, held, project=ROOT):
    """Consume an explicit final-controller audit, never silently waive M0–M5."""
    ref=request.get('mask_readiness')
    need(ref is not None,'All mandatory M0/M2/M3/M4/M5/empty checks must finish before final planning')
    path=check_reference(ref,project,held);doc=runtime.read_json(path)
    required={'M0_gap','M2_oracle_gate','M3_gated_training','M4_gate_background_matrix','M5_gated_sectional','empty_false_alarms'}
    need(doc.get('schema')=='plume_wind_les_mask_final_readiness_v1' and doc.get('status')=='complete'
         and doc.get('protocol_uid')==uid and doc.get('addendum_sha256')==runtime.ADDENDUM_SHA256
         and doc.get('test_only') is False and doc.get('detector_seal_sha256')==detector['reference']['sha256']
         and set(doc.get('requirements',{}))==required,'Mask addendum final prerequisites are incomplete or use a different frozen detector')
    check_reference(doc.get('controller_source'),project,held)
    for name in sorted(required):
        row=doc['requirements'][name]
        need(row.get('checks_complete') is True and row.get('evidence') and row.get('status') in ('complete','ineligible_explained'),
             'Missing actually checked final prerequisite: '+name)
        if row['status']=='ineligible_explained':
            reason=row.get('reason','')
            need(isinstance(reason,str) and len(reason.strip())>=50 and row.get('attempts_complete') is True
                 and not any(word in reason.lower() for word in ('not yet','pending','todo','will train')),
                 'Unfinished mask work is not a completed ineligibility finding: '+name)
        for source in row['evidence']:check_reference(source,project,held)
    need(doc.get('downstream_training_after_detector_freeze') is True and doc.get('gate_on_off_share_detector_rejection') is True
         and doc.get('fixed_baseline_bypasses_detector_and_gate') is True and doc.get('no_validation_gate_tuning') is True,
         'The common frozen-gate causal order or paired-ablation policy was violated')
    return {'reference':ref,'requirements':doc['requirements']}

def selected_item(items, key, method_sha, splits):
    matches = [item for item in items if item['split'] in splits and item['record']['key'] == key and item['record']['method_binding_sha256'] == method_sha]
    need(matches, 'Selected method has no complete provenance-bound source record')
    return matches[0]

def resolve_method(item, held, project=ROOT, *, fixed_replica=False):
    """Preflight current actual builders/auxiliary providers on CPU, no forward."""
    need((item['eligible'] or fixed_replica and item['input_binding']['role'] == 'cal') and not item['record']['diagnostic_only'], 'Oracle/ineligible method cannot be sealed')
    doc = item_document(item, project, held)
    family = doc['family'];need(family in ('les_emission_grid', section.FAMILY,'les_pipeline_emission'), 'Unsupported final method family')
    if family=='les_pipeline_emission':
        try:import les_pipeline as pipeline
        except ImportError as exc:raise ValueError('Actual full-pipeline final adapter is not integrated') from exc
        need(isinstance(item.get('method'),dict),'Pipeline report must preserve its actual frozen method descriptor')
        method=pipeline.resolve_final_method(item['method'],project)
        need(isinstance(method,dict) and method.get('family')==family and method.get('key')==item['record']['key']
             and method.get('method_binding_sha256')==item['record']['method_binding_sha256']
             and method.get('method_signature')==item['record']['method_signature']
             and method.get('calibration_entry_sha256')==item['record'].get('calibration_entry_sha256'),
             'Actual pipeline final resolver changed the selected method, gate or scalar')
        files=method.get('held_files',{})
        need(files and 'scripts/les_pipeline.py' in files and 'src/plume_wind/v3.py' in files,
             'Pipeline final method must expose all actual source/model/calibration proof dependencies')
        for rel,row in files.items():
            check_reference({'path':rel,**row},project,held)
        need(files['src/plume_wind/v3.py']['sha256']=='e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382',
             'Pipeline replaced the fixed original physics/scorer')
        need(method.get('preflight_no_prediction') is True and 'velocity' in method,
             'Pipeline preflight must use existing completed artifacts and explicitly declare prediction dependencies')
        method['selection_reference']=item['reference']
        method['stage']=item['stage'];method['mask_stage']=item.get('mask_stage')
        return method
    raw = report.raw_signature(item['record']);key = item['record']['key'];parts = grid.raw_key(key).split('|')
    expected_aux = raw.get('auxiliary', {})
    actual_aux = {}
    for name, expected in expected_aux.items():
        path = relative_path(project, expected['path'])
        model, record = grid.auxiliary_model(path, expected['task'], 'cpu', {})
        del model
        if name.startswith('segf:'):
            record = grid.core.filtered_seg_auxiliary(record)
        need(record == expected, 'Current auxiliary provider/weights/class/preprocessing differs from the selected method')
        actual_aux[name] = record
        need(runtime.file_record(path)['sha256'] == expected['sha256'], 'Selected weight changed during strict loader verification')
        add_file(held, path, project)
        for child in path.parent.rglob('*'):
            if child.is_file() and '__pycache__' not in child.parts and not child.name.endswith('.pyc'):
                add_file(held, child, project)
    ecfg = load_config(Path(project) / 'configs/v2.json')['emission']
    code = section.runtime_binding() if family == section.FAMILY else grid.runtime_binding()
    if family == section.FAMILY and doc['tag'] == 'none':
        profile = section.stripe_profile(raw['protocol_uid'], ecfg, code)
        need(doc['velocity']['profile_sha256'] == digest_json(profile), 'Current stripe source differs')
        velocity_spec = None
        signature = section.method_signature(grid.raw_key(key), digest_json(profile), raw['protocol_uid'], ecfg, code, actual_aux)
    else:
        table_path = relative_path(project, doc['velocity']['path']);add_file(held, table_path, project)
        table = runtime.read_json(table_path)
        profile = table['profile']
        need(not table['diagnostic_only'] and profile['method'] != 'oracle', 'Truth velocity is not a final model')
        velocity_spec = {'tag': table['tag'], 'profile': profile, 'profile_sha256': table['profile_sha256'],
                         'pixel_required': family == section.FAMILY, 'source_record': reference(table_path, project)}
        signature = section.method_signature(grid.raw_key(key), table['profile_sha256'], raw['protocol_uid'], ecfg, code, actual_aux) if family == section.FAMILY else grid.method_signature(grid.raw_key(key), table, ecfg, code, actual_aux)
    need(signature == raw, 'Current scientific calculator differs from the selected validation method')
    entry = None
    if item['record']['calibration_applied']:
        snapshot = check_reference(doc['calibration_snapshot'], project, held)
        schema = section.CAL_SCHEMA if family == section.FAMILY else grid.CAL_SCHEMA
        bank = grid.load_bank(snapshot, raw['protocol_uid'], schema)
        entry = grid.entry_for(bank, grid.raw_key(key), raw, required=True)
        domain = bank.get('calibration_split', 'les_cal')
        live_path = grid.calibration_path(project, schema, domain)
        live = grid.load_bank(live_path, raw['protocol_uid'], schema, domain)
        need(grid.entry_for(live, grid.raw_key(key), raw, required=True) == entry, 'Live final bank differs from the selected historical coefficient')
        add_file(held, live_path, project)
        actual = grid.calibrated_signature(key, raw, entry, schema=schema)
        need(actual == item['record']['method_signature'] and digest_json(entry) == item['record']['calibration_entry_sha256'], 'Selected scalar differs from full les_cal fit')
    return {'key': key, 'family': family, 'stage': item['stage'], 'method_signature': item['record']['method_signature'],
            'method_binding_sha256': item['record']['method_binding_sha256'], 'calibration_entry_sha256': digest_json(entry) if entry else None,
            'calibration_domain': entry['fit_split'] if entry else doc.get('calibration_domain','les_cal'),
            'auxiliary': actual_aux, 'velocity': velocity_spec, 'selection_reference': item['reference'], 'emission_config': ecfg}

def velocity_arguments(spec, split, operation_id, save_flow, project=ROOT):
    profile = spec['profile'];method = profile['method']
    values = ['--tag', spec['tag'], '--method', method, '--split', split, '--final', '--operation-id', operation_id,
              '--bin', profile['bin'], '--raft-resize', profile['raft_resize'], '--velocity-aggregate', profile['velocity_aggregate'],
              '--speed-policy', profile['speed_policy']['name'], '--save-flow' if save_flow else '--no-save-flow']
    if method in ('raft', 'hybrid', 'velnet'):
        values += ['--checkpoint', str(relative_path(project, profile['checkpoint']['path']))]
    if method == 'hybrid':values += ['--hybrid-mode', profile['hybrid_mode']]
    filt = profile['flow_filter']
    if filt == 'learned':filt = 'learned:' + str(relative_path(project, profile['filter_checkpoint']['path']))
    values += ['--flow-filter', filt, '--device', 'cuda' if method != 'lk' or profile['flow_filter'] == 'learned' else 'cpu']
    return values

def preflight_velocity(spec, uid, held, project=ROOT):
    args = velocity.parser().parse_args(velocity_arguments(spec, 'les_test', 'preflight_only', spec['pixel_required'], project))
    args.device = 'cpu'
    velocity.validate_args(args)
    cfg = load_config(Path(project) / 'configs/v2.json')
    speed, speed_held = velocity.speed_policy_binding(args.speed_policy, project, args.speed_policy_proof)
    bundle = velocity.load_bundle(args, cfg)
    current = velocity.build_profile(args, cfg, bundle, uid, speed)
    need(current == spec['profile'] and digest_json(current) == spec['profile_sha256'], 'Current model/input/flow builder differs from the registered selection profile')
    for name, expected in {**bundle['held'], **speed_held}.items():
        path = Path(name);need(runtime.file_record(path) == expected, 'Actual selected flow dependency changed')
        add_file(held, path, project)
    del bundle

def method_arguments(method, split, operation_id, output, project=ROOT):
    key, family = method['key'], method['family']
    if family=='les_pipeline_emission':
        import les_pipeline as pipeline
        values=pipeline.final_arguments(method,split,operation_id,output)
        need(isinstance(values,list) and all(isinstance(x,str) for x in values)
             and '--final' in values and '--operation-id' in values and '--only' in values and '--split' in values
             and '--fit' not in values and '--write-calibration' not in values,
             'Pipeline adapter must emit explicit once-only exact-method final arguments')
        need(values[values.index('--operation-id')+1]==operation_id and values[values.index('--only')+1]==key
             and values[values.index('--split')+1]==split,
             'Pipeline final arguments changed the selected operation/key')
        return values
    parts = grid.raw_key(key).split('|')
    calibration = [] if method.get('calibration_domain','les_cal') == 'les_cal' else ['--calibration-domain',method['calibration_domain']]
    if family == section.FAMILY:
        frame = parts[3]
        spec = frame + '=' + str(relative_path(project, method['auxiliary'][frame]['path'])) if frame.startswith('learned:') else frame
        return ['--tag', parts[0], '--split', split, '--frames', spec, '--only', key, '--final', '--operation-id', operation_id,
                '--workers', '4', '--device', 'cpu', '--output-dir', str(Path(project) / output), *calibration]
    values = ['--stage', method['stage'], '--split', split, '--tags', parts[0], '--only', key, '--final', '--operation-id', operation_id,
              '--workers', '4', '--device', 'cpu', '--output-dir', str(Path(project) / output)]
    for flag, name, fallback in (('--emis-filters', parts[3], 'none'), ('--masks', parts[4], 'thresh')):
        if name in method['auxiliary']:
            spec = name + '=' + str(relative_path(project, method['auxiliary'][name]['path']))
        else:spec = fallback if name == '-' else name
        values += [flag, spec]
    if parts[6].startswith('learned:'):
        values += ['--regressors', parts[6].split(':',1)[1] + '=' + str(relative_path(project, method['auxiliary'][parts[6]]['path']))]
    return values + calibration

def dependency_graph(methods, bindings, project=ROOT):
    """Concrete commands/signatures; a shared profile is predicted once per split."""
    nodes, velocity_nodes = [], {}
    for split in PROTECTED:
        need(split in bindings and bindings[split]['samples'] == runtime.COUNTS[split], 'Every complete protected dataset must already be registered')
        sources = {}
        for method in methods:
            spec = method['velocity']
            if spec:
                identity = (spec['tag'], spec['profile_sha256'])
                previous = sources.get(identity)
                if previous:previous['pixel_required'] |= spec['pixel_required']
                else:sources[identity] = copy.deepcopy(spec)
        profile_owners = {}
        for identity, spec in sorted(sources.items()):
            tag, profile_sha = identity
            operation = 'velocity__' + split + '__' + digest_json(identity)[:18]
            save_flow = spec['pixel_required'] or any(value['pixel_required'] for value in sources.values() if value['profile_sha256'] == profile_sha)
            owner = profile_owners.get(profile_sha)
            if owner:
                kind = 'velocity_alias'
                signature = {'protocol_uid': bindings[split]['protocol_uid'], 'stage': 'velocity_alias', 'split': split, 'tag': tag,
                             'source_tag': owner['tag'], 'input_binding': bindings[split], 'profile_sha256': profile_sha, 'save_flow': bool(spec['pixel_required'])}
                args = None;requires = [owner['id']]
            else:
                kind = 'velocity';requires = []
                signature = velocity.final_signature(tag, bindings[split], profile_sha, save_flow)
                args = velocity_arguments(spec, split, operation, save_flow, project)
                profile_owners[profile_sha] = {'id': operation, 'tag': tag}
            node = {'id': operation, 'kind': kind, 'split': split, 'requires': requires, 'signature': signature,
                    'signature_sha256': digest_json(signature), 'tag': tag, 'profile_sha256': profile_sha,
                    'argv': [str(Path(project).parent / '.venv/bin/python'), '-B', '-u', str(Path(project) / 'scripts/les_velocity.py'), *args] if args else None,
                    'expected_table': f'outputs/les/velocity/{split}/{tag}.json', 'save_flow': signature['save_flow']}
            nodes.append(node);velocity_nodes[(split,tag,profile_sha)] = operation
        for method in methods:
            operation = ('sectional__' if method['family'] == section.FAMILY else 'emission__') + split + '__' + digest_json((method['key'],method['method_binding_sha256']))[:18]
            source = method['velocity']
            requires = [velocity_nodes[(split,source['tag'],source['profile_sha256'])]] if source else []
            if method['family']=='les_pipeline_emission':
                import les_pipeline as pipeline
                function=pipeline.final_signature
            else:function = section.final_signature if method['family'] == section.FAMILY else grid.final_signature
            signature = function(method['key'], bindings[split], method['method_binding_sha256'], method['calibration_entry_sha256'])
            output = 'outputs/les/results/' + split + '/final_' + digest_json((method['key'],method['method_binding_sha256']))[:20]
            entry = 'scripts/les_pipeline.py' if method['family']=='les_pipeline_emission' else 'scripts/les_local.py' if method['family'] == section.FAMILY else 'scripts/les_grid.py'
            kind='pipeline_emission' if method['family']=='les_pipeline_emission' else 'sectional' if method['family'] == section.FAMILY else 'emission'
            nodes.append({'id': operation, 'kind': kind, 'split': split,
                'execution_backend':method.get('execution_backend','gpu_evaluation') if kind=='pipeline_emission' else 'cpu',
                'requires': requires, 'signature': signature, 'signature_sha256': digest_json(signature), 'method': method,
                'argv': [str(Path(project).parent / '.venv/bin/python'), '-B', '-u', str(Path(project) / entry),
                         *method_arguments(method, split, operation, output, project)], 'expected_wave': output})
    need(len({node['id'] for node in nodes}) == len(nodes), 'Duplicate logical final operation')
    seen = set()
    for node in nodes:
        need(set(node['requires']) <= seen, 'Final dependencies are incomplete/cyclic')
        seen.add(node['id'])
    return nodes


def real_dependency_plan(request,methods,uid,held,project=ROOT):
    """A real event is a separately bound source modality, never a128px LES split."""
    ref=request.get('real_operation_plan')
    need(ref is not None,'An actual once-only five-stage real-event plan is required before selection seal')
    check_reference(ref,project,held)
    try:import les_real as pipeline
    except ImportError as exc:raise ValueError('Actual real pipeline producer is not integrated') from exc
    builder=getattr(pipeline,'final_real_operations',None)
    need(callable(builder) and callable(getattr(pipeline,'verify_final_real_operation',None)),
         'Final real pipeline adapter/verification is not integrated; do not seal a plan omitting the real event')
    value=builder(methods,ref,project)
    need(isinstance(value,dict) and value.get('operations') and value.get('held_files')
         and set(value.get('input_bindings',{}))=={'aviris3_real'},'Incomplete concrete real-event dependency plan')
    binding=value['input_bindings']['aviris3_real']
    need(binding.get('protocol_uid')==uid and binding.get('events')==1 and binding.get('frames')==3
         and binding.get('development_observed') is True and binding.get('emission_truth_available') is False,
         'The previously observed one-event real diagnostic is not independent emission-accuracy evidence')
    fixed=pipeline.FIXED_FILES
    for rel,sha in fixed.items():
        row=binding.get('files',{}).get(rel)
        need(isinstance(row,dict) and row.get('sha256')==sha,'Real input differs from the fixed nativeSWIR enhancement event')
        check_reference({'path':rel,**row},project,held)
    for rel,row in value['held_files'].items():check_reference({'path':rel,**row},project,held)
    for node in value['operations']:
        need(node.get('kind')=='real_pipeline' and node.get('split')=='aviris3_real'
             and node.get('signature',{}).get('input_binding')==binding
             and node.get('five_stages_accounted') is True and node.get('expected_outputs')
             and node.get('argv') and node.get('signature_sha256')==digest_json(node['signature']),
             'Real final operation must bind actual source/model/inputs and account for all five stages')
    return value

def prepare(request, project=ROOT):
    need(request.get('schema') == REQUEST_SCHEMA, 'Wrong final request schema')
    runtime.assert_scoring_unchanged(project)
    held = {}
    fallback=request.get('rb_fallback_proof')
    fallback_path=check_reference(fallback,project,held).relative_to(project).as_posix() if fallback else None
    policy=report.selection_policy(fallback_path,project=project)
    items, uid, documents, manifests = load_selection_reports(request.get('selection_reports'), project, held)
    detector=detector_freeze(request,uid,held,project)
    mask_audit=mask_readiness(request,uid,detector,held,project)
    general = report.choose_general(items,policy['general_split'],primary=True,project=project);target, _ = report.choose_target(items,policy['targets'],primary=True,project=project)
    need(general is not None and target is not None, 'General LES validation and all-four-noise target winners must exist')
    target_item = selected_item(items,target['key'],target['method_binding_sha256'],policy['targets'])
    expected = request.get('expected_selection', {})
    for name,item in (('general',general),('target',target_item)):
        need(expected.get(name) == {'key':item['record']['key'],'method_binding_sha256':item['record']['method_binding_sha256']}, 'Dry-run requested selection differs from actual complete validation: '+name)
    audit = coverage(items,request,uid,held,project)
    reproduction = checked_reproduction(request,[general,target_item],uid,held,project)
    baseline = {}
    for name,key in (('fixed_v3',grid.FROZEN_KEY),('e05',grid.E05_KEY),('lk',grid.LK_KEY)):
        spec=request.get('fixed_baselines',{}).get(name)
        if spec:
            need(spec.get('key')==key and spec.get('split') in ('les_val','les_val_rb'),
                 'Fixed baseline must keep its exact declared unchanged key/full validation source')
            source=selected_item(items,key,spec.get('method_binding_sha256'),(spec['split'],))
        else:
            candidates = [item for item in items if item['split']=='les_val' and item['record']['key']==key]
            need(len(candidates)==1,'Fixed baseline needs an explicit actual unchanged full LES validation record')
            source=candidates[0]
        baseline[name] = source
    choices = [('general',general),('target',target_item),*baseline.items()]
    allowed_replicas={row['role']:row for row in reproduction.get('replica_methods',[])}
    for replica in request.get('replicas',[]):
        need(replica==allowed_replicas.get(replica.get('role')),'Final replica must be an exact already-verified full-chain member with fixed primary options')
        need(isinstance(replica.get('role'),str) and replica['role'].startswith('replica_'), 'Replicas must have explicit fixed roles')
        source = selected_item(items,replica['key'],replica['method_binding_sha256'],('les_cal_rb','les_val_rb',*tuple(f'les_tval_rb_n{n:03d}' for n in (25,50,100,200))))
        choices.append((replica['role'],source))
    methods, identities = [], {}
    for role,item in choices:
        identity = (item['record']['key'],item['record']['method_binding_sha256'])
        if identity in identities:
            existing=identities[identity]
            if role in baseline and existing['family']=='les_pipeline_emission':
                need(existing.get('detector_enabled') is False and existing.get('gate_enabled') is False,
                     'A fixed baseline cannot alias a detector/gated general method')
            existing['roles'].append(role);continue
        method = resolve_method(item,held,project,fixed_replica=role.startswith('replica_'));method['roles']=[role]
        if role in baseline and method['family']=='les_pipeline_emission':
            need(method.get('detector_enabled') is False and method.get('gate_enabled') is False,
                 'The fixed baseline must explicitly bypass both detector and gate')
        identities[identity]=method;methods.append(method)
    for method in methods:
        if method['velocity']:preflight_velocity(method['velocity'],uid,held,project)
    bindings = {}
    for name in PROTECTED:
        if name in runtime.EMPTY_SPLITS:
            need(all(m['family']=='les_pipeline_emission' for m in methods),
                 'Every selected/baseline/replica needs the actual empty adapter; never route empty through positive-Q grid')
        split = (runtime.EmptySplit if name in runtime.EMPTY_SPLITS else runtime.FrozenSplit)(name,project)
        need(split.binding['protocol_uid']==uid,'Protected dataset belongs to a different frozen experiment')
        bindings[name] = split.binding
        for path in split.held:add_file(held,Path(path),project)
        del split
    for folder in ('src','scripts'):
        for path in sorted((Path(project)/folder).rglob('*.py')):
            if '__pycache__' not in path.parts:add_file(held,path,project)
    add_file(held,Path(project)/'configs/v2.json',project)
    nodes=dependency_graph(methods,bindings,project)
    real=real_dependency_plan(request,methods,uid,held,project)
    bindings.update(real['input_bindings'])
    for node in real['operations']:
        need(node['id'] not in {n['id'] for n in nodes},'Duplicate real/LES final operation')
        need(set(node.get('requires',[]))<={n['id'] for n in nodes},'Real operation has unresolved/unordered dependencies')
        nodes.append(node)
    byte_execution = None
    if request.get('byte_execution_policy') is not None:
        from plume_wind import final_byte_guard_user_v2 as byte
        ref = request['byte_execution_policy']
        byte_policy, _ = byte.permission_map(ref,request,methods,uid,held,project)
        byte.bind_nodes(nodes,ref,project)
        byte_execution = {'policy':copy.deepcopy(ref),'guard':byte_policy['guard']}
    verify_holds(held,project)
    result = {'schema':PLAN_SCHEMA,'status':'prepared','protocol_uid':uid,'basis':policy['general_basis'],
        'request':copy.deepcopy(request),'request_sha256':digest_json(request),
        'addendum_sha256':runtime.ADDENDUM_SHA256,'rb_fallback':policy['rb_fallback'],
        'target_basis':policy['target_basis'],'selection_rule':policy['rule'],'detector_freeze':detector,'mask_readiness':mask_audit,
        'general':{'key':general['record']['key'],'method_binding_sha256':general['record']['method_binding_sha256']},
        'target':{'key':target_item['record']['key'],'method_binding_sha256':target_item['record']['method_binding_sha256'],'macro_within20':target['macro_within20']},
        'coverage':audit,'reproducibility':reproduction,'methods':methods,'input_bindings':bindings,'holds':held,
        'selection_reports':request['selection_reports'],'selection_source_manifests':manifests,'operations':nodes,
        'protected_predictions_executed':False,'satellite_performance_claim':False}
    if byte_execution is not None:result['byte_execution']=byte_execution
    return result

def validate_plan(plan, project=ROOT):
    need(plan.get('schema')==PLAN_SCHEMA and plan.get('status')=='prepared'
         and plan.get('basis') in ('les_val_rb_only','les_val_only') and plan.get('addendum_sha256')==runtime.ADDENDUM_SHA256
         and plan.get('detector_freeze') and plan.get('mask_readiness'),'Invalid or premature prepared final plan')
    if plan['basis']=='les_val_rb_only':
        need(plan.get('selection_rule')==report.MASK_RULE and plan.get('target_basis')=='equal_weight_four_rb_target_validation_noise_levels',
             'Final primary ranking must use RB validation and the four RB target regimes')
    else:
        need(plan.get('rb_fallback',{}).get('status')=='build_failed_explained','Plain final selection needs an actual RB build-failure exception')
    verify_holds(plan['holds'],project)
    need(isinstance(plan.get('request'),dict) and plan.get('request_sha256')==digest_json(plan['request']),
         'Prepared plan no longer binds its actual explicit selection request')
    seen=set()
    for node in plan['operations']:
        need(node['id'] not in seen and (node['split'] in PROTECTED or node['kind']=='real_pipeline' and node['split']=='aviris3_real') and node['signature_sha256']==digest_json(node['signature']) and
             node['signature']['input_binding']==plan['input_bindings'][node['split']] and set(node['requires'])<=seen,'Invalid concrete final dependency/signature')
        need(node['kind'] in ('velocity','velocity_alias','emission','sectional','pipeline_emission','real_pipeline'),'Unknown final operation kind')
        seen.add(node['id'])
    need(seen,'Empty final dependency plan')
    if plan.get('byte_execution') is not None:
        from plume_wind import final_byte_guard_user_v2 as byte
        ref=plan['request'].get('byte_execution_policy')
        need(ref==plan['byte_execution']['policy'],'Final transport policy is not part of its sealed request')
        value,_=byte.permission_map(ref,plan['request'],plan['methods'],plan['protocol_uid'],dict(plan['holds']),project)
        need(plan['byte_execution']['guard']==value['guard'],'Final transport original byte source changed')
        for node in plan['operations']:
            if node['kind'] not in ('pipeline_emission','real_pipeline'):
                need('byte_execution' not in node and 'producer_argv' not in node,'Unsupported transport operation');continue
            original=copy.deepcopy(node);original['argv']=original.pop('producer_argv');original.pop('byte_execution')
            byte.bind_nodes([original],ref,project)
            need(original==node,'Concrete original final command/transport differs')
    else:
        need(plan['request'].get('byte_execution_policy') is None and
             all('byte_execution' not in n and 'producer_argv' not in n for n in plan['operations']),
             'Final byte transport is missing its actual sealed policy')

def seal_plan(plan_path, project=ROOT):
    plan=runtime.read_json(plan_path);validate_plan(plan,project)
    need(prepare(plan['request'],project)==plan,'Recomputed complete selection/dependency plan differs; never seal edited metadata or future placeholders')
    root=Path(project);target=root/'outputs/les/selection_seal.json'
    need(not target.exists(),'A selection is already sealed; do not rewrite it')
    ledger=root/'outputs/les/test_ledger.jsonl'
    need(not ledger.exists() or not ledger.read_text().strip(),'Protected final attempts already exist before selection seal')
    directory=root/'outputs/les/final_operations'
    need(not directory.exists() or not list(directory.glob('*.json')),'A protected operation already has a previous attempt')
    for node in plan['operations']:
        if node.get('byte_execution'):
            need(not relative_path(root,node['byte_execution']['receipt']).parent.exists(),
                 'A final byte transport attempt already exists before selection seal')
        outputs=node['expected_outputs'] if node['kind']=='real_pipeline' else [node.get('expected_table',node.get('expected_wave'))]
        for name in outputs:
            output=relative_path(root,name)
            need(not output.exists(),'An existing protected result cannot be overwritten')
    authority={'schema':'plume_wind_les_selection_seal_v1','status':'sealed','utc':runtime.now(),'basis':plan['basis'],
        'addendum_sha256':plan['addendum_sha256'],'rb_fallback':plan.get('rb_fallback'),
        'detector_freeze':plan['detector_freeze'],'mask_readiness':plan['mask_readiness'],
        'target_basis':plan['target_basis'],'protocol_uid':plan['protocol_uid'],'general':plan['general'],'target':plan['target'],
        'coverage':plan['coverage'],'reproducibility':plan['reproducibility'],'plan':reference(Path(plan_path),root),
        'controller':reference(root/'scripts/les_final_user_v2.py',root),'holds':plan['holds'],
        'allowed_final_operations':{node['id']:{'split':node['split'],'signature_sha256':node['signature_sha256']} for node in plan['operations']}}
    grid.new_json(target,authority)
    return authority

def verify_original_completed_operation(node, project=ROOT):
    if node['kind']=='real_pipeline':
        import les_real as pipeline
        return pipeline.verify_final_real_operation(node,project)
    root=Path(project);marker_path=root/'outputs/les/final_operations'/(node['id']+'.json')
    marker=runtime.read_json(marker_path)
    need(marker.get('status')=='complete' and marker.get('signature')==node['signature'] and
         marker.get('selection_seal_sha256')==runtime.file_record(root/'outputs/les/selection_seal.json')['sha256'], 'Started/incomplete/mismatched final operation; never auto-retry')
    evidence=marker.get('evidence',{});need(evidence,'Final operation has no actual output evidence')
    for name,expected in evidence.items():need(runtime.file_record(relative_path(root,name))==expected,'Completed final output changed')
    if node['kind'] in ('velocity','velocity_alias'):
        path=root/node['expected_table'];table=velocity.validate_table(runtime.read_json(path),node['signature']['input_binding'],node['tag'],root,allow_diagnostic=False)
        need(table.get('final') is True and table['profile_sha256']==node['profile_sha256'] and table.get('has_pixel_fields') is node['save_flow'],'Final velocity output/cache does not match its exact producer plan')
        if node['save_flow']:velocity.validate_flow_cache(table,root,verify_arrays=True)
    else:
        manifest=root/node['expected_wave']/'run_manifest.json'
        values,_=report.load_wave(manifest.parent,{},root)
        need(len(values)==1 and values[0]['record']['key']==node['method']['key'] and
             values[0]['record']['method_binding_sha256']==node['method']['method_binding_sha256'],'Final calculator output differs from selected method')
    return reference(marker_path,root)

def verify_completed_operation(node, project=ROOT):
    marker=verify_original_completed_operation(node,project)
    if node.get('byte_execution'):
        from plume_wind import final_byte_guard_user_v2 as byte
        byte.verify_receipt(node,marker,project,runtime.file_record(Path(project)/'outputs/les/selection_seal.json')['sha256'])
    return marker

def verify_completion(plan_path, project=ROOT):
    plan=runtime.read_json(plan_path);validate_plan(plan,project)
    seal=runtime.read_json(Path(project)/'outputs/les/selection_seal.json')
    need(seal.get('plan')==reference(Path(plan_path),project),'Final selection seal/plan changed')
    markers=[]
    for node in plan['operations']:markers.append(verify_completed_operation(node,project))
    return {'schema':'plume_wind_les_final_completion_v1','status':'complete','protocol_uid':plan['protocol_uid'],
        'plan':reference(Path(plan_path),project),'seal':reference(Path(project)/'outputs/les/selection_seal.json',project),
        'operations':markers,'every_declared_final_operation_verified':True,'satellite_performance_claim':False}

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    action=ap.add_mutually_exclusive_group(required=True)
    action.add_argument('--prepare',metavar='REQUEST_JSON');action.add_argument('--seal',metavar='PLAN_JSON')
    action.add_argument('--verify-completion',metavar='PLAN_JSON')
    ap.add_argument('--output',help='fresh prepared plan/completion JSON inside project/verification')
    args=ap.parse_args(argv)
    if args.prepare:
        need(args.output,'Preparation needs a fresh explicit reviewable plan path')
        request=runtime.read_json(args.prepare);value=prepare(request)
    elif args.seal:
        value=seal_plan(Path(args.seal).resolve())
    else:
        value=verify_completion(Path(args.verify_completion).resolve())
    if args.output:
        output=Path(args.output);output=(output if output.is_absolute() else ROOT/output).resolve()
        need(output.is_relative_to(ROOT/'verification'),'Prepared artifacts belong below project/verification')
        grid.new_json(output,value)
    print(json.dumps({'status':value['status'],'protocol_uid':value['protocol_uid'],
        'protected_predictions_executed':False,'operations':len(value.get('operations',value.get('allowed_final_operations',{})))}),flush=True)

if __name__=='__main__':main()
