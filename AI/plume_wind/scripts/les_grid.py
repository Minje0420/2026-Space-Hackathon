"""Full-population LES emission evaluation using the unchanged V3 worker/scorer.

Only full les_cal may fit a scalar. Target noise levels are actual registered
sensor regimes, not the old clean-image noise-reduction assumptions. Protected
checks require an exact sealed operation and are never automatically repeated.
"""
from __future__ import annotations
import argparse
import copy
import inspect
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
from multiprocessing import Pool

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
import numpy as np
import les_runtime as runtime
import les_velocity as velocity
import v3_grid as core
from plume_wind import nets, v3 as physics
from plume_wind.data import load_config, sha256_file
from v3_velocity import atomic_json, digest_json, file_lock, safe_tag

MANIFEST_SCHEMA = 'plume_wind_les_grid_manifest_v1'
CAL_SCHEMA = 'plume_wind_les_calibration_v1'
SEC_CAL_SCHEMA = 'plume_wind_les_sectional_calibration_v1'
METHOD_SCHEMA = 'plume_wind_les_emission_method_v1'
STAGES = ('A', 'B', 'C', 'D', 'E', 'S', 'comparison')
FROZEN_KEY = 'e06_dn_prior1_fine|wmedian|strict|none|-|fb0|learned:rg'
E05_KEY = 'e05|median|strict|none|thresh|fb0|ime'
LK_KEY = 'lk|median|strict|none|thresh|fb0|ime'
FROZEN = {'e06': '9e1cf33913e606e7482b22fd6912ebe35a684a111c9a816388dbba8d7f99ab44',
          'e05': '1132c0b716a517c0f98421f4ce16b28ff65d802f3204d28276f568efaffd9ed5',
          'dn': '4cdd7aebfb1f9c8896ef3b8fa5810e87f3aadcbbbb0284e1798300accc0b632a',
          'rg': 'b9b7c6d133542db12a70ca418a2c3661b561548b4a56ab0cbff31f8971e3325a'}

def new_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())

def corrected(key):
    if key.endswith('_gcal'):
        raise ValueError('LES A/B/C supports only the separately frozen scalar correction')
    return key.endswith('_cal')

def raw_key(key):
    return key[:-4] if corrected(key) else key

def parse_only(key):
    if key is None:
        return None
    corrected(key)
    return core.parse_only(key)

def definitions(value, kind):
    values = value.split(',') if value else []
    if not values or any(not item for item in values):
        raise ValueError('Explicit nonempty ' + kind + ' definitions are required')
    return core._definitions(values, kind)

def checkpoint_path(value):
    path = Path(value)
    path = path if path.is_absolute() else ROOT / path
    path = path.resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError('Use an archived checkpoint inside the current LES project')
    return path

def regressor_definitions(value):
    result = {}
    if not value:
        return result
    for item in value.split(','):
        if '=' not in item:
            raise ValueError('Regressors need explicit alias=checkpoint definitions')
        alias, path = item.split('=', 1)
        safe_tag(alias)
        name = 'learned:' + alias
        if name in result:
            raise ValueError('Duplicate learned emission alias')
        result[name] = str(checkpoint_path(path))
    return result

