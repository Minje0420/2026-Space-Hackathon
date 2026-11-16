"""구름 AI(OmniCloudMask) 실제 연결 (2026-11-16, 여수환)

하는 일
  1) 표적마다 Sentinel-2 L2A 영상을 받는다 (AWS Earth Search, 무료·로그인 없음)
     - '맑은 날' 장면 1개(장면 운량 < 5%)와 '흐린 날' 장면 1개(30~80%)
     - 표적 중심 12 km x 12 km, Red(B04)·Green(B03)·NIR(B08) 10 m + 참고용 SCL(Sentinel-2 자체 구름 분류)
  2) OmniCloudMask로 화소별 구름 판단 → 50 m로 줄여 판단(탑재 컴퓨터와 같은 방식) → 표적 운량
  3) Sentinel-2 자체 구름 분류(SCL)와 비교 → AI가 맞게 보는지 확인
  4) 흐린 날 운량을 스케줄러에 넣어 한 통과를 돌린다 (업링크 운량으로 사용)

실행 (인터넷 되는 컴퓨터, adcs/ 폴더에서)
    pip install omnicloudmask pystac-client matplotlib astropy
    python -m scripts.run_cloud_ai --output outputs/cloud_ai_NEW --model-dir models/omnicloudmask
  처음 실행 때 모델 파일(약 60 MB)을 --model-dir에 내려받는다. 이 폴더가 나중에 비행 소프트웨어에 넣을 모델이다.
  인터넷 없이 흐름만 확인: --fake (가짜 영상 + 가짜 모델)
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cloud_ocm import OmniCloudJudge, roi_fractions  # noqa: E402

STAC = 'https://earth-search.aws.element84.com/v1'
SHORT = {'syn-incheon-landfill': '인천', 'syn-pyeongtaek-lng': '평택', 'syn-samcheok-lng': '삼척',
         'syn-tongyeong-lng': '통영', 'syn-jeju-lng': '제주', 'syn-daegu-landfill': '대구'}
SCL_THICK, SCL_THIN, SCL_SHADOW = (8, 9), (10,), (3,)


# --------------------------------------------------------------------------- 영상 받기
def search_scene(lat, lon, dates, cloud_lo, cloud_hi):
    from pystac_client import Client
    cat = Client.open(STAC)
    s = cat.search(collections=['sentinel-2-l2a'], intersects={'type': 'Point', 'coordinates': [lon, lat]},
                   datetime=dates, query={'eo:cloud_cover': {'gte': cloud_lo, 'lte': cloud_hi}},
                   sortby=[{'field': 'properties.datetime', 'direction': 'desc'}], max_items=20)
    items = list(s.items())
    return items[0] if items else None


def read_window(item, lat, lon, half_m=6000.0):
    """표적 중심 정사각형을 10 m 격자로 읽는다. 반환 (rgnir[3,H,W] 반사도, scl[H,W], 표적 화소)."""
    import rasterio
    from rasterio.warp import transform
    from rasterio.windows import from_bounds
    bands = {}
    for key in ('red', 'green', 'nir', 'scl'):
        href = item.assets[key].href
        with rasterio.open(href) as ds:
            x, y = transform('EPSG:4326', ds.crs, [lon], [lat])
            win = from_bounds(x[0]-half_m, y[0]-half_m, x[0]+half_m, y[0]+half_m, ds.transform)
            out_px = int(round(2*half_m/10.0))
            arr = ds.read(1, window=win, out_shape=(out_px, out_px), boundless=True, fill_value=0,
                          resampling=rasterio.enums.Resampling.nearest)
            bands[key] = arr
    p = item.properties
    offset = 0.0
    if str(p.get('s2:processing_baseline', '0')) >= '04.00' and not p.get('earthsearch:boa_offset_applied', False):
        offset = -1000.0
    rg = np.stack([bands['red'], bands['green'], bands['nir']]).astype(np.float32)
    valid = rg > 0
    rg = np.where(valid, np.clip((rg+offset)/10000.0, 1e-4, None), 0.0).astype(np.float32)
    n = rg.shape[-1]
    return rg, bands['scl'], (n//2, n//2)


def scl_fraction(scl, center_rc, half_m=6000.0, gsd=10.0):
    m = np.zeros_like(scl, dtype=np.uint8)
    m[np.isin(scl, SCL_THICK)] = 1; m[np.isin(scl, SCL_THIN)] = 2; m[np.isin(scl, SCL_SHADOW)] = 3
    f = roi_fractions(m, center_rc, gsd, half_m)
    f['cloud_fraction'] = f['thick']+f['thin']
    return f


# --------------------------------------------------------------------------- 가짜 모드 (인터넷 없이 흐름 확인)
def fake_scene(kind, seed):
    rng = np.random.default_rng(seed)
    n = 1200
    img = (rng.random((3, n, n))*0.05+0.05).astype(np.float32)
    scl = np.full((n, n), 4, np.uint8)
    if kind == 'cloudy':
        cut = int(n*rng.uniform(0.2, 0.8))
        img[:, :, cut:] = 0.7; scl[:, cut:] = 9
    return img, scl, (n//2, n//2)


def fake_predict(img):
    m = np.zeros(img.shape[1:], np.uint8); m[img[2] > 0.5] = 1
    return m[None]


# --------------------------------------------------------------------------- 그림
def save_png(path, rgnir, mask, title):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    rgb = np.stack([rgnir[0], rgnir[1], rgnir[1]*0.6+rgnir[0]*0.4], -1)
    rgb = np.clip(rgb/np.percentile(rgb[rgb > 0], 98) if (rgb > 0).any() else rgb, 0, 1)
    fig, ax = plt.subplots(1, 2, figsize=(8, 4))
    ax[0].imshow(rgb); ax[0].set_title('image (R, G)', fontsize=9)
    ax[1].imshow(np.asarray(mask)[0] if np.ndim(mask) == 3 else mask, cmap=ListedColormap(['#2a2a2a', 'white', '#9ecbff', '#7a5a2a']),
                 vmin=0, vmax=3, interpolation='nearest')
    ax[1].set_title('OmniCloudMask: black clear / white thick / blue thin / brown shadow', fontsize=8)
    for a in ax:
        a.set_xticks([]); a.set_yticks([])
    fig.suptitle(title, fontsize=10); fig.tight_layout(); fig.savefig(path, dpi=110); plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--request', default='examples/continuous_pass/orbit_request.json')
    ap.add_argument('--dates', default='2025-03-01/2025-10-31')
    ap.add_argument('--model-dir', default='models/omnicloudmask')
    ap.add_argument('--judge-gsd', type=float, default=50.0)
    ap.add_argument('--device', default='cpu')
    ap.add_argument('--fake', action='store_true', help='인터넷 없이 가짜 영상·가짜 모델로 흐름만 확인')
    ap.add_argument('--no-scheduler', action='store_true')
    a = ap.parse_args(argv)
    out = Path(a.output); out.mkdir(parents=True, exist_ok=False)
    req = json.loads(Path(a.request).read_text(encoding='utf-8'))
    facs = [f for f in req['mission']['facilities'] if f['facility_id'] in SHORT]
    if a.fake:
        judge = OmniCloudJudge(fake_predict, judge_gsd_m=a.judge_gsd)
    else:
        Path(a.model_dir).mkdir(parents=True, exist_ok=True)
        judge = OmniCloudJudge(judge_gsd_m=a.judge_gsd, model_dir=a.model_dir, device=a.device)
    res = {'mode': 'fake' if a.fake else 'real', 'judge_gsd_m': a.judge_gsd, 'dates': a.dates, 'scenes': {}}
    for kind, (lo, hi) in (('clear', (0, 5)), ('cloudy', (30, 80))):
        res['scenes'][kind] = {}
        for i, f in enumerate(facs):
            fid = f['facility_id']
            if a.fake:
                rg, scl, rc = fake_scene(kind, i); meta = {'item_id': f'fake-{kind}-{i}'}
            else:
                item = search_scene(f['latitude_deg'], f['longitude_deg'], a.dates, lo, hi)
                if item is None:
                    res['scenes'][kind][fid] = {'error': 'no scene found'}; print(kind, fid, 'no scene'); continue
                rg, scl, rc = read_window(item, f['latitude_deg'], f['longitude_deg'])
                meta = {'item_id': item.id, 'datetime': item.properties.get('datetime'),
                        'scene_cloud_cover_pct': item.properties.get('eo:cloud_cover')}
            t0 = time.time()
            r = judge.judge(rg, 10.0, rc)
            dt = time.time()-t0
            # 그림용 마스크(판단 해상도)
            from src.cloud_ocm import downsample
            small, _ = downsample(rg, 10.0, a.judge_gsd)
            mask = judge.predict(small)
            ref = scl_fraction(scl, rc)
            row = {**meta, 'ocm_cloud_fraction': round(r['cloud_fraction'], 3), 'ocm_thick': round(r['thick'], 3),
                   'ocm_thin': round(r['thin'], 3), 'ocm_shadow': round(r['shadow'], 3),
                   'scl_cloud_fraction': round(ref['cloud_fraction'], 3), 'inference_s': round(dt, 2),
                   'decision_ocm': 'skip' if r['cloud_fraction'] > 0.5 else 'shoot',
                   'decision_scl': 'skip' if ref['cloud_fraction'] > 0.5 else 'shoot'}
            res['scenes'][kind][fid] = row
            save_png(out/f'{kind}_{fid}.png', rg, mask, f"{SHORT[fid]} {kind}: OCM {row['ocm_cloud_fraction']:.2f} / SCL {row['scl_cloud_fraction']:.2f}")
            print(kind, SHORT[fid], row, flush=True)
    rows = [r for k in res['scenes'].values() for r in k.values() if 'ocm_cloud_fraction' in r]
    if rows:
        o = np.array([r['ocm_cloud_fraction'] for r in rows]); s = np.array([r['scl_cloud_fraction'] for r in rows])
        res['agreement'] = {'scenes': len(rows), 'mean_abs_diff': float(np.mean(np.abs(o-s))),
                            'same_decision': int(sum(r['decision_ocm'] == r['decision_scl'] for r in rows)),
                            'mean_inference_s': float(np.mean([r['inference_s'] for r in rows]))}
        print('agreement', res['agreement'])
    # 흐린 날 운량을 업링크 운량으로 넣어 스케줄러 한 통과
    if not a.no_scheduler:
        clouds = {fid: r['ocm_cloud_fraction'] for fid, r in res['scenes']['cloudy'].items() if 'ocm_cloud_fraction' in r}
        res['scheduler_input_clouds'] = clouds
        from scripts import run_onboard_scheduler as R
        sargs = argparse.Namespace(orbit_dir='../outputs/continuous_pass_orbit_500km_20261115', request=a.request,
                                   adcs_request='../outputs/design_500km_proposal/requests/adcs.json', satellite='sat-A', lead_s=90.0,
                                   max_slew_rate=2.0, wheel_margin=0.9, nullspace=True, priority=[], pass_start=18667)
        ctx = R.pass_setup(sargs, 18667)
        for name, cl in (('clear_day', {}), ('cloudy_day_ocm', clouds)):
            rep, _, _ = R.one(sargs, ctx, table=R.ground_table(), clouds=cl, pass_id=f'sat-A@18667 {name}')
            res[f'scheduler_{name}'] = {'observed': [o['facility_id'] for o in rep['observed']], 'not_observed': rep['not_observed']}
            print('scheduler', name, R.line(rep), flush=True)
    (out/'summary.json').write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding='utf-8')
    print('wrote', out)


if __name__ == '__main__':
    main()
