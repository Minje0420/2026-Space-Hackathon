"""Stage5B summaries; final closure runs the separate validation mass ceiling.

The report's CSV summaries stay metadata-only. Its one-shot supplemental child
reads only new frozen validation payloads and the immutable mass package.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import time
import subprocess
import sys

TOL = (10, 15, 20, 25, 30, 40, 50)
METHODS = tuple('seed7_'+path for path in ('blend_cal','ime_p95_cal','direct_flux','mass_v1','mass_v1_recalibrated','mass_hybrid'))+tuple('true_field_'+path for path in ('blend_cal','ime_p95_cal','direct_flux'))
BINS = ('below_0.5', '0.5_to_1', '1_to_3', '3_to_8', '8_to_20', 'above_20')
BIN_KO = ('0.5px 미만', '0.5~1px', '1~3px', '3~8px', '8~20px', '20px 초과')
SCOPE = 'simulation; validation-only Stage5B sensitivity; no training or choice'


def csv_recount(path, metadata, stored):
    """Single scalar CSV read; compare all7counts to already stored GPU scores."""
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        expected = ['index', 'gsd_m', 'snr', 'emission_true_kgph', 'emission_estimate_kgph', 'relative_error']
        if reader.fieldnames not in (expected, expected+['base_scene_index']):
            raise RuntimeError('Only exact6-column or Stage7-extended7-column predictions are allowed: '+str(path))
        has_base_scene = reader.fieldnames == expected+['base_scene_index']
        raw = list(reader)
    if len(raw) != len(metadata): raise RuntimeError('CSV whole-population length differs')
    def equal(a, b):
        return a == b or (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=1e-13, abs_tol=1e-13)
    records = []
    for i, (r, m) in enumerate(zip(raw, metadata)):
        q, estimate = float(r['emission_true_kgph']), float(r['emission_estimate_kgph'])
        gsd, snr, signed = float(r['gsd_m']), float(r['snr']), float(r['relative_error'])
        if int(r['index']) != i or m['index'] != i: raise RuntimeError('CSV index order differs')
        if has_base_scene:
            expected_base = m.get('base_scene_index', m.get('base_index', i))
            try: actual_base = int(r['base_scene_index'])
            except (ValueError, TypeError) as exc:
                raise RuntimeError('CSV base_scene_index is not an integer: '+str(path)) from exc
            if type(expected_base) is not int or actual_base != expected_base:
                raise RuntimeError('CSV base_scene_index differs from frozen metadata: '+str(path))
        if not math.isfinite(q) or q <= 0 or not equal(q, m['emission_mean_kgph']): raise RuntimeError('CSV truth differs from frozen metadata')
        if not equal(gsd, m['gsd_m']) or not equal(snr, m['snr']): raise RuntimeError('CSV GSD/SNR differs from metadata')
        relative = (estimate-q)/q
        if not equal(signed, relative): raise RuntimeError('CSV signed error differs')
        records.append((abs(relative), gsd, snr, m['true_displacement_px_mean']))
    def compare(expected, subset):
        finite = [r[0] for r in subset if math.isfinite(r[0])]
        got = {'n': len(subset), 'reported': len(finite), 'success': {str(k): sum(x <= k/100 for x in finite) for k in TOL}}
        for field in ('n', 'reported', 'success'):
            if got[field] != expected[field]: raise RuntimeError('CSV recount differs from GPU '+field+': '+str(path))
        if 'no_output' in expected and expected['no_output'] != got['n']-got['reported']:
            raise RuntimeError('CSV no-output count differs')
    for name, predicate in [('all', lambda r: True), ('gsd_ge10', lambda r: r[1] >= 10),
                            ('snr_ge4', lambda r: r[2] >= 4), ('gsd_ge10_snr_ge4', lambda r: r[1] >= 10 and r[2] >= 4)]:
        compare(stored['subsets'][name], [r for r in records if predicate(r)])
    for size, expected in stored['per_pixel_size'].items(): compare(expected, [r for r in records if r[1] == float(size)])
    if 'per_displacement_bin' in stored:
        tests = (lambda x: x < .5, lambda x: .5 <= x < 1, lambda x: 1 <= x < 3,
                 lambda x: 3 <= x < 8, lambda x: 8 <= x <= 20, lambda x: x > 20)
        for name, predicate in zip(BINS, tests): compare(stored['per_displacement_bin'][name], [r for r in records if predicate(r[3])])
    return len(records)


def read(path): return json.loads(path.read_text(encoding='utf-8-sig'))
def write(path, value):
    with path.open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def csv_write(path, rows, fields):
    with path.open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def row(method, spec, size, record, **extra):
    return {'scope': SCOPE, 'method': method, 'source_variant': spec['source_variant'], 'family': spec['family'],
            'arm': spec['arm'], 'noise_level': spec['noise_level'], 'interval_s': spec['interval_s'],
            'total_span_s': spec['total_span_s'], 'gsd_m': size, 'n': record['n'], 'reported': record['reported'],
            'no_output': record['n']-record['reported'], **{f'within_{k}_pct': record['success'][str(k)] for k in TOL}, **extra}


def counts(record):
    return '/'.join(str(record['success'][str(k)]) for k in TOL)+f"건 / {record['n']}건, 미출력 {record['n']-record['reported']}건"


def group_name(spec):
    source = '원래 검증 장면' if spec['source_variant'] == 'old' else '새 val2/tval2 장면'
    noise = '원래 장면별 잡음 고정' if spec['family'] == 'general' else (
        ('절대 잡음 ' if spec['arm'] == 'A' else '20초 기준 잡음 ')+str(spec['sigma_ref'])+' ppm·m')
    return source+', '+('일반 장면' if spec['family'] == 'general' else '100~200 kg/h 목표 장면')+f", arm {spec['arm']}, "+noise


def resource(root):
    path = root/'control/gpu_jobs.jsonl'
    starts, spans = {}, defaultdict(list)
    for line in path.read_text().splitlines():
        try: event = json.loads(line)
        except json.JSONDecodeError: continue
        if not str(event.get('job_id', '')).startswith(('stage5B_', 'stage5b_')): continue
        key = (str(event['device']).removeprefix('GPU-'), event['job_id'], event['pid'])
        if event['event'] == 'start': starts[key] = event['time_unix']
        elif event['event'] == 'end' and key in starts: spans[key[0]].append((starts.pop(key), event['time_unix']))
    for (device, _, _), start in starts.items(): spans[device].append((start, time.time()))
    seconds = 0.
    for entries in spans.values():
        merged = []
        for begin, end in sorted(entries):
            if merged and begin <= merged[-1][1]: merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else: merged.append((begin, end))
        seconds += sum(end-begin for begin, end in merged)
    return {'card_hours': seconds/3600, 'open_jobs': len(starts), 'rule': 'physical-card union of Stage5B jobs',
            'overlaps_other_project_stages': True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--output', default='interval/partB/report')
    p.add_argument('--allow-partial', action='store_true')
    p.add_argument('--ceiling-device', default='cuda:0', help='One-shot validation-only frozen-mass diagnostic card')
    a = p.parse_args()
    root = a.root.resolve()
    output = (root/a.output).resolve()
    if root.name != '20261116_plume_wind_velocity_v4' or not output.is_relative_to(root):
        p.error('Report must stay in own v4 project')
    catalog = read(root/'interval/partB/ALL_SETS.json')
    available = [s for s in catalog['sets'] if (root/'interval/partB/results'/s['name']/'results.json').is_file()]
    complete = len(available) == catalog['total_sets'] == 154
    if not a.allow_partial and not complete: raise RuntimeError('All154 Stage5B datasets are required for a complete report')
    output.mkdir(parents=True, exist_ok=False)
    summary, displacement, curves, appendix = [], [], defaultdict(list), [
        'Stage5B 새 속도 모델의 촬영 간격 실험 전체 수치 부록.',
        '모든 수치는 validation 역할 LES 시뮬레이션이며 위성 성능이 아니다. 시차와 정합 오차는 모형에 없다.',
        '7수치는 ±10/15/20/25/30/40/50% 순서이다. 미출력은 실패이며 분모에서 제외하지 않았다.',
        '변위는 두 쌍의 정답 시간평균 수송 벡터 크기×간격/GSD의 평균이다. 정확히20px는8~20px에 포함한다.', '']
    above400, recounts = {}, []
    for spec in sorted(available, key=lambda s: (s['source_variant'], s['family'], s['arm'], s['noise_level'], s['interval_s'])):
        result = read(root/'interval/partB/results'/spec['name']/'results.json')
        if result['primary_seed'] != 7 or not result['FP32'] or result['selection_eligible']:
            raise RuntimeError('Stage5B primary/inference/selection scope differs')
        if set(result['records']) != set(METHODS): raise RuntimeError('Required6observedpaths+explicit3diagnostics differ')
        descriptor = read(root/spec['dataset']/'DATASET.json')
        metadata = [json.loads(x) for x in (root/descriptor['metadata']).read_text(encoding='utf-8').splitlines() if x]
        above400[spec['name']] = result['absolute_noise_above400_cases']
        for method in METHODS:
            record = result['records'][method]
            path = (root/'interval/partB/results'/spec['name']/record['prediction_csv']).resolve()
            if not path.is_relative_to(root): raise RuntimeError('Prediction CSV path escapes own root')
            n = csv_recount(path, metadata, record)
            recounts.append({'set': spec['name'], 'method': method, 'N': n,
                             'all7_subsets_GSD_match': True, 'displacement_bins_match': True,
                             'csv': str(path.relative_to(root))})
            all_cases, pixel = record['subsets']['all'], record['per_pixel_size']
            for size, value in [('all', all_cases), *pixel.items()]: summary.append(row(method, spec, size, value))
            for label in BINS: displacement.append(row(method, spec, 'all', record['per_displacement_bin'][label], displacement_bin=label))
            curve = (method, spec['source_variant'], spec['family'], spec['arm'], spec['noise_level'])
            curves[curve].append((spec, all_cases, pixel.get('25')))
            appendix.extend([method+', '+group_name(spec)+f", 간격 {spec['interval_s']}초.",
                '전체: '+counts(all_cases)+'.', '25m만: '+(counts(pixel['25']) if '25' in pixel else '장면0건')+'.',
                '변위별: '+'; '.join(label+' '+counts(record['per_displacement_bin'][key]) for key, label in zip(BINS, BIN_KO))+'.', ''])
    fields = ['scope', 'method', 'source_variant', 'family', 'arm', 'noise_level', 'interval_s', 'total_span_s', 'gsd_m',
              'n', 'reported', 'no_output', *[f'within_{k}_pct' for k in TOL]]
    csv_write(output/'summary.csv', summary, fields)
    csv_write(output/'displacement_summary.csv', displacement, fields+['displacement_bin'])
    text = ['Stage5B 새 속도 모델 촬영 간격 실험 보고서', '',
        '모든 수치는 validation 역할 LES 장면에 실제 배경을 더한 시뮬레이션이다. 위성 성능이 아니다. 시차와 영상 정합 오차는 모형에 넣지 않았다.',
        '본 과제의 동결 방법을 바꾸지 않았다. 새 모델도 cal2 속도 지표로 선택한 구성을 먼저 봉인했고, 미리 정한 기본 시드7만 이 실험에 사용했다. 간격 곡선으로 모델이나 보정 계수를 고르지 않았다.',
        '새 속도에 연결한 세 경로는 기존 동결 blend 보정식, 기존 동결 IME_p95 보정식, 관측 질량과 픽셀 속도의 직접 단면 플럭스다. 정답 질량은 이 세 경로의 추론에 들어가지 않는다.',
        '추가 mass_v1·mass_v1_recalibrated·mass_hybrid는 동결 질량 패키지, cal 자료 전용 속도 소스별 잔차 보정, 추정 잡음·픽셀 크기별 기존/새 질량 경로 선택이다. 간격 실험·검증·시험 자료로 보정이나 경로를 고르지 않았다.',
        'true_field 세 경로는 별도 진단이다. 저장한 정답 중간 프레임 속도장을 넣고 같은 관측 질량 경로를 사용한다. 유효하지 않은 정답 픽셀 속도는0이므로 원래 StageA의 쌍별 정답 평균 속도 진단과 구별한다.',
        'Arm A는 잡음을 고정한다. Arm B의 sigma(interval)=sigma_ref×sqrt(20/interval)은 노출 시간에 관한 센서 가정이며 측정값이 아니다.',
        '새 모델의 학습 간격은2~40초다. 따라서50초는 새 모델의 간격 외삽이다. 원래 Stage5A 모델의 학습 간격8~60초에서는2·4·6초가 외삽이다.',
        'Arm B의 기준200ppm·m에서2초와4초의 잡음은 각각약632와447ppm·m로 새 모델의 절대 잡음 학습 범위25~400ppm·m보다 크다. 이 조건과 원래 일반 장면의400초과 사례는 별도 외삽으로 읽어야 한다.',
        f'완료 세트는{len(available)}/154개다.'+(' 필수 전체 결과다.' if complete else ' 미완료 중간 보고서다.'), '',
        '원래77개 세트의 관측 배열은 그대로 참조했고 새 중간 프레임 픽셀 정답만 추가했다. 새val2/tval2 장면은 첫 프레임clean과 원래 단위 잡음 draw를 재사용해 두 뒤 프레임만 바꿨다.',
        '각 역할의 마지막 저장 프레임이 부족한 장면은 모든 간격에서 공통 제외했다. 동결 뒤 장면을 추가로 고르거나 제외하지 않았다. 원래48px 이동 제한은 쓰지 않았다.']
    for mode in ('old', 'new'):
        path = root/'interval/partB'/(mode+'_DROPPED_SCENES.json')
        if not path.is_file(): continue
        drops = read(path)
        selected = drops['dropped']
        if mode == 'old': selected = read(root/'interval/sets/DROPPED_SCENES.json')['dropped']
        text.append(('원래 검증' if mode == 'old' else '새 검증')+f" 장면 공통 제외{len(selected)}건, 유지 목표{drops['kept']['target']}건·일반{drops['kept']['general']}건.")
        for run, n in sorted(Counter(r.get('run_id', r.get('les_run_id')) for r in selected).items()): text.append(f'제외 실행·추적기{run}: {n}건.')
    text.extend(['', '간격2·4·6·8·12·16·20·24·30초는 전체4~60초로71.4초와88.7초 창 모두에 들어간다.',
                 '간격40초는 전체80초여서88.7초 창에만 들어간다. 간격50초는 전체100초로 두 창 모두에 들어가지 않는다.', '',
                 '아래 최고 간격은 민감도 곡선의 기술적 최대값이다. 선택이나 임무 성능 확정에 사용하지 않았다.'])
    best_rows = []
    for key, values in sorted(curves.items()):
        values.sort(key=lambda x: x[0]['interval_s'])
        for size, position in [('all', 1), ('25', 2)]:
            entries = [(v[0], v[position]) for v in values if v[position] is not None]
            if not entries: continue
            if len({r['n'] for _, r in entries}) != 1: raise RuntimeError('Intervals use different scene counts')
            best = max(r['success']['20'] for _, r in entries)
            descriptions = []
            for i, (spec, rec) in enumerate(entries):
                if rec['success']['20'] != best: continue
                neighbours = []
                for j in (i-1, i+1):
                    if 0 <= j < len(entries):
                        ns, nr = entries[j]
                        neighbours.append(f"{ns['interval_s']}초{nr['success']['20']}건, 차이{best-nr['success']['20']}건")
                descriptions.append(f"{spec['interval_s']}초{best}/{rec['n']}건, 이웃 "+'; '.join(neighbours))
                best_rows.append({'scope': SCOPE, 'method': key[0], 'source_variant': key[1], 'family': key[2],
                    'arm': key[3], 'noise_level': key[4], 'gsd_m': size, 'interval_s': spec['interval_s'],
                    'n': rec['n'], 'within_20_pct': best, 'neighbours': '; '.join(neighbours)})
            text.append(key[0]+', '+group_name(values[0][0])+', '+('전체 화소' if size == 'all' else '25m만')+': '+'; '.join(descriptions)+'.')
    csv_write(output/'best_intervals.csv', best_rows, ['scope', 'method', 'source_variant', 'family', 'arm', 'noise_level',
               'gsd_m', 'interval_s', 'n', 'within_20_pct', 'neighbours'])
    text.extend(['', '정답 속도장 진단의 간격 의존성:'])
    for key, values in sorted(curves.items()):
        if not key[0].startswith('true_field_'): continue
        values.sort(key=lambda v: v[0]['interval_s'])
        nsuccess = {r['success']['20'] for _, r, _ in values}
        text.append(key[0]+', '+group_name(values[0][0])+': '+('±20% 성공 수가 간격에 따라 변했다. ' if len(nsuccess) > 1 else '±20% 성공 수가 같았다. ')+
                    ', '.join(f"{s['interval_s']}초{r['success']['20']}/{r['n']}건" for s, r, _ in values)+'.')
    hours = resource(root)
    text.extend(['', '전체·25m의 모든 간격별7허용치와 미출력, 변위6구간의7허용치 성공 수는 APPENDIX_ALL7_KO.txt와 두 summary CSV에 있다.',
        '전방 처리와 질량 경로는 GPU에서 계산했고 CPU동일 입력300사례 대조를 통과한 경로를 재사용했다. 새 모델 추론과 최종 수치는FP32다.',
        '변경 사항은 고정 간격 GPU생성기, 원래77세트의 픽셀 정답 추가, 새val2/tval2의 단위 잡음 draw 보존, 시드7의 세 관측 질량 경로와 정답 속도장 진단 추가다. 기존 관측·보정·선택·보호 시험은 수정하지 않았다.',
        f"Stage5B 자체 그래픽카드 사용량은{hours['card_hours']:.6f}card-hours다. 같은 카드에서 다른 단계와 겹친 시간은 전체 프로젝트 계산에서 한 번만 센다."])
    (output/'REPORT_KO.txt').write_text('\n'.join(text)+'\n', encoding='utf-8')
    (output/'APPENDIX_ALL7_KO.txt').write_text('\n'.join(appendix)+'\n', encoding='utf-8')
    write(output/'RESOURCE_ACCOUNTING.json', hours)
    write(output/'CSV_RECOUNT_VERIFIED.json', {'passed': True, 'records': recounts,
          'expected_method_sets': 1386, 'completed_method_sets': len(recounts),
          'all154x9_complete': complete and len(recounts) == 1386,
          'single_csv_read_each': True, 'image_arrays_read': False, 'stored_gpu_counts_unchanged': True})
    write(output/'EXTRAPOLATION_METADATA.json', {'new_training_spacing_s': [2, 40], 'new_absolute_noise_range_ppm_m': [25, 400],
          'interval50_is_extrapolation': True, 'above400_cases_by_set': above400,
          'armB_is_sensor_assumption_not_measurement': True, 'original_model_interval2_4_6_extrapolation': True})
    ceiling = None
    if complete:
        # Required Stage6d reporting gap: fixed mass_v1 with exact middlefield.
        # This does not change the31 preregistered methods or any test claim.
        subprocess.run([sys.executable, '-B', str(root/'stage6d/true_velocity_mass_ceiling.py'),
                        '--root', str(root), '--scope', 'all-new-reporting', '--execute',
                        '--device', a.ceiling_device, '--batch-size', '16'], check=True, cwd=root)
        ceiling = read(root/'stage6d/true_velocity_ceiling/COMPLETE.json')
        if not (ceiling.get('complete') is True and ceiling.get('dataset_count') == 83
                and ceiling.get('selection_eligible') is False and ceiling.get('protected_test_data_read') is False):
            raise RuntimeError('All83 supplemental validation-only frozen-mass ceilings must finish before Stage5B closure')
    write(output/'COMPLETE.json', {'status': 'complete' if complete else 'partial', 'datasets': len(available), 'expected_datasets': 154,
          'methods_per_set': 9, 'required_observed_mass_paths': 3, 'additional_stage6d_mass_paths':3, 'primary_seed': 7, 'simulation_only': True,
          'selection_eligible': False, 'resource': hours,
          'stage6d_true_velocity_mass_ceiling': 'stage6d/true_velocity_ceiling/COMPLETE.json' if ceiling else None})
    if complete:
        write(root/'interval/partB/COMPLETE.json', {'status': 'complete', 'datasets': 154, 'primary_seed': 7,
              'required_new_mass_paths': 3, 'explicit_true_field_diagnostics': 3,
              'data_complete': 'interval/partB/DATA_COMPLETE.json',
              'results_complete': 'interval/partB/RESULTS_COMPLETE.json',
              'report_complete': str((output/'COMPLETE.json').relative_to(root)),
              'validation_only': True, 'model_selection': False, 'simulation_only': True,
              'stage6d_true_velocity_mass_ceiling': 'stage6d/true_velocity_ceiling/COMPLETE.json'})
    print(json.dumps({'status': 'complete' if complete else 'partial', 'datasets': len(available), 'output': str(output)}))


if __name__ == '__main__': main()