def verify_stage(stage, tables, auxiliary, filters, masks):
    if stage not in ('A', 'B'):
        return
    if set(filters) != {'none'} or not set(masks) <= {'thresh', 'oracle'}:
        raise ValueError('Transfer/recalibration stages keep the frozen emission preprocessing')
    if set(auxiliary) - {'learned:rg'}:
        raise ValueError('A/B may not silently substitute a new helper model')
    if 'learned:rg' in auxiliary and auxiliary['learned:rg']['sha256'] != FROZEN['rg']:
        raise ValueError('A/B learned emission calculator differs from the sealed V3 model')
    for tag, table in tables.items():
        p = table['profile']
        if p['method'] == 'oracle':
            continue
        if tag == 'lk':
            ok = p['method'] == 'lk' and p['flow_filter'] == 'none' and p['bin'] == 'none'
        elif tag == 'e05':
            ok = p['method'] == 'raft' and p['checkpoint']['sha256'] == FROZEN['e05'] and p['flow_filter'] == 'none' and p['bin'] == 'none'
        elif tag == FROZEN_KEY.split('|')[0]:
            ok = (p['method'] == 'raft' and p['checkpoint']['sha256'] == FROZEN['e06'] and p['flow_filter'] == 'learned'
                  and p['filter_checkpoint']['sha256'] == FROZEN['dn'] and p['bin'] == 'none'
                  and p['speed_policy'].get('name') == 'v3_prior1_fine')
        else:
            ok = False
        if not ok or p.get('velocity_aggregate') != 'original' or p.get('raft_resize') != 'checkpoint':
            raise ValueError('A/B velocity profile differs from the exact frozen transfer or fixed baseline')

def variant_columns(table):
    if table['profile']['method'] != 'oracle':
        return table['variants']
    columns = list(table['variants'].values())
    if not columns or any(value != columns[0] for value in columns[1:]):
        raise ValueError('Oracle compatibility variants disagree on the actual true transport')
    return {'truth|truth': columns[0]}

def variant_binding(table, variant):
    source = 'median|strict' if table['profile']['method'] == 'oracle' else variant
    if source not in table['profile']['variant_rules']:
        raise ValueError('Velocity source variant is not declared by its registered profile')
    return {'key_variant': variant, 'source_variant': source, 'rule': table['profile']['variant_rules'][source]}

def diagnostic(key, table):
    parts = key.split('|')
    return bool(table.get('diagnostic_only') or table['profile'].get('diagnostic_only') or
                table['profile']['method'] == 'oracle' or parts[0] == 'oracle' or parts[4] == 'oracle')

def transfer_method_allowed(stage, key, table):
    """A/B change neither the sealed ordinary method nor the fixed baselines."""
    return stage not in ('A', 'B') or key in (FROZEN_KEY, E05_KEY, LK_KEY) or diagnostic(key, table)

def runtime_binding():
    return {'physics_sha256': sha256_file(ROOT / 'src/plume_wind/v3.py'),
            'physics_runtime': core.emission_runtime(),
            'worker': digest_json(inspect.getsource(core._work)),
            'worker_init': digest_json(inspect.getsource(core._init)),
            'prepare': digest_json(inspect.getsource(_prepare_arrays)),
            'provider': digest_json(inspect.getsource(runtime.load_any_aux)),
            'score': digest_json(inspect.getsource(runtime.make_record)),
            'groups': digest_json(inspect.getsource(runtime.per_pixel_size)),
            'scalar': digest_json(inspect.getsource(physics.calibration_factor))}

def auxiliary_model(path, task, device, held):
    path = checkpoint_path(path)
    before = runtime.file_record(path)
    model, checkpoint, record = runtime.load_any_aux(path, device)
    if checkpoint.get('task') != task or checkpoint.get('_checkpoint_sha256') != before['sha256'] or not checkpoint.get('_protocol_verified'):
        raise ValueError('Wrong task, incomplete training, or changed auxiliary model')
    apply = {'seg': nets.apply_seg, 'denoise': nets.apply_denoise, 'regress': nets.apply_regress}[task]
    record = {**record, 'runtime_sha256': digest_json({'class': inspect.getsource(type(model)),
        'apply': inspect.getsource(apply), 'block': inspect.getsource(nets._block),
        'scale': inspect.getsource(nets.frame_scale), 'triplet': inspect.getsource(nets._triplet),
        'padding': inspect.getsource(nets._padded), 'regress_inputs': inspect.getsource(nets.regress_inputs) if task == 'regress' else None,
        'mass_constant': physics.PPM_M_TO_KG_M2})}
    record['runtime_dependencies'] = {name: runtime.file_record(ROOT / name) for name in
                                      nets.paper_dependency_paths(checkpoint.get('arch', 'unet'))}
    for name, expected in record['runtime_dependencies'].items():
        held[str(ROOT / name)] = expected
    held[str(path)] = before
    for filename in ('completion.json', 'train.status.json', 'train.provenance.json'):
        proof = path.parent / filename
        held[str(proof)] = runtime.file_record(proof)
    runtime.assert_held(held)
    return model, record

