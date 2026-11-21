"""위성 탑재 스케줄러 (2026-11-16, 전력·스케줄링 담당: 여수환)

팀 결정: 지상은 표적 목록과 점수만 올리고, 위성이 통과 직전과 통과 중에
스스로 판단해서 찍을 표적·순서·응시 시간을 정한다. 건너뛴 표적과 이유는
내려보내서 지상이 다음 점수에 반영한다.

흐름
  1. 지상   : make_uplink()      표적별 점수(score)와 요청 모드(신속 관측/정량)
  2. 통과 전 : plan_pass()        이번 통과에 보이는 표적 고르기, FOG 켤 시각, 배터리 사전 확인
                                 (촬영 모드 둘 — 팀 결정 2026-11-16 오후: 정밀 40 s(0·16·32 s 3장 + 여유 8 s, 2026-11-17 팀 결정)는
                                  지금 새는 곳·수리 확인 대기, 신속 관측 1 s(사진 1장, 농도만)는 그 외. 정밀을 먼저 최대한 많이, 남는 시간에 신속 관측)
  3. 통과 중 : run_onboard_pass() 명제누나의 run_pass + SelectionChecks(휠, 별추적기)
                                 위에 구름·FOG·배터리 판단을 OnboardChecks.extra로 추가
  4. 통과 후 : pass_report()      찍은 것 / 건너뛴 것(이유) / 시간 부족 → 다운링크
  5. 지상   : update_ground_table() 건너뛴 표적 점수 올리기

전력 판단은 보수적이다: 판단 시점부터 통과가 끝날 때까지 **발전이 0**이라고
가정하고, 그래도 다음 그림자(최대 35.8분)와 밤 다운링크를 버틸 만큼
(reserve_bus_wh) 최소 SOC 위에 남는지 본다. 실제로는 낮 통과 중 발전이
소비보다 크므로(전력_상황별_계산 사례 B·C), 이 규칙은 안전 모드 복귀 직후처럼
SOC가 낮을 때만 걸리는 안전장치다.
"""
from __future__ import annotations

import math

import numpy as np
from dataclasses import dataclass, field

from .dynamics import quat_rotate
from .sequence import SelectionChecks, run_pass

INSPECTION = 'inspection'
STARE_S = 40.0          # 응시 시간 [s] (2026-11-16 변경 10 → 40: 풍속 추정에 사진 간격 필요, 민제형 시뮬레이션)
FRAME_INTERVAL_S = 16.0  # 사진 간격 [s] → 응시 40 s 동안 0, 16, 32 s에 3장, 남은 8 s는 여유 (2026-11-17 팀 결정: 메탄 AI LES 저장값 0·16·32 s에 맞춤, 예전 15 s)
# 최대 회전 속도 (팀 결정 2026-11-17, docs/SLEW_TIMING.md): 표적 따라가기 + 회전을 합친 몸체 전체 각속도를 2.5°/s로 제한
# (예전 2°/s는 회전분만 제한해서 실제 최대 2.27~2.45°/s였음. 별추적기 추적 한계 3°/s까지 0.5°/s 여유)
MAX_SLEW_RATE_DEG_S = 2.5
RATE_LIMIT_TOTAL = True
# 업링크에 'mode'/'stare_s'/'frame_interval_s'가 있으면 표적마다 그 값을 쓴다 (priority.make_landfill_uplink).
# 없으면(예전 업링크) 모든 표적이 위 STARE_S·FRAME_INTERVAL_S 정밀 모드 → 예전과 같은 동작.


# --------------------------------------------------------------------------- 정책값
@dataclass
class PowerPolicy:
    """버스 측 전력 가정 (전력_상황별_계산.md, ADCS_POWER.md). 모두 가정값."""
    battery_wh: float = 120.0
    soc_min: float = 0.30
    discharge_eff: float = 0.90
    standby_w: float = 18.0          # 대기(일조): 자세제어 8(MEMS 포함) + 컴퓨터 8 + 열 1 + S밴드 1
    wheel_w: float = 1.0             # tracking_power_timeline 통과 평균 0.94 W
    fog_w: float = 7.0               # Astrix NS급
    cooling_w: float = 12.0          # 검출기 냉각
    cooling_lead_s: float = 300.0    # 첫 관측창 5분 전부터 냉각
    payload_w: float = 20.0          # 응시 중 탑재체 추가 부하
    reserve_bus_wh: float = 16.3     # 다음 그림자 35.8분 x 22 W = 13.1 + 밤 다운링크 8분 x 24 W = 3.2

    def available_bus_wh(self, soc):
        """최소 SOC 위에서 버스로 꺼낼 수 있는 에너지 [Wh]."""
        return max(0.0, soc-self.soc_min)*self.battery_wh*self.discharge_eff


