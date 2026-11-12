# 발표용 결과 자료

원본 소스·입력·검증 보고서와 함께 읽는 결과 목록입니다. 아래 자료는 합성 시뮬레이션과 알고리즘 검증 결과이며 실제 센서·비행 실증과 구분합니다.

## 핵심 통합 사례

- 변경 설계: 650 km, RAAN 0/1/2°, 자유 roll, 두 합성 표적에 각각 2회, 총 4회×105초.
- 원래 500 km 대조군과 구분합니다. 각 관측의 사전 획득·설정 휠 상태와 이상적 태양 추적 가정을 유지합니다.
- [설계와 검증 범위](QUALIFIED_OBSERVATIONS.md)
- [동결 실행본 ZIP](../dist/qualified_observation_v4_final.zip)

## 분야별 그림과 원시 자료

| 분야 | 자료 | 용도 |
| --- | --- | --- |
| orbit | [comparison_90d.png](../orbit/outputs/studies_20261112_final/comparison_90d.png) | 500km 설계의 위도별 기회/일·최대공백·80초창과SSO 비교 |
| orbit | [access_durations_7d.png](../orbit/outputs/studies_20261112_final/access_durations_7d.png) | 관측창 길이와80초 목표의 관계 |
| orbit | [season_phase_sensitivity.png](../orbit/outputs/studies_20261112_final/season_phase_sensitivity.png) | 계절·초기위상에 따른 차이 |
| adcs | [feedforward_comparison.png](../adcs/outputs/validation_frame_fix_20261112_v4/plots/feedforward_comparison.png) | 동일이득에서PD/rateFF/fullFF이동표적추적오차비교 |
| adcs | [nominal_transition.png](../adcs/outputs/validation_frame_fix_20261112_v4/plots/nominal_transition.png) | 명목전환의오차감쇠·body각속도·휠토크/운동량 |
| adcs | [saturated_tracking_window-A.png](../adcs/outputs/validation_frame_fix_20261112_v4/plots/saturated_tracking_window-A.png) | 휠제약을초과한실패사례를함께제시 |
| adcs | [summary.json](../adcs/outputs/validation_frame_fix_20261112_v4/summary.json) | 6개민감도사례·feedforward·수렴·초기획득숫자 |
| power | [proposal_verify_sat-model-A.png](../power/outputs/proposal_feedback_validation/proposal_verify_sat-model-A.png) | 제안서 표11 전기부하 검증용4단 그래프; 가시성/ADCS 검증 일정 아님 |
| power | [proposal_verify_sat-model-A_trace.csv](../power/outputs/proposal_feedback_validation/proposal_verify_sat-model-A_trace.csv) | 위 그래프 원시trace CSV |
| power | [24h_verify_shortage_sat-model-A.png](../power/docs/figures/24h_verify_shortage_sat-model-A.png) | 전력부족 실패 대조 |
| scheduling | [comparison.svg](../scheduling/outputs/analysis_feedback/comparison.svg) | 보완 후12합성사례4방법 보상 비교 |
| scheduling | [comparison.csv](../scheduling/outputs/analysis_feedback/comparison.csv) | 보상/관측수/지연/위반 CSV |
| scheduling | [qualified_schedule.png](../outputs/qualified_design_isolated_v4/qualified_observation_v4_final_report/qualified_schedule.png) | 650km 변경설계4×105초 실제 일정 그림 |
| methane | [panels.svg](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/analysis/panels.svg) | 새 회전 타원 성공: 입력/정답/예측/오류 4패널; F1=1 |
| methane | [plume_candidates.csv](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/result/plume_candidates.csv) | 새 회전 타원 성공: 입력/정답/예측/오류 4패널; F1=1 |
| methane | [plume_mask.csv](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/result/plume_mask.csv) | 새 회전 타원 성공: 입력/정답/예측/오류 4패널; F1=1 |
| methane | [detection_summary.json](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/result/detection_summary.json) | 새 회전 타원 성공: 입력/정답/예측/오류 4패널; F1=1 |
| methane | [independent_metrics.json](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/independent_metrics.json) | 새 회전 타원 성공: 입력/정답/예측/오류 4패널; F1=1 |
| methane | [coordinates.json](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/analysis/coordinates.json) | 새 회전 타원 성공: 입력/정답/예측/오류 4패널; F1=1 |
| methane | [panels.svg](../methane/outputs/generalization_validation_v1/new_multi_lobe/analysis/panels.svg) | 여러 성분의 플룸 후보 분리 성공 |
| methane | [plume_candidates.csv](../methane/outputs/generalization_validation_v1/new_multi_lobe/result/plume_candidates.csv) | 여러 성분의 플룸 후보 분리 성공 |
| methane | [plume_mask.csv](../methane/outputs/generalization_validation_v1/new_multi_lobe/result/plume_mask.csv) | 여러 성분의 플룸 후보 분리 성공 |
| methane | [detection_summary.json](../methane/outputs/generalization_validation_v1/new_multi_lobe/result/detection_summary.json) | 여러 성분의 플룸 후보 분리 성공 |
| methane | [independent_metrics.json](../methane/outputs/generalization_validation_v1/new_multi_lobe/independent_metrics.json) | 여러 성분의 플룸 후보 분리 성공 |
| methane | [coordinates.json](../methane/outputs/generalization_validation_v1/new_multi_lobe/analysis/coordinates.json) | 여러 성분의 플룸 후보 분리 성공 |
| methane | [panels.svg](../methane/outputs/generalization_validation_v1/new_weak_tapered/analysis/panels.svg) | 약한 신호316픽셀 전부 미탐 |
| methane | [plume_candidates.csv](../methane/outputs/generalization_validation_v1/new_weak_tapered/result/plume_candidates.csv) | 약한 신호316픽셀 전부 미탐 |
| methane | [plume_mask.csv](../methane/outputs/generalization_validation_v1/new_weak_tapered/result/plume_mask.csv) | 약한 신호316픽셀 전부 미탐 |
| methane | [detection_summary.json](../methane/outputs/generalization_validation_v1/new_weak_tapered/result/detection_summary.json) | 약한 신호316픽셀 전부 미탐 |
| methane | [independent_metrics.json](../methane/outputs/generalization_validation_v1/new_weak_tapered/independent_metrics.json) | 약한 신호316픽셀 전부 미탐 |
| methane | [coordinates.json](../methane/outputs/generalization_validation_v1/new_weak_tapered/analysis/coordinates.json) | 약한 신호316픽셀 전부 미탐 |
| methane | [panels.svg](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/analysis/panels.svg) | 넓은 플룸2838픽셀 전부 미탐; F1=0 |
| methane | [plume_candidates.csv](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/result/plume_candidates.csv) | 넓은 플룸2838픽셀 전부 미탐; F1=0 |
| methane | [plume_mask.csv](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/result/plume_mask.csv) | 넓은 플룸2838픽셀 전부 미탐; F1=0 |
| methane | [detection_summary.json](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/result/detection_summary.json) | 넓은 플룸2838픽셀 전부 미탐; F1=0 |
| methane | [independent_metrics.json](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/independent_metrics.json) | 넓은 플룸2838픽셀 전부 미탐; F1=0 |
| methane | [coordinates.json](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/analysis/coordinates.json) | 넓은 플룸2838픽셀 전부 미탐; F1=0 |
| methane | [panels.svg](../methane/outputs/generalization_validation_v1/mitigation_broad_clean_strip/analysis/panels.svg) | 같은 넓은 플룸에 사전 지정 청정 배경을 사용한 조건부 완화; F1=0.9998 |
| methane | [plume_candidates.csv](../methane/outputs/generalization_validation_v1/mitigation_broad_clean_strip/result/plume_candidates.csv) | 같은 넓은 플룸에 사전 지정 청정 배경을 사용한 조건부 완화; F1=0.9998 |
| methane | [plume_mask.csv](../methane/outputs/generalization_validation_v1/mitigation_broad_clean_strip/result/plume_mask.csv) | 같은 넓은 플룸에 사전 지정 청정 배경을 사용한 조건부 완화; F1=0.9998 |
| methane | [detection_summary.json](../methane/outputs/generalization_validation_v1/mitigation_broad_clean_strip/result/detection_summary.json) | 같은 넓은 플룸에 사전 지정 청정 배경을 사용한 조건부 완화; F1=0.9998 |
| methane | [independent_metrics.json](../methane/outputs/generalization_validation_v1/mitigation_broad_clean_strip/independent_metrics.json) | 같은 넓은 플룸에 사전 지정 청정 배경을 사용한 조건부 완화; F1=0.9998 |
| methane | [coordinates.json](../methane/outputs/generalization_validation_v1/mitigation_broad_clean_strip/analysis/coordinates.json) | 같은 넓은 플룸에 사전 지정 청정 배경을 사용한 조건부 완화; F1=0.9998 |
| methane | [panels.svg](../methane/outputs/generalization_validation_v1/stress_curve_blank/analysis/panels.svg) | 곡면 비플룸 배경에서335픽셀 오탐; F1=0 |
| methane | [plume_candidates.csv](../methane/outputs/generalization_validation_v1/stress_curve_blank/result/plume_candidates.csv) | 곡면 비플룸 배경에서335픽셀 오탐; F1=0 |
| methane | [plume_mask.csv](../methane/outputs/generalization_validation_v1/stress_curve_blank/result/plume_mask.csv) | 곡면 비플룸 배경에서335픽셀 오탐; F1=0 |
| methane | [detection_summary.json](../methane/outputs/generalization_validation_v1/stress_curve_blank/result/detection_summary.json) | 곡면 비플룸 배경에서335픽셀 오탐; F1=0 |
| methane | [independent_metrics.json](../methane/outputs/generalization_validation_v1/stress_curve_blank/independent_metrics.json) | 곡면 비플룸 배경에서335픽셀 오탐; F1=0 |
| methane | [coordinates.json](../methane/outputs/generalization_validation_v1/stress_curve_blank/analysis/coordinates.json) | 곡면 비플룸 배경에서335픽셀 오탐; F1=0 |
| qualified_v4 | [qualified_tracking.png](../outputs/qualified_design_isolated_v4/qualified_observation_v4_final_report/qualified_tracking.png) | 원본 검증 근거 |
| qualified_v4 | [qualified_observation_result.json](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/design_650km/qualified_observation_result.json) | 원본 검증 근거 |
| qualified_v4 | [selected_observation_validation.json](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/exact_selected_replay/selected_observation_validation.json) | 원본 검증 근거 |
| qualified_v4 | [qualified_observation_result.json](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/control_500km/qualified_observation_result.json) | 원본 검증 근거 |
| qualified_v4 | [test_results.json](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/final_test_evidence/test_results.json) | 원본 검증 근거 |
| methane | [report.json](../methane/outputs/generalization_validation_v1/report.json) | 원본 검증 근거 |
| methane | [report.md](../methane/outputs/generalization_validation_v1/report.md) | 원본 검증 근거 |
| qualified_v4 | [qualified_observation_v4_final.manifest.json](../dist/qualified_observation_v4_final.manifest.json) | 원본 검증 근거 |
| qualified_v4 | [qualified_observation_v4_final.replay.json](../dist/qualified_observation_v4_final.replay.json) | 원본 검증 근거 |

## 재현

각 분야 README와 docs/VALIDATION.md(스케줄링은 VALIDATION_RESULTS.md)의 명령을 사용합니다. 동결 v4의 재실행은 QUALIFIED_OBSERVATIONS.md를 따릅니다. ZIP의 SHA-256과 대표 출력 목록은 publication_manifest.json에 있습니다.