def method_signature(key, table, ecfg, code, auxiliary):
    parts = key.split('|')
    relevant = {name: auxiliary[name] for name in (parts[3], parts[4], parts[6]) if name in auxiliary}
    value = {'schema': METHOD_SCHEMA, 'key': key, 'protocol_uid': table['profile']['protocol_uid'],
             'velocity_profile_sha256': table['profile_sha256'], 'variant': variant_binding(table, '|'.join(parts[1:3])),
             'auxiliary': relevant, 'runtime': code, 'diagnostic_only': diagnostic(key, table)}
    if not parts[6].startswith('learned:'):
        value.update(emission_config=ecfg, mass_constant=physics.PPM_M_TO_KG_M2,
                     filter_code=None if parts[3].startswith('learned:') else core.classical_filter_code(parts[3]))
    return value

CALIBRATION_DOMAINS = ('les_cal', 'les_cal_rb', 'les_cal_rb_native')

def calibration_path(project, schema=CAL_SCHEMA, calibration_split=None):
    domain = calibration_split or 'les_cal'
    if schema not in (CAL_SCHEMA, SEC_CAL_SCHEMA) or domain not in CALIBRATION_DOMAINS:
        raise ValueError('Unknown positive calibration family/domain')
    stem = 'calibration_sec' if schema == SEC_CAL_SCHEMA else 'calibration'
    suffix = '' if domain == 'les_cal' else domain.removeprefix('les_cal')
    return Path(project) / 'outputs/les' / (stem + suffix + '.json')

def empty_bank(protocol_uid, schema=CAL_SCHEMA, calibration_split=None):
    if schema not in (CAL_SCHEMA, SEC_CAL_SCHEMA):
        raise ValueError('Unknown separate LES scalar-bank family')
    domain = calibration_split or 'les_cal'
    if domain not in CALIBRATION_DOMAINS:
        raise ValueError('Empty/Q=0 or validation data cannot define a calibration domain')
    value = {'schema': schema, 'protocol_uid': protocol_uid, 'version': 0, 'entries': {}}
    if domain != 'les_cal': value['calibration_split'] = domain
    return value

def load_bank(path, protocol_uid, schema=CAL_SCHEMA, calibration_split=None):
    value = runtime.read_json(path) if Path(path).exists() else empty_bank(protocol_uid, schema, calibration_split)
    if value.get('schema') != schema or value.get('protocol_uid') != protocol_uid or type(value.get('version')) is not int or value['version'] < 0:
        raise ValueError('Wrong LES scalar bank/protocol/version')
    domain = value.get('calibration_split', 'les_cal')
    if domain not in CALIBRATION_DOMAINS or calibration_split is not None and domain != calibration_split:
        raise ValueError('Scalar bank calibration domain differs from the explicit requested domain')
    for key, entry in value.get('entries', {}).items():
        if (corrected(key) or entry.get('fit_split') != domain or entry.get('fit_count') != 300 or
                entry.get('input_binding', {}).get('protocol_uid') != protocol_uid or
                entry.get('input_binding', {}).get('split') != domain or not math.isfinite(entry.get('factor', math.nan)) or entry['factor'] <= 0):
            raise ValueError('Invalid correction or mixed calibration domains in scalar bank')
    return value

def history_path(project, bank):
    directory = 'calibration_sec_history' if bank['schema'] == SEC_CAL_SCHEMA else 'calibration_history'
    if bank.get('calibration_split', 'les_cal') != 'les_cal':
        directory = directory.removesuffix('_history') + bank['calibration_split'].removeprefix('les_cal') + '_history'
    return Path(project) / 'outputs/les' / directory / f"v{bank['version']:06d}_{digest_json(bank)}.json"

