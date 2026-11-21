"""Korean single-panel timeline of one pass for the presentation (from continuous_pass summary)."""
import json, sys, matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
plt.rcParams['font.family'] = 'Noto Sans CJK JP'   # includes Korean glyphs
src = sys.argv[1] if len(sys.argv) > 1 else 'outputs/continuous_pass_500km_20261115/summary.json'
dst = sys.argv[2] if len(sys.argv) > 2 else 'pass_timeline.png'
d = json.load(open(src)); t0 = d['pass_span_s'][0]
name = {'syn-incheon-landfill': '인천 (매립지)', 'syn-pyeongtaek-lng': '평택 (LNG)', 'syn-samcheok-lng': '삼척 (LNG)',
        'syn-daegu-landfill': '대구 (매립지)', 'syn-tongyeong-lng': '통영 (LNG)'}
win = {t['id']: [x-t0 for x in t['window_s']] for t in d['targets']}
ev = d['runs']['stare_10s']['events']
order = ['syn-pyeongtaek-lng', 'syn-incheon-landfill', 'syn-tongyeong-lng', 'syn-daegu-landfill', 'syn-samcheok-lng']
ink, ink2, surf = '#0b0b0b', '#52514e', '#ffffff'
cw, cs, cst = '#e4e3df', '#eb6834', '#2a78d6'
fig, ax = plt.subplots(figsize=(8.6, 4.2), facecolor=surf); ax.set_facecolor(surf)
X0 = 85
for i, tg in enumerate(order):
    y = len(order)-1-i
    a, b = win[tg]; ax.barh(y, b-a, left=a, height=.62, color=cw, edgecolor=surf, lw=2)
    sel = next((e for e in ev if e['event'] == 'select' and e['target'] == tg), None)
    st = next((e for e in ev if e['event'] == 'settled' and e['target'] == tg), None)
    ob = next((e for e in ev if e['event'] == 'observed' and e['target'] == tg), None)
    if sel and st:
        s0 = max(sel['t']-t0, X0); s1 = st['t']-t0
        ax.barh(y, s1-s0, left=s0, height=.30, color=cs, edgecolor=surf, lw=1)
        ax.text(s0+(s1-s0)/2, y+.30, f"{sel['slew_angle_deg']:.0f}° 기동", ha='center', va='bottom', fontsize=12.5, color=ink2)
    if ob:
        ax.barh(y, 10, left=ob['stare_start']-t0, height=.30, color=cst, edgecolor=surf, lw=1)
        ax.text(ob['stare_end']-t0+1.2, y, f"촬영 {'①②③④'[order.index(tg)]}", va='center', fontsize=13.5, color=ink, fontweight='bold')
    if tg == 'syn-samcheok-lng':
        ax.text(b+1.5, y, '시간 부족 → 건너뜀', va='center', fontsize=12.5, color=ink2)
ax.set_yticks(range(len(order)), [name[t] for t in reversed(order)], fontsize=13.5, color=ink)
ax.set_xlim(X0, 240); ax.set_xlabel('통과 시작 후 시간 [초]', fontsize=13.5, color=ink2)
for s in ('top', 'right', 'left'):
    ax.spines[s].set_visible(False)
ax.tick_params(axis='y', length=0); ax.tick_params(axis='x', colors=ink2, labelsize=12.5)
ax.grid(axis='x', alpha=.25)
ax.legend(handles=[Patch(color=cw, label='보이는 시간'), Patch(color=cs, label='자세 돌리기 (최대 2°/s)'), Patch(color=cst, label='응시 촬영 10초')],
          frameon=False, fontsize=12.5, loc='upper center', bbox_to_anchor=(.5, 1.16), ncol=3)
fig.tight_layout(); fig.savefig(dst, dpi=220, facecolor=surf)
