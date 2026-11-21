"""Separate context certificates for saved, truncated seasonal access catalogs.

No propagation, geometry, input catalog or live analysis output is changed.
Full-group bounds concern groups whose true START is inside the segment.
Unknown past/future accesses are never synthesized or appended.
"""
from pathlib import Path
from itertools import product
from statistics import mean
import argparse
import csv
import hashlib
import json
import sys

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_metrics import build_passes, build_visits, TIERS
from tools.proposal_metrics import merge_accesses

SETS = ('K68_origin_lat0.0_lon0.0', 'N8_sites')
SSOS = {'sso_three_1030', 'sso_one_1030', 'sso_one_1200', 'sso_one_1330'}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def intervals_touch_band(rows, left, right):
    return [row['window_id'] for row in rows if float(row['end_s']) > left and float(row['start_s']) < right]


def _summary_of_realizations(realizations):
    counts = [item['count'] for item in realizations]
    means = [item['observed_minimum_mean_visible_s'] for item in realizations if item['count']]
    unbounded = any(item['right_context_can_extend_visible_time'] for item in realizations if item['count'])
    lower, upper = min(counts), max(counts)
    minimum_mean = min(means) if means else None
    maximum_mean = None if unbounded else max(means) if means else None
    return {'true_full_group_count_lower': lower, 'true_full_group_count_upper': upper,
        'count_identified': lower == upper, 'zero_count_possible': 0 in counts,
        'true_full_group_mean_visible_s_lower': minimum_mean,
        'true_full_group_mean_visible_s_upper': maximum_mean,
        'mean_visible_identified_if_positive_count': bool(means) and not unbounded and minimum_mean == maximum_mean,
        'mean_visible_unconditionally_identified': bool(means) and 0 not in counts and not unbounded and minimum_mean == maximum_mean,
        'right_context_makes_upper_unbounded': unbounded,
        'realizations_evaluated': len(realizations),
        'interpretation': 'Bounds over unknown boundary membership/qualification, not a trajectory or hardware prediction; null upper is unbounded or undefined.'}