def entry_for(bank, key, signature, required=False):
    entry = bank['entries'].get(key)
    if entry is None:
        if required:
            raise ValueError('No full-les_cal coefficient for the exact frozen method')
        return None
    if entry.get('method_binding_sha256') != digest_json(signature):
        raise ValueError('Correction belongs to different weights, preprocessing, source or velocity profile')
    return entry

def fit_entry(values, split, signature, *, calibration_split=None):
    runtime.require_split_policy(split.name, fit=True)
    domain = calibration_split or 'les_cal'
    if domain not in CALIBRATION_DOMAINS or split.name != domain or len(split) != 300 or np.asarray(values).shape != (300,):
        raise ValueError('A scalar requires the entire ordered declared positive calibration population')
    factor = float(physics.calibration_factor(values, split.truth))
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError('The unchanged scalar fitter returned a nonpositive/nonfinite factor')
    valid = np.isfinite(values) & (np.asarray(values) > 0)
    return {'fit_split': domain, 'fit_count': 300, 'fit_valid_count': int(valid.sum()), 'input_binding': split.binding,
            'method_binding_sha256': digest_json(signature),
            'calibration_runtime_sha256': signature['runtime']['scalar'],
            'factor': factor}

def merge_bank(path, additions, split, project=ROOT, *, schema=CAL_SCHEMA, calibration_split=None):
    runtime.require_split_policy(split.name, fit=True)
    domain = calibration_split or 'les_cal'
    if domain not in CALIBRATION_DOMAINS or split.name != domain:
        raise ValueError('Scalar writer domain must match the actual full calibration split')
    if domain != 'les_cal' and Path(path).resolve() != calibration_path(project, schema, domain).resolve():
        raise ValueError('RB calibration must use its separate namespace; never replace the plain bank')
    if not additions:
        raise ValueError('Refuse an empty LES calibration wave')
    with file_lock(str(path) + '.lock'):
        bank = load_bank(path, split.binding['protocol_uid'], schema, domain)
        changed = False
        entries = copy.deepcopy(bank['entries'])
        for key, entry in additions.items():
            if entry.get('input_binding') != split.binding or entry.get('fit_count') != 300 or entry.get('fit_split') != domain:
                raise ValueError('Coefficient does not bind the full frozen les_cal cohort')
            if key in entries and entries[key] != entry:
                raise ValueError('A method coefficient is immutable; use a distinct method alias after a protocol change')
            if key not in entries:
                entries[key] = entry
                changed = True
        if changed:
            bank = {'schema': schema, 'protocol_uid': bank['protocol_uid'], 'version': bank['version'] + 1,
                    'parent_sha256': digest_json(bank), 'entries': entries}
            if domain != 'les_cal': bank['calibration_split'] = domain
            snapshot = history_path(project, bank)
            if snapshot.exists():
                if runtime.read_json(snapshot) != bank:
                    raise ValueError('Immutable calibration-history collision')
            else:
                new_json(snapshot, bank)
            atomic_json(path, bank)
        return bank

def calibrated_signature(key, raw_signature, entry, *, schema=CAL_SCHEMA):
    return {'schema': METHOD_SCHEMA, 'key': key, 'raw_method': raw_signature,
            'correction': {'schema': schema, 'entry_sha256': digest_json(entry), 'factor': entry['factor']},
            'diagnostic_only': raw_signature['diagnostic_only']}

def final_signature(key, binding, method_sha, calibration_entry_sha256=None):
    return {'protocol_uid': binding['protocol_uid'], 'stage': 'emission', 'split': binding['split'],
            'key': key, 'input_binding': binding, 'method_binding_sha256': method_sha,
            'calibration_entry_sha256': calibration_entry_sha256}

