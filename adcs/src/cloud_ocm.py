"""구름 판단: OmniCloudMask(MIT, DPIRD-DMA) → 스케줄러용 표적 운량 (2026-11-16)

OmniCloudMask 입력/출력 (v1.8.1 docstring 기준)
  입력  (3, H, W) 배열 = Red, Green, NIR, 해상도 10~50 m (더 고해상도면 줄여서 넣기)
        NIR이 없으면 NIR 자리에 0을 넣는다 (공식 사용 안내: 모델이 이 경우도 학습되어
        Red·Green만으로도 좋은 결과). 2026-11-16 수정: 예전 주석의 'RGB로 대체'는 공식 안내와 다름
  출력  (1, H, W) uint8: 0 맑음, 1 두꺼운 구름, 2 얇은 구름, 3 구름 그림자

이 모듈이 하는 일
  1) 가시광 카메라 영상을 판단용 해상도(기본 50 m)로 줄인다  → 탑재 컴퓨터 계산량 감소
  2) OmniCloudMask로 화소별 분류
  3) 표적 주변(SWIR 시야 10~12 km)만 잘라 운량 = (두꺼운 + 얇은 구름) 비율,
     그림자 비율은 따로 계산 (그림자는 SWIR 신호를 줄이므로 옵션으로 포함)
  4) CloudBook에 표적별 최신 판단을 시각과 함께 저장 → 스케줄러 cloud_fn(facility_id, t)

얇은 구름도 운량에 넣는다: 메탄 SWIR 반사 신호를 바꾸기 때문 (보수적 선택, 팀 확인 필요).
모델 가중치는 비행 소프트웨어에 미리 넣어 둔다(destination_model_dir). 궤도에서 다운로드하지 않는다.
"""
from __future__ import annotations

import math

import numpy as np

CLEAR, THICK, THIN, SHADOW = 0, 1, 2, 3


def to_ocm_input(red, green, nir=None):
    """(3, H, W) float32 = Red, Green, NIR. NIR 밴드가 없는 카메라면 NIR = 0 (OmniCloudMask 사용 안내)."""
    r = np.asarray(red, dtype=np.float32); g = np.asarray(green, dtype=np.float32)
    if r.shape != g.shape:
        raise ValueError('red and green must have the same shape')
    n = np.zeros_like(r) if nir is None else np.asarray(nir, dtype=np.float32)
    if n.shape != r.shape:
        raise ValueError('nir must have the same shape as red')
    return np.stack([r, g, n])


def downsample(img, src_gsd_m, dst_gsd_m):
    """(C, H, W) 평균 풀링으로 해상도 낮추기. dst가 src보다 작거나 같으면 그대로."""
    k = int(round(dst_gsd_m/src_gsd_m))
    if k <= 1:
        return img, src_gsd_m
    c, h, w = img.shape
    h2, w2 = h//k, w//k
    out = img[:, :h2*k, :w2*k].reshape(c, h2, k, w2, k).mean(axis=(2, 4))
    return out.astype(np.float32), src_gsd_m*k


def roi_fractions(mask, center_rc, gsd_m, half_width_m=6000.0):
    """표적 중심 화소(row, col) 주변 정사각형(기본 12 km)에서 등급별 비율."""
    m = np.asarray(mask)[0] if np.ndim(mask) == 3 else np.asarray(mask)
    r = int(math.ceil(half_width_m/gsd_m)); r0, c0 = center_rc
    win = m[max(0, r0-r):r0+r+1, max(0, c0-r):c0+r+1]
    n = win.size
    if n == 0:
        return None
    return {'clear': float(np.mean(win == CLEAR)), 'thick': float(np.mean(win == THICK)),
            'thin': float(np.mean(win == THIN)), 'shadow': float(np.mean(win == SHADOW)), 'pixels': int(n)}


class OmniCloudJudge:
    """predict_fn: 기본은 omnicloudmask.predict_from_array (가중치 미리 저장).
    시험에서는 같은 형식의 가짜 함수를 넣을 수 있다."""

    def __init__(self, predict_fn=None, *, judge_gsd_m=50.0, half_width_m=6000.0, count_shadow=False,
                 model_dir=None, device='cpu'):
        if predict_fn is None:
            from omnicloudmask import predict_from_array

            def predict_fn(a):
                p = a.shape[-1] if a.shape[-1] < 1000 else 1000
                return predict_from_array(a, patch_size=p, patch_overlap=0 if p == a.shape[-1] else 300,
                                          inference_device=device, destination_model_dir=model_dir)
        self.predict = predict_fn
        self.judge_gsd_m, self.half_width_m, self.count_shadow = judge_gsd_m, half_width_m, count_shadow

    def judge(self, rgnir, src_gsd_m, target_rc_src):
        """rgnir: (3, H, W) Red, Green, NIR 반사도. target_rc_src: 원본 영상에서 표적 화소.
        반환: dict(cloud_fraction, thick, thin, shadow, ...)"""
        img, gsd = downsample(np.asarray(rgnir, dtype=np.float32), src_gsd_m, self.judge_gsd_m)
        k = gsd/src_gsd_m
        rc = (int(target_rc_src[0]/k), int(target_rc_src[1]/k))
        mask = self.predict(img)
        f = roi_fractions(mask, rc, gsd, self.half_width_m)
        if f is None:
            return None
        f['cloud_fraction'] = f['thick']+f['thin']+(f['shadow'] if self.count_shadow else 0.0)
        f['judge_gsd_m'] = gsd
        return f


CLOUD_MAX_AGE_S = 600.0   # 팀 결정(2026-11-16, 고정): 관측한 지 10분이 지난 구름 정보는 '모름'


class CloudBook:
    """표적별 최신 구름 판단. 관측 시각에서 10분(CLOUD_MAX_AGE_S, 고정)이 지나면 '모름'(None).
    출처: 업링크로 받은 천리안 2A 운량(source='GK2A') 또는 탑재 카메라 판단(source='onboard_camera').
    같은 표적에 새 판단이 들어오면 관측 시각이 더 늦은 것으로 바꾼다."""

    max_age_s = CLOUD_MAX_AGE_S

    def __init__(self):
        self.book = {}

    def put(self, facility_id, t, result, source='onboard_camera'):
        old = self.book.get(facility_id)
        if old is None or t >= old[0]:
            self.book[facility_id] = (t, result, source)

    def source(self, facility_id):
        v = self.book.get(facility_id)
        return None if v is None else v[2]

    def cloud_fn(self, facility_id, t):
        v = self.book.get(facility_id)
        if v is None or t-v[0] > self.max_age_s or v[1] is None:
            return None
        return v[1]['cloud_fraction']