def context_for_set(windows, facilities, duration_s, *, run_id, site_set, candidate_class, satellite_ids=None):
    ids = {site['facility_id'] for site in facilities}
    windows = [dict(row, start_s=float(row['start_s']), end_s=float(row['end_s'])) for row in windows if row['facility_id'] in ids]
    if any(not 0 <= row['start_s'] < row['end_s'] <= duration_s+1e-6 for row in windows):
        raise ValueError('Context QA requires the unchanged clipped segment domain')
    passes = build_passes(windows, facilities, run_id=run_id, site_set=site_set, candidate_class=candidate_class)
    left_ids = {row['pass_id'] for row in passes if row['start_s'] < 600.}
    right_ids = {row['pass_id'] for row in passes if duration_s-row['end_s'] < 600.}
    satellite_context = []
    for satellite in sorted(set(satellite_ids or ()) | {row['satellite_id'] for row in windows}):
        own = [row for row in windows if row['satellite_id'] == satellite]
        first, last = intervals_touch_band(own, 0., 600.), intervals_touch_band(own, duration_s-600., duration_s)
        satellite_context.append({'satellite_id': satellite,
            'first600_seconds_raw_empty': not first, 'last600_seconds_raw_empty': not last,
            'first600_member_window_ids': first, 'last600_member_window_ids': last,
            'left_uncertain_pass_ids': [row['pass_id'] for row in passes if row['satellite_id'] == satellite and row['pass_id'] in left_ids],
            'right_uncertain_pass_ids': [row['pass_id'] for row in passes if row['satellite_id'] == satellite and row['pass_id'] in right_ids]})
    point_rows, point_bounds = [], {metric: [0, 0] for metric in ['point_P', 'point_U']+
        ['point_'+style+'_dwell_'+tier for style in ('P', 'U') for tier in ('40', '60', '70', '80')]}
    for facility in facilities:
        own = [row for row in windows if row['facility_id'] == facility['facility_id']]
        for style in ('P', 'U'):
            groups = merge_accesses(own, style)
            threshold = 1800. if style == 'P' else 0.
            left_uncertain = bool(groups) and (groups[0]['start_s'] < threshold if style == 'P' else groups[0]['start_s'] == 0.)
            right_uncertain = bool(groups) and (duration_s-groups[-1]['end_s'] < threshold if style == 'P' else abs(duration_s-groups[-1]['end_s']) < 1e-6)
            record = {'facility_id': facility['facility_id'], 'style': style,
                'join_rule': 'end-to-next-start gap <1800s' if style == 'P' else 'overlap/touch gap<=0',
                'observed_groups': len(groups), 'left_context_uncertain': left_uncertain,
                'right_context_uncertain': right_uncertain,
                'left_parent_window_ids': groups[0]['member_window_ids'] if left_uncertain else [],
                'right_parent_window_ids': groups[-1]['member_window_ids'] if right_uncertain else [],
                'count_bounds': {}}
            for dwell in (None, 40., 60., 70., 80.):
                metric = 'point_'+style+('_dwell_'+str(int(dwell)) if dwell is not None else '')
                qualified = [True if dwell is None else group['max_single_access_dwell_s'] >= dwell for group in groups]
                count = sum(qualified)
                lower = count-int(bool(qualified) and qualified[0] and left_uncertain)
                upper = count+int(dwell is not None and bool(qualified) and not qualified[-1] and right_uncertain)
                record['count_bounds'][metric] = {'lower': lower, 'upper': upper, 'observed': count}
                point_bounds[metric][0] += lower; point_bounds[metric][1] += upper
            point_rows.append(record)
    tiers = {}
    for tier in TIERS:
        fixed, optional = [], []
        for row in passes:
            if row['tier_'+tier]:
                (optional if row['pass_id'] in left_ids else fixed).append(row)
            elif row['pass_id'] in right_ids:
                optional.append(row)
        # At most one first and one last uncertain pass per satellite. The
        # actual positive-time catalog has no missing interior events.
        if len(optional) > 6:
            raise ValueError('Unexpected boundary uncertainty; do not publish guessed narrow bounds')
        pass_realizations, visit_realizations = [], []
        for flags in product((False, True), repeat=len(optional)):
            chosen = fixed + [row for row, keep in zip(optional, flags) if keep]
            chosen = [dict(row, **{'tier_'+tier: True}) for row in chosen]
            chosen.sort(key=lambda row: (row['start_s'], row['pass_id']))
            pass_realizations.append({'count': len(chosen),
                'observed_minimum_mean_visible_s': mean(row['visible_time_s'] for row in chosen) if chosen else None,
                'right_context_can_extend_visible_time': any(row['pass_id'] in right_ids for row in chosen)})
            visits = build_visits(chosen, tier)
            prefix_choices = (False, True) if visits and chosen[0]['start_s'] < 1800. else (False,)
            for previous_visit_can_join in prefix_choices:
                selected = visits[1:] if previous_visit_can_join else visits
                remaining = {pid for visit in selected for pid in visit['parent_pass_ids']}
                tail_can_extend = bool(selected) and (
                    any(row['pass_id'] in right_ids for row in chosen if row['pass_id'] in remaining)
                    or duration_s-max(row['start_s'] for row in chosen if row['pass_id'] in remaining) < 1800.)
                visit_realizations.append({'count': len(selected),
                    'observed_minimum_mean_visible_s': mean(row['visible_time_s'] for row in selected) if selected else None,
                    'right_context_can_extend_visible_time': tail_can_extend})
        observed_passes = [row for row in passes if row['tier_'+tier]]
        observed_visits = build_visits(passes, tier)
        tiers[tier] = {'truncated_domain_pass_count': len(observed_passes),
            'truncated_domain_visit_count': len(observed_visits),
            'passes': _summary_of_realizations(pass_realizations),
            'visits': _summary_of_realizations(visit_realizations)}
    bounds = {metric: {'lower': pair[0], 'upper': pair[1]} for metric, pair in point_bounds.items()}
    for tier, result in tiers.items():
        for kind in ('passes', 'visits'):
            bounds[tier+'_'+kind] = {'lower': result[kind]['true_full_group_count_lower'],
                                      'upper': result[kind]['true_full_group_count_upper']}
    return {'site_set': site_set, 'site_count': len(facilities), 'actual_duration_s': duration_s,
        'satellite_context': satellite_context, 'point_context': point_rows,
        'first1800_seconds_raw_empty': not intervals_touch_band(windows, 0., 1800.),
        'last1800_seconds_raw_empty': not intervals_touch_band(windows, duration_s-1800., duration_s),
        'left_uncertain_pass_ids': sorted(left_ids), 'right_uncertain_pass_ids': sorted(right_ids),
        'uncertain_passes': [row for row in passes if row['pass_id'] in left_ids | right_ids],
        'tiers': tiers, 'metric_count_bounds': bounds,
        'count_membership': 'True complete groups whose START is inside [0,actual_end); missing context is bounded without creating any unknown access rows.',
        'means': 'Full-group union-visible time; unknown future connectivity can leave the upper bound unbounded. Truncated-domain means remain in the original analysis.'}


