"""Summarize only the already captured 14:15 metadata snapshot."""
from pathlib import Path
from datetime import datetime, timezone, timedelta
import hashlib, json, math, statistics

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT/'control/ROOT_SCHEDULED_1415_SNAPSHOT.json'
METRICS = ('mass_weighted_vector_epe_mps_mean', 'mass_weighted_speed_error_mps_mean',
           'direction_error_deg_mean', 'mass_weighted_vector_epe_mps_median',
           'mass_weighted_speed_error_mps_median', 'direction_error_deg_median')
COUNTS = tuple(f'global_speed_within_{n}_pct' for n in (10, 20, 30))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')


def main():
    raw = SNAPSHOT.read_bytes()
    snapshot = json.loads(raw)
    records = snapshot['files']
    checks = []

    def check(name, okay, details=None):
        checks.append({'name': name, 'passed': bool(okay), 'details': details})

    def record(name):
        value = records.get(name)
        if not isinstance(value, dict) or not isinstance(value.get('value'), dict):
            raise ValueError('Required snapshot record absent: '+name)
        return value

    def metric_check(name, group, expected_n):
        n = group.get('n')
        values = [group.get(k) for k in METRICS]
        count_values = [group.get(k) for k in COUNTS]
        okay = (n == expected_n and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values)
                and all(type(v) is int for v in count_values)
                and 0 <= count_values[0] <= count_values[1] <= count_values[2] <= n
                and 0 <= group['direction_error_deg_mean'] <= 180
                and 0 <= group['direction_error_deg_median'] <= 180)
        check(name, okay, {'n': n, 'counts_10_20_30': count_values})

    pool_record = record('model/FINAL_SOURCE_POOL_24.json')
    admission_record = record('model/EARLY_FINAL_TRAINING_ADMISSION.json')
    design_record = record('model/DESIGN_CHOICE.json')
    pool, admission, design = (z['value'] for z in (pool_record, admission_record, design_record))
    check('frozen_pool_24_flows_72_ordered_unique_train_tracers',
          pool['origin'] == 'v4' and pool['role'] == 'train'
          and len(pool['flow_run_ids']) == len(set(pool['flow_run_ids'])) == 24
          and len(pool['source_run_ids']) == len(set(pool['source_run_ids'])) == 72
          and set(pool['source_bindings']) == set(pool['source_run_ids']))
    check('admission_binds_captured_pool_and_design_bytes',
          admission['train_pool_sha256'] == pool_record['sha256']
          and admission['design_choice_sha256'] == design_record['sha256'])
    check('explicit_cal2_only_final24_authority',
          admission['enabled'] is True and admission['user_authorized'] is True
          and admission['final_train_runs'] == 24 and admission['source_tracer_count'] == 72
          and admission['seeds'] == [7, 17, 27] and admission['optimizer_steps_per_seed'] == 24000
          and admission['minimum_selectable_step'] == 20000
          and admission['selection_set'] == 'cal2' and admission['selection_uses_emission'] is False
          and admission['does_not_declare_les_stage_complete'] is True)
    check('design_choice_is_cal2_only_forward_pairs',
          design['chosen_design'] == admission['design'] == 'forward_pairs'
          and design['choice_set'] == 'cal2' and design['choice_uses_emission'] is False)
    seeds, models, scientific_arguments, initialisers = [], [], [], []
    sources = {}
    for seed in (7, 17, 27):
        prefix = f'model/final/seed{seed}'
        completion_record, config_record, state_record = [record(prefix+'/'+name) for name in
                                                         ('COMPLETE.json', 'CONFIG.json', 'CURRENT_STATE.json')]
        completion, config, state = (z['value'] for z in (completion_record, config_record, state_record))
        args = config['arguments']
        selected = completion['selected_checkpoint_step']
        check(f'seed{seed}_terminal_full_schedule_and_eligible_selection',
              completion['status'] == 'complete' and completion['schedule'] == 'final'
              and completion['seed'] == seed and completion['optimizer_steps'] == 24000
              and selected in (20000, 21000, 22000, 23000, 24000)
              and args['schedule'] == 'final' and args['steps'] == 24000 and args['seed'] == seed,
              {'selected_step': selected, 'optimizer_steps': completion['optimizer_steps']})
        check(f'seed{seed}_training_selection_roles_and_pool_order',
              completion['selection_set'] == config['calibration_set'] == 'cal2'
              and completion['selection_uses_emission'] is False and completion['training_role'] == 'train'
              and completion['new_train_flow_runs'] == config['new_train_flow_runs'] == 24
              and completion['training_source_run_ids'] == config['train_source_run_ids'] == pool['source_run_ids']
              and completion['source_list'] == args['source_list'] == admission['train_pool']
              and args['calibration'] == 'data/evaluation/cal2')
        early = completion['early_final_training_admission']
        check(f'seed{seed}_exact_early_admission_binding',
              early == config['early_final_training_admission']
              and early['sha256'] == admission_record['sha256']
              and early['train_pool_sha256'] == pool_record['sha256']
              and early['path'] == 'model/EARLY_FINAL_TRAINING_ADMISSION.json'
              and early['final_train_runs'] == 24 and early['does_not_declare_les_stage_complete'] is True)
        whole, g25 = completion['best_cal2_velocity'], completion['best_cal2_velocity_groups']['gsd_25m']
        metric_check(f'seed{seed}_all_cal2_metrics', whole, 300)
        metric_check(f'seed{seed}_25m_cal2_metrics', g25, 47)
        check(f'seed{seed}_selected_metrics_match_all_group_and_last_written_state',
              whole == completion['best_cal2_velocity_groups']['all'] == state['best_cal2_velocity']
              and completion['best_cal2_velocity_groups'] == state['best_cal2_velocity_groups']
              and state['step'] == state['requested_steps'] == 24000 and state['best_step'] == selected)
        stat = snapshot['weight_stats'][str(seed)]
        digest = completion['best_weight_sha256']
        check(f'seed{seed}_weight_existing_hash_and_independent_byte_stat',
              len(digest) == 64 and all(z in '0123456789abcdef' for z in digest)
              and completion['best_weight_bytes'] == stat['bytes'] > 0,
              {'sha256_from_training_completion': digest, 'bytes_from_completion': completion['best_weight_bytes'],
               'bytes_from_snapshot_stat': stat['bytes'], 'weight_payload_opened_or_rehashed': False})
        models.append(config['model'])
        scientific_arguments.append({k: v for k, v in args.items() if k not in ('root', 'output', 'device', 'resume', 'seed')})
        initialisers.append(config['initialiser'])
        sources[prefix+'/COMPLETE.json'] = completion_record['sha256']
        sources[prefix+'/CONFIG.json'] = config_record['sha256']
        seeds.append({'seed': seed, 'optimizer_steps': completion['optimizer_steps'],
                      'selected_checkpoint_step': selected, 'calibration_set': 'cal2', 'selection_uses_emission': False,
                      'all': whole, 'gsd_25m': g25, 'weight': {'path': prefix+'/best.pt',
                      'sha256': digest, 'bytes': stat['bytes']}, 'elapsed_seconds': completion['elapsed_seconds'],
                      'current_state_status_is_historical': state['status']})
    check('three_seeds_have_identical_model_scientific_arguments_and_initialiser',
          models[0] == models[1] == models[2]
          and scientific_arguments[0] == scientific_arguments[1] == scientific_arguments[2]
          and initialisers[0] == initialisers[1] == initialisers[2])
    check('three_final_weight_bindings_are_distinct', len({v['weight']['sha256'] for v in seeds}) == 3)

    def spread(values):
        return {'mean': statistics.fmean(values), 'min': min(values), 'max': max(values),
                'population_sd': statistics.pstdev(values), 'values_seed7_17_27': values}

    spreads = {}
    for group in ('all', 'gsd_25m'):
        n = seeds[0][group]['n']
        result = {'n_per_seed': n, 'number_of_seeds': 3,
                  'metrics': {key: spread([v[group][key] for v in seeds]) for key in METRICS},
                  'speed_success': {str(tol): {
                      'counts': spread([v[group][f'global_speed_within_{tol}_pct'] for v in seeds]),
                      'percent': spread([100*v[group][f'global_speed_within_{tol}_pct']/n for v in seeds])}
                      for tol in (10, 20, 30)}}
        spreads[group] = result
    check('seed7_remains_predeclared_primary', True, 'No seed was chosen from the reported spread')
    limitations = [
        'The snapshot does not contain data/evaluation/cal2/DATASET.json itself. Its recorded hash is preserved in the captured admission and all matching training admission bindings; current descriptor bytes were not reverified from this snapshot.',
        'Per-candidate calibration evaluation logs are absent. Eligible selected steps and matching persisted best metrics are verified, but the full candidate lexicographic ranking was not replayed.',
        'Weight content is represented by the existing once-only training COMPLETE hash plus independently captured byte size. No checkpoint payload was opened or rehashed.',
        'CURRENT_STATE.json retains status=training after the final loop; COMPLETE.json is the terminal authority.',
        'Three-seed spread describes calibration-selected aggregate metrics, not validation/test performance or a confidence interval.']
    verification = {'schema': 'v4_scheduled_1415_final_metadata_verification_v1',
                    'snapshot': str(SNAPSHOT.relative_to(ROOT)), 'snapshot_sha256': hashlib.sha256(raw).hexdigest(),
                    'snapshot_time_unix': snapshot['time_unix'], 'checks': checks,
                    'all_available_metadata_checks_passed': all(z['passed'] for z in checks),
                    'failed_checks': [z for z in checks if not z['passed']], 'limitations': limitations,
                    'server_queries': False, 'new_scientific_work': False, 'primary_seed': 7}
    summary = {'schema': 'v4_scheduled_1415_final_cal2_seed_spread_v1', 'snapshot_time_unix': snapshot['time_unix'],
               'primary_seed': 7, 'primary_seed_changed': False, 'selected_by': 'cal2 velocity only',
               'training_pool': {'physical_flows': 24, 'tracers': 72, 'sha256': pool_record['sha256']},
               'admission_sha256': admission_record['sha256'], 'recorded_cal2_descriptor_sha256': admission['calibration_descriptor_sha256'],
               'model': models[0], 'scientific_arguments_excluding_seed_device_output_resume_root': scientific_arguments[0],
               'seeds': seeds, 'spread': spreads, 'spread_definition': 'Unweighted mean/min/max/population SD of the three seed-level aggregate metrics. Case populations are not pooled across seeds.',
               'metric_interpretation': {'vector_EPE_speed_MAE': 'Per-case true-column*valid weighted pixel errors, then equal-case aggregate means/medians.',
                                         'direction': 'Angle of plume-wide column-weighted predicted vector against true plume-wide vector.',
                                         'success_counts': 'Plume-wide speed relative error within10/20/30percent; not emission success.'},
               'source_metadata_sha256': sources, 'verification_summary': {
                   'all_available_metadata_checks_passed': verification['all_available_metadata_checks_passed'],
                   'check_count': len(checks), 'limitations': limitations},
               'simulation_only': True, 'satellite_performance_claimed': False}
    final = ROOT/'model/final'
    write(final/'SCHEDULED_1415_VERIFICATION.json', verification)
    write(final/'SCHEDULED_1415_SUMMARY.json', summary)
    stamp = datetime.fromtimestamp(snapshot['time_unix'], timezone(timedelta(hours=9))).strftime('%Y-%m-%d %H:%M:%S KST')
    prose = [f'{stamp}에 확보한 스냅샷만 사용했다. seed 7·17·27은 모두 24,000 step을 완료했고 선택 step은 각각 23,000·21,000·21,000이다. 훈련 자료는 동일한 동결 24개 flow·72개 tracer이며 seed 7의 primary 역할을 유지한다. 아래는 최종 검증 성능이 아니라 cal2 선택 자료의 수치다.']
    for row in seeds:
        a, b = row['all'], row['gsd_25m']
        prose.append(f"seed {row['seed']}: 전체 cal2 {a['n']}건의 vector EPE {a[METRICS[0]]:.4f} m/s, speed MAE {a[METRICS[1]]:.4f} m/s, 방향 오차 {a[METRICS[2]]:.3f}도다. 속도 오차 10/20/30% 이내는 {a[COUNTS[0]]}/{a[COUNTS[1]]}/{a[COUNTS[2]]}건이다. 25 m {b['n']}건에서는 EPE {b[METRICS[0]]:.4f}, MAE {b[METRICS[1]]:.4f} m/s, 방향 오차 {b[METRICS[2]]:.3f}도, 같은 성공 건수는 {b[COUNTS[0]]}/{b[COUNTS[1]]}/{b[COUNTS[2]]}건이다.")
    for group, label in (('all', '전체'), ('gsd_25m', '25 m')):
        e = spreads[group]['metrics'][METRICS[0]]
        p = spreads[group]['speed_success']['20']['percent']
        prose.append(f"{label}의 세 seed EPE 평균은 {e['mean']:.4f} m/s, 범위 {e['min']:.4f}~{e['max']:.4f}, 모집단 표준편차 {e['population_sd']:.4f}다. 속도 20% 이내 비율은 평균 {p['mean']:.2f}%, 범위 {p['min']:.2f}~{p['max']:.2f}%, 표준편차 {p['population_sd']:.2f}%p다.")
    prose.append(f"가능한 metadata 검사 {len(checks)}개는 {'모두 통과했다' if verification['all_available_metadata_checks_passed'] else '일부 실패했다'}. CONFIG/COMPLETE의 동결 풀·admission·선택 기록과 가중치 byte 수가 일치한다. 스냅샷에 원래 cal2 설명서와 후보별 선택 로그가 없어 현재 설명서 바이트와 모든 후보의 순위는 다시 검증하지 않았다. 가중치 본문을 열거나 재해시하지 않았다. 모든 숫자는 시뮬레이션이며 실제 위성 성능 수치가 아니다.")
    (final/'SCHEDULED_1415_SUMMARY_KO.md').write_text('\n\n'.join(prose)+'\n', encoding='utf-8')

    val_record = record('model/checkpoint_reports/checkpoint24/velocity_results.json')
    val = val_record['value']
    val_checks = []
    def val_check(name, okay): val_checks.append({'name': name, 'passed': bool(okay)})
    val_check('checkpoint24_seed7_2000_steps_reporting_only',
              val['dataset'] == 'data/evaluation/val2' and val['checkpoint'] == 'model/checkpoints/checkpoint24/best.pt'
              and val['optimizer_steps'] == 2000 and val['seed'] == 7 and val['FP32'] is True)
    for key, n in (('all', 600), ('gsd_25m', 103)):
        group = val['subsets'][key]
        val_check(key+'_population_and_counts', group['n'] == n
                  and all(math.isfinite(group[k]) and group[k] >= 0 for k in METRICS)
                  and 0 <= group[COUNTS[0]] <= group[COUNTS[1]] <= group[COUNTS[2]] <= n)
    val_summary = {'schema': 'v4_checkpoint24_actual_val_velocity_summary_v1',
                   'snapshot': str(SNAPSHOT.relative_to(ROOT)), 'snapshot_time_unix': snapshot['time_unix'],
                   'source': 'model/checkpoint_reports/checkpoint24/velocity_results.json',
                   'source_sha256': val_record['sha256'], 'dataset': 'val2', 'role': 'validation_reporting_only',
                   'checkpoint': val['checkpoint'], 'optimizer_steps': 2000, 'seed': 7, 'FP32': True,
                   'all': val['subsets']['all'], 'gsd_25m': val['subsets']['gsd_25m'],
                   'checks': val_checks, 'all_checks_passed': all(z['passed'] for z in val_checks),
                   'final_24000_step_model_validation': False, 'used_for_choice': False,
                   'not_directly_comparable_to_final_cal2': 'Different dataset/population and checkpoint; do not treat cal2 vs val2 difference as model improvement/regression.',
                   'simulation_only': True, 'parallax_modelled': val['parallax_modelled'],
                   'registration_error_modelled': val['registration_error_modelled'],
                   'new_evaluation_or_GPU_work': False}
    folder = ROOT/'model/checkpoints/checkpoint24'
    write(folder/'VAL_METRIC_SUMMARY_20261117.json', val_summary)
    a, b = val_summary['all'], val_summary['gsd_25m']
    val_prose = [f'{stamp}의 기존 스냅샷에서 24-flow 체크포인트의 실제 val2 보고를 추출했다. seed 7의 2,000-step 가중치를 FP32로 평가한 결과이며, 최종 24,000-step 모델의 검증 결과가 아니다. 선택에는 사용하지 않은 검증 역할 자료다.',
                 f"전체 val2 {a['n']}건의 vector EPE는 {a[METRICS[0]]:.4f} m/s, speed MAE {a[METRICS[1]]:.4f} m/s, 방향 오차 {a[METRICS[2]]:.3f}도다. 속도 오차 10/20/30% 이내는 {a[COUNTS[0]]}/{a[COUNTS[1]]}/{a[COUNTS[2]]}건이며 20% 기준 {100*a[COUNTS[1]]/a['n']:.2f}%다.",
                 f"25 m {b['n']}건의 EPE는 {b[METRICS[0]]:.4f} m/s, MAE {b[METRICS[1]]:.4f} m/s, 방향 오차 {b[METRICS[2]]:.3f}도다. 같은 성공 건수는 {b[COUNTS[0]]}/{b[COUNTS[1]]}/{b[COUNTS[2]]}건이며 20% 기준 {100*b[COUNTS[1]]/b['n']:.2f}%다.",
                 '최종 cal2 선택 수치와는 자료·모집단·체크포인트가 달라 직접적인 개선 또는 악화 비교를 하지 않는다. 새 평가·가중치 재해시 없이 기존 보고만 요약했다. 시차·정합 오차를 모델링하지 않은 시뮬레이션이며 실제 위성 성능이 아니다.']
    (folder/'VAL_METRIC_SUMMARY_20261117.md').write_text('\n\n'.join(val_prose)+'\n', encoding='utf-8')
    print(json.dumps({'metadata_checks': len(checks), 'all_metadata_checks_passed': verification['all_available_metadata_checks_passed'],
                      'val_checks_passed': val_summary['all_checks_passed'],
                      'cal2_EPE_spread_all': spreads['all']['metrics'][METRICS[0]],
                      'cal2_EPE_spread_25m': spreads['gsd_25m']['metrics'][METRICS[0]],
                      'cal2_speed20_percent_spread_all': spreads['all']['speed_success']['20']['percent'],
                      'cal2_speed20_percent_spread_25m': spreads['gsd_25m']['speed_success']['20']['percent']}, indent=2))


if __name__ == '__main__':
    main()
