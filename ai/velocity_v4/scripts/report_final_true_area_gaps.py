"""Reporting only: compare stored final-model validation aggregates with old diagnostics.

No scientific runtime, tensors, arrays, checkpoints, subprocesses or test paths.
Only the fixed five old validation sets and the fixed 77 old interval sets qualify.
An unproved population produces an explicit non-comparable record, never a gap.
"""
from collections import Counter
import argparse
import hashlib
import json
from pathlib import Path

TOLERANCES = ('10', '15', '20', '25', '30', '40', '50')
PIXELS = ('2.5', '5', '10', '25', '32.5')
FRACTIONS = ('0.01', '0.03', '0.10')
PATHS = ('blend_cal', 'ime_p95_cal', 'direct_flux', 'mass_v1', 'mass_v1_recalibrated', 'mass_hybrid')
OLD_FIVE = ('les_val_rb', 'les_tval_rb_n025', 'les_tval_rb_n050', 'les_tval_rb_n100', 'les_tval_rb_n200')
ADMIN_UPDATES = {'split', 'experiment_scope', 'sensitivity_only', 'training_eligible', 'choice_eligible',
                 'trained_interval_extrapolation_new_model', 'trained_absolute_noise_above400_new_model'}
HISTORY = 'report/appendices/stage6_mass_history/'


def need(condition, message):
    if not condition:
        raise ValueError(message)


def inside(root, relative):
    path = (root / relative).resolve()
    need(path.is_relative_to(root), 'Own reporting metadata paths only')
    need(path.suffix.lower() in {'.json', '.jsonl', '.py', '.txt'}, 'Metadata/source only')
    need('test' not in relative.lower(), 'Test paths are excluded from this report')
    return path


def load(root, relative, expected=None):
    path = inside(root, relative)
    data = path.read_bytes()
    if expected:
        need(len(data) == expected['bytes'] and hashlib.sha256(data).hexdigest() == expected['sha256'],
             'Frozen metadata byte binding differs: ' + relative)
    return json.loads(data.decode('utf-8-sig'))


def rows(root, relative, expected):
    path = inside(root, relative)
    data = path.read_bytes()
    need(len(data) == expected['bytes'] and hashlib.sha256(data).hexdigest() == expected['sha256'],
         'Frozen ordered scene metadata differs: ' + relative)
    return [json.loads(line) for line in data.decode('utf-8-sig').splitlines() if line.strip()]


def group(record, pixel, historical=False):
    return record['all'] if historical and pixel == 'all' else record['subsets']['all'] if pixel == 'all' else record['per_pixel_size'][pixel]


def validate_record(record, population):
    for pixel in ('all', *PIXELS):
        rec = group(record, pixel)
        n = len(population) if pixel == 'all' else sum(float(r['gsd_m']) == float(pixel) for r in population)
        need(rec['n'] == n and 0 <= rec['reported'] <= n, 'Stored group population differs')
        values = [rec['success'][t] for t in TOLERANCES]
        need(values == sorted(values) and all(0 <= x <= rec['reported'] for x in values), 'Invalid saved success counts')


