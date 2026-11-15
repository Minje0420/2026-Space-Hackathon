"""Sectional LES estimates from existing predicted pixel caches, without new AI.

The six original localflux estimators and old v3_local two-pair aggregation are
unchanged. A cached global velocity never substitutes for actual pixel fields.
Use --tag none for stripe/stripe_cons without optical flow. All mass inputs are
observed noisy frames (optionally the existing denoiser), never clean images.
"""
from __future__ import annotations
import argparse
import inspect
import json
import math
from multiprocessing import Pool
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
import numpy as np
import les_grid as grid
import les_runtime as runtime
import les_velocity as velocity
import v3_local as legacy
from plume_wind import localflux, nets, v3 as physics
from plume_wind.data import load_config, sha256_file
from plume_wind.geometry import flow_to_velocity
from v3_velocity import digest_json, file_lock

FAMILY = 'les_sectional'
CAL_SCHEMA = grid.SEC_CAL_SCHEMA
LEVELS = legacy.LEVELS_USED
METHOD_SCHEMA = 'plume_wind_les_sectional_method_v1'
FRAME_INPUTS = {'none', 'gauss1', 'gauss2', 'median3', 'wiener5', 'bilateral'}

def parse_only(key):
    if key is None:
        return None
    parts = key.split('|')
    if (len(parts) != 7 or parts[1] != 'sec' or parts[2] not in (*LEVELS, 'shape') or parts[4:6] != ['thresh', '-']
            or grid.raw_key(parts[6]) not in localflux.LOCAL_ESTIMATORS):
        raise ValueError('Exact sectional key must be tag|sec|level|frames|thresh|-|estimator[_cal]')
    if (parts[0] == 'none') != (parts[2] == 'shape') or parts[0] == 'none' and not grid.raw_key(parts[6]).startswith('stripe'):
        raise ValueError('Stripe-only uses none|sec|shape and cannot invent sectional flow fields')
    return parts

def frame_definitions(value):
    result = {}
    for spec in value.split(','):
        if spec.startswith('learned:'):
            if '=' in spec:
                name, path = grid.core._named(spec)
            else:
                name, path = 'learned:dn', spec.split(':', 1)[1]
            spec = name + '=' + str(grid.checkpoint_path(path))
        else:
            name = spec
            if name not in FRAME_INPUTS:
                raise ValueError('Sectional mass frames must retain motion; tmean/unknown inputs are forbidden')
        if name in result:
            raise ValueError('Duplicate mass-input alias; distinct denoisers need explicit names')
        result[name] = spec
    if not result:
        raise ValueError('At least one explicit observed mass input is required')
    return result

def runtime_binding():
    return {'physics_sha256': sha256_file(ROOT / 'src/plume_wind/v3.py'),
            'localflux_sha256': sha256_file(ROOT / 'src/plume_wind/localflux.py'),
            'case': digest_json(inspect.getsource(case_estimates)), 'geometry': digest_json(inspect.getsource(aligned_inputs)),
            'bulk': digest_json(inspect.getsource(physics.pair_flow_vector)), 'mask': digest_json(inspect.getsource(physics.threshold_mask)),
            'scalar': digest_json(inspect.getsource(physics.calibration_factor)),
            'provider': digest_json(inspect.getsource(runtime.load_any_aux)),
            'score': digest_json(inspect.getsource(runtime.make_record)), 'groups': digest_json(inspect.getsource(runtime.per_pixel_size))}

def stripe_profile(uid, ecfg, code):
    return {'schema': 'plume_wind_les_stripe_source_v1', 'protocol_uid': uid, 'method': 'stripe_only',
            'no_velocity_truth_used': True, 'no_pixel_fields_fabricated': True, 'native_grid': True,
            'emission_config': ecfg, 'runtime': code}

