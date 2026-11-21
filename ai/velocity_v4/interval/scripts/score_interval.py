"""Inference only on separately frozen validation-role interval scenes.

Never invokes construct/execute/FrozenSplit or a shared GPU controller. The two
sealed methods call the unmodified, hash-anchored portable predict_case API.
Other methods call the unchanged numerical functions on copied, pinned weights.
Launch with python -B. Admission and the six card-hour ceiling belong to the
experiment's outer controller, which must check main-run state before launch.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
for _name in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[_name] = '1'

PHYSICS_SHA = 'e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382'
E05_SHA = '1132c0b716a517c0f98421f4ce16b28ff65d802f3204d28276f568efaffd9ed5'
STAGED_PROFILE_SHA = '53e3a9227844801e7c698c1ec5fa46204cf63d43b2eabd5710eca458bc9c9c5f'
STAGED_ENTRY_SHA = '485197f1132ff247e1ad42b01befe4e0eb2856d1d3a29b98b792db3718c49b2f'
KEYS = {
    'sealed_target': 'm3_s7_gated_reference_DN_scratch|median|strict|none|detected|fb0|blend_cal',
    'sealed_general': 'm3_s7_gated_reference_DN_scratch|wmedian|strict|DN_finetune|detected|fb0|ime_p95_cal',
    'stageD': 'd_stageD_s7_ungated_e06_stat001_3000_v1|median|always|DN_mixed|detected|fb0|ime_p95_cal',
    'e05': 'e05|median|strict|none|thresh|fb0|ime',
    'lk': 'lk|median|strict|none|thresh|fb0|ime',
    'truth_velocity': 'oracle|truth|truth|none|thresh|fb0|ime',
}


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def record(path):
    path = Path(path)
    need(path.is_file() and not path.is_symlink(), 'Missing/nonordinary input: ' + str(path))
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'sha256': digest, 'bytes': path.stat().st_size}


def canonical(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def child(root, relative):
    path = Path(root).joinpath(relative).resolve()
    need(path.is_relative_to(Path(root).resolve()), 'Path outside isolated experiment: ' + str(path))
    return path


def frozen_record(manifest, path):
    """Accept mapping/list manifests while requiring an explicit content anchor."""
    found = []
    def walk(value, key=''):
        if isinstance(value, dict):
            if 'sha256' in value and ('bytes' in value or 'size' in value):
                name = str(value.get('path', value.get('name', key))).replace('\\', '/')
                if name.split('/')[-1] == path.name:
                    found.append({'sha256': value['sha256'], 'bytes': value.get('bytes', value.get('size'))})
            for name, item in value.items():
                walk(item, name)
        elif isinstance(value, list):
            for item in value:
                walk(item, key)
    walk(manifest)
    unique = {json.dumps(value, sort_keys=True) for value in found}
    need(len(unique) == 1, 'No unique frozen content record for ' + str(path))
    return json.loads(next(iter(unique)))


class Facts:
    def __init__(self, name, meta, np):
        self.name, self.meta = name, meta
        self.truth = np.asarray([row['emission_mean_kgph'] for row in meta], dtype=np.float64)
    def __len__(self):
        return len(self.meta)


def load_set(directory, np):
    need(directory.name.startswith('les_dt') and 'test' not in directory.name, 'Only new interval sets')
    meta_path, array_path = directory/'metadata.jsonl', directory/'noisy.npy'
    freeze_path = directory/'FROZEN_HASHES.json'
    frozen = read(freeze_path)
    held = {str(path): frozen_record(frozen, path) for path in (meta_path, array_path)}
    for path, expected in held.items():
        need(record(path) == expected, 'Frozen derived input differs: ' + path)
    rows = [json.loads(line) for line in meta_path.read_text(encoding='utf-8').splitlines() if line.strip()]
    need(rows and [r['index'] for r in rows] == list(range(len(rows))), 'Whole ordered derived population required')
    for row in rows:
        need(row['base_split'] in ('les_val_rb', 'les_tval_rb_n025'), 'Only the two declared validation bases')
        for field in ('role', 'les_role', 'source_role'):
            if field in row:
                need(row[field] == 'val', 'Non-validation material forbidden')
    arrays = np.load(array_path, mmap_mode='r', allow_pickle=False)
    need(arrays.shape == (len(rows), 3, 128, 128), 'Native128 whole triplets required')
    facts = Facts(directory.name, rows, np)
    need(np.isfinite(facts.truth).all() and (facts.truth > 0).all(), 'Positive recomputed truth required')
    return arrays, facts, held


def load_module(path):
    spec = importlib.util.spec_from_file_location('interval_portable_capsule', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def known(row):
    return {'source_rc': (row['source_row'], row['source_col']), 'gsd_m': row['gsd_m'], 'frame_times_s': row['frame_times_s']}


def prepare_predictor(args, np, torch):
    """Return (prediction function, immutable dependencies, public provenance)."""
    if args.method in ('sealed_target', 'sealed_general'):
        need(args.capsule and args.anchor, 'Capsule directory and externally retained anchor are required')
        cap = child(args.root, args.capsule)
        api = load_module(cap/'portable_capsule.py')
        verified = api.verify_capsule(cap, args.anchor)
        expected = KEYS[args.method]
        need(verified.manifest['method_key'] == expected, 'Wrong sealed method capsule')
        models = api.load_models(verified, args.device)
        provenance = {'capsule': str(cap), 'capsule_anchor': args.anchor,
                      'full_training_provenance_revalidated': False, 'scalar_factor': verified.manifest['scalar_factor']}
        def predict(frames, row):
            value, detected, _, _ = api.predict_case(verified, models, frames, known(row), args.device)
            return value, detected
        provenance['capsule_verified_at_end'] = lambda: api.verify_capsule(cap, args.anchor)
        return predict, {}, provenance

    project = child(args.root, args.project)
    sys.path[:0] = [str(project/'src'), str(project/'scripts')]
    import les_velocity as velocity
    import v3_velocity as legacy
    from plume_wind import nets, raft_model
    from plume_wind.pipeline import lk_flow_fn
    from plume_wind.pipeline_estimation import estimate_case
    from plume_wind.detector import probability_maps
    from plume_wind.input_pipeline import transform_probabilities
    held = {str(project/'src/plume_wind/v3.py'): {'sha256': PHYSICS_SHA, 'bytes': (project/'src/plume_wind/v3.py').stat().st_size}}
    cfg = read(project/'configs/v2.json')
    held[str(project/'configs/v2.json')] = record(project/'configs/v2.json')
    if args.method == 'truth_velocity':
        from plume_wind import v3
        def predict(frames, row):
            vectors, _ = velocity.oracle_case(row)
            east, north = vectors['median|strict']
            source = known(row)['source_rc']
            masks = np.stack([v3.threshold_mask(frame, source, cfg['emission']) for frame in frames])
            value = v3.sequence_emissions_both(frames, masks, source, east, north, row['gsd_m'], cfg['emission'])[0]['ime']
            return value, True
        return predict, held, {'scalar_factor': 1.0, 'diagnostic_only': True,
            'diagnostic_definition': 'Original Stage A oracle|truth|truth|none|thresh|fb0|ime: unchanged threshold-detected area, raw observed mass, mean truth transport vector; no learned detector/gate or fitted scalar',
            'standalone_copied_numerical_sources': True, 'full_training_provenance_revalidated': False}

    def load_weight(path, expected, family, task=None):
        path = child(project, path)
        info = record(path)
        need(info['sha256'] == expected, 'Copied weight differs: ' + str(path))
        held[str(path)] = info
        ck = torch.load(path, map_location='cpu', weights_only=True)
        need(isinstance(ck.get('model'), dict), 'Original trained model state required')
        if family == 'raft':
            raft_cfg = copy.deepcopy(ck['config']['raft'])
            model = raft_model.build_raft(raft_cfg['variant'], pretrained=False)
        else:
            schema = ck.get('schema')
            if schema == 'plume_wind_les_pipeline_aux_checkpoint_v1':
                # pipeline_nets.load_pipeline_aux fixes these architecture
                # fields after verifying its completed training protocol;
                # they are intentionally absent from the saved payload.
                need(ck.get('task') == task, 'Wrong pipeline auxiliary task')
                arch, width = 'unet', 32
            elif schema == 'plume_wind_les_detector_checkpoint_v1':
                # detector.load_detector admits only the proven seg UNet32.
                # Detector payloads intentionally omit task/arch/width too.
                need(task == 'seg', 'Wrong original detector task')
                arch, width = 'unet', 32
            else:
                need(ck['task'] == task, 'Wrong auxiliary task')
                arch, width = ck['arch'], ck['width']
            model = nets.build(task, arch, width)
            raft_cfg = None
        model.load_state_dict(ck['model'], strict=True)
        model.to(args.device).eval()
        return model, ck, raft_cfg

    scalar = 1.0
    if args.method == 'stageD':
        profile_path = child(project, args.profile)
        registered = read(profile_path)
        profile = registered['profile']
        need(registered['profile_sha256'] == canonical(profile) == STAGED_PROFILE_SHA, 'Exact stage D profile required')
        held[str(profile_path)] = record(profile_path)
        for relative, expected in profile['source_files'].items():
            path = child(project, relative)
            need(record(path) == expected, 'Stage D numerical source differs: ' + relative)
            held[str(path)] = expected
        bank_path = child(project, args.bank or ('outputs/les/pipeline/calibration/'+STAGED_PROFILE_SHA+'.json'))
        bank = read(bank_path)
        entry = bank['entries'][KEYS['stageD'][:-4]]
        need(bank['pipeline_profile_sha256'] == STAGED_PROFILE_SHA and canonical(entry) == STAGED_ENTRY_SHA, 'Exact frozen stage D scalar required')
        scalar = float(entry['factor'])
        held[str(bank_path)] = record(bank_path)
        spec = profile['specification']
        need(spec['mode'] == 'ungated' and not spec['flow'].get('denoiser'), 'Requested original ungated D branch required')
        model_info = profile['models']['flow']
        flow_model, _, raft_cfg = load_weight(model_info['path'], model_info['sha256'], 'raft')
        cfg['raft'] = raft_cfg
        flow_fn = legacy.raft_input_flow_fn(flow_model, cfg, args.device, spec['flow'].get('raft_resize', 'checkpoint'))
        info = profile['models']['mass:DN_mixed']
        mass_model, _, _ = load_weight(info['path'], info['sha256'], 'nets', 'denoise')
        ip = profile['input_pipeline']
        info = ip['detector']['checkpoint']
        detector, _, _ = load_weight(info['path'], info['sha256'], 'nets', 'seg')
        context, parameters = ip['detector']['context'], ip['gate_parameters']
        def observed_case(frames, row):
            probs = probability_maps(detector, frames, context=context, device=args.device)
            return transform_probabilities(frames, known(row)['source_rc'], probs, mode='ungated', gate_parameters=parameters)
        mass_models = {'DN_mixed': mass_model}
    else:
        if args.method == 'e05':
            model, _, raft_cfg = load_weight(args.checkpoint, E05_SHA, 'raft')
            cfg['raft'] = raft_cfg
            flow_fn = legacy.raft_input_flow_fn(model, cfg, args.device, 'checkpoint')
        else:
            flow_fn = lk_flow_fn(cfg)
        def observed_case(frames, row):
            return {'frames': frames.copy(), 'gate': np.ones(frames.shape[1:], np.float32), 'area': None,
                    'detected': True, 'later_models_must_skip': False, 'gate_enabled': False}
        mass_models = {'none': None}
    def infer(frames, times, gsd):
        return velocity.infer_flow_case(frames, times, gsd, flow_fn)
    providers = {'velocity': infer, 'flow_denoiser': None, 'mass_denoisers': mass_models,
                 'regressors': {}, 'sectional': False, 'device': args.device}
    if args.method == 'stageD' and spec['flow'].get('confidence'):
        from plume_wind import gated_confidence as confidence
        confidence_spec = spec['flow']['confidence']
        need(confidence_spec == {'policy': 'gated_background_v2'} and profile['confidence']['mode'] == 'raw',
             'Only the frozen original raw ungated confidence policy is supported')
        def contextual(original_raw, frames, gate, times, gsd):
            _, fields = velocity.infer_flow_case(frames, times, gsd, flow_fn)
            context_value = confidence.signal_context(original_raw, fields['frames'], gate,
                mode='raw', gate_enabled=False, alpha_receipt=None, calibration_fingerprint=None)
            variants = confidence.velocity_variants(context_value, fields, times, gsd)
            return velocity.apply_speed_policy(variants, gsd, spec['flow'].get('speed_policy', 'none')), fields, context_value
        providers['velocity_context'] = contextual
    raw_key = KEYS[args.method][:-4] if KEYS[args.method].endswith('_cal') else KEYS[args.method]
    suffix = raw_key.split('|', 1)[1]
    def predict(frames, row):
        observed = observed_case(frames, row)
        result = estimate_case(observed, known(row), providers, cfg['emission'], only=suffix,
                               **({'original_raw': frames} if providers.get('velocity_context') else {}))
        return float(result['estimates'].get(suffix, math.nan))*scalar, bool(observed['detected'])
    return predict, held, {'scalar_factor': scalar, 'standalone_copied_numerical_sources': True,
                           'full_training_provenance_revalidated': False}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', type=Path, required=True)
    ap.add_argument('--method', choices=KEYS, required=True)
    ap.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    ap.add_argument('--project', default='project')
    ap.add_argument('--data-dir', default='sets')
    ap.add_argument('--sets', help='Comma-separated derived names; default all currently frozen sets')
    ap.add_argument('--probe-cases', type=int, default=0, help='Inference qualification only; writes separate probe, never partial result CSV')
    ap.add_argument('--probe-tag', default='', help='Unique qualification evidence suffix; preserves earlier probes')
    ap.add_argument('--capsule')
    ap.add_argument('--anchor')
    ap.add_argument('--profile', default='outputs/les/pipeline/profiles/d_stageD_s7_ungated_e06_stat001_3000_v1.json')
    ap.add_argument('--bank')
    ap.add_argument('--checkpoint', default='outputs/v2/e05_large_plume09_30k/best.pt')
    args = ap.parse_args()
    args.root = args.root.resolve()
    need(args.root.name == '20261116_plume_wind_dt_interval', 'Explicit isolated experiment root required')
    if args.device == 'cpu':
        os.environ['CUDA_VISIBLE_DEVICES'] = ''
    import numpy as np
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    predict, held, provenance = prepare_predictor(args, np, torch)
    end_verify = provenance.pop('capsule_verified_at_end', None)
    from plume_wind import v3
    import les_runtime as runtime
    source = Path(v3.__file__)
    need(record(source)['sha256'] == PHYSICS_SHA, 'Unchanged seven-tolerance scorer required')
    for path, expected in held.items():
        need(record(path) == expected, 'Pinned input differs before scoring: ' + path)
    data_dir = child(args.root, args.data_dir)
    names = args.sets.split(',') if args.sets else sorted(path.parent.name for path in data_dir.glob('les_dt*/FROZEN_HASHES.json'))
    need(names and len(names) == len(set(names)), 'Distinct frozen derived sets required')
    if args.probe_cases:
        arrays, facts, data_held = load_set(child(data_dir, names[0]), np)
        started = time.monotonic()
        values=[]
        with torch.inference_mode():
            for row in facts.meta[:args.probe_cases]:
                value, detected = predict(np.asarray(arrays[row['index']], np.float32), row)
                values.append({'index':row['index'],'estimate':float(value) if np.isfinite(value) else None,'detected':bool(detected)})
        probe_name = args.method+'_'+args.device+('_'+args.probe_tag if args.probe_tag else '')+'.json'
        write(child(args.root/'probes', probe_name),{'method':args.method,'device':args.device,'set':names[0],'cases':len(values),'elapsed_seconds':time.monotonic()-started,'values':values,'scope':'qualification only; not included in experiment counts'})
        print(json.dumps({'probe':True,'method':args.method,'cases':len(values),'elapsed_seconds':time.monotonic()-started}),flush=True)
        return
    for name in names:
        directory = child(data_dir, name)
        arrays, facts, data_held = load_set(directory, np)
        out = args.root/'results'/args.method/name
        need(not out.exists(), 'Preserve any previous scoring attempt: ' + str(out))
        out.mkdir(parents=True)
        started = time.monotonic()
        predictions = np.full(len(facts), np.nan, np.float64)
        detected = []
        with torch.inference_mode():
            for index, row in enumerate(facts.meta):
                frames = np.asarray(arrays[index], np.float32)
                need(np.isfinite(frames).all(), 'Finite observed maps required')
                predictions[index], decision = predict(frames, row)
                detected.append(decision)
                if (index+1) % 50 == 0:
                    print(json.dumps({'set': name, 'method': args.method, 'completed': index+1, 'n': len(facts)}), flush=True)
        runtime.write_predictions(out/'predictions.csv', predictions, facts)
        record_value = {'key': KEYS[args.method], 'subsets': v3.success_record(predictions, facts.truth, v3.subset_masks(facts.meta)),
                        'per_pixel_size': runtime.per_pixel_size(predictions, facts), 'prediction_csv': 'predictions.csv'}
        for part in record_value['subsets'].values():
            part['no_output'] = part['n']-part['reported']
        result = {'schema': 'plume_wind_dt_interval_sensitivity_result_v1',
                  'purpose': 'validation-role simulation sensitivity experiment; no selection or protected evaluation',
                  'split': name, 'samples': len(facts), 'method': args.method,
                  'experimental': args.method == 'stageD', 'diagnostic_only': args.method == 'truth_velocity',
                  'calibration_refit': False, 'training': False, 'primary_selection_eligible': False,
                  'device': args.device, 'elapsed_seconds': time.monotonic()-started,
                  'detection_positive': int(sum(detected)), 'records': [record_value], 'provenance': provenance,
                  'frozen_inputs': data_held, 'numerical_physics_sha256': PHYSICS_SHA}
        for path, expected in {**held, **data_held}.items():
            need(record(path) == expected, 'Frozen dependency changed during inference: ' + path)
        if end_verify:
            end_verify()
        write(out/'results.json', result)
        print(json.dumps({'set': name, 'method': args.method, 'complete': True,
                          'elapsed_seconds': result['elapsed_seconds']}), flush=True)


if __name__ == '__main__':
    main()