def prove_population(baseline, current, original, enriched, result, diagnostic):
    """Strict, ordered full-population proof; never construct a new subset."""
    need(baseline['role'] == current['role'] == diagnostic['role'] == 'val', 'Validation roles required')
    need(diagnostic.get('name') == baseline['name'] and diagnostic.get('diagnostic_only') is True,
         'Historical diagnostic identity/scope differs')
    need(current['name'] == (baseline['name'] if baseline['stage'] == 'stage4' else 'old_'+baseline['name']),
         'Current old-population descriptor name differs')
    n = baseline['n']
    need(n == diagnostic['n'] == len(original) == len(enriched), 'Full population sizes differ')
    need((result.get('N') if baseline['stage'] == 'stage4' else result.get('samples')) == n,
         'Stored final result population differs')
    need(result.get('selection_eligible') is False and result.get('calibration_refit') is False,
         'Reporting-only final result required')
    need(result.get('FP32') is True and result.get('primary_seed') == 7, 'Sealed FP32 primary model required')
    for kind in baseline['observation_bindings']:
        original_binding = baseline['observation_bindings'][kind]
        actual_path = current['arrays'][kind]
        need(actual_path == original_binding['path'], 'Frozen observation path differs: ' + kind)
        need(current['files'][actual_path] == original_binding['record'], 'Frozen observation hash binding differs: ' + kind)
    for i, (left, right) in enumerate(zip(original, enriched)):
        need(left.get('les_role', left.get('role')) == right.get('les_role', right.get('role')) == 'val',
             'Scene role differs')
        need(left.get('index', i) == right.get('index', i) == i, 'Scene order or index differs')
        for key, value in left.items():
            if baseline['stage'] == 'partB' and key in ADMIN_UPDATES:
                continue
            need(key in right and right[key] == value, 'Original scientific scene metadata changed: ' + key)
        need(float(left['gsd_m']) in tuple(map(float, PIXELS)), 'Unexpected pixel group')
        need(float(left['emission_mean_kgph']) > 0, 'Invalid emission denominator')
    if baseline['stage'] == 'stage4':
        embedded = result['dataset']
        for key in ('name', 'role', 'arrays', 'metadata', 'files'):
            need(embedded[key] == current[key], 'Embedded final dataset differs: ' + key)
        need(result.get('source_role') == 'val', 'Final old-set role differs')
    else:
        need(current.get('observations_reused_byte_unchanged') is True,
             'Old observations byte-reuse declaration missing')
        need(result['set']['name'] == 'old_' + baseline['name'] and result['set']['source_variant'] == 'old',
             'Only original 77 retained populations qualify')
        need(result['set']['dataset'] == baseline['current_descriptor'].rsplit('/', 1)[0],
             'Result descriptor differs from original old-set catalog mapping')
    expected_gsd = Counter(str(float(r['gsd_m'])) for r in original)
    for fraction in FRACTIONS:
        rec = diagnostic['methods']['true_area_f' + fraction]
        need(rec['all']['n'] == n, 'Historical diagnostic full denominator differs')
        for pixel in PIXELS:
            need(rec['per_pixel_size'][pixel]['n'] == expected_gsd[str(float(pixel))],
                 'Historical diagnostic pixel population differs')
    return {'same_ordered_full_population': True, 'scene_count': n,
            'frozen_observation_bindings_unchanged': True,
            'every_original_scientific_metadata_field_unchanged': True,
            'new_subset_created': False,
            'historical_limit': 'diagnostic.json has no embedded scene digest; fixed-input historical source definition and original frozen metadata/noisy bindings supply that provenance; no claim of a new diagnostic execution'}


def derive_gaps(stage, name, result, diagnostic, population):
    methods = [f'seed{seed}_{path}' for seed in ((7, 17, 27) if stage == 'stage4' else (7,)) for path in PATHS]
    output = []
    for method in methods:
        record = result['records'][method]
        validate_record(record, population)
        for pixel in ('all', *PIXELS):
            current = group(record, pixel)
            for fraction in FRACTIONS:
                reference = group(diagnostic['methods']['true_area_f' + fraction], pixel, historical=True)
                need(reference['n'] == current['n'] and current['n'] > 0, 'Diagnostic denominator differs or is empty')
                output.append({'stage': stage, 'set': name, 'method': method, 'pixel_size': pixel,
                    'fraction': fraction, 'n': current['n'], 'reported': current['reported'],
                    'success': current['success'], 'true_area_success': reference['success'],
                    'true_area_minus_final_pp': {t: 100*(reference['success'][t]-current['success'][t])/current['n'] for t in TOLERANCES},
                    'selection_eligible': False})
    return output