def method_signature(key, profile_sha, uid, ecfg, code, auxiliary):
    parts = key.split('|')
    relevant = {parts[3]: auxiliary[parts[3]]} if parts[3] in auxiliary else {}
    return {'schema': METHOD_SCHEMA, 'family': FAMILY, 'key': key, 'protocol_uid': uid,
            'velocity_profile_sha256': profile_sha, 'level': parts[2], 'observed_mass_input': parts[3],
            'auxiliary': relevant, 'emission_config': ecfg, 'runtime': code, 'diagnostic_only': False,
            'actual_predicted_pixels_required': parts[0] != 'none', 'additional_learned_model': False,
            'global_speed_prior_applied_to_pixels_or_bulk': False,
            'geometry_policy': 'mass inputs area-averaged first to actual cache grid; pixel-center source transform; effective GSD and actual times',
            'pair_combination': 'old v3_local mean of finite positive two-adjacent-pair estimates; failure stays NaN'}

def final_signature(key, binding, method_sha, calibration_entry_sha256=None):
    return {'protocol_uid': binding['protocol_uid'], 'stage': 'sectional', 'split': binding['split'], 'key': key,
            'input_binding': binding, 'method_binding_sha256': method_sha, 'calibration_entry_sha256': calibration_entry_sha256}

def aligned_inputs(noisy, meta, arrays=None, row=None):
    """Align observed mass input to the actual cache geometry; never resize flow."""
    if arrays is None:
        return np.asarray(noisy, dtype=np.float32), (meta['source_row'], meta['source_col']), float(meta['gsd_m']), meta['frame_times_s']
    k = row.get('bin_factor')
    if (type(k) is not int or k < 1 or row.get('native_gsd_m') != float(meta['gsd_m']) or
            row.get('effective_gsd_m') != float(meta['gsd_m'] * k) or row.get('frame_times_s') != list(meta['frame_times_s']) or
            row.get('source_rc_transform') != '(native_source_rc + 0.5)/bin_factor - 0.5'):
        raise ValueError('Cached physical scale/time/source-transform differs from the ordered input case')
    frames = physics.bin_frames(np.asarray(noisy, dtype=np.float32), k)
    if frames.shape != arrays['frames'].shape or row.get('native_crop_shape') != [frames.shape[-2]*k, frames.shape[-1]*k]:
        raise ValueError('Cached displacement grid and observed mass grid differ')
    shape = frames.shape[-2:]
    for pair in (0, 1):
        for direction in ('forward', 'backward'):
            flow = arrays[f'{direction}_{pair}']
            if flow.shape != (2, *shape) or not np.issubdtype(flow.dtype, np.floating):
                raise ValueError('Missing/malformed actual pixel displacement field')
            texture = arrays.get(f'texture_{direction}_{pair}')
            if texture is not None and texture.shape != shape:
                raise ValueError('Cached texture grid differs from actual displacement grid')
    source = tuple((float(meta[name]) + .5) / k - .5 for name in ('source_row', 'source_col'))
    if not all(-.5 <= value < side - .5 for value, side in zip(source, shape)):
        raise ValueError('Source coordinate lies outside the actual cached crop')
    return frames, source, row['effective_gsd_m'], row['frame_times_s']

def case_estimates(task):
    """Same old v3_local calls/aggregation, supplied with verified existing fields."""
    index, tag, mass_inputs, source, gsd, times, ecfg, arrays = task
    levels = LEVELS if arrays is not None else ('shape',)
    output = {}
    for level in levels:
        bulk, rel = None, [None, None]
        if arrays is not None:
            en, weights = [], []
            for a in range(2):
                fa, fw, bw = arrays['frames'][a], arrays[f'forward_{a}'], arrays[f'backward_{a}']
                texture = arrays.get(f'texture_forward_{a}')
                value = physics.pair_flow_vector(fa, fw, bw, texture, level, 'median')
                rel[a] = localflux.reliable_mask(fa, fw, bw, texture, level)
                if value is not None:
                    en.append(flow_to_velocity(value[0], value[1], gsd, times[a+1]-times[a]))
                    weights.append(value[2])
            if en:
                weights = np.asarray(weights, dtype=np.float64)
                bulk = (float(np.sum(weights * [v[0] for v in en]) / weights.sum()),
                        float(np.sum(weights * [v[1] for v in en]) / weights.sum()))
        for name, frames in mass_inputs.items():
            masks = [physics.threshold_mask(frames[a], source, ecfg) for a in range(2)]
            values = {estimator: [] for estimator in localflux.LOCAL_ESTIMATORS}
            for a in range(2):
                if bulk is not None and math.hypot(*bulk) > 0:
                    speed = math.hypot(*bulk)
                    axis = (bulk[0]/speed, bulk[1]/speed)
                else:
                    speed, axis = None, localflux.plume_axis(frames[a], masks[a], source)
                result = localflux.pair_emissions(frames[a], frames[a+1], masks[a], source, axis, gsd, times[a+1]-times[a], ecfg,
                    flow_px=arrays[f'forward_{a}'] if arrays is not None else None, reliable=rel[a], fallback_speed=speed)
                for estimator in localflux.LOCAL_ESTIMATORS:
                    values[estimator].append(result[estimator])
            for estimator in localflux.LOCAL_ESTIMATORS:
                if arrays is None and not estimator.startswith('stripe'):
                    continue
                valid = [value for value in values[estimator] if np.isfinite(value) and value > 0]
                output[f'{tag}|sec|{level}|{name}|thresh|-|{estimator}'] = float(np.mean(valid)) if valid else math.nan
    return index, output