@dataclass
class FogPolicy:
    """팀 결정 (2026-11-16): FOG는 낮 촬영 통과 10~15분 전에 켜고 촬영이 끝나면 끈다."""
    lead_s: float = 720.0            # 첫 관측창 12분 전 (10~15분의 가운데)
    warmup_s: float = 600.0          # 켠 뒤 안정까지 (가정, 제조사 확인 필요)
    failed: bool = False             # FOG 고장 → MEMS만 사용


@dataclass
class CloudPolicy:
    max_cloud_fraction: float = 0.5  # 레포 지상 스케줄러 기본값과 같음 (민제형 AI 출력 형식 확정 후 조정)


# --------------------------------------------------------------------------- 1. 지상
@dataclass
class GroundEntry:
    facility_id: str
    base_priority: float = 1.0       # 지상이 정함: 누출 경보 3, 수리 확인 2, 평소 1 등
    last_observed_s: float | None = None
    consecutive_skips: int = 0
    last_skip_reason: str | None = None


def score(entry: GroundEntry, now_s: float, *, age_weight_per_day=0.2, skip_bonus=0.5, max_skips_counted=3):
    """점수 = 기본 우선순위 x (1 + 0.2 x 마지막 관측 후 지난 날) + 0.5 x 연속 건너뜀(최대 3회)."""
    days = 0.0 if entry.last_observed_s is None else max(0.0, (now_s-entry.last_observed_s)/86400.0)
    return entry.base_priority*(1+age_weight_per_day*days)+skip_bonus*min(entry.consecutive_skips, max_skips_counted)


def make_uplink(table: dict[str, GroundEntry], now_s: float, clouds: dict | None = None, cloud_obs_s: float | None = None):
    """업링크 목록: [{facility_id, score, cloud_fraction, cloud_obs_s, cloud_source}] 점수 높은 순.
    clouds: 지상이 천리안 2A 영상으로 계산한 표적 주변 운량 {facility_id: 0~1}. 없는 표적은 None(모름).
    cloud_obs_s: 그 천리안 영상의 관측 시각 [epoch 후 초]. 위성은 이 시각부터 10분이 지나면 '모름'으로 처리."""
    clouds = clouds or {}
    up = []
    for e in table.values():
        c = clouds.get(e.facility_id)
        up.append({'facility_id': e.facility_id, 'score': round(score(e, now_s), 4),
                   'cloud_fraction': None if c is None else float(c),
                   'cloud_obs_s': None if c is None else cloud_obs_s,
                   'cloud_source': None if c is None else 'GK2A'})
    return sorted(up, key=lambda u: (-u['score'], u['facility_id']))


def cloud_book_from_uplink(uplink):
    """업링크의 천리안 운량을 위성의 구름 장부(CloudBook)에 넣는다. 탑재 카메라 판단은 나중에 같은 장부에 덮어쓴다."""
    from .cloud_ocm import CloudBook
    book = CloudBook()
    for u in uplink:
        if u.get('cloud_fraction') is not None and u.get('cloud_obs_s') is not None:
            book.put(u['facility_id'], float(u['cloud_obs_s']), {'cloud_fraction': u['cloud_fraction']}, source='GK2A')
    return book


def update_ground_table(table: dict[str, GroundEntry], report: dict, now_s: float):
    """다운링크 보고를 받아 다음 업링크 점수에 반영. 찍었으면 초기화, 못 찍었으면 연속 건너뜀 +1."""
    for o in report['observed']:
        e = table[o['facility_id']]
        e.last_observed_s = o['stare_end_s']; e.consecutive_skips = 0; e.last_skip_reason = None
    for s in report['not_observed']:
        e = table[s['facility_id']]
        e.consecutive_skips += 1; e.last_skip_reason = s['reason']
    return table


# --------------------------------------------------------------------------- 2. 통과 전
@dataclass
class PassPlan:
    targets: list                    # run_pass용 표적
    t_start: float
    t_end: float
    first_window_s: float
    fog_on_s: float | None
    fog_ready_s: float | None
    cooling_on_s: float
    decision_s: float                # 통과 전 판단 시각 (이 시각의 SOC를 기준으로 계산)
    soc_at_decision: float
    decisions: list = field(default_factory=list)   # 통과 전 판단 기록
    go: bool = True