def create_report(root, output=None):
    root = Path(root).resolve()
    output = Path(output) if output else root/'report/appendices'
    need(output.resolve().is_relative_to(root), 'Own report output required')
    manifest = load(root, HISTORY + 'FINAL_GAP_POPULATION_BASELINES.json')
    need(manifest['schema'] == 'historical_mass_diagnostic_population_baselines_v1', 'Baseline schema differs')
    need(manifest['stage4_sets'] == 5 and manifest['partB_sets'] == 77, 'Fixed 5+77 population scope differs')
    need(Counter(x['stage'] for x in manifest['sets']) == {'stage4': 5, 'partB': 77}, 'Fixed stage population counts differ')
    need({x['name'] for x in manifest['sets'] if x['stage'] == 'stage4'} == set(OLD_FIVE), 'Fixed old five differ')
    old_catalog = load(root, 'interval/sets/ALL_SETS.json', manifest['old77_catalog_binding'])
    need(old_catalog['total_sets'] == len(old_catalog['sets']) == 77, 'Original old77 catalog differs')
    need({x['name'] for x in manifest['sets'] if x['stage'] == 'partB'} == {x['name'] for x in old_catalog['sets']},
         'Original retained old77 names differ')
    definition = manifest['historical_source_definition']
    source = inside(root, definition['copy_relative']).read_bytes()
    need(hashlib.sha256(source).hexdigest() == definition['sha256'], 'Historical input-path source definition differs')
    need(definition['definition_only_not_original_execution_byte_certificate'] is True,
         'Historical provenance limitation must remain explicit')
    statuses, all_gaps = [], []
    for baseline in manifest['sets']:
        name, stage = baseline['name'], baseline['stage']
        need(name in OLD_FIVE if stage == 'stage4' else name.startswith(('les_dtA_', 'les_dtB_')),
             'Undeclared historical population')
        expected_descriptor = ('data/evaluation/'+name if stage == 'stage4' else 'interval/partB/sets/old_'+name)+'/DATASET.json'
        expected_result = 'stage4/results/'+name+'/RESULTS.json' if stage == 'stage4' else 'interval/partB/results/old_'+name+'/results.json'
        need(baseline['current_descriptor'] == expected_descriptor and baseline['result'] == expected_result,
             'Fixed reporting-only result paths differ')
        try:
            current = load(root, baseline['current_descriptor'])
            original = rows(root, baseline['original_metadata']['path'], baseline['original_metadata']['record'])
            enriched = rows(root, current['metadata'], current['files'][current['metadata']])
            diagnostic = load(root, baseline['diagnostic']['path'], baseline['diagnostic']['record'])
            result = load(root, baseline['result'])
            proof = prove_population(baseline, current, original, enriched, result, diagnostic)
            result_gaps = derive_gaps(stage, name, result, diagnostic, original)
            all_gaps.extend(result_gaps)
            statuses.append({'stage': stage, 'set': name, 'comparable': True, 'proof': proof,
                             'records': len(result_gaps), 'historical_diagnostic_sha256': baseline['diagnostic']['record']['sha256']})
        except (OSError, ValueError, KeyError, TypeError, AssertionError) as exc:
            statuses.append({'stage': stage, 'set': name, 'comparable': False, 'gap_computed': False,
                             'reason': str(exc), 'statement': '동일 모집단 연결을 검증하지 못해 참영역 기준과 비교불가; 새 subset·재평가 없음'})
    need(len(statuses) == 82 and len({(x['stage'], x['set']) for x in statuses}) == 82, 'Fixed population scope is incomplete or duplicated')
    text = ['새 final 속도 모델과 과거 참영역 IME 진단의 차이 — 저장 scalar만 사용한 보고',
            '대상은 Stage4의 old validation5세트에서 seed7/17/27×6경로, B의 old77세트에서 primary seed7×6경로다. 새 val2/tval2·새 B77·시험은 이 비교에서 제외한다.',
            '동일 순서·전체 모집단의 원래 과학 metadata와 동결 관측 path/hash binding을 확인한다. 배열·NN·checkpoint는 읽지 않으며 새 진단·subset·선택·보정은 없다.',
            '과거 diagnostic.json은 scene digest를 내장하지 않았다. 당시 입력 경로를 정의한 source와 변하지 않은 frozen metadata/noisy 기록으로 연결하며, 당시 실행의 소스 byte 전체 인증으로 확대하지 않는다.',
            '성공 수와 차이의 순서는 ±10/15/20/25/30/40/50%다. 차이=(과거 참영역 IME−새 final 경로)/같은 분모×100의 %p다. 음수는 새 경로가 특정 참영역 IME보다 높다는 뜻이다. 이 진단은 모든 질량 경로의 보편적 정보 상한이 아니다.',
            '과거 진단은 pair-transport 평균 참속도를 사용했다. 이번83세트의 정확한 중간 pixel field 진단과 구분한다. 모든 수치는 시뮬레이션이며 시차·정합 오차와 실제 위성 성능을 포함하지 않는다.']
    text.append('차이는 각 실행에 저장된 실제 JSON 성공 수를 사용하며 CSV raw truth로 다시 채점하지 않는다. 역사 old82의 원래 FP32 truth→FP64 상대오차 계약과 독립 반환 검증은 stage6d/OLD82_SCALAR_RETURN_VERIFIED_20261117.json에 보존했다. raw CSV truth로 재계산하면 한 사례의 전체/2.5m 두 집계가 달라지는 정밀도 범위가 있으며 25m에는 영향이 없다. 수치·허용치·선택 규칙을 바꾸지 않았다.')
    for status in statuses:
        if not status['comparable']:
            text.append(status['stage'] + '/' + status['set'] + ': ' + status['statement'] + '. 근거: ' + status['reason'] + '.')
    for row in all_gaps:
        text.append(row['stage'] + '/' + row['set'] + ', ' + row['method'] + ', '
                    + ('전체' if row['pixel_size'] == 'all' else row['pixel_size']+' m')
                    + ', 참영역 fraction ' + row['fraction'] + ': 새 경로 성공 '
                    + '/'.join(str(row['success'][t]) for t in TOLERANCES) + f'/{row["n"]}건, 미출력 {row["n"]-row["reported"]}건; '
                    + '참영역 기준−새 경로 차이 ' + '/'.join(f'{row["true_area_minus_final_pp"][t]:+.4f}' for t in TOLERANCES) + '%p.')
    result = {'schema': 'final_velocity_vs_historical_true_area_report_v1', 'reporting_only': True,
              'sets': statuses, 'records': all_gaps, 'expected_populations': 82,
              'comparable_populations': sum(x['comparable'] for x in statuses),
              'all_populations_comparable': all(x['comparable'] for x in statuses),
              'all_groups': ['all', *PIXELS], 'tolerances': list(TOLERANCES), 'fractions': list(FRACTIONS),
              'new_evaluation': False, 'test_read': False, 'GPU_work': False, 'selection_changed': False}
    output.mkdir(parents=True, exist_ok=True)
    (output/'FINAL_VELOCITY_TRUE_AREA_GAPS.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    (output/'FINAL_VELOCITY_TRUE_AREA_GAPS_KO.txt').write_text('\n\n'.join(text)+'\n', encoding='utf-8')
    return {'appendix': str((output/'FINAL_VELOCITY_TRUE_AREA_GAPS_KO.txt').relative_to(root)),
            'metadata': str((output/'FINAL_VELOCITY_TRUE_AREA_GAPS.json').relative_to(root)),
            'comparable_populations': result['comparable_populations'], 'expected_populations': 82,
            'records': len(all_gaps), 'selection_changed': False}


def self_test():
    import copy
    population = [{'index': i, 'role': 'val', 'gsd_m': float(p), 'emission_mean_kgph': 100+i,
                   'les_run_id': 'synthetic_'+str(i), 'les_output_index': [1, 5, 9], 'noise_seed': i+3,
                   'frame_times_s': [2, 10, 18], 'source_row': 64, 'source_col': 32, 'split': 'old'} for i,p in enumerate(PIXELS)]
    binding = {'path': 'original/noisy.npy', 'record': {'sha256': 'a'*64, 'bytes': 7}}
    baseline = {'stage': 'stage4', 'name': 'les_val_rb', 'role': 'val', 'n': 5, 'observation_bindings': {'noisy': binding}}
    descriptor = {'name': 'les_val_rb', 'role': 'val', 'arrays': {'noisy': binding['path']},
                  'metadata': 'meta.jsonl', 'files': {binding['path']: binding['record']}}
    def rec(n): return {'n': n, 'reported': n, 'success': {t: n for t in TOLERANCES}}
    old = {'all': rec(5), 'per_pixel_size': {p: rec(1) for p in PIXELS}}
    current = {'subsets': {'all': rec(5)}, 'per_pixel_size': {p: rec(1) for p in PIXELS}}
    diagnostic = {'name': 'les_val_rb', 'diagnostic_only': True, 'role': 'val', 'n': 5,
                  'methods': {'true_area_f'+f: old for f in FRACTIONS}}
    result = {'N': 5, 'FP32': True, 'primary_seed': 7, 'source_role': 'val', 'selection_eligible': False,
              'calibration_refit': False, 'dataset': descriptor,
              'records': {f'seed{s}_{p}': current for s in (7,17,27) for p in PATHS}}
    prove_population(baseline, descriptor, population, population, result, diagnostic)
    output = derive_gaps('stage4', 'les_val_rb', result, diagnostic, population)
    need(len(output) == 18*6*3 and all(v == 0 for r in output for v in r['true_area_minus_final_pp'].values()), 'Matching fixture failed')
    worse = copy.deepcopy(result)
    for record in worse['records'].values():
        for aggregate in [record['subsets']['all'], *record['per_pixel_size'].values()]:
            aggregate['success'] = {t: 0 for t in TOLERANCES}
    positive = derive_gaps('stage4', 'les_val_rb', worse, diagnostic, population)
    need(all(value == 100 for r in positive for value in r['true_area_minus_final_pp'].values()), 'Gap sign/denominator failed')
    lower_reference = copy.deepcopy(diagnostic)
    for record in lower_reference['methods'].values():
        for aggregate in [record['all'], *record['per_pixel_size'].values()]:
            aggregate['success'] = {t: 0 for t in TOLERANCES}
    negative = derive_gaps('stage4', 'les_val_rb', result, lower_reference, population)
    need(all(value == -100 for r in negative for value in r['true_area_minus_final_pp'].values()), 'Above-diagnostic negative gap lost')
    rejected = []
    for label, change in [('order', lambda x: x.reverse()), ('noise', lambda x: x[0].update(noise_seed=999)),
                          ('frame', lambda x: x[0].update(les_output_index=[1,5,11])),
                          ('subset', lambda x: x.pop()), ('missing_field', lambda x: x[0].pop('source_col'))]:
        edited = copy.deepcopy(population); change(edited)
        try: prove_population(baseline, descriptor, population, edited, result, diagnostic)
        except ValueError: rejected.append(label)
        else: raise AssertionError('Unsafe population accepted: '+label)
    bbase = {**baseline, 'stage': 'partB', 'name': 'les_dtA_val_rb_base_i08',
             'current_descriptor': 'interval/partB/sets/old_les_dtA_val_rb_base_i08/DATASET.json'}
    bdesc = {**descriptor, 'name': 'old_'+bbase['name'], 'observations_reused_byte_unchanged': True}
    bresult = {**result, 'samples': 5, 'set': {'name': 'old_'+bbase['name'], 'source_variant': 'old',
                'dataset': bbase['current_descriptor'].rsplit('/',1)[0]}}
    enriched = copy.deepcopy(population)
    for r in enriched: r.update(split='old_'+bbase['name'], middle_massweighted_velocity_east_north_mps=[2,1])
    bdiagnostic = {**diagnostic, 'name': bbase['name']}
    prove_population(bbase, bdesc, population, enriched, bresult, bdiagnostic)
    need(len(derive_gaps('partB', bbase['name'], bresult, bdiagnostic, population)) == 6*6*3, 'B fixed primary scope failed')
    changed = copy.deepcopy(bdesc); changed['files'][binding['path']] = {'sha256': 'b'*64, 'bytes': 7}
    try: prove_population(bbase, changed, population, enriched, bresult, bdiagnostic)
    except ValueError: rejected.append('observation_hash')
    else: raise AssertionError('Changed observations accepted')
    return {'passed': True, 'fixture_only': True, 'real_results_read': False, 'NN_or_arrays_imported': False,
            'matching_stage4_records': len(output), 'matching_B_records': 108,
            'positive_and_negative_gap_sign_and_denominator_verified': True, 'rejected': rejected}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if not args.self_test:
        parser.error('Standalone execution is restricted to --self-test; the approved report writer owns production reporting')
    print(json.dumps(self_test()))