def source_files(auxiliary):
    result = grid.source_files(auxiliary)
    for name in ('scripts/les_local.py', 'scripts/v3_local.py', 'src/plume_wind/localflux.py',
                 'src/plume_wind/geometry.py', 'src/plume_wind/confidence.py', 'src/plume_wind/synth.py'):
        result[name] = runtime.file_record(ROOT / name)
    return result

def validate_document(doc, facts, project=ROOT):
    """Read-only explicit family adapter used by les_report; never runs a model."""
    descriptor = doc.get('velocity', {})
    names = doc.get('frame_inputs', [])
    if not names or len(names) != len(set(names)):
        raise ValueError('Sectional observed mass inputs are empty/duplicated')
    for name in names:
        if name not in FRAME_INPUTS and not (name.startswith('learned:') and doc.get('aux', {}).get(name, {}).get('task') == 'denoise'):
            raise ValueError('Sectional mass input is not an observed classical/denoised triplet')
    profile = descriptor.get('profile')
    if descriptor.get('kind') == 'stripe_only':
        if doc.get('tag') != 'none' or profile != stripe_profile(facts.binding['protocol_uid'], doc['emission_config'], doc['runtime']):
            raise ValueError('Stripe-only result invented a velocity source')
    elif descriptor.get('kind') == 'pixel_cache':
        relative = descriptor['path']
        path = Path(project) / relative
        if (Path(relative).is_absolute() or '\\' in relative or any(part in ('', '.', '..') for part in relative.split('/')) or
                not path.resolve().is_relative_to(Path(project).resolve()) or any(parent.is_symlink() for parent in (path, *path.parents))):
            raise ValueError('Sectional source descriptor escapes the archived project')
        if runtime.file_record(path) != {key: descriptor[key] for key in ('sha256', 'bytes')}:
            raise ValueError('Sectional source table changed')
        table = velocity.validate_table(runtime.read_json(path), facts.binding, doc['tag'], project, allow_diagnostic=False)
        if not table.get('has_pixel_fields') or table['profile']['method'] not in ('lk', 'raft', 'hybrid'):
            raise ValueError('A global/oracle velocity cannot become a constant per-pixel field')
        velocity.validate_flow_cache(table, project, verify_arrays=True)
        profile = table['profile']
        if descriptor.get('flow_cache') != table['flow_cache'] or runtime.protected(facts.name) and not table.get('final'):
            raise ValueError('Sectional source pixel cache/final role differs')
    else:
        raise ValueError('Unknown/nonactual sectional velocity source')
    if digest_json(profile) != descriptor.get('profile_sha256'):
        raise ValueError('Sectional source profile hash differs')
    if doc.get('runtime', {}).get('localflux_sha256') != doc.get('source_files', {}).get('src/plume_wind/localflux.py', {}).get('sha256'):
        raise ValueError('Sectional physical source differs from its archived runtime')
    return descriptor['profile_sha256']

