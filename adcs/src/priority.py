"""매립지 표적 우선순위 점수 (2026-11-16, 김경은 점수식 → 코드: 여수환)

점수 = 지금 이 표적을 찍으면 잡아낼 것으로 기대되는 메탄 배출량 [kg/h]

    S_i(t) = Q_i x D(Q_i) x P_i x A_i(t)

  Q  배출량 [kg/h]   과거 위성 검출값의 가중 평균, 가중치 e^(-경과일/365). 검출 기록 없으면 100
  D  탐지 비율        min(1, Q / 탐지 한계). 지상 점수는 탐지 한계 100 kg/h(천저, 25 m).
                     위성은 관측창마다 기울임에 따른 해상도로 탐지 한계를 다시 계산한다 (detect_limit_kg_h)
  P  지금 새고 있을 확률  (가중 검출 횟수 + 0.52 x 2) / (가중 관측 횟수 + 2). 수리 통보 후 확인 전이면 1
  A  관측 공백        min(3, 우리 위성이 마지막으로 본 뒤 지난 날 / 3.3일). 한 번도 안 봤으면 3

시간 단위: 날(day). t = 0 은 2026-11-16 00:00 UTC (궤도 시뮬레이션 epoch과 같음), 과거 기록은 음수.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

DECAY_DAYS = 365.0          # 기록 감쇠 기간 (팀 확정 필요)
PRIOR_P = 0.52              # 사전 누출 확률 (Cusworth et al. 2024: 미국 매립지 52%가 100 kg/h 초과)
PRIOR_WEIGHT = 2.0          # 사전값 가중치 (팀 확정 필요)
PRIOR_Q = 100.0             # 검출 기록 없을 때 배출량 [kg/h]
DETECT_LIMIT_NADIR = 100.0  # 탐지 한계 [kg/h], 제안서 22쪽 (천저 25 m 기준)
GSD_NADIR_M = 25.0
REVISIT_DAYS = 20/6         # 표적 20곳 / 하루 6곳
A_MAX = 3.0
# 촬영 모드 (팀 결정 2026-11-16 오후)
#   정밀(quantification) 40 s: 사진 0·16·32 s 3장 + 여유 8 s (풍속 → 배출량, 2026-11-17 팀 결정, 예전 0·15·30 s + 10 s). 지금 새는 곳·수리 확인 대기
#   신속 관측(inspection)      1 s: 사진 1장 (메탄 농도만 — 팀 결정 2026-11-16 오후). 그 외 매립지
#     노출은 흔들림 0.2화소 기준상 약 0.07~0.4 s 이하여야 한다(docs/METHANE_HANDOFF_500KM.md 4-2).
#     응시 전 자세 안정 2 s 확인은 따로 하므로, 1 s는
#     사진 한 장의 촬영 신호·노출·읽기와 지향 흔들림 여유다 (가정값, 탑재체 팀 확인).
#   정밀 대상을 먼저 최대한 많이 찍고 남는 시간에 신속 관측 (onboard.PassOptimizer 비교 순서:
#   정밀 개수 → 정밀+신속 전체 점수 합 → 가장 빠듯한 여유 → 총 회전각, 팀 결정 2026-11-17)
QUANT_STARE_S, QUANT_FRAME_INTERVAL_S = 40.0, 16.0
INSPECT_STARE_S, INSPECT_FRAMES = 1.0, 1
ACTIVE_LEAK_DAYS = 730.0    # 마지막 관측이 검출이고 이 기간 안이면 '지금 새는 곳' (Cusworth 2024: 수개월~수년 지속)
EPOCH = date(2026, 11, 16)


def day_of(iso: str) -> float:
    """'2025-08-22' → epoch(2026-11-16) 기준 날짜 수 (음수 = 과거)."""
    y, m, d = (int(x) for x in iso.split('-'))
    return float((date(y, m, d)-EPOCH).days)


@dataclass
class Landfill:
    facility_id: str
    name: str
    latitude_deg: float
    longitude_deg: float
    detections: list = field(default_factory=list)    # [(day, kg/h)] 위성 검출 (우리 위성 + 외부 위성)
    observations: list = field(default_factory=list)  # [day] 관측한 날 (검출한 날 포함)
    last_seen_by_us: float | None = None               # 우리 위성이 마지막으로 본 날
    repair_pending: bool = False                       # 수리 통보 후 아직 확인 안 함
    log: list = field(default_factory=list)            # 못 찍은 이유 등 운용 기록

    # ---- 네 항
    def q_hat(self, now):
        w = [(math.exp(-(now-d)/DECAY_DAYS), q) for d, q in self.detections if d <= now]
        s = sum(x for x, _ in w)
        return PRIOR_Q if s <= 0 else sum(x*q for x, q in w)/s

    def p_leak(self, now):
        if self.repair_pending:
            return 1.0
        det = sum(math.exp(-(now-d)/DECAY_DAYS) for d, _ in self.detections if d <= now)
        obs = sum(math.exp(-(now-d)/DECAY_DAYS) for d in self.observations if d <= now)
        return (det+PRIOR_P*PRIOR_WEIGHT)/(obs+PRIOR_WEIGHT)

    def a_gap(self, now):
        if self.last_seen_by_us is None:
            return A_MAX
        return min(A_MAX, max(0.0, now-self.last_seen_by_us)/REVISIT_DAYS)

    def mode(self, now):
        """('quantification' | 'inspection', 이유). 수리 확인 대기 또는 지금 새는 곳이면 정밀 40 s."""
        if self.repair_pending:
            return 'quantification', 'repair_pending'
        dets = [d for d, _ in self.detections if d <= now]
        looks = [d for d in self.observations if d <= now]+dets
        if dets and max(dets) >= max(looks) and now-max(dets) <= ACTIVE_LEAK_DAYS:
            return 'quantification', 'active_leak'
        return 'inspection', 'routine'

    def score(self, now, detect_limit=DETECT_LIMIT_NADIR, a=None):
        q = self.q_hat(now)
        return q*min(1.0, q/detect_limit)*self.p_leak(now)*(self.a_gap(now) if a is None else a)

    # ---- 갱신
    def record_observation(self, day, detected_kg_h=None):
        """우리 위성이 봤다: 검출이면 배출량, 깨끗하면 None. 수리 확인 대기는 판정이 나므로 해제."""
        self.observations.append(day)
        if detected_kg_h is not None:
            self.detections.append((day, float(detected_kg_h)))
        self.last_seen_by_us = day
        self.repair_pending = False

    def notify_repair(self):
        self.repair_pending = True


def gsd_m(off_nadir_rad):
    """기울임에 따른 지상 화소 크기 근사: 25 m / cos^1.5 (가로 1/cos, 세로 1/cos^2의 기하 평균).
    30°에서 약 31 m — 제안서 23쪽 '30~35 m'와 맞음."""
    c = max(math.cos(off_nadir_rad), 0.2)
    return GSD_NADIR_M/c**1.5


def detect_limit_kg_h(off_nadir_rad):
    """탐지 한계가 화소 크기에 비례한다고 가정 (가정, 메탄 팀 확인 필요)."""
    return DETECT_LIMIT_NADIR*gsd_m(off_nadir_rad)/GSD_NADIR_M


def window_value(q, p, a, off_nadir_rad):
    """관측창별 가치 [kg/h] = Q x D(Q, 기울임) x P x A. 위성이 경로를 고를 때 쓴다."""
    return q*min(1.0, q/detect_limit_kg_h(off_nadir_rad))*p*a


# ---- 김경은 표적 목록 (2026-11-16)
LANDFILLS = [
    ('lf-busan-saenggok', '부산 생곡쓰레기매립장', 35.132, 128.878, [('2025-08-22', 772), ('2025-11-05', 1121)]),
    ('lf-gwangju', '광주 광역위생매립장', 35.089, 126.886, [('2025-02-14', 1468), ('2025-05-30', 895), ('2025-07-27', 562)]),
    ('lf-sudokwon', '수도권매립지', 37.573, 126.622, [('2025-04-06', 763), ('2025-06-22', 410), ('2025-08-24', 514)]),
    ('lf-daegu-bangcheon', '대구 방천리 위생매립장', 35.875, 128.513, []),
    ('lf-daejeon-geumgo', '대전 금고동 위생매립장', 36.465, 127.396, []),
    ('lf-wonju', '원주 광역쓰레기매립장', 37.323, 127.873, []),
    ('lf-yeosu-manheung', '여수 만흥위생매립장', 34.770, 127.734, []),
    ('lf-yeonggwang', '영광군 환경관리센터', 35.425, 126.432, []),
    ('lf-changwon', '창원시 생활폐기물매립장', 35.172, 128.697, []),
    ('lf-jeonju', '전주권 광역쓰레기매립장', 35.802, 127.063, []),
    ('lf-pohang-hodong', '포항 호동쓰레기매립장', 35.978, 129.392, []),
    ('lf-jeju', '제주 환경자원순환센터', 33.539, 126.707, []),
    ('lf-suncheon', '순천 생활폐기물매립장', 34.968, 127.542, []),
    ('lf-mokpo', '목포시 위생매립장', 34.834, 126.412, []),
    ('lf-gyeongju-cheongun', '경주 천군매립장', 35.855, 129.223, []),
    ('lf-gangneung', '강릉시 쓰레기매립장', 37.694, 128.985, []),
    ('lf-cheonan', '천안 폐기물매립장', 36.836, 127.105, []),
    ('lf-andong', '안동시 광역매립장', 36.550, 128.672, []),
    ('lf-ulsan-samsan', '울산 삼산매립장', 35.537, 129.356, []),
    ('lf-cheongju-hakcheon', '청주 학천 매립장 일대', 36.634, 127.385, []),
]

SHORT = {'lf-busan-saenggok': '부산', 'lf-gwangju': '광주', 'lf-sudokwon': '수도권', 'lf-daegu-bangcheon': '대구',
         'lf-daejeon-geumgo': '대전', 'lf-wonju': '원주', 'lf-yeosu-manheung': '여수', 'lf-yeonggwang': '영광',
         'lf-changwon': '창원', 'lf-jeonju': '전주', 'lf-pohang-hodong': '포항', 'lf-jeju': '제주', 'lf-suncheon': '순천',
         'lf-mokpo': '목포', 'lf-gyeongju-cheongun': '경주', 'lf-gangneung': '강릉', 'lf-cheonan': '천안', 'lf-andong': '안동',
         'lf-ulsan-samsan': '울산', 'lf-cheongju-hakcheon': '청주'}


def landfill_table():
    t = {}
    for fid, name, lat, lon, dets in LANDFILLS:
        e = Landfill(fid, name, lat, lon)
        for iso, q in dets:
            d = day_of(iso)
            e.detections.append((d, float(q))); e.observations.append(d)   # 공개 자료는 검출한 날만 있음
        t[fid] = e
    return t


def make_landfill_uplink(table, now_day, clouds=None, cloud_obs_s=None):
    """업링크: 표적별 Q, P, A, 천저 점수 + 천리안 운량. 위성은 관측창마다 D를 다시 계산해 가치를 정한다."""
    clouds = clouds or {}
    up = []
    for e in table.values():
        q, p, a = e.q_hat(now_day), e.p_leak(now_day), e.a_gap(now_day)
        c = clouds.get(e.facility_id)
        mode, why = e.mode(now_day)
        quant = mode == 'quantification'
        up.append({'facility_id': e.facility_id, 'score': round(q*min(1.0, q/DETECT_LIMIT_NADIR)*p*a, 3),
                   'mode': mode, 'mode_reason': why, 'stare_s': QUANT_STARE_S if quant else INSPECT_STARE_S,
                   'frame_interval_s': QUANT_FRAME_INTERVAL_S if quant else None,
                   'frames': 3 if quant else INSPECT_FRAMES,
                   'q_kg_h': round(q, 2), 'p_leak': round(p, 4), 'a_gap': round(a, 4),
                   'cloud_fraction': None if c is None else float(c), 'cloud_obs_s': None if c is None else cloud_obs_s,
                   'cloud_source': None if c is None else 'GK2A'})
    return sorted(up, key=lambda u: (u['mode'] != 'quantification', -u['score'], u['facility_id']))