def plan_pass(uplink, windows, references, *, now_s, soc_now, power: PowerPolicy, fog: FogPolicy,
              lead_s=90.0, tail_s=90.0):
    """windows: [{facility_id, start_s, end_s}] 이번 통과 관측창 (궤도 모듈 출력, 해 높이 30° 이상 이미 반영)
    references: facility_id -> 자세 기준(TiltLimitedReference)
    now_s: 판단 시각(보통 첫 관측창 12분 전 이전). soc_now: 그 시각의 SOC."""
    up = {u['facility_id']: u for u in uplink}
    wins = [w for w in windows if w['facility_id'] in up]
    first = min(w['start_s'] for w in wins); last = max(w['end_s'] for w in wins)
    t_start, t_end = first-lead_s, last+tail_s
    decisions = []
    # FOG: 첫 관측창 lead_s 전에 켬. 이미 그 시각이 지났으면(늦은 업링크 등) 지금 켬.
    fog_on = None if fog.failed else max(now_s, first-fog.lead_s)
    if fog.failed:
        decisions.append({'item': 'fog', 'decision': 'off', 'reason': 'FOG failed: MEMS only, images flagged degraded pointing'})
    cooling_on = first-power.cooling_lead_s
    targets = []
    for w in sorted(wins, key=lambda w: w['start_s']):
        u = up[w['facility_id']]
        tg = {'id': w['facility_id'], 'priority': float(u['score']), 'window': (float(w['start_s']), float(w['end_s'])),
              'reference': references[w['facility_id']]}
        for k in ('q_kg_h', 'p_leak', 'a_gap'):
            if k in u:
                tg[k] = float(u[k])
        if 'stare_s' in u:      # 표적별 촬영 모드 (새 업링크). 없으면 계획기·run_pass의 기본값을 그대로 씀
            st = float(u['stare_s'])
            tg.update(mode=u.get('mode', 'quantification'), stare_s=st, stare_options=[st],
                      frame_interval_s=u.get('frame_interval_s'))
            if 'frames' in u:
                tg['frames'] = int(u['frames'])
        targets.append(tg)
    plan = PassPlan(targets, t_start, t_end, first, fog_on, None if fog_on is None else fog_on+fog.warmup_s,
                    cooling_on, now_s, soc_now, decisions)
    # 배터리 사전 확인: 발전 0 가정으로 통과 끝까지 + 가장 짧은 응시 1회 + 예비를 버틸 수 있나?
    one = min((tg.get('stare_s', STARE_S) for tg in targets), default=STARE_S)
    need = plan_energy_wh(plan, power, now_s, t_end)+power.payload_w*one/3600+power.reserve_bus_wh
    avail = power.available_bus_wh(soc_now)
    if avail < need and fog_on is not None:          # FOG를 끄면 버틸 수 있나? (신속 관측만, 정밀도 저하)
        plan.fog_on_s = plan.fog_ready_s = None
        need2 = plan_energy_wh(plan, power, now_s, t_end)+power.payload_w*one/3600+power.reserve_bus_wh
        if avail >= need2:
            decisions.append({'item': 'fog', 'decision': 'off', 'reason': f'battery: {avail:.1f} Wh < {need:.1f} Wh with FOG'})
            need = need2
        else:
            plan.fog_on_s, plan.fog_ready_s = fog_on, fog_on+fog.warmup_s
    if avail < need:
        plan.go = False
        decisions.append({'item': 'pass', 'decision': 'skip whole pass',
                          'reason': f'battery: available {avail:.1f} Wh < needed {need:.1f} Wh (no generation assumed)'})
    else:
        decisions.append({'item': 'pass', 'decision': 'go', 'battery_margin_wh': round(avail-need, 2),
                          'fog_on_s': plan.fog_on_s, 'fog_ready_s': plan.fog_ready_s})
    return plan


def _overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1)-max(a0, b0))


def plan_energy_wh(plan: PassPlan, power: PowerPolicy, t0, t1):
    """t0~t1 동안 대기·휠·FOG·냉각 소비 [버스 Wh] (탑재체 응시 에너지는 따로)."""
    e = (power.standby_w+power.wheel_w)*max(0.0, t1-t0)
    if plan.fog_on_s is not None:
        e += power.fog_w*_overlap(t0, t1, plan.fog_on_s, plan.t_end)
    e += power.cooling_w*_overlap(t0, t1, plan.cooling_on_s, plan.t_end)
    return e/3600.0