def validate_method(row, doc, facts, profile_sha, bank):
    parts = parse_only(row['key'])
    raw = grid.raw_key(row['key'])
    expected = method_signature(raw, profile_sha, facts.binding['protocol_uid'], doc['emission_config'], doc['runtime'], doc['aux'])
    if parts[0] != doc['tag'] or row.get('diagnostic_only') is not False or parts[3] not in doc['frame_inputs']:
        raise ValueError('Sectional method/tag/observed input lineage differs')
    if row['calibration_applied']:
        entry = grid.entry_for(bank, raw, expected, required=True)
        signature = grid.calibrated_signature(row['key'], expected, entry, schema=CAL_SCHEMA)
        if row['calibration_entry_sha256'] != digest_json(entry):
            raise ValueError('Sectional scalar entry differs')
    else:
        entry, signature = None, expected
        if grid.corrected(row['key']) or row.get('calibration_entry_sha256') is not None:
            raise ValueError('Sectional raw key silently applied a coefficient')
    if row['method_signature'] != signature or row['method_binding_sha256'] != digest_json(signature):
        raise ValueError('Sectional physical/mass/cache method binding differs')
    eligible = facts.binding['role'] == 'val'
    if row.get('eligible_for_selection') is not eligible:
        raise ValueError('Sectional method has the wrong selection role')
    return eligible

def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tag', required=True)
    ap.add_argument('--split', choices=list(runtime.COUNTS), required=True)
    ap.add_argument('--frames', default='none')
    ap.add_argument('--only')
    ap.add_argument('--write-calibration', action='store_true')
    ap.add_argument('--calibration-domain', choices=grid.CALIBRATION_DOMAINS, help='explicit separate RB bank; default retains plain les_cal coefficients')
    ap.add_argument('--final', action='store_true')
    ap.add_argument('--operation-id')
    ap.add_argument('--output-dir', required=True)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    ap.add_argument('--limit', type=int, help='rejected: complete frozen populations only')
    ap.add_argument('--data-dir', help='compatibility: must equal this split fixed source directory')
    ap.add_argument('--config', help='compatibility: must be the frozen configs/v2.json')
    ap.add_argument('--checkpoint', help='optional compatibility assertion against the already-cached flow model')
    ap.add_argument('--flow-filter', help='optional compatibility assertion; never invokes a new flow model')
    return ap

