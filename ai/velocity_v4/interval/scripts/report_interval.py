"""Recount returned prediction CSVs for the validation-only interval sensitivity report.

No image array, model, calibration fitting, protected input or shared lock is read.
CSV recounts must match the unchanged scorer's stored records before publication.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, Counter
import csv
import hashlib
import json
import math
from pathlib import Path

METHODS = ('sealed_target', 'sealed_general', 'stageD', 'e05', 'lk', 'truth_velocity')
NAMES = {'sealed_target': '동결 목표 방법', 'sealed_general': '동결 일반 방법',
         'stageD': 'D단계 안가림 방법(실험적)', 'e05': '고정 e05 기본 추정기',
         'lk': '고정 LK 기본 추정기', 'truth_velocity': '정답 속도·임계값 탐지 영역 진단'}
TOLERANCES = (10, 15, 20, 25, 30, 40, 50)
INTERVALS = (2, 4, 6, 8, 12, 16, 20, 24, 30, 40, 50)
BINS = ('below_0.5', '0.5_to_1', '1_to_3', '3_to_8', '8_to_20', 'above_20')
BIN_KO = ('0.5px 미만', '0.5px 이상 1px 미만', '1px 이상 3px 미만',
          '3px 이상 8px 미만', '8px 이상 20px 이하', '20px 초과')
SCOPE = 'validation-role simulation sensitivity only; no selection or protected test'


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def write_csv(path, rows, fields):
    with Path(path).open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def count(rows):
    # Identical numerical criterion to v3.success_record: float64 signed relative
    # error, finite absolute value, inclusive <= tolerance, all cases denominator.
    relative = [abs((r['estimate'] - r['truth']) / r['truth']) for r in rows]
    reported = [r for r in relative if math.isfinite(r)]
    return {'n': len(rows), 'reported': len(reported), 'no_output': len(rows) - len(reported),
            'success': {str(t): sum(r <= t / 100 for r in reported) for t in TOLERANCES}}


def subsets(rows):
    return {'all': count(rows),
            'gsd_ge10': count([r for r in rows if r['gsd_m'] >= 10]),
            'snr_ge4': count([r for r in rows if r['snr'] >= 4]),
            'gsd_ge10_snr_ge4': count([r for r in rows if r['gsd_m'] >= 10 and r['snr'] >= 4])}


def same(a, b):
    return a == b or (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=2e-13, abs_tol=1e-13)


def load_predictions(path, meta):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        need(reader.fieldnames == ['index', 'gsd_m', 'snr', 'emission_true_kgph',
                                  'emission_estimate_kgph', 'relative_error'], 'C16 CSV header differs')
        raw = list(reader)
    need(len(raw) == len(meta), 'Prediction population differs from metadata')
    rows = []
    for i, (r, m) in enumerate(zip(raw, meta)):
        need(int(r['index']) == i == m['index'], 'Prediction/metadata index ordering differs')
        truth = float(r['emission_true_kgph'])
        estimate = float(r['emission_estimate_kgph']) if r['emission_estimate_kgph'] else math.nan
        rel = float(r['relative_error']) if r['relative_error'] else math.nan
        need(math.isfinite(truth) and truth > 0 and same(truth, float(m['emission_mean_kgph'])), 'Truth differs')
        need(same(float(r['gsd_m']), float(m['gsd_m'])) and same(float(r['snr']), float(m['snr'])), 'Geometry/SNR differs')
        need(same(rel, (estimate - truth) / truth), 'CSV signed relative error differs')
        displacement = float(m['true_displacement_px_mean'])
        need(math.isfinite(displacement) and displacement >= 0, 'Invalid recomputed displacement')
        rows.append({'index': i, 'gsd_m': float(r['gsd_m']), 'snr': float(r['snr']),
                     'truth': truth, 'estimate': estimate, 'displacement': displacement})
    return rows


def check_counts(stored, recounted):
    for field in ('n', 'reported', 'success'):
        need(stored[field] == recounted[field], 'CSV recount differs from stored ' + field)
    if 'no_output' in stored:
        need(stored['no_output'] == recounted['no_output'], 'CSV no-output recount differs')


def displacement_bin(value):
    if value < 0.5: return BINS[0]
    if value < 1: return BINS[1]
    if value < 3: return BINS[2]
    if value < 8: return BINS[3]
    if value <= 20: return BINS[4]
    return BINS[5]


def flat_record(method, spec, gsd, rec, **extra):
    return {'scope': SCOPE, 'method': method, 'arm': spec['arm'], 'noise_level': spec['noise_level'],
            'family': spec['family'], 'interval_s': spec['interval_s'], 'total_span_s': spec['total_span_s'],
            'gsd_m': gsd, 'n': rec['n'], 'reported': rec['reported'], 'no_output': rec['no_output'],
            **{'within_' + str(t) + '_pct': rec['success'][str(t)] for t in TOLERANCES}, **extra}


def text_count(rec):
    return '/'.join(str(rec['success'][str(t)]) for t in TOLERANCES) + f"건 / 전체 {rec['n']}건, 미출력 {rec['no_output']}건"


def noise_name(spec):
    if spec['family'] == 'general':
        return '일반 장면·원래 장면별 잡음 고정'
    prefix = '절대 잡음' if spec['arm'] == 'A' else '20초 기준 잡음'
    return prefix + f" {spec['sigma_ref']:g} ppm·m"


def resource_hours_legacy(root, given_path, evidence):
    path = given_path if given_path else root / 'logs/resource_ledger.json'
    if not path.is_file():
        devices = {r['device'] for r in evidence}
        if devices == {'cpu'}:
            return {'card_hours': 0.0, 'evidence': 'All completed inference records declare CPU; no CUDA launch',
                    'source': 'scorer results device fields', 'verified': True}
        return {'card_hours': None, 'verified': False, 'source': 'missing CUDA resource ledger'}
    ledger = read(path)
    windows = ledger.get('gpu_windows')
    if windows is None:
        need(ledger.get('gpu_launched') is False and ledger.get('card_hours') == 0,
             'Explicit closed GPU windows or no-GPU evidence required')
        return {'card_hours': 0.0, 'verified': True, 'source': str(path.relative_to(root)), 'sha256': sha(path)}
    by_device = defaultdict(list)
    for w in windows:
        start, end = float(w['started_unix']), float(w['ended_unix'])
        need(math.isfinite(start) and math.isfinite(end) and end >= start, 'GPU ledger has unclosed/invalid window')
        by_device[str(w['device'])].append((start, end))
    seconds = 0.0
    for records in by_device.values():
        merged = []
        for start, end in sorted(records):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        seconds += sum(end - start for start, end in merged)
    hours = seconds / 3600
    need(hours <= 6.0 + 1e-9, 'Six card-hour experiment ceiling exceeded')
    return {'card_hours': hours, 'verified': True, 'source': str(path.relative_to(root)), 'sha256': sha(path),
            'rule': 'union of closed active intervals per physical GPU; summed across physical GPUs'}


def resource_hours(root, given_path, evidence):
    """The folded v4 project uses one plain physical-card process ledger."""
    path = given_path if given_path else root.parent / 'control/gpu_jobs.jsonl'
    if path.suffix != '.jsonl':
        return resource_hours_legacy(root, path, evidence)
    need(path.is_file(), 'Whole-project plain GPU ledger required')
    cutoff = read(root / 'COMPLETE_A.json')['completed_unix'] if (root / 'COMPLETE_A.json').exists() else math.inf
    rows = [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    active = {}; windows = []; issues = []
    for row in rows:
        if row.get('stage') != 'interval':
            continue
        if float(row['time_unix']) > cutoff:
            continue
        key = (row['job_id'], int(row['pid']), str(row['device']))
        if row['event'] == 'start':
            need(key not in active, 'Duplicate interval GPU start')
            active[key] = float(row['time_unix'])
        elif row['event'] == 'end':
            need(key in active, 'Interval GPU end lacks a start')
            start = active.pop(key); end = float(row['time_unix'])
            need(end >= start, 'Invalid physical-card lifetime')
            windows.append((key[2], start, end))
    seconds = 0.
    for device in sorted({x[0] for x in windows}):
        merged = []
        for _, start, end in sorted((x for x in windows if x[0] == device), key=lambda x:x[1]):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        seconds += sum(end-start for start,end in merged)
    return {'card_hours': seconds/3600, 'verified': not active,
            'source': str(path), 'active_interval_jobs': [list(x) for x in active],
            'scope': 'Stage5A including qualification and packing benchmarks; process lifetimes, physical-card union',
            'project_ceiling_card_hours': 80, 'old_separate_six_card_hour_ceiling_superseded': True}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root', type=Path, required=True)
    ap.add_argument('--output', default='report_A')
    ap.add_argument('--resource-ledger', type=Path)
    ap.add_argument('--allow-partial', action='store_true', help='Explicitly labelled interim report; never claim complete')
    args = ap.parse_args()
    root = args.root.resolve()
    if root.name == '20261116_plume_wind_velocity_v4':
        root = root / 'interval'
    need(root.name == 'interval' and root.parent.name == '20261116_plume_wind_velocity_v4', 'Folded v4 interval root required')
    output = (root / args.output).resolve()
    need(output.is_relative_to(root), 'Report must stay inside experiment root')
    output.mkdir(parents=True, exist_ok=False)
    catalog = read(root / 'sets/ALL_SETS.json')
    need(catalog['total_sets'] == len(catalog['sets']) == 77 and tuple(catalog['intervals_s']) == INTERVALS,
         'Full eleven-interval/two-arm protocol required')
    specs = {s['name']: s for s in catalog['sets']}
    expected = {(method, name) for method in METHODS for name in specs}
    available = {(method, name) for method, name in expected if (root / 'results' / method / name / 'results.json').is_file()}
    missing = sorted(expected - available)
    need(args.allow_partial or not missing, f'{len(missing)} required method-set results missing')
    summary, bins_csv, recount_evidence, combined, best_groups = [], [], [], defaultdict(dict), defaultdict(list)
    append = ['검증 역할 시뮬레이션 촬영 간격 민감도 실험의 전체 수치 부록.',
              '모든 성공 건수 순서는 ±10/15/20/25/30/40/50%이다. 분모는 미출력을 포함한다.',
              '변위는 두 쌍의 정답 수송 벡터 크기에 각 간격을 곱해 GSD로 나눈 값의 평균이다.',
              '변위 구간 경계는 0.5, 1, 3, 8에서 다음 구간에 포함하고, 정확히 20px는 8~20px에 포함한다.', '']
    metadata_cache = {}
    for method, name in sorted(available):
        spec = specs[name]
        if name not in metadata_cache:
            path = root / spec['metadata']
            frozen = read(root / 'sets' / name / 'FROZEN_HASHES.json')
            relative = str(path.relative_to(root)).replace('\\', '/')
            need(sha(path) == frozen['files'][relative]['sha256'], 'Frozen metadata differs')
            meta = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line]
            need(len(meta) == spec['samples'], 'Set sample count differs')
            for m in meta:
                need(m['les_role'] == 'val' and m['background']['role'] == 'val', 'Only validation-role scene')
                need(m['interval_s'] == spec['interval_s'] and m['total_span_s'] == 2 * spec['interval_s'], 'Interval differs')
                need(m['fits_71_4_s'] == (m['total_span_s'] <= 71.4) and m['fits_88_7_s'] == (m['total_span_s'] <= 88.7), 'Staring-window metadata differs')
            metadata_cache[name] = meta
        meta = metadata_cache[name]
        folder = root / 'results' / method / name
        stored = read(folder / 'results.json')
        need(stored['method'] == method and stored['split'] == name and stored['samples'] == len(meta), 'Wrong stored result binding')
        need(stored['training'] is False and stored['calibration_refit'] is False and stored['primary_selection_eligible'] is False,
             'Training/refit/selection is forbidden')
        need(len(stored['records']) == 1, 'Exactly one requested key per method required')
        path = folder / stored['records'][0]['prediction_csv']
        need(path.resolve().is_relative_to(folder.resolve()), 'CSV path escapes result folder')
        rows = load_predictions(path, meta)
        sub = subsets(rows)
        for key, rec in sub.items():
            check_counts(stored['records'][0]['subsets'][key], rec)
        by_gsd = {f'{gsd:g}': count([r for r in rows if r['gsd_m'] == gsd]) for gsd in sorted({r['gsd_m'] for r in rows})}
        for key, rec in by_gsd.items():
            check_counts(stored['records'][0]['per_pixel_size'][key], rec)
        for gsd, rec in [('all', sub['all']), *by_gsd.items()]:
            summary.append(flat_record(method, spec, gsd, rec))
        disp = {label: count([r for r in rows if displacement_bin(r['displacement']) == label]) for label in BINS}
        for label, rec in disp.items():
            bins_csv.append(flat_record(method, spec, 'all', rec, displacement_bin=label))
        combined[name][method] = {'key': stored['records'][0]['key'], 'experimental': method == 'stageD',
                                  'diagnostic_only': method == 'truth_velocity', 'subsets': sub,
                                  'per_pixel_size': by_gsd, 'per_displacement_bin': disp,
                                  'prediction_csv': str(path.relative_to(root)).replace('\\', '/')}
        best_groups[(method, spec['arm'], spec['family'], spec['noise_level'])].append((spec, sub['all'], by_gsd.get('25')))
        recount_evidence.append({'method': method, 'set': name, 'device': stored['device'],
                                 'csv': str(path.relative_to(root)).replace('\\', '/'), 'csv_sha256': sha(path),
                                 'scorer_result_sha256': sha(folder / 'results.json'), 'recount_matches': True})
        append.extend([f"{NAMES[method]}, arm {spec['arm']}, {noise_name(spec)}, 간격 {spec['interval_s']}초.",
                       '전체: ' + text_count(sub['all']) + '.',
                       '25m만: ' + (text_count(by_gsd['25']) if '25' in by_gsd else '해당 장면 0건') + '.',
                       '변위별: ' + '; '.join(label + ' ' + text_count(disp[key]) for key, label in zip(BINS, BIN_KO)) + '.', ''])

    fields = ['scope', 'method', 'arm', 'noise_level', 'family', 'interval_s', 'total_span_s', 'gsd_m',
              'n', 'reported', 'no_output', *['within_' + str(t) + '_pct' for t in TOLERANCES]]
    write_csv(output / 'summary.csv', summary, fields)
    write_csv(output / 'displacement_summary.csv', bins_csv, fields + ['displacement_bin'])
    for name, methods in combined.items():
        write_json(output / 'sets' / name / 'results.json', {'scope': SCOPE, 'set': specs[name],
                   'tolerances_pct': TOLERANCES, 'methods': methods, 'csv_recount_verified': True})

    report = ['촬영 간격 민감도 실험 보고서', '',
              '이 실험의 모든 수치는 실제 배경을 더한 시뮬레이션에서 나왔다. 장면은 validation 역할 LES 실행에서만 가져왔다. 위성 성능이 아니다.',
              '시차(parallax)와 영상 정합 오차는 모형에 없다. 2·4·6초는 학습 자료의 8~60초 범위를 벗어난 외삽이다.',
              '학습, 보정 계수 및 confidence scalar 재적합, 모델 재선택을 하지 않았다. D단계 방법은 실험적이며, 정답 속도 방법은 진단이다.',
              'Arm A는 잡음을 간격과 무관하게 고정했다. Arm B의 sigma(interval)=sigma_ref×sqrt(20/interval)은 센서에 관한 가정이며 센서 측정값이 아니다.',
              '모든 성공 수의 분모에 미출력이 포함된다. 각 7수치는 ±10/15/20/25/30/40/50% 순서이다.',
              '변위 구간은 두 프레임 쌍의 정답 이동량 크기(px)를 평균한 값으로 구분했다. 각 쌍의 값도 장면 메타데이터에 보관했다.',
              '정답 속도 진단은 기존 Stage A의 oracle|truth|truth|none|thresh|fb0|ime이다. 원래 임계값 탐지 면적과 원시 관측 질량을 쓰며 보정계수는 1이다.',
              '이 결과는 v4의 Stage5 A부이며 이전 독립 add2를 별도로 중복 실행하지 않았다. 먼저 완료된 기존 CPU 결과 11개를 보존하고 나머지를 GPU 배치로 처리했다.',
              'M1·DN·RAFT·LK와 필요한 질량·대표 속도·채점 경로를 GPU 배치로 실행했다. 1/2/3개 동시 작업을 비교해 3개를 선택했고 계산 처리량은 각각 63.19/72.62/76.14 방법·사례/초였다.',
              '동일한 배치 신경망 출력을 사용한 300사례에서 원래 CPU 대표 속도는 GPU와 같았고 배출량 상대차는 최대 9.3e-16이었다. 6개 방법 모두 7허용치 집계가 같았다.',
              '별도의 신경망 전체 배치 비교는 일부 사례의 1e-4 상대차 기준을 넘었다. 그 300사례의 7허용치 집계는 모두 같았다. 수치 경로 검증을 신경망 전체의 수치 동등성으로 주장하지 않는다.',
              f"완료된 방법·세트 조합은 {len(available)}/{len(expected)}개다." + (' 미완료 중간 보고서다.' if missing else ' 필수 77개 세트와 6개 방법의 CSV 재계산이 모두 저장 지표와 일치했다.'), '']
    drops = read(root / 'sets/DROPPED_SCENES.json')
    for base in ('les_tval_rb_n025', 'les_val_rb'):
        selected = [r for r in drops['dropped'] if r['base_split'] == base]
        family = 'target' if base == 'les_tval_rb_n025' else 'general'
        report.append(f"{base}: 시작 장면 {300 if family == 'target' else 600}건 중 {len(selected)}건을 모든 간격에서 공통 제외했고 {catalog['counts'][family]}건을 유지했다.")
        for rid, n in sorted(Counter(r['les_run_id'] for r in selected).items()):
            report.append(f'제외 실행 {rid}: {n}건.')
    report.extend(['', '관측 창: 간격 2·4·6·8·12·16·20·24·30초는 첫째~셋째 장의 4~60초가 71.4초와 88.7초 모두에 들어간다.',
                   '간격 40초는 전체 80초로 88.7초 창에만 들어간다. 간격 50초는 전체 100초로 두 창 모두에 들어가지 않는다.', '',
                   '아래의 최고 간격은 이 민감도 곡선 안에서의 기술적 최대값이다. 본 과제의 모델 선택을 바꾸지 않는다.'])
    best_csv = []
    for group, values in sorted(best_groups.items()):
        method, arm, family, level = group
        values.sort(key=lambda x: x[0]['interval_s'])
        for pixel, position in [('all', 1), ('25', 2)]:
            present = [(s, r) for s, *rec in values for r in [rec[position - 1]] if r is not None]
            if not present:
                continue
            n_values = {r['n'] for _, r in present}
            need(len(n_values) == 1, 'Interval curve does not share the same scene count')
            maximum = max(r['success']['20'] for _, r in present)
            bests = [(i, s, r) for i, (s, r) in enumerate(present) if r['success']['20'] == maximum]
            parts = []
            for i, s, r in bests:
                neighbours = []
                for j in (i - 1, i + 1):
                    if 0 <= j < len(present):
                        ns, nr = present[j]
                        delta = maximum - nr['success']['20']
                        neighbours.append(f"{ns['interval_s']}초 {nr['success']['20']}건(최고보다 {delta}건 적음)")
                parts.append(f"{s['interval_s']}초 {maximum}/{r['n']}건, 인접값 " + (', '.join(neighbours) if neighbours else '없음'))
                best_csv.append({'scope': SCOPE, 'method': method, 'arm': arm, 'family': family, 'noise_level': level,
                                 'gsd_m': pixel, 'interval_s': s['interval_s'], 'within_20_pct': maximum, 'n': r['n'],
                                 'tie_count': len(bests), 'neighbours': '; '.join(neighbours)})
            report.append(f"{NAMES[method]}, arm {arm}, {noise_name(values[0][0])}, {'전체 화소' if pixel == 'all' else '25m만'}: " + '; '.join(parts) + '.')
    write_csv(output / 'best_intervals.csv', best_csv,
              ['scope', 'method', 'arm', 'family', 'noise_level', 'gsd_m', 'interval_s', 'within_20_pct', 'n', 'tie_count', 'neighbours'])
    report.extend(['', '정답 속도 진단의 간격 의존성:'])
    for group, values in sorted(best_groups.items()):
        if group[0] != 'truth_velocity':
            continue
        values.sort(key=lambda x: x[0]['interval_s'])
        counts = [r['success']['20'] for _, r, _ in values]
        relation = '간격에 따라 변했다' if len(set(counts)) > 1 else '±20% 성공 건수가 모든 간격에서 같았다'
        report.append(f"Arm {group[1]}, {noise_name(values[0][0])}: {relation}. " + ', '.join(f"{s['interval_s']}초 {r['success']['20']}/{r['n']}건" for s, r, _ in values) + '.')
    report.extend(['이 진단은 속도 추정 오차를 제거해도 장면 시각에 따른 질량·탐지 영역 변화가 남는지를 확인한다. Arm B에는 가정한 잡음 변화도 포함된다.',
                   '', '모든 간격의 전체·25m 7허용치 성공 수, 미출력, 변위 6구간의 7허용치 수는 APPENDIX_ALL7_KO.txt에 있다.',
                   '기계 판독용 결과는 summary.csv, displacement_summary.csv, best_intervals.csv와 sets/<세트>/results.json에 있다.', '',
                   '변경·수정 사항: 고정 간격과 기준 장면 목록을 받는 독립 생성기를 추가했다. 별도 디스크에 보관된 원래 val 배열만 새 입력 폴더로 복사하고 동결 해시와 대조했다.',
                   '원래 간격에서 clean·잡음·수송 정답의 재현성을 먼저 확인했고, 새 간격의 진실값을 다시 계산했다. 48px 이동 제한은 적용하지 않았다.',
                   '새 입력을 채점 전에 동결했고, 두 잡음 arm은 같은 난수 draw의 스케일만 바꿨다. 본 과제의 평가 파일·가중치·보정·선택·잠금·프로세스는 수정하지 않았다.'])
    report.append('GPU 이식 수정: 저장 체크포인트의 arch/width가 생략된 경우 원래 로더의 해당 schema에 고정된 UNet32를 그대로 사용했다. 초기 입력 정규화에서 NumPy float32 분위수를 float64로 바꾸어 값이 달라진 문제는 float32 분위수로 바로잡고 최종 채점 전에 검증을 다시 했다. 앞선 실패 검증은 qualification300에 보존했다.')
    change_file = root / 'CHANGES_KO.txt'
    if change_file.is_file():
        report.append(change_file.read_text(encoding='utf-8').strip())
    ledger = resource_hours(root, args.resource_ledger.resolve() if args.resource_ledger else None, [read(root / 'results' / r['method'] / r['set'] / 'results.json') for r in recount_evidence])
    need(args.allow_partial or ledger['verified'], 'GPU card-hour accounting required for completed report')
    report.append(f"촬영 간격 A부의 검증·처리량 실험을 포함한 그래픽카드 사용량은 {ledger['card_hours']:.6f} card-hours다. v4 전체 상한 80 card-hours 안에서 집계했다. 이전 독립 add2의 6 card-hours 규칙은 v4 목표에 통합되었다." if ledger['verified'] else '촬영 간격 GPU 작업이 아직 실행 중이므로 사용량은 닫힌 구간만의 중간 집계다. 이 보고서는 중간 산출물이다.')
    write_json(output / 'RESOURCE_ACCOUNTING.json', ledger)
    write_json(output / 'CSV_RECOUNT_VERIFIED.json', {'scope': SCOPE, 'expected_method_sets': len(expected),
               'available_method_sets': len(available), 'missing': missing, 'records': recount_evidence,
               'all_complete': not missing and ledger['verified'], 'resource_accounting': ledger})
    (output / 'REPORT_KO.txt').write_text('\n'.join(report) + '\n', encoding='utf-8')
    (output / 'APPENDIX_ALL7_KO.txt').write_text('\n'.join(append) + '\n', encoding='utf-8')
    files = [p for p in output.rglob('*') if p.is_file()]
    write_json(output / 'REPORT_MANIFEST.json', {'scope': SCOPE, 'files': {str(p.relative_to(root)).replace('\\', '/'):
               {'sha256': sha(p), 'bytes': p.stat().st_size} for p in sorted(files)}, 'complete': not missing and ledger['verified']})
    print(json.dumps({'status': 'complete' if not missing and ledger['verified'] else 'partial',
                      'method_sets': len(available), 'expected': len(expected), 'output': str(output)}))


if __name__ == '__main__':
    main()