def parent_j2_catalog(clipped, global_windows, facilities, context, *, offset_s,
                      source_horizon_s, source_run_id, source_sha256, site_set, candidate_class):
    """Look up real preserved parent groups; never append them to native data."""
    if not context['uncertain_passes'] and not any(row['left_context_uncertain'] or row['right_context_uncertain'] for row in context['point_context']):
        return {'status': 'no_boundary_parent_lookup_needed', 'source_windows_sha256': source_sha256}
    parents = build_passes(global_windows, facilities, run_id=source_run_id,
                          site_set=site_set, candidate_class=candidate_class)
    by_window = {wid: parent for parent in parents for wid in parent['member_window_ids']}
    clipped_by_id = {row['window_id']: row for row in clipped}
    records, parent_ids = [], set()
    for partial in context['uncertain_passes']:
        originals = {clipped_by_id[wid]['parent_window_id'] for wid in partial['member_window_ids']}
        groups = {by_window[wid]['pass_id']: by_window[wid] for wid in originals}
        parent_ids.update(groups)
        records.append({'clipped_pass_id': partial['pass_id'], 'global_parent_passes': [
            {'pass_id': group['pass_id'], 'source_run_id': source_run_id,
             'source_windows_sha256': source_sha256, 'start_s_global': group['start_s'],
             'end_s_global': group['end_s'], 'start_s_in_matched_scope': group['start_s']-offset_s,
             'end_s_in_matched_scope': group['end_s']-offset_s,
             'unique_site_count': group['unique_site_count'], 'visible_time_s': group['visible_time_s'],
             'tier_flags': {tier: group['tier_'+tier] for tier in TIERS},
             'source_horizon_pass_context_complete': group['start_s'] >= 600. and source_horizon_s-group['end_s'] >= 600.}
            for group in groups.values()]})
    visit_records = []
    by_id = {row['pass_id']: row for row in parents}
    for tier in TIERS:
        for visit in build_visits(parents, tier):
            if not parent_ids.intersection(visit['parent_pass_ids']):
                continue
            member = [by_id[pid] for pid in visit['parent_pass_ids']]
            visit_records.append({'tier': tier, 'visit_id': visit['visit_id'],
                'global_parent_pass_ids': visit['parent_pass_ids'],
                'start_s_in_matched_scope': visit['start_s']-offset_s,
                'end_s_in_matched_scope': visit['end_s']-offset_s,
                'source_horizon_visit_context_complete': visit['start_s'] >= 1800.
                    and source_horizon_s-max(row['start_s'] for row in member) >= 1800.
                    and all(row['start_s'] >= 600. and source_horizon_s-row['end_s'] >= 600. for row in member)})
    point_records = []
    for record in context['point_context']:
        if not (record['left_context_uncertain'] or record['right_context_uncertain']):
            continue
        ids = record['left_parent_window_ids'] + record['right_parent_window_ids']
        originals = {clipped_by_id[wid]['parent_window_id'] for wid in ids}
        groups = merge_accesses([row for row in global_windows if row['facility_id'] == record['facility_id']], record['style'])
        for group in groups:
            if originals.intersection(group['member_window_ids']):
                point_records.append({'facility_id': record['facility_id'], 'style': record['style'],
                    'global_parent_window_ids': group['member_window_ids'],
                    'start_s_in_matched_scope': group['start_s']-offset_s,
                    'end_s_in_matched_scope': group['end_s']-offset_s,
                    'max_single_access_dwell_s': group['max_single_access_dwell_s']})
    return {'status': 'preserved_parent_catalog_lookup_only', 'source_run_id': source_run_id,
        'source_windows_sha256': source_sha256, 'source_available_horizon_s': source_horizon_s,
        'pass_parents': records, 'visit_parents': visit_records, 'point_P_U_parents': point_records,
        'limitation': 'J2 parent groups clarify the J2 boundary only. They do not supply missing GMAT past/future context or certify groups near the source444day horizon.'}


