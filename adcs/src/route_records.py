"""후보 루트 기록을 표로 만든다 — 발표·검증용 (2026-11-17, 전력·스케줄링: 여수환)

PassOptimizer(record_top=N)가 계획할 때마다 남긴 기록(trace['route_records'])을
발표 자료에 넣을 표(Markdown)와 JSON으로 바꾼다.

**실제 운영(위성 탑재 비행 소프트웨어)에는 이 파일을 넣지 않는다.**
위성은 루트 하나만 고르면 되고, "가능한 루트 중에서 이걸 골랐다"는 표는
지상에서 시뮬레이션으로 보여줄 때만 필요하다. 설명: docs/ROUTE_RECORDS.md
"""
from __future__ import annotations

import json
from pathlib import Path

MODE_KO = {'quantification': '정밀', 'inspection': '신속'}
REASON_KO = {
    'no time left in window': '관측창 시간 부족',
    'wheel momentum': '휠 운동량 한계',
    'star tracker sun/earth avoidance': '별추적기 태양·지구 회피',
    'battery': '배터리 부족',
    'cloud': '구름',
    'over max_targets': '후보 수 제한 초과',
}


def _name(fid, names):
    return (names or {}).get(fid, fid)


def _reason(r):
    return REASON_KO.get(r, r)


def lost_text(row):
    if row['chosen']:
        return '—'
    if row['lost_at_tier'] == 0:
        return '모든 기준 동률 (먼저 찾은 루트를 고름)'
    return f"{row['lost_at_tier']}단계({row['lost_at']})에서 짐"


def route_rows(record, names=None):
    """기록 하나 → 표의 행 목록 (상위 루트, 고른 루트 포함)."""
    rows = []
    for r in record['top_routes']:
        route = ' → '.join(f"{_name(l['target'], names)}({MODE_KO.get(l['mode'], l['mode'])})" for l in r['legs'])
        rows.append({'순위': r['rank'], '루트': route, '결과': '선택' if r['chosen'] else '가능',
                     '정밀 개수': r['n_quantification'], '점수 합': r['total_value'],
                     '최소 여유 [s]': r['min_slack_s'], '총 회전각 [°]': r['total_slew_deg'], '탈락 이유': lost_text(r)})
    return rows


def to_markdown(record, names=None, title=None):
    """기록 하나 → Markdown (발표용 표)."""
    out = [f"### {title or '계획 시각 ' + str(record['t']) + ' s'}", '']
    out.append('후보 표적: ' + ', '.join(_name(x, names) for x in record['candidates']))
    if record['excluded_targets']:
        out.append('처음부터 뺀 표적: ' + ', '.join(f"{_name(x['target'], names)}({_reason(x['reason'])})"
                                             for x in record['excluded_targets']))
    out.append(f"조건을 모두 지킨 루트 {record['n_feasible_routes']}개 / 조건에 걸려 버린 루트 {record['n_rejected_routes']}개")
    out.append('')
    rows = route_rows(record, names)
    if rows:
        cols = list(rows[0])
        out.append('| ' + ' | '.join(cols) + ' |')
        out.append('|' + '---|'*len(cols))
        for r in rows:
            out.append('| ' + ' | '.join(str(r[c]) for c in cols) + ' |')
        out.append('')
    if record['rejected_by_reason']:
        out.append('조건에 걸려 버린 루트 (이유별 개수, 예시)')
        out.append('')
        for reason, r in sorted(record['rejected_by_reason'].items(), key=lambda kv: -kv[1]['count']):
            ex = '; '.join(' → '.join(_name(x, names) for x in e) for e in r['examples'])
            out.append(f"- {_reason(reason)}: {r['count']}개 (예: {ex})")
        out.append('')
    return '\n'.join(out)


def write_records(records, out_dir, names=None):
    """통과 하나의 기록 전체 → out_dir/route_records.json, route_records.md.
    첫 기록이 통과 전체 계획, 그 뒤는 표적 하나가 끝날 때마다 다시 계획한 것."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out/'route_records.json').write_text(json.dumps(records, indent=1, ensure_ascii=False, default=float), encoding='utf-8')
    md = ['# 후보 루트 기록 (발표·검증용, 실제 운영에서는 쓰지 않음)', '']
    for i, rec in enumerate(records, 1):
        md.append(to_markdown(rec, names, title=f"{i}번째 계획 (시각 {rec['t']} s)" + (' — 통과 전체 계획' if i == 1 else ' — 다시 계획')))
    (out/'route_records.md').write_text('\n'.join(md), encoding='utf-8')
    return out/'route_records.json', out/'route_records.md'
