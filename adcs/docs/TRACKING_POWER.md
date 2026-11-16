# tracking_power_timeline 1차 (IR-04, 1.2.0 제안) — 연속 통과 (2026-11-15)

출력: `outputs/tracking_power_timeline_20261115/`
- `tracking_power_timeline.csv`: 0.1초 간격, 휠 4개 합 추가 전력(W, baseline 위), 성분(축 일/구리 손실/속도·드라이버), 휠별 rpm·토크
- `adcs_electrical_policy.json`: IR-04 정책 필드 (`baseline_includes_wheel_idle`=true, `motor_efficiency` 0.8, `regeneration_efficiency` 0, 손실 모델, 적용 구간)

조건: sat-A 한국 통과 1회(약 5분), 응시 10초 × 4곳, 기동 최대 2°/s, 영공간 관리 ON(0.04 N·m·s), 휠 마찰 0.5 mN·m, 휠 RW4-0.4급(0.4 N·m·s @ 약 6000 rpm).

| 항목 | 영공간 관리 ON (기본) | 관리 OFF | ON + 회생 50% |
|---|---|---|---|
| 통과 평균 | 0.94 W | 0.19 W | 0.66 W |
| 최대 순간 | **11.9 W** (첫 60° 기동 시작, 10 W 넘는 시간 1.3 s) | 7.0 W | 10.9 W |
| 상위 1% | 8.9 W | 4.2 W | 8.4 W |
| 통과 전체 에너지 | 0.078 Wh | 0.016 Wh | 0.055 Wh |
| 응시 중 | 평균 0.21 W, 최대 0.36 W | | |

- 최대 순간 전력의 96%는 축 일(토크 × 휠 회전속도). 영공간 관리로 휠이 더 빨리 돌고 있어서 같은 토크에 전력이 더 든다.
- 손실 법칙은 저장소 모델(보정 안 됨)이다. **휠 제품이 정해지면 데이터시트 전력 맵으로 다시 뽑아야 한다** (RW4-0.4는 아직 TBD).
- 통과 중 자세제어 전체 순간 최대(참고): FOG 7 + 별 추적기 2 + MEMS 1.5 + 휠 idle 2~4 + 휠 추가 12 ≈ **25~27 W**.
- 배터리 전류 = (이 값 + 다른 부하) / 버스 전압 → 전력 팀 계산.

재현: `python -m scripts.export_tracking_power --output outputs/tracking_power_NEW [--regen 0.5] [--no-nullspace] [--wheel-inertia 6.4e-4]`