def bound_sso_comparisons(records):
    result, groups = [], {}
    for record in records:
        groups.setdefault((record['season'], record['altitude_nominal_m'], record['force_model_sha256']), []).append(record)
    for key, cases in groups.items():
        references = {row['architecture']: row for row in cases if row['architecture'] in SSOS}
        for candidate in [row for row in cases if row['architecture'] not in SSOS]:
            if set(references) != SSOS:
                raise ValueError('Boundary comparison requires the same four force-matched SSO cases')
            for site_set in SETS:
                for metric, num in candidate['native'][site_set]['metric_count_bounds'].items():
                    all_bounds = {name: row['native'][site_set]['metric_count_bounds'][metric] for name, row in references.items()}
                    dlo = max(row['lower'] for row in all_bounds.values())
                    dhi = max(row['upper'] for row in all_bounds.values())
                    lower = num['lower']/dhi if dhi > 0 else None
                    upper = num['upper']/dlo if dlo > 0 else None
                    exact = num['lower'] == num['upper'] and dlo == dhi and dlo > 0
                    result.append({'season': key[0], 'candidate_case_id': candidate['case_id'],
                        'candidate_class': candidate['candidate_class'], 'site_set': site_set, 'metric': metric,
                        'candidate_count_lower': num['lower'], 'candidate_count_upper': num['upper'],
                        'all_four_SSO_count_bounds': all_bounds, 'best_SSO_count_lower': dlo, 'best_SSO_count_upper': dhi,
                        'full_context_ratio_lower': lower, 'full_context_ratio_upper': upper,
                        'full_context_ratio_lower_percent': 100*lower if lower is not None else None,
                        'full_context_ratio_upper_percent': 100*upper if upper is not None else None,
                        'raw_truncated_domain_ratio_is_exact_full_context_ratio': exact,
                        'target2_5_status': 'not_assessed_here; never upgrade an uncertain full-context ratio into a complete target claim'})
    return result