def _prepare_arrays(temporary, split, ecfg, filters, masks, models, device):
    """Same observed preprocessing/mask attachment as V3; no emission formula."""
    noisy, clean, meta, n = split.noisy, split.clean, split.meta, len(split)
    np.save(Path(temporary) / 'noisy.npy', noisy)
    for fi, (name, spec) in enumerate(filters.items()):
        frames = np.stack([nets.apply_denoise(models[name], noisy[i], device) for i in range(n)]) if spec.startswith('learned:') else np.stack([core.apply_filter(spec, noisy[i]) for i in range(n)])
        np.save(Path(temporary) / f'frames_{fi}.npy', frames.astype(np.float32))
    frame_sets = [np.load(Path(temporary) / f'frames_{fi}.npy', mmap_mode='r') for fi in range(len(filters))]
    for mi, (name, spec) in enumerate(masks.items()):
        base = None
        if spec == 'oracle':
            base = np.stack([[core.truth_mask(frame) for frame in clean[i]] for i in range(n)])
        elif spec.startswith('seg:'):
            base = np.stack([nets.apply_seg(models[name], noisy[i], device) for i in range(n)])
        for fi, frames in enumerate(frame_sets):
            current = np.stack([core.filtered_seg_masks(models[name], frames[i], device) for i in range(n)]) if spec.startswith('segf:') else base
            attached = np.zeros(frames.shape, dtype=bool)
            for i in range(n):
                source = (meta[i]['source_row'], meta[i]['source_col'])
                for t in range(frames.shape[1]):
                    attached[i, t] = core.threshold_mask(frames[i, t], source, ecfg) if current is None else core.attach_to_source(current[i].any(axis=0) if frames.shape[1] == 1 else current[i, t], source, ecfg['near_source_px'])
            np.save(Path(temporary) / f'mask_{fi}_{mi}.npy', attached)

def source_files(auxiliary):
    names = ['scripts/les_grid.py', 'scripts/les_runtime.py', 'scripts/les_velocity.py', 'scripts/v3_grid.py',
             'scripts/v3_velocity.py', 'scripts/verify_les_inputs.py', 'src/plume_wind/v3.py', 'src/plume_wind/nets.py', 'configs/v2.json']
    if any(row['training_domain'] == 'les_training' for row in auxiliary.values()):
        names.append('src/plume_wind/les_nets.py')
    for record in auxiliary.values():
        names.extend(record.get('runtime_dependencies', {}))
    return {name: runtime.file_record(ROOT / name) for name in sorted(set(names))}

def publish_sources(out, sources):
    for name, expected in sources.items():
        target = out / 'source_snapshot' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with (ROOT / name).open('rb') as src, target.open('xb') as dst:
            shutil.copyfileobj(src, dst)
        if runtime.file_record(target) != expected:
            raise RuntimeError('Source snapshot differs from the actual running source')

def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--stage', choices=STAGES, required=True)
    ap.add_argument('--split', choices=list(runtime.COUNTS), required=True)
    ap.add_argument('--tags', required=True)
    ap.add_argument('--emis-filters', default='none')
    ap.add_argument('--masks', default='thresh')
    ap.add_argument('--regressors', default='')
    ap.add_argument('--only')
    ap.add_argument('--write-calibration', action='store_true')
    ap.add_argument('--calibration-domain', choices=CALIBRATION_DOMAINS, help='explicit RB fit/evaluation bank; default preserves the original plain calibration')
    ap.add_argument('--final', action='store_true')
    ap.add_argument('--operation-id')
    ap.add_argument('--output-dir', required=True)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    return ap

