"""Korean, single-message presentation figures from scripts/slide_data.py traces and study summaries.

Usage (from adcs/):  python scripts/slide_figures.py <data dir> <out dir>
"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

plt.rcParams['font.family'] = 'Noto Sans CJK JP'   # carries Korean glyphs
INK, INK2, GRID, SURF = '#14213D', '#52514e', '#e4e3df', '#FFFFFF'
BLUE, ORANGE, GRAY = '#2a78d6', '#eb6834', '#a3a29e'
data = Path(sys.argv[1]); out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
STUDY = Path('outputs')


def base(w=8.0, h=5.2):
    fig, ax = plt.subplots(figsize=(w, h), facecolor=SURF)
    ax.set_facecolor(SURF)
    for s in ('top', 'right'):
        ax.spines[s].set_visible(False)
    for s in ('left', 'bottom'):
        ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=15)
    ax.grid(color=GRID, lw=1); ax.set_axisbelow(True)
    return fig, ax


def save(fig, name):
    fig.tight_layout(); fig.savefig(out/name, dpi=200, facecolor=SURF); plt.close(fig)


# 1) B-dot detumbling
b = np.load(data/'bdot.npz'); t = b['t_orbits']; R = b['rate_deg_s']
fig, ax = base()
for r in R:
    ax.plot(t, r, color=GRAY, lw=1, alpha=.55)
ax.plot(t, np.median(R, axis=0), color=BLUE, lw=3, label='중앙값')
ax.plot([], [], color=GRAY, lw=1.5, label='무작위 시작 12회')
ax.axhline(0.2, color=ORANGE, lw=2, ls='--', label='목표 0.2°/s')
ax.set_yscale('log'); ax.set_ylim(0.05, 15); ax.set_xlim(0, 3)
ax.set_yticks([0.1, 0.2, 0.5, 1, 2, 5, 10], ['0.1', '0.2', '0.5', '1', '2', '5', '10'])
ax.set_xlabel('분리 후 궤도 바퀴 수', fontsize=17, color=INK2); ax.set_ylabel('회전 속도 [°/s]', fontsize=17, color=INK2)
ax.legend(frameon=False, fontsize=15, loc='upper right')
tmax = max(float(t[np.argmax(r < 0.2)]) for r in R)
ax.annotate(f'모두 {tmax:.1f}바퀴 안에\n0.2°/s 아래', xy=(tmax, 0.2), xytext=(1.95, 1.6), fontsize=17, color=INK,
            arrowprops=dict(arrowstyle='->', color=INK2))
save(fig, 'fig_bdot.png')

# 2) Safe mode sun acquisition
s = np.load(data/'safe.npz'); ts = s['t_s']/60; A = s['angle_deg']
fig, ax = base()
for a in A:
    ax.plot(ts, a, color=BLUE, lw=1.2, alpha=.45)
ax.plot([], [], color=BLUE, lw=2, label='무작위 시작 20회')
ax.axhline(10, color=ORANGE, lw=2, ls='--', label='정렬 기준 10°')
ax.set_xlim(0, 95); ax.set_ylim(0, 180)
ax.set_xlabel('안전 모드 진입 후 시간 [분]', fontsize=17, color=INK2)
ax.set_ylabel('태양전지판과 태양 사이 각도 [°]', fontsize=17, color=INK2)
ax.legend(frameon=False, fontsize=15, loc='upper right')
ax.text(42, 70, '그림자(식) 구간에서는 기다렸다가\n햇빛이 들면 135초 안에 정렬', fontsize=17, color=INK)
save(fig, 'fig_safe.png')

# 3) Stare: required body rate
st = np.load(data/'stare.npz')
fig, ax = base()
for i, (col, lab) in enumerate(((BLUE, '관측 1'), (ORANGE, '관측 2'))):
    ax.plot(st[f'rate_t{i}'], st[f'rate{i}'], color=col, lw=3, label=lab)
ax.axhline(1.1, color=INK, lw=2, ls='--', label='목표 한계 1.1°/s')
pk = max(float(st['rate0'].max()), float(st['rate1'].max()))
ax.axhline(pk*1.15, color=GRAY, lw=1.5, ls=':', label=f'여유 15% 포함 {pk*1.15:.2f}°/s')
ax.set_ylim(0, 1.3); ax.set_xlim(0, 80)
ax.set_xlabel('응시 시작 후 시간 [초]', fontsize=17, color=INK2); ax.set_ylabel('필요한 회전 속도 [°/s]', fontsize=17, color=INK2)
ax.legend(frameon=False, fontsize=15, loc='lower center', ncol=2)
save(fig, 'fig_stare_rate.png')

# 4) Stare: pointing error
fig, ax = base()
for i, col in ((0, BLUE), (1, ORANGE)):
    P = st[f'point{i}']; tt = st[f't{i}']
    for j, p in enumerate(P):
        ax.plot(tt, p, color=col, lw=1.3, alpha=.6, label=(f'관측 {i+1} (5회)' if j == 0 else None))
ax.axhline(10, color=INK, lw=2, ls='--', label='목표 10″ = 지상 화소 1개')
ax.set_ylim(0, 25); ax.set_xlim(0, 80)
ax.set_xlabel('응시 시작 후 시간 [초]', fontsize=17, color=INK2); ax.set_ylabel('지향 오차 [초각, ″]', fontsize=17, color=INK2)
ax.legend(frameon=False, fontsize=15, loc='upper right')
save(fig, 'fig_stare_error.png')

# 5) Selection rule: wheel saturation with stored momentum
sel = json.loads((STUDY/'selection_checks_500km_20261115/summary.json').read_text())['scenarios']
loads = [k.split('_')[2].replace('nms', '') for k in sel if k.startswith('wheel_loaded') and k.endswith('_off')]
off = [sel[f'wheel_loaded_{l}nms_checks_off']['saturated_fraction']*100 for l in loads]
on = [sel[f'wheel_loaded_{l}nms_checks_on']['saturated_fraction']*100 for l in loads]
miss_off = [len(sel[f'wheel_loaded_{l}nms_checks_off']['missed']) for l in loads]
fig, ax = base(6.4, 4.6)
x = np.arange(len(loads)); w = .36
ax.bar(x-w/2, off, w, color=GRAY, edgecolor=SURF, lw=2, label='규칙 없음')
ax.bar(x+w/2, on, w, color=BLUE, edgecolor=SURF, lw=2, label='규칙 있음')
for xi, v, m in zip(x-w/2, off, miss_off):
    ax.text(xi, v+1, f'{v:.0f}%' + ('\n자세 놓침' if m else ''), ha='center', fontsize=14, color=INK)
for xi, v in zip(x+w/2, on):
    ax.text(xi, v+1, f'{v:.0f}%', ha='center', fontsize=14, color=INK)
ax.set_xticks(x, [f'{l} N·m·s' for l in loads], fontsize=15)
ax.set_xlabel('통과 전 휠에 쌓여 있던 회전량', fontsize=17, color=INK2)
ax.set_ylabel('휠 포화 시간 [%]', fontsize=17, color=INK2); ax.set_ylim(0, 55)
ax.legend(frameon=False, fontsize=15, loc='upper left')
save(fig, 'fig_rule.png')

# 6) Wheel failure: pointing RMS
wf = json.loads((STUDY/'wheel_failure_500km_20261115/summary.json').read_text())['stare_mekf']['results']
cases = [('nominal', '정상\n(휠 4기)'), ('fail_w2', '1기 고장\n감지 후 3기'), ('undetected_w2', '1기 고장\n감지 못함')]
fig, ax = base(6.4, 4.6)
x = np.arange(len(cases)); w = .36
for j, (o, col, lab) in enumerate((('obs_001', BLUE, '관측 1'), ('obs_002', ORANGE, '관측 2'))):
    v = [wf[c][o]['pointing_rms_arcsec'] for c, _ in cases]
    ax.bar(x+(j-.5)*w, v, w, color=col, edgecolor=SURF, lw=2, label=lab)
    for xi, vi in zip(x+(j-.5)*w, v):
        ax.text(xi, vi+.6, f'{vi:.1f}″', ha='center', fontsize=14, color=INK)
ax.set_xticks(x, [l for _, l in cases], fontsize=15)
ax.set_ylabel('지향 오차 RMS [″]', fontsize=17, color=INK2); ax.set_ylim(0, 38)
ax.legend(frameon=False, fontsize=15, loc='upper left')
save(fig, 'fig_wheelfail.png')

# 7) Null-space management vs friction
n = np.load(data/'nullspace.npz')
fig, ax = base(6.4, 4.6)
ax.plot(n['friction_t'], n['friction_err'], color=ORANGE, lw=3, label='마찰 · 관리 없음')
ax.plot(n['friction_null_t'], n['friction_null_err'], color=BLUE, lw=3, label='마찰 · 영공간 관리')
ax.set_xlim(0, float(n['friction_t'][-1])); ax.set_ylim(0, 110)
ax.set_xlabel('응시 시작 후 시간 [초]', fontsize=17, color=INK2); ax.set_ylabel('지향 오차 [″]', fontsize=17, color=INK2)
ax.legend(frameon=False, fontsize=15, loc='center right')
fr = float(np.sqrt(np.mean(n['friction_err']**2))); nl = float(np.sqrt(np.mean(n['friction_null_err']**2)))
ax.text(20, fr+5, f'평균 {fr:.0f}″', fontsize=17, color=ORANGE, fontweight='bold')
ax.text(20, nl+8, f'평균 {nl:.1f}″ (마찰 없을 때와 같음)', fontsize=17, color=BLUE, fontweight='bold')
save(fig, 'fig_nullspace.png')
print('ok', sorted(p.name for p in out.glob('fig_*.png')))