def run(root, analysis_root, output):
    root, analysis_root, output = Path(root).resolve(), Path(analysis_root).resolve(), Path(output).resolve()
    if root.name != '20261115_orbit_constellation_search' or not analysis_root.is_relative_to(root) or not output.is_relative_to(root) or output.exists():
        raise ValueError('A new QA output under the isolated root is required')
    source = load(analysis_root/'SUMMARY.json')
    if source['status'] != 'passed':
        raise ValueError('Use completed actual native analysis only')
    hashes = {artifact['path']: artifact['sha256'] for artifact in source['artifacts']}
    original_requests = [path for path in (root/'analysis_requests').glob('*.json') if sha(path) == source['input_request_sha256']]
    if not original_requests:
        raise ValueError('The original relative-path native analysis request is required for parent J2 lookup')
    original_request_path = original_requests[0]
    request_specs = {spec['analysis_id']: spec for spec in load(original_request_path)['cases']}
    facilities = {name: load(root/'research_sites'/(name+'.json'))['sites'] for name in SETS}
    result = []
    for marker in sorted(analysis_root.glob('*/CASE_ANALYSIS_COMPLETED.json')):
        if sha(marker) != hashes[marker.relative_to(analysis_root).as_posix()]:
            raise ValueError('Actual case analysis marker changed')
        case = load(marker)
        geometry_request_path = marker.parent/'access_geometry_request.json'
        if sha(geometry_request_path) != hashes[geometry_request_path.relative_to(analysis_root).as_posix()]:
            raise ValueError('Analyzed geometry request changed')
        satellite_ids = [satellite['satellite_id'] for satellite in load(geometry_request_path)['mission']['satellites']]
        spec = request_specs[marker.parent.name]
        parent_csv = (original_request_path.parent/spec['control_windows']['path']).resolve()
        parent_request = (original_request_path.parent/spec['control_request']['path']).resolve()
        if sha(parent_csv) != spec['control_windows']['sha256'] or sha(parent_request) != spec['control_request']['sha256']:
            raise ValueError('Preserved global J2 parent catalog/request changed')
        global_j2 = read_csv(parent_csv)
        parent_mission = load(parent_request)['mission']
        record = {key: case[key] for key in ['case_id', 'candidate_class', 'architecture', 'season', 'altitude_nominal_m', 'force_model_sha256']}
        record.update(native={}, matched_J2={}, parent_analysis_sha256=sha(marker))
        for kind, filename, run_id in [('native', 'native_windows.csv', case['run_id']),
                                      ('matched_J2', 'matched_J2_windows.csv', case['source_J2_control']['run_id'])]:
            path = marker.parent/filename
            if sha(path) != hashes[path.relative_to(analysis_root).as_posix()]:
                raise ValueError('Actual analyzed window catalog changed')
            rows = read_csv(path)
            for name, sites in facilities.items():
                duration = case['statistics'][name]['coverage']['actual_end_s']
                value = context_for_set(rows, sites, duration, run_id=run_id,
                    site_set=name, candidate_class=case['candidate_class'], satellite_ids=satellite_ids)
                value['source_windows_sha256'] = sha(path)
                if kind == 'matched_J2':
                    value['parent_catalog_auxiliary'] = parent_j2_catalog(rows, global_j2, sites, value,
                        offset_s=case['source_J2_control']['offset_s'], source_horizon_s=float(parent_mission['duration_s']),
                        source_run_id=run_id, source_sha256=sha(parent_csv), site_set=name, candidate_class=case['candidate_class'])
                record[kind][name] = value
        result.append(record)
    if len(result) != source['actual_analyzed_force_cases']:
        raise ValueError('Native boundary QA case coverage is incomplete')
    output.mkdir(parents=True)
    comparisons = bound_sso_comparisons(result)
    save(output/'BOUNDARY_COUNT_AND_RATIO_BOUNDS.json', comparisons)
    summary = {'status': 'passed', 'meaning': 'Context QA was completed; uncertain counters or means remain explicitly uncertain.',
        'source_analysis_summary_sha256': sha(analysis_root/'SUMMARY.json'),
        'source_analysis_path': analysis_root.relative_to(root).as_posix(), 'source_sha256': sha(__file__),
        'cases': result, 'ratio_bounds': comparisons,
        'definitions': {'point_P_gap_s': 1800., 'point_U_rule': 'overlap/touch', 'satellite_pass_gap_s': 600.,
                        'visit_consecutive_pass_start_gap_s': 1800., 'all_thresholds': 'strict < except U overlap/touch <=0'},
        'limitations': ['The original analyzed raw windows, counts and physics have not been changed.',
            'No past/future access is fabricated. Full context can be certified by empty bands; otherwise IDs and conservative bounds are supplied.',
            'An uncertain or undefined complete-group rate is not proof of achieving a whole-period or general performance target.']}
    save(output/'SUMMARY.json', summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--analysis-root', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    result = run(args.root, args.analysis_root, args.output)
    print(json.dumps({'status': result['status'], 'cases': len(result['cases'])}))