# --------------------------------------------------------------------------- 3. 통과 중
class OnboardChecks(SelectionChecks):
    """명제누나 SelectionChecks(휠 90%, 별추적기 최소 1기) + 구름·FOG·배터리.

    cloud_fn(facility_id, t) -> 운량 0~1 또는 None(모름). None이면 찍으러 간다(가시광 판단 없음으로 기록).
    """

    def __init__(self, plan: PassPlan, power: PowerPolicy, cloud: CloudPolicy, cloud_fn=None,
                 camera_fn=None, cloud_book=None, **kw):
        super().__init__(**kw)
        self.plan, self.power, self.cloud, self.cloud_fn = plan, power, cloud, cloud_fn
        self.camera_fn, self.cloud_book = camera_fn, cloud_book

    def on_arrival(self, t, tg, events):
        """도착 후 카메라 확인 (2026-11-16 추가, 팀 미구현 사례 G).
        표적에 도착해 안정된 순간 가시광 카메라 첫 영상을 OmniCloudMask로 판단한다.
        camera_fn(facility_id, t) -> {'cloud_fraction': 0~1, ...} 또는 None(카메라 실패 = 그냥 찍음).
        운량이 기준을 넘으면 응시(탑재체 20 W × STARE_S)를 하지 않고 다음 표적으로 다시 계획한다.
        판단은 CloudBook에 'onboard_camera'로 남겨 남은 경로 계획(같은 통과 10분 안)에도 쓴다."""
        if self.camera_fn is None:
            return None
        res = self.camera_fn(tg['id'], t)
        if res is None:
            return None, {'arrival_cloud_fraction': None}
        if self.cloud_book is not None:
            self.cloud_book.put(tg['id'], t, res, source='onboard_camera')
        c = float(res['cloud_fraction'])
        detail = {'arrival_cloud_fraction': round(c, 4), 'cloud_source': 'onboard_camera'}
        if c > self.cloud.max_cloud_fraction:
            return 'cloud (camera on arrival)', detail
        return None, detail

    def fog_ready(self, t):
        return self.plan.fog_ready_s is not None and t >= self.plan.fog_ready_s

    def spent_wh(self, t, events):
        """판단 시각부터 t까지 쓴 에너지(발전 0 가정) = 기본 소비 + 이미 고른 응시의 탑재체 소비."""
        e = plan_energy_wh(self.plan, self.power, self.plan.decision_s, t)
        e += sum(self.power.payload_w*ev.get('stare_s', 0.0)/3600 for ev in events if ev['event'] == 'select')
        return e

    def extra(self, t, state, tg, begin, stare_len, detail, events):
        out = {}
        # (1) 구름
        c = None if self.cloud_fn is None else self.cloud_fn(tg['id'], t)
        out['cloud_fraction'] = c
        if c is not None and c > self.cloud.max_cloud_fraction:
            return 'cloud', out
        # (2) FOG: 안정 전이면 MEMS로 찍고 '지향 정밀도 저하'로 표시 (건너뛰지는 않음)
        out['fog_ready'] = self.fog_ready(begin)
        # (3) 배터리: 이 응시 + 남은 통과 + 예비를 발전 0으로도 버틸 수 있나
        avail = self.power.available_bus_wh(self.plan.soc_at_decision)-self.spent_wh(t, events)
        need = (self.power.payload_w*stare_len/3600
                + plan_energy_wh(self.plan, self.power, t, self.plan.t_end)+self.power.reserve_bus_wh)
        out['battery_margin_wh'] = round(avail-need, 3)
        if avail < need:
            return 'battery', out
        return None, out


def run_onboard_pass(config, plan: PassPlan, standby, *, power, cloud, cloud_fn, base_checks: dict,
                     max_slew_rate_deg_s=MAX_SLEW_RATE_DEG_S, wheel_manager=None, optimize=True, wheel_friction=None,
                     camera_fn=None, cloud_book=None, record_top=0, rate_limit_total=RATE_LIMIT_TOTAL):
    """통과 하나 실행. base_checks: SelectionChecks 인자(휠 여유, 별추적기 등).
    optimize=True: PassOptimizer로 경로 전체를 계획(기본). False: 예전 방식(점수 높은 것부터 하나씩).
    record_top: 발표·검증용 후보 루트 기록 개수 (기본 0 = 끔, 실제 운영에서는 쓰지 않음) → trace['route_records']"""
    if not plan.go:
        return None, [], None
    chk = OnboardChecks(plan, power, cloud, cloud_fn, camera_fn=camera_fn, cloud_book=cloud_book, **base_checks)
    planner = PassOptimizer(config, chk, stare_s=STARE_S, slew_rate_check_rad_s=math.radians(max_slew_rate_deg_s),
                            record_top=record_top) if optimize else None
    trace, events, final = run_pass(config, plan.targets, standby, plan.t_start, plan.t_end,
                                    stare_s=STARE_S, frame_interval_s=FRAME_INTERVAL_S, max_slew_rate_deg_s=max_slew_rate_deg_s,
                                    rate_limit_total=rate_limit_total,
                                    selection='priority_deadline', checks=chk, wheel_manager=wheel_manager,
                                    planner=planner, wheel_friction=wheel_friction)
    if planner is not None and trace is not None:
        trace['planner_stats'] = planner.stats
        if planner.record_top:
            trace['route_records'] = planner.records
    return trace, events, final