def main(argv=None):
    args = parser().parse_args(argv)
    runtime.require_split_policy(args.split, final=args.final, fit=args.write_calibration)
    if args.write_calibration and args.split != (args.calibration_domain or 'les_cal'):
        raise ValueError('Declare the actual positive calibration domain before sectional fit inference')
    runtime.assert_scoring_unchanged()
    only = parse_only(args.only)
    if args.limit is not None or args.workers < 1 or args.final and not only or args.write_calibration and only and grid.corrected(args.only):
        raise ValueError('Sectional evaluation requires full N, positive workers and one exact final/raw-fit key')
    if args.split == 'val600' and not only:
        raise ValueError('Old validation is an exact post-selection comparison only')
    if only and only[0] != args.tag:
        raise ValueError('Exact sectional key must match its explicit tag')
    if args.tag != 'none':
        grid.safe_tag(args.tag)
    expected_data = ROOT / ('data/external' if args.split == 'gf5' else 'data/v2' if args.split in ('val600', 'test') else 'data/les')
    if args.data_dir and Path(args.data_dir).resolve() != expected_data.resolve() or args.config and Path(args.config).resolve() != (ROOT/'configs/v2.json').resolve():
        raise ValueError('Compatibility options may not override a frozen source/configuration')
    frames = frame_definitions(args.frames)
    if only:
        if only[3] not in frames:
            raise ValueError('Exact sectional key needs its explicit observed mass input')
        frames = {only[3]: frames[only[3]]}
    out = Path(args.output_dir);out = (out if out.is_absolute() else ROOT/out).resolve()
    if not out.is_relative_to(ROOT/'outputs/les/results'):
        raise ValueError('Use a fresh sectional wave under outputs/les/results')
    with file_lock(out/'.grid.lock', nonblocking=True):
        if any(path.name != '.grid.lock' for path in out.iterdir()):
            raise FileExistsError('Sectional wave already has an attempt; never overwrite/retry')
        split = runtime.FrozenSplit(args.split)
        ecfg, code = load_config(ROOT/'configs/v2.json')['emission'], runtime_binding()
        table, cache, held = None, None, dict(split.held)
        if args.tag == 'none':
            if args.checkpoint or args.flow_filter not in (None, 'none'):
                raise ValueError('Stripe-only cannot accept a hidden flow model')
            profile = stripe_profile(split.binding['protocol_uid'], ecfg, code)
            descriptor = {'kind': 'stripe_only', 'profile': profile, 'profile_sha256': digest_json(profile)}
        else:
            path = ROOT/'outputs/les/velocity'/args.split/(args.tag+'.json')
            held[str(path)] = runtime.file_record(path)
            table = velocity.validate_table(runtime.read_json(path), split.binding, args.tag, ROOT, allow_diagnostic=False)
            if table['profile']['method'] not in ('lk','raft','hybrid') or not table.get('has_pixel_fields'):
                raise ValueError('Sectional methods require actual cached pixel predictions, not global velocity/truth')
            cache = velocity.validate_flow_cache(table, ROOT, verify_arrays=True)
            if args.final and not table.get('final'):
                raise ValueError('Final sectional dependency must be an already-sealed final velocity operation')
            profile = table['profile']
            if args.checkpoint and sha256_file(grid.checkpoint_path(args.checkpoint)) != profile.get('checkpoint',{}).get('sha256'):
                raise ValueError('Compatibility checkpoint differs from the cached model')
            if args.flow_filter is not None:
                if args.flow_filter.startswith('learned:'):
                    matches = sha256_file(grid.checkpoint_path(args.flow_filter.split(':',1)[1])) == (profile.get('filter_checkpoint') or {}).get('sha256')
                else:
                    matches = args.flow_filter == profile['flow_filter']
                if not matches:raise ValueError('Compatibility flow filter differs from the actual cached input')
            descriptor = {'kind':'pixel_cache','path':path.relative_to(ROOT).as_posix(),**held[str(path)],
                          'profile_sha256':table['profile_sha256'],'flow_cache':table['flow_cache']}
        models, auxiliary = {}, {}
        for name,spec in frames.items():
            if spec.startswith('learned:'):
                _,path = grid.core._named(spec)
                models[name],auxiliary[name] = grid.auxiliary_model(path,'denoise',args.device,held)
        sources=source_files(auxiliary)
        for name,value in sources.items():held[str(ROOT/name)] = value
        domain=args.calibration_domain or 'les_cal'
        bank_path=grid.calibration_path(ROOT,CAL_SCHEMA,domain)
        bank=grid.load_bank(bank_path,split.binding['protocol_uid'],CAL_SCHEMA,domain)
        marker,operation=None,None
        if args.final:
            raw=grid.raw_key(args.only)
            signature=method_signature(raw,descriptor['profile_sha256'],split.binding['protocol_uid'],ecfg,code,auxiliary)
            entry=grid.entry_for(bank,raw,signature,required=True) if grid.corrected(args.only) else None
            effective=grid.calibrated_signature(args.only,signature,entry,schema=CAL_SCHEMA) if entry else signature
            operation=args.operation_id or ('sectional__'+args.split+'__'+digest_json(args.only)[:20])
            marker=runtime.begin_final(operation,args.split,final_signature(args.only,split.binding,digest_json(effective),digest_json(entry) if entry else None))
        elif args.operation_id:
            raise ValueError('An operation ID belongs to protected final admission only')
        grid.new_json(out/'attempt.json',{'status':'started','family':FAMILY,'input_binding':split.binding,'tag':args.tag})
        grid.publish_sources(out,sources)
        columns,seen={},set()
        def tasks():
            for i,meta in enumerate(split.meta):
                arrays,row=velocity.load_flow_case(table,i,ROOT) if table else (None,None)
                observed,source,gsd,times=aligned_inputs(split.noisy_frames(i),meta,arrays,row)
                mass_inputs={name:np.asarray(nets.apply_denoise(models[name],observed,args.device) if spec.startswith('learned:') else physics.apply_filter(spec,observed),dtype=np.float32) for name,spec in frames.items()}
                yield i,args.tag,mass_inputs,source,gsd,times,ecfg,arrays
        with Pool(args.workers) as pool:
            for i,result in pool.imap_unordered(case_estimates,tasks(),chunksize=1):
                if i in seen or not 0<=i<len(split):raise ValueError('Duplicate/reordered sectional case')
                seen.add(i)
                for key,value in result.items():
                    if only and key!=grid.raw_key(args.only):continue
                    columns.setdefault(key,np.full(len(split),math.nan))[i]=value
        if seen!=set(range(len(split))) or not columns or only and set(columns)!={grid.raw_key(args.only)}:
            raise ValueError('Sectional wave omitted cases or the requested exact method')
        split.verify_held();runtime.assert_held(held)
        if runtime_binding()!=code:raise RuntimeError('Sectional physical/runtime source changed')
        if table:velocity.validate_flow_cache(table,ROOT,verify_arrays=True)
        signatures={key:method_signature(key,descriptor['profile_sha256'],split.binding['protocol_uid'],ecfg,code,auxiliary) for key in columns}
        if args.write_calibration:
            bank=grid.merge_bank(bank_path,{key:grid.fit_entry(values,split,signatures[key],calibration_split=args.calibration_domain) for key,values in columns.items()},split,schema=CAL_SCHEMA,calibration_split=args.calibration_domain)
        records,dumps=[],{}
        for key,values in sorted(columns.items()):
            signature=signatures[key]
            entry=grid.entry_for(bank,key,signature,required=bool(only and grid.corrected(args.only)))
            outputs=[(key,values,signature,None)]
            if entry is not None:outputs.append((key+'_cal',values*entry['factor'],grid.calibrated_signature(key+'_cal',signature,entry,schema=CAL_SCHEMA),entry))
            for scored,estimates,method,applied in outputs:
                if only and scored!=args.only:continue
                record=runtime.make_record(scored,estimates,split)
                record.update(per_pixel_size=runtime.per_pixel_size(estimates,split),method_signature=method,method_binding_sha256=digest_json(method),
                    calibration_applied=applied is not None,calibration_entry_sha256=digest_json(applied) if applied else None,
                    diagnostic_only=False,eligible_for_selection=runtime.ROLES[args.split]=='val')
                records.append(record)
                if only:dumps[scored]=estimates
        grid.core.require_exact_dump(dumps,args.only,len(split))
        if not records or only and len(records)!=1:raise ValueError('Empty/ambiguous sectional output')
        snapshot=grid.history_path(ROOT,bank) if bank['version'] else None
        info={'schema':runtime.RESULT_SCHEMA,'family':FAMILY,'status':'complete','stage':'S','split':args.split,'samples':len(split),
            'protocol_uid':split.binding['protocol_uid'],'input_binding':split.binding,'source_kind':split.binding['source_kind'],
            'hypothesis':False,'noise_scale':1.0,'utc':runtime.now(),'tag':args.tag,'only':args.only,'final':args.final,
            'aux':auxiliary,'runtime':code,'source_files':sources,'emission_config':ecfg,'frame_inputs':list(frames),
            'calibration_version':bank['version'],'calibration_snapshot':{'path':snapshot.relative_to(ROOT).as_posix(),**runtime.file_record(snapshot)} if snapshot else None,
            'final_operation':{'operation_id':operation,'marker_path':marker.relative_to(ROOT).as_posix()} if marker else None}
        filename=args.tag+'__sec'+('__final' if only else '')+'.json'
        if args.calibration_domain is not None:info['calibration_domain']=domain
        grid.new_json(out/filename,{**info,'velocity':descriptor,'records':records})
        if only:runtime.write_predictions(out/'final_per_sample.csv',dumps[args.only],split)
        split.verify_held();runtime.assert_held(held)
        files={path.relative_to(out).as_posix():runtime.file_record(path) for path in sorted(out.rglob('*')) if path.is_file() and path.name!='.grid.lock'}
        grid.new_json(out/'run_manifest.json',{**info,'schema':grid.MANIFEST_SCHEMA,'records_files':[filename],'files':files,'combinations':len(records)})
        if marker:runtime.end_final(marker,[out/'run_manifest.json',*[out/name for name in files]])
        print(json.dumps({'status':'complete','family':FAMILY,'split':args.split,'combinations':len(records),'output_dir':str(out)}),flush=True)

if __name__=='__main__':main()
