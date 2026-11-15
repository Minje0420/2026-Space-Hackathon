"""Five Korean scientific figures from explicitly hashed completed artifacts.

The caller chooses the finalists and same-altitude best SSO before this tool.
No candidate selection, orbit computation, or numeric tuning occurs here.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def korean_font(root):
    portable = Path(root) / 'assets/fonts/NotoSansCJK-Regular.ttc'
    provenance = Path(root) / 'assets/fonts/FONT_PROVENANCE.json'
    if portable.is_file():
        expected = next(item['sha256'] for item in load(provenance)['files'] if item['path'].endswith(portable.name))
        if sha(portable) != expected:
            raise ValueError('Portable Korean font hash mismatch')
    candidates = [portable, Path('C:/Windows/Fonts/malgun.ttf')]
    candidates.extend(Path(path) for path in font_manager.findSystemFonts()
                      if any(term in path.lower() for term in ('notosanscjk', 'notosanskr', 'nanum', 'malgun')))
    for path in candidates:
        if path.is_file():
            font_manager.fontManager.addfont(str(path))
            name = font_manager.FontProperties(fname=str(path)).get_name()
            plt.rcParams.update({'font.family': name, 'axes.unicode_minus': False, 'font.size': 10})
            return {'path': str(path), 'sha256': sha(path), 'family': name}
    raise RuntimeError('A Korean font is required; do not publish missing-glyph figures')


def pointer(value, path):
    for component in path.strip('/').split('/') if path else []:
        value = value[int(component)] if isinstance(value, list) else value[component.replace('~1', '/').replace('~0', '~')]
    return value


def render(root, request_path, output):
    root, request_path, output = Path(root).resolve(), Path(request_path).resolve(), Path(output).resolve()
    if not request_path.is_relative_to(root) or not output.is_relative_to(root) or output.exists():
        raise ValueError('Use a request inside the new root and a new output directory')
    request = load(request_path)
    if root.name != '20261115_orbit_constellation_search':
        raise ValueError('Only the new constellation study may receive output')
    used = {}

    def checked(spec):
        path = (request_path.parent / spec['path']).resolve()
        if not path.is_relative_to(root):
            raise ValueError('Figure inputs must be returned to the new root')
        digest = sha(path)
        if digest != spec['sha256']:
            raise ValueError('Figure source hash mismatch: ' + str(path))
        used[path.relative_to(root).as_posix()] = digest
        return path

    cases = []
    for item in request['cases']:
        source = load(checked(item['statistics']))
        statistics = pointer(source, item['statistics'].get('json_pointer', ''))
        annual = statistics['year']
        if annual['candidate_class'] != item['candidate_class']:
            raise ValueError('Figure candidate class mismatch')
        cases.append(dict(item, statistics=statistics))
    if not cases or cases[0]['role'] != 'original' or len({case['case_id'] for case in cases}) != len(cases):
        raise ValueError('Original first and unique explicitly classified cases required')
    years = {case['statistics']['year']['period']['calendar_year'] for case in cases}
    sets = {case['statistics']['year']['site_set'] for case in cases}
    if len(years) != 1 or len(sets) != 1:
        raise ValueError('Do not mix year or site set in comparison figures')
    year = next(iter(years))
    site_count = cases[0]['statistics']['year']['site_count']
    font = korean_font(root)
    output.mkdir(parents=True)
    footer = f'{year}년 KST · 재구성 {site_count}개 점 표적 · 맑음 가정 · 기하학적 기회'
    footer += '\n분류: ' + ' / '.join(case['label_ko'] + ' [' + case['candidate_class'] + ']' for case in cases)
    artifacts = []

    def finish(figure, filename, context=footer):
        figure.text(.01, .008, context, fontsize=8, color='#444444')
        figure.tight_layout(rect=(0, .09, 1, .99))
        path = output / filename
        figure.savefig(path, dpi=180, bbox_inches='tight')
        plt.close(figure)
        artifacts.append({'path': filename, 'sha256': sha(path)})

    fig, axes = plt.subplots(2, 1, figsize=(11, 8), sharex=True)
    for axis, tier, title in zip(axes, ('any', '50_percent'), ('한 지점 이상 포함 통과', '절반 이상 고유 지점 포함 통과')):
        for case in cases:
            values = [case['statistics'][f'm_{month:02d}']['tiers'][tier]['passes']['per_day'] for month in range(1, 13)]
            annual = case['statistics']['year']
            count = annual['tiers'][tier]['passes']['count']
            days = annual['period']['normalization_days']
            axis.plot(range(1, 13), values, marker='o', label=f"{case['label_ko']} [{case['candidate_class']}] · {count:,}회/{days:g}일")
        axis.set_ylabel('통과 수 / 일')
        axis.set_title(title)
        axis.grid(alpha=.25)
        axis.legend(fontsize=8)
    axes[-1].set_xticks(range(1, 13))
    axes[-1].set_xlabel('월')
    finish(fig, '01_monthly_passes.png', footer + '\n절반 포함: 통과 전체에서 누적한 고유 표적 수 ≥ ceil(전체의 50%) · 순간 시야 범위가 아님')

    fig, axis = plt.subplots(figsize=(12, 6))
    width = .8 / len(cases)
    for index, case in enumerate(cases):
        histogram = case['statistics']['year']['tiers']['any']['passes']['daily_histogram']
        values = [histogram[str(key)]['count'] for key in range(5)]
        bars = axis.bar(np.arange(5) - .4 + width * (index + .5), values, width, label=case['label_ko'])
        for bar, key in zip(bars, range(5)):
            record = histogram[str(key)]
            axis.annotate(f"{record['count']}/{record['denominator']}\n({record['percent']:.1f}%)",
                (bar.get_x() + bar.get_width()/2, bar.get_height()), ha='center', va='bottom', fontsize=7, rotation=90 if len(cases) > 3 else 0)
    axis.set_xticks(range(5), ['0회', '1회', '2회', '3회', '4회 이상'])
    axis.set_ylabel('해당 KST 날짜 수')
    axis.set_title('일별 통과 횟수 분포: 위성별 통과의 군집 합계')
    axis.legend(fontsize=8)
    axis.margins(y=.32)
    finish(fig, '02_daily_pass_histogram.png')

    fig, axes = plt.subplots(1, 3, figsize=(13, 5))
    for axis, field, title in zip(axes, ('median_s', 'p90_s', 'maximum_s'), ('중앙 대기시간', '90백분위 대기시간', '최대 대기시간')):
        for index, case in enumerate(cases):
            latency = case['statistics']['year']['latency']['pooled_equal_site_uniform_time']
            value = latency[field]
            if value is None:
                axis.text(index, 0, '우측 검열\n확정 불가', ha='center', va='bottom', fontsize=8)
            else:
                axis.bar(index, value/3600.)
                axis.text(index, value/3600., f'{value/3600.:.2f}시간', ha='center', va='bottom', fontsize=8)
        axis.set_title(title)
        axis.set_ylabel('시간')
        axis.set_xticks(range(len(cases)), [case['label_ko'] for case in cases], rotation=30, ha='right')
        axis.margins(y=.18)
    finish(fig, '03_uniform_time_latency.png', footer + ' · 균등 연속 도착→각 지점의 다음 P 시작 · 활성 창에도 다음 시작까지 대기')

    bound_path = checked(request['winter_bound'])
    with bound_path.open(encoding='utf-8-sig', newline='') as stream:
        bounds = [row for row in csv.DictReader(stream) if row['site_set'] == request.get('bound_site_set', 'K63')
                  and row['tier'] == request.get('bound_tier', 'any') and int(row['month']) in (11, 12, 1)]
    lookup = {int(row['month']): row for row in bounds}
    if set(lookup) != {11, 12, 1}:
        raise ValueError('Exact winter bound rows not found')
    fig, axis = plt.subplots(figsize=(11, 6))
    width = .8 / (len(cases) + 1)
    months = (11, 12, 1)
    values = [float(lookup[month]['proved_loose_upper_per_day']) for month in months]
    axis.bar(np.arange(3) - .4 + width/2, values, width, label='태양만의 매우 느슨한 증명 상한', color='#b5b5b5')
    for index, case in enumerate(cases):
        achieved = [case['statistics'][f'm_{month:02d}']['tiers']['any']['passes']['per_day'] for month in months]
        axis.bar(np.arange(3) - .4 + width*(index + 1.5), achieved, width, label=case['label_ko'])
    axis.set_xticks(range(3), ['11월', '12월', '1월'])
    axis.set_yscale('log')
    axis.set_ylabel('통과 / 일 (로그 축)')
    axis.set_title('겨울 달성값과 태양 상한: 상한과의 차이는 회복 가능한 설계 여유가 아님')
    axis.legend(fontsize=8)
    finish(fig, '04_winter_bound_vs_achieved.png', footer + ' · 태양 상한은 궤도·지향·응시 제약을 완화한 천장')

    guard_fields = request['guard_fields']
    guard_cases = [case for case in cases if case.get('guards')]
    if not guard_fields or not guard_cases:
        raise ValueError('Explicit guard comparison sources are required')
    fig, axes = plt.subplots((len(guard_fields)+2)//3, 3, figsize=(14, 4*((len(guard_fields)+2)//3)), squeeze=False)
    for axis, field in zip(axes.flat, guard_fields):
        for index, case in enumerate(guard_cases):
            spec = case['guards'][field['id']]
            value = pointer(load(checked(spec)), spec['json_pointer'])
            if value is None:
                axis.text(index, 0, '미확인', ha='center', fontsize=8)
            else:
                numeric = float(value) * field.get('scale', 1.)
                axis.bar(index, numeric)
                label = f'{numeric:,.0f}' if numeric.is_integer() else f'{numeric:.3f}'
                axis.text(index, numeric, label, ha='center', va='bottom', fontsize=8)
        if field.get('threshold') is not None:
            axis.axhline(field['threshold'], color='crimson', linestyle='--', label=field.get('threshold_label_ko', '동결 가드'))
            axis.legend(fontsize=8)
        axis.set_title(field['label_ko'])
        axis.set_ylabel(field['unit_ko'])
        axis.set_xticks(range(len(guard_cases)), [case['label_ko'] for case in guard_cases], rotation=30, ha='right')
        axis.margins(y=.2)
    for axis in list(axes.flat)[len(guard_fields):]:
        axis.set_visible(False)
    guard_footer = footer.split('\n분류: ')[0] + '\n분류: ' + ' / '.join(
        case['label_ko'] + ' [' + case['candidate_class'] + ']' for case in guard_cases)
    finish(fig, '05_guard_comparison.png', guard_footer + ' · 공통 가드의 실제 수치 · 하드웨어 성능 인증 아님')

    provenance = {'status': 'completed', 'request_sha256': sha(request_path),
        'generator_sha256': sha(__file__), 'font': font, 'input_files': used,
        'figures': artifacts, 'case_classes': {case['case_id']: case['candidate_class'] for case in cases},
        'limitations': ['Only completed explicitly hashed input values are plotted.',
            'Best SSO and finalists are selected by a separate frozen analysis; this tool performs no selection.',
            'Latency quantiles are not averaged across sites; saved pooled exact-time quantiles are used.',
            'Winter solar ceiling is deliberately loose, not a reachable optimum or recoverable performance margin.']}
    (output/'FIGURE_PROVENANCE.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    (output/'FIGURE_REQUEST.json').write_bytes(request_path.read_bytes())
    return provenance


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    result = render(args.root, args.input, args.output)
    print(json.dumps({'status': result['status'], 'figures': len(result['figures'])}))