def main(argv=None):
    args = parser().parse_args(argv)
    runtime.require_split_policy(args.split, final=args.final, fit=args.write_calibration)
    if args.write_calibration and args.split != (args.calibration_domain or 'les_cal'):
        raise ValueError('Declare the actual calibration domain before any scalar-fit inference')
    if args.stage == 'A' and args.calibration_domain not in (None, 'les_cal'):
        raise ValueError('Unchanged transfer gap must retain the same plain-domain coefficients')
    runtime.assert_scoring_unchanged()
    only = parse_only(args.only)
    if args.workers < 1 or args.final and not only or args.write_calibration and (args.stage == 'A' or only and corrected(args.only)):
        raise ValueError('Invalid worker/final/calibration mode')
    if args.stage == 'A' and only and corrected(args.only):
        raise ValueError('Unchanged transfer stage cannot apply a new LES correction')
    if args.stage == 'B' and only and not args.write_calibration and not corrected(args.only):
        raise ValueError('Recalibrated stage evaluates its exact _cal method')
    if args.split == 'val600' and (args.stage != 'comparison' or not only):
        raise ValueError('Old val600 is an exact post-selection comparison, not a method-choice dataset')
    if args.stage == 'comparison' and (args.split != 'val600' or args.write_calibration):
        raise ValueError('Comparison stage only reads the frozen old val600')
    tags = args.tags.split(',')
    if not tags or len(tags) != len(set(tags)) or any(not tag for tag in tags) or only and tags != [only[0]]:
        raise ValueError('Unique explicit tags must match an exact requested key')
    for tag in tags:
        if tag != 'oracle':
            safe_tag(tag)
    out = Path(args.output_dir)
    out = out if out.is_absolute() else ROOT / out
    out = out.resolve()
    if not out.is_relative_to((ROOT / 'outputs/les/results').resolve()):
        raise ValueError('Use a fresh wave below outputs/les/results')
    with file_lock(out / '.grid.lock', nonblocking=True):
        if any(path.name != '.grid.lock' for path in out.iterdir()):
            raise FileExistsError('Wave already has an attempt; preserve it, never overwrite/retry')
        split = runtime.FrozenSplit(args.split)
        cfg = load_config(ROOT / 'configs/v2.json')
        ecfg = cfg['emission']
        tables, table_records, held = {}, {}, dict(split.held)
        for tag in tags:
            path = ROOT / 'outputs/les/velocity' / args.split / (tag + '.json')
            held[str(path)] = runtime.file_record(path)
            table = velocity.validate_table(runtime.read_json(path), split.binding, tag, ROOT, allow_diagnostic=not args.final)
            if table.get('has_pixel_fields'):
                velocity.validate_flow_cache(table, ROOT, verify_arrays=True)
            tables[tag] = table
            table_records[tag] = {'path': path.relative_to(ROOT).as_posix(), **held[str(path)], 'profile_sha256': table['profile_sha256']}
        filters, masks = definitions(args.emis_filters, 'filter'), definitions(args.masks, 'mask')
        regressors = regressor_definitions(args.regressors)
        if only:
            estimator = raw_key(only[6])
            if estimator.startswith('learned:'):
                if estimator not in regressors:
                    raise ValueError('Exact learned key needs its explicit completed regressor')
                regressors = {estimator: regressors[estimator]}
                filters, masks = {}, {}
            else:
                if only[3] not in filters or only[4] not in masks:
                    raise ValueError('Exact physical key needs the same registered filter/mask definitions')
                filters, masks, regressors = {only[3]: filters[only[3]]}, {only[4]: masks[only[4]]}, {}
        if not filters and not regressors or filters and not masks:
            raise ValueError('Refuse an empty emission matrix')
        weights, models, auxiliary, reg_tasks = {}, {}, {}, []
        for name, spec in filters.items():
            if spec.startswith('learned:'):
                _, path = core._named(spec)
                models[name], auxiliary[name] = auxiliary_model(path, 'denoise', args.device, held)
        for name, spec in masks.items():
            if spec.startswith(('seg:', 'segf:')):
                _, path = core._named(spec)
                models[name], record = auxiliary_model(path, 'seg', args.device, held)
                auxiliary[name] = core.filtered_seg_auxiliary(record) if spec.startswith('segf:') else record
        for name, path in regressors.items():
            model, record = auxiliary_model(path, 'regress', 'cpu', held)
            if name in auxiliary and auxiliary[name] != record:
                raise ValueError('One alias cannot denote different denoiser/regressor model proofs')
            auxiliary[name] = record
            reg_tasks.append((name, path, auxiliary[name]['sha256']))
            del model
        verify_stage(args.stage, tables, auxiliary, filters or {'none': 'none'}, masks or {'thresh': 'thresh'})
        if only and not transfer_method_allowed(args.stage, raw_key(args.only), tables[only[0]]):
            raise ValueError('A/B keep the exact sealed method/baselines; other ordinary combinations belong to C/E')
        code, sources = runtime_binding(), source_files(auxiliary)
        for name, expected in sources.items():
            held[str(ROOT / name)] = expected
        domain = args.calibration_domain or 'les_cal'
        bank_path = calibration_path(ROOT, calibration_split=domain)
        bank = load_bank(bank_path, split.binding['protocol_uid'], calibration_split=domain)
        tasks, raw_signatures = [], {}
        for tag, table in tables.items():
            for variant, values in variant_columns(table).items():
                if only and variant != '|'.join(only[1:3]):
                    continue
                tasks.append((tag, variant, values))
        if not tasks or only and len(tasks) != 1:
            raise ValueError('Requested registered velocity variant is absent')
        final_marker, operation = None, None
        if args.final:
            raw = raw_key(args.only)
            sig = method_signature(raw, tables[only[0]], ecfg, code, auxiliary)
            if diagnostic(raw, tables[only[0]]):
                raise ValueError('Oracle truth is never a final/external method')
            entry = entry_for(bank, raw, sig, required=True) if corrected(args.only) else None
            effective = calibrated_signature(args.only, sig, entry) if entry else sig
            operation = args.operation_id or ('emission__' + args.split + '__' + digest_json(args.only)[:20])
            final_marker = runtime.begin_final(operation, args.split, final_signature(args.only, split.binding, digest_json(effective), digest_json(entry) if entry else None))
        elif args.operation_id:
            raise ValueError('Operation IDs belong to sealed protected checks only')
        new_json(out / 'attempt.json', {'status': 'started', 'stage': args.stage, 'input_binding': split.binding, 'argv': sys.argv if argv is None else list(argv)})
        publish_sources(out, sources)
        with tempfile.TemporaryDirectory(prefix='les_grid_') as temporary:
            _prepare_arrays(temporary, split, ecfg, filters, masks, models, args.device)
            with Pool(args.workers, initializer=core._init, initargs=(temporary, split.meta, ecfg, list(filters), list(masks), reg_tasks,
                      str(Path(temporary) / 'noisy.npy'), runtime.load_any_aux)) as pool:
                done = list(pool.imap_unordered(core._work, tasks))
        if len(done) != len(tasks) or len({(row[0], row[1]) for row in done}) != len(tasks):
            raise ValueError('Worker wave is incomplete or duplicated')
        raw_values, additions = {}, {}
        for tag, variant, columns in sorted(done):
            for rest, values in columns.items():
                key = tag + '|' + variant + '|' + rest
                if only and key != raw_key(args.only):
                    continue
                if not transfer_method_allowed(args.stage, key, tables[tag]):
                    continue
                values = np.asarray(values, dtype=np.float64)
                if values.shape != (len(split),) or key in raw_values:
                    raise ValueError('Worker output truncates/duplicates the full population')
                raw_values[key] = values
                sig = method_signature(key, tables[tag], ecfg, code, auxiliary)
                raw_signatures[key] = sig
                if args.write_calibration:
                    additions[key] = fit_entry(values, split, sig, calibration_split=args.calibration_domain)
        if not raw_values:
            raise ValueError('No requested method was evaluated')
        split.verify_held()
        runtime.assert_held(held)
        if runtime_binding() != code:
            raise RuntimeError('Emission/source/scoring runtime changed during evaluation')
        if args.write_calibration:
            bank = merge_bank(bank_path, additions, split, calibration_split=args.calibration_domain)
        by_tag, dumps = {}, {}
        for key, values in raw_values.items():
            sig = raw_signatures[key]
            entry = None if args.stage == 'A' else entry_for(bank, key, sig,
                required=bool(only and corrected(args.only)) or args.stage == 'B' and not args.write_calibration)
            variants = [(key, values, sig, None)]
            if entry is not None:
                variants.append((key + '_cal', values * entry['factor'], calibrated_signature(key + '_cal', sig, entry), entry))
            for scored_key, estimates, signature, applied in variants:
                if args.stage == 'B' and not args.write_calibration and applied is None:
                    continue
                if only and scored_key != args.only:
                    continue
                row = runtime.make_record(scored_key, estimates, split)
                row.update(per_pixel_size=runtime.per_pixel_size(estimates, split), method_signature=signature,
                           method_binding_sha256=digest_json(signature), calibration_applied=applied is not None,
                           calibration_entry_sha256=digest_json(applied) if applied else None,
                           diagnostic_only=diagnostic(key, tables[key.split('|')[0]]),
                           eligible_for_selection=runtime.ROLES[args.split] == 'val' and not diagnostic(key, tables[key.split('|')[0]]))
                by_tag.setdefault(key.split('|')[0], []).append(row)
                if only:
                    dumps[scored_key] = estimates
        core.require_exact_dump(dumps, args.only, len(split))
        if not by_tag or only and sum(map(len, by_tag.values())) != 1:
            raise ValueError('Final/exact wave is empty or contains extra methods')
        snapshot = history_path(ROOT, bank) if bank['version'] else None
        if snapshot and runtime.read_json(snapshot) != bank:
            raise ValueError('Scalar bank lacks its immutable historical snapshot')
        info = {'schema': runtime.RESULT_SCHEMA, 'family': 'les_emission_grid', 'status': 'complete', 'stage': args.stage,
                'split': args.split, 'samples': len(split), 'input_binding': split.binding, 'protocol_uid': split.binding['protocol_uid'],
                'source_kind': split.binding['source_kind'], 'noise_scale': 1.0, 'hypothesis': False, 'utc': runtime.now(),
                'only': args.only, 'final': args.final, 'aux': auxiliary, 'source_files': sources, 'runtime': code,
                'calibration_version': bank['version'], 'calibration_snapshot': {'path': snapshot.relative_to(ROOT).as_posix(), **runtime.file_record(snapshot)} if snapshot else None}
        info['final_operation'] = {'operation_id': operation, 'marker_path': final_marker.relative_to(ROOT).as_posix()} if final_marker else None
        if args.calibration_domain is not None: info['calibration_domain'] = domain
        result_files = []
        for tag, rows in by_tag.items():
            relative = tag + ('__final' if only else '') + '.json'
            new_json(out / relative, {**info, 'velocity': table_records[tag], 'records': sorted(rows, key=lambda row: row['key'])})
            result_files.append(relative)
        if only:
            runtime.write_predictions(out / 'final_per_sample.csv', dumps[args.only], split)
        split.verify_held()
        runtime.assert_held(held)
        files = {path.relative_to(out).as_posix(): runtime.file_record(path) for path in sorted(out.rglob('*')) if path.is_file() and path.name != '.grid.lock'}
        manifest = {**info, 'schema': MANIFEST_SCHEMA, 'records_files': result_files, 'files': files,
                    'combinations': sum(map(len, by_tag.values()))}
        new_json(out / 'run_manifest.json', manifest)
        if final_marker is not None:
            runtime.end_final(final_marker, [out / 'run_manifest.json', *[out / name for name in files]])
        print(json.dumps({'status': 'complete', 'split': args.split, 'stage': args.stage, 'combinations': manifest['combinations'], 'output_dir': str(out)}), flush=True)

if __name__ == '__main__':
    main()