def camera_fn_from_judge(judge, capture_fn):
    """OmniCloudJudge + 카메라 촬영 함수를 OnboardChecks.camera_fn 형태로 묶는다.
    capture_fn(facility_id, t) -> (rgnir (3,H,W), gsd_m, target_rc) 또는 None(촬영 실패)."""
    def camera_fn(facility_id, t):
        shot = capture_fn(facility_id, t)
        if shot is None:
            return None
        img, gsd, rc = shot
        return judge.judge(img, gsd, rc)
    return camera_fn


# --------------------------------------------------------------------------- 4. 통과 후 보고
def pass_report(plan: PassPlan, events, *, pass_id, time_decimals=2):
    """다운링크 보고: 찍은 것, 못 찍은 것(마지막 이유), 통과 전 판단."""
    def frame_time(value):
        return float(value) if time_decimals is None else round(value, time_decimals)

    sel = {}
    observed = []
    modes = {tg['id']: tg.get('mode') for tg in plan.targets}
    for e in events:
        if e['event'] == 'select':
            sel[e['target']] = e
        if e['event'] == 'observed':
            s = sel.get(e['target'], {})
            observed.append({'facility_id': e['target'], 'mode': modes.get(e['target']), 'stare_s': e['stare_s'],
                             'frame_times_s': [frame_time(x) for x in e.get('frame_times', [])],
                             'stare_start_s': frame_time(e['stare_start']), 'stare_end_s': frame_time(e['stare_end']),
                             'cloud_fraction': s.get('cloud_fraction'), 'fog_ready': s.get('fog_ready'),
                             'degraded_pointing': not s.get('fog_ready', True)})
    got = {o['facility_id'] for o in observed}
    reasons = {}
    for e in events:
        if e['event'] in ('skip', 'missed') and e['target'] not in got:
            reasons.setdefault(e['target'], []).append(e['reason'])
    not_obs = []
    for tg in plan.targets:
        if tg['id'] in got:
            continue
        rs = reasons.get(tg['id'])
        if not plan.go:
            rs = ['battery (pass skipped before start)']
        not_obs.append({'facility_id': tg['id'], 'reason': (rs[-1] if rs else 'no time left in window'),
                        'all_reasons': sorted(set(rs)) if rs else ['no time left in window']})
    return {'pass_id': pass_id, 'go': plan.go, 'pre_pass_decisions': plan.decisions,
            'fog_on_s': plan.fog_on_s, 'fog_ready_s': plan.fog_ready_s, 'fog_off_s': plan.t_end if plan.fog_on_s is not None else None,
            'observed': observed, 'not_observed': not_obs}


