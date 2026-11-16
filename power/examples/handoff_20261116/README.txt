스케줄링 → 전력 넘김 자료 (2026-11-16, 여수환)
설명 문서: https://claude.ai/artifact/FxRSFvZsdSatqkSSJhL23U
매립지 20곳(김경은 점수식) 7일 운용, sat-B 다표적 통과 6번, epoch 2026-11-16
- power_timeline_sat-B_<통과>.csv : 1초 간격 부하 시간표 (base/fog/cooling/payload/wheel/total W, 자세 q, 몸체 기준 태양 방향)
- summary.json : 가정값 + 통과별 에너지 요약
- power_timeline.png : 통과별 부하 그림
- export_schedule_power.py : 다시 만드는 스크립트 (onboard_scheduler_20261116.zip을 덮어쓴 뒤 adcs/에서
  python -m scripts.export_schedule_power --output <새 폴더>)
발전량은 들어 있지 않음 → sun_body + 패널 모델로 계산