# --------------------------------------------------------------------------- 3b. 최적 경로 계획기
class PassOptimizer:
    """가능한 촬영 순서를 전부 계산해서 하나를 고른다 (팀 결정 2026-11-16).

    조건(하나라도 어기면 그 경로는 버림)
      - 관측창: 응시 [시작, 시작+표적의 stare_s(정밀 40 / 신속 관측 1 s)]가 창 안
      - 휠: 회전 경로와 응시 동안 예측 휠 운동량 <= 0.9 x 한계 (각운동량 보존으로 예측)
      - 별추적기: 회전 경로·응시 동안 태양 34°, 지구 +20°를 피한 별추적기 >= 1기
      - 구름: 운량 <= 0.5 (모르면 통과)
      - 배터리: 발전 0 가정으로 남은 통과 + 고른 응시들의 탑재체(20 W x 각 응시 시간) + 예비 16.3 Wh를
        SOC 30% 위에서 버팀
    고르는 기준(앞에서부터 비교, 같으면 다음)
      0) 정밀(40 s) 표적 개수 최대 — 지금 새는 곳·수리 확인 대기를 무조건 많이 (팀 결정 2026-11-17)
      1) 정밀 + 신속 관측(1 s, 사진 1장) 전체 점수 합 최대
      2) 가장 빠듯한 시간 여유(창 끝 - 응시 끝) 최대  → 예측보다 회전이 늦어도 성공
      3) 총 회전 각도 최소 → 휠 운동량·전력 절약
    회전 시간 예측은 run_pass와 같은 단순 모델(8 s + 각도/1.5°/s, 실제보다 보수적).

    후보 루트 기록 (record_top, 2026-11-17 추가) — 발표·검증용, 실제 운영에서는 뺀다
      record_top=N(> 0)이면 계획할 때마다 self.records에 하나씩 남긴다:
        - 조건을 다 지킨 루트 상위 N개: 순위, 비교 키 4개, 최적 루트에 몇 번째 기준에서 졌는지, 표적별 응시 시각
        - 조건에 걸려 버린 루트: 이유별 개수와 예시 (관측창 시간 부족, 휠, 별추적기, 배터리)
        - 처음부터 뺀 표적: 구름, 배터리, 후보 수 제한
      기록할 때는 모든 루트를 끝까지 계산하려고 분기 한정(가지치기)을 끈다. 고르는 루트는 같다
      (tests/test_route_records.py). 기본값 0(끔)이면 예전과 똑같이 동작한다.
      위성 탑재 비행 소프트웨어에서는 record_top을 쓰지 않고, 이 기록 코드(_note_rejected, _make_record)와
      src/route_records.py를 뺀다. 위성은 루트 하나만 고르면 되고, 후보 표는 지상 시뮬레이션에서 보여줄 때만
      필요하기 때문이다 (계산 시간·메모리 절약). 설명: docs/ROUTE_RECORDS.md
    """

    TIERS = ('정밀 개수', '점수 합', '가장 빠듯한 여유', '총 회전각')   # 비교 순서 (기록에서 '몇 번째 기준에서 졌나'에 씀)

    def __init__(self, config, checks: OnboardChecks, *, stare_s=STARE_S, slew_rate_est_rad_s=math.radians(1.85),
                 slew_overhead_s=8.7, slew_rate_check_rad_s=math.radians(2.0), max_targets=12, cache_s=1.0,
                 record_top=0, entry_settle_s=7.0):
        self.config, self.chk = config, checks
        self.stare_s = float(stare_s)
        self.rate_est, self.overhead, self.rate_chk = slew_rate_est_rad_s, slew_overhead_s, slew_rate_check_rad_s
        self.max_targets, self.cache_s = max_targets, cache_s
        # 2026-11-17 회전 시간 예측 보정 (docs/SLEW_TIMING.md): 1.85°/s + 8.7 s, 창이 열리기 전에 도착하면
        # 창이 열린 뒤 entry_settle_s(7 s) 뒤에 응시 시작 — src/sequence.run_pass와 같은 규칙
        self.entry_settle = float(entry_settle_s)
        self._cache = {}
        self.stats = {'calls': 0, 'sequences_evaluated': 0, 'feasible_sequences': 0}
        self.last = None
        self._logged = set()
        # 발표·검증용 후보 루트 기록 (기본 0 = 끔). 실제 운영에서는 쓰지 않는다 (위 설명, docs/ROUTE_RECORDS.md)
        self.record_top = int(record_top)
        self.records = []

    def _log(self, events, t, fid, reason, **kw):
        if (fid, reason) not in self._logged:
            self._logged.add((fid, reason))
            events.append({'event': 'skip', 't': t, 'target': fid, 'reason': reason, 'by': 'planner', **kw})

    # ---- 한 구간(현재 자세 → 표적 응시) 평가
    def _leg(self, t, q, state, tg):
        from .sequence import _slerp, attitude_angle
        a, b = tg['window']
        ang = attitude_angle(q, tg['reference'](max(t, a))[0])
        est = t+self.overhead+ang/self.rate_est
        begin = est if est >= a+self.entry_settle else a+self.entry_settle
        st = float(tg.get('stare_s', self.stare_s))
        end = begin+st
        if end > b:
            return 'no time left in window'
        chk = self.chk
        qb = tg['reference'](begin)[0]
        path = []
        for i in range(1, chk.path_samples+1):
            f = i/(chk.path_samples+1)
            qm, d = _slerp(q, qb, f)
            n = float(np.linalg.norm(d))
            path.append((qm, d/n if n > 1e-12 else np.zeros(3), t+f*(begin-t)))
        stare = []
        for i in range(chk.stare_samples):
            ts = begin+st*i/max(chk.stare_samples-1, 1)
            qr, wr, _ = tg['reference'](ts)
            stare.append((qr, np.asarray(wr, dtype=float), ts))
        if chk.wheel_margin is not None:
            fr = chk.wheel_peak_fraction(self.config, state, [(x, ax) for x, ax, _ in path], [(x, w) for x, w, _ in stare], self.rate_chk)
            if fr > chk.wheel_margin:
                return 'wheel momentum'
        if chk.trackers_on:
            low = min([chk.trackers_available(x, ts) for x, _, ts in path]+[chk.trackers_available(x, ts) for x, _, ts in stare])
            if low < chk.min_trackers:
                return 'star tracker sun/earth avoidance'
        val, off = tg['priority'], None
        if 'q_kg_h' in tg and chk.pos_fn is not None:   # 매립지 점수식: 관측창별 D(기울임 → 해상도 → 탐지 한계)
            from .priority import window_value
            mid = begin+st/2
            qm = tg['reference'](mid)[0]
            bore = quat_rotate(qm, np.asarray(getattr(self.config, 'boresight', (0, 0, 1)), dtype=float))
            r = chk.pos_fn(mid); nadir = -r/np.linalg.norm(r)
            off = math.acos(float(np.clip(bore@nadir, -1, 1)))
            val = window_value(tg['q_kg_h'], tg['p_leak'], tg['a_gap'], off)
        return {'begin': begin, 'end': end, 'slack': b-end, 'angle': ang, 'q_end': tg['reference'](end)[0],
                'value': val, 'off_nadir_deg': None if off is None else math.degrees(off), 'stare_s': st,
                'quant': tg.get('mode', 'quantification') == 'quantification'}

    def __call__(self, t, state, cands, events):
        key = (tuple(sorted(c['id'] for c in cands)), int(t//self.cache_s), len(events))
        if key in self._cache:
            return self._cache[key]
        self.stats['calls'] += 1
        chk = self.chk
        rec = self.record_top > 0          # 발표·검증용 기록 (실제 운영에서는 끔)
        excluded, rejected = [], {}
        # 구름: 경로와 무관하므로 먼저 거른다
        pool = []
        for tg in cands:
            c = None if chk.cloud_fn is None else chk.cloud_fn(tg['id'], t)
            if c is None or c <= chk.cloud.max_cloud_fraction:
                pool.append(tg)
            else:
                self._log(events, t, tg['id'], 'cloud', cloud_fraction=c)
                if rec:
                    excluded.append({'target': tg['id'], 'reason': 'cloud', 'cloud_fraction': c})
        def is_quant(x):
            return x.get('mode', 'quantification') == 'quantification'
        ordered = sorted(pool, key=lambda x: (not is_quant(x), -x['priority']))
        pool = ordered[:self.max_targets]
        if rec:
            excluded += [{'target': x['id'], 'reason': 'over max_targets'} for x in ordered[self.max_targets:]]
        # 배터리: 탑재체에 쓸 수 있는 에너지 (응시마다 20 W x 그 표적의 응시 시간)
        p = chk.power
        avail = p.available_bus_wh(chk.plan.soc_at_decision)-chk.spent_wh(t, events)
        base = plan_energy_wh(chk.plan, p, t, chk.plan.t_end)+p.reserve_bus_wh
        budget = avail-base

        def stare_wh(x):
            return p.payload_w*float(x.get('stare_s', self.stare_s))/3600
        for tg in pool:
            if stare_wh(tg) > budget+1e-12:
                self._log(events, t, tg['id'], 'battery')
                if rec:
                    excluded.append({'target': tg['id'], 'reason': 'battery'})
        best = {'key': None, 'seq': [], 'trail': []}
        legs = {}
        found, trail = [], []              # found: 기록용 (더 붙일 표적이 없는 루트), trail: 지금 루트의 구간 정보

        def leg(tprev, qprev, tg, prev_id):
            k = (prev_id, tg['id'], round(tprev, 1))
            if k not in legs:
                legs[k] = self._leg(tprev, qprev, state, tg)
            return legs[k]                 # dict(가능) 또는 탈락 이유 문자열

        # 지금 자세에서 바로 갈 때 휠·별추적기에 걸리는 표적은 이유를 남긴다
        for tg in pool:
            r = self._leg(t, state.q, state, tg)
            legs[(None, tg['id'], round(t, 1))] = r
            if isinstance(r, str) and r != 'no time left in window':
                self._log(events, t, tg['id'], r)

        def dfs(tcur, qcur, prev_id, used, seq, n_quant, total, min_slack, total_ang, wh):
            if seq:
                self.stats['sequences_evaluated'] += 1
                self.stats['feasible_sequences'] += 1
                # 비교 순서 (팀 결정 2026-11-17): 정밀 개수 → 전체 점수 합 → 가장 빠듯한 여유 → 총 회전각
                k = (n_quant, round(total, 9), round(min_slack, 3), -round(total_ang, 6))
                if best['key'] is None or k > best['key']:
                    best['key'], best['seq'] = k, list(seq)
                    if rec:
                        best['trail'] = list(trail)
            # 분기 한정: 남은 정밀 표적을 다 찍고 남은 표적 점수를 천저 점수(관측창 가치의 상한)로 다 더해도
            # 지금 최고를 못 넘으면 그만 (기록할 때는 모든 루트를 보려고 끔 — 고르는 루트는 같음)
            if best['key'] is not None and not rec:
                rest = [x for x in pool if x['id'] not in used]
                ub_n = n_quant+sum(1 for x in rest if is_quant(x))
                ub_total = total+sum(x['priority'] for x in rest)
                if ub_n < best['key'][0]:
                    return
                if ub_n == best['key'][0] and ub_total < best['key'][1]-1e-9:
                    return
            extended = False
            for tg in pool:
                if tg['id'] in used:
                    continue
                if wh+stare_wh(tg) > budget+1e-12:
                    if rec:
                        self._note_rejected(rejected, seq, tg, 'battery')
                    continue
                lg = leg(tcur, qcur, tg, prev_id)
                if not isinstance(lg, dict):
                    if rec:
                        self._note_rejected(rejected, seq, tg, lg)
                    continue
                extended = True
                seq.append((tg, lg['begin'], lg['stare_s'])); trail.append(lg)
                used.add(tg['id'])
                dfs(lg['end'], lg['q_end'], tg['id'], used, seq,
                    n_quant+(1 if lg['quant'] else 0), total+lg['value'],
                    min(min_slack, lg['slack']), total_ang+lg['angle'], wh+stare_wh(tg))
                used.discard(tg['id']); seq.pop(); trail.pop()
            if rec and seq and not extended:   # 더 붙일 표적이 없는 루트 = 후보 루트 하나
                found.append((k, list(seq), list(trail)))

        dfs(t, state.q, None, set(), [], 0, 0.0, math.inf, 0.0, 0.0)
        self.last = {'t': t, 'key': best['key'], 'order': [x[0]['id'] for x in best['seq']],
                     'payload_budget_wh': round(budget, 3)}
        if rec:
            self.records.append(self._make_record(t, cands, budget, best, found, rejected, excluded))
        self._cache[key] = best['seq']
        return best['seq']

    # ---- 발표·검증용 기록 (record_top > 0일 때만 부름. 실제 운영 소프트웨어에서는 뺀다)
    def _note_rejected(self, rejected, seq, tg, reason, max_examples=3):
        """조건에 걸려 버린 루트(지금 루트 + tg)를 이유별로 센다. 이유마다 예시는 max_examples개까지."""
        r = rejected.setdefault(reason, {'count': 0, 'examples': []})
        r['count'] += 1
        if len(r['examples']) < max_examples:
            r['examples'].append([x[0]['id'] for x in seq]+[tg['id']])

    def _make_record(self, t, cands, budget, best, found, rejected, excluded):
        """계획 한 번의 기록: 상위 record_top개 루트, 버린 루트 이유, 처음부터 뺀 표적."""
        best_ids = [x[0]['id'] for x in best['seq']]
        if best['seq'] and not any([x[0]['id'] for x in s] == best_ids for _, s, _ in found):
            found.append((best['key'], best['seq'], best['trail']))   # 고른 루트가 더 늘릴 수 있는 루트였던 경우
        found.sort(key=lambda f: f[0], reverse=True)                  # 같은 키는 먼저 찾은 순서 유지
        rows = []
        for rank, (k, seq, trail) in enumerate(found, 1):
            ids = [x[0]['id'] for x in seq]
            chosen = ids == best_ids
            if rank > self.record_top and not chosen:
                continue
            tier = None if chosen else next((i+1 for i in range(4) if k[i] != best['key'][i]), 0)
            rows.append({'rank': rank, 'route': ids, 'chosen': chosen,
                         'n_quantification': k[0], 'total_value': round(k[1], 3), 'min_slack_s': round(k[2], 2),
                         'total_slew_deg': round(math.degrees(-k[3]), 2),
                         'lost_at_tier': tier, 'lost_at': None if chosen else (self.TIERS[tier-1] if tier else '동률'),
                         'legs': [{'target': x[0]['id'], 'mode': x[0].get('mode', 'quantification'),
                                   'stare_start_s': round(lg['begin'], 2), 'stare_end_s': round(lg['end'], 2),
                                   'stare_s': lg['stare_s'], 'slew_deg': round(math.degrees(lg['angle']), 2),
                                   'slack_s': round(lg['slack'], 2), 'value': round(lg['value'], 3),
                                   'off_nadir_deg': None if lg['off_nadir_deg'] is None else round(lg['off_nadir_deg'], 2)}
                                  for x, lg in zip(seq, trail)]})
        return {'t': round(t, 2), 'candidates': [x['id'] for x in cands], 'excluded_targets': excluded,
                'payload_budget_wh': round(budget, 3), 'chosen': best_ids,
                'n_feasible_routes': len(found), 'n_rejected_routes': sum(r['count'] for r in rejected.values()),
                'rejected_by_reason': rejected, 'top_routes': rows}
