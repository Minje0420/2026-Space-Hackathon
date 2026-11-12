# 산출 파일과 열 정의

기계 판독 원본은 `contracts/contract.json`이다. 다음 표는 버전 1.1.0의 읽기용 목록이다.

## ephemeris

파일: `ephemeris.csv` · 형식: csv · 스키마: `ephemeris.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| satellite_id | {"type": "string", "minLength": 1} |
| time_s | {"type": "number", "minimum": 0} |
| frame | {"const": "GCRS", "type": "string"} |
| x_m | {"type": "number"} |
| y_m | {"type": "number"} |
| z_m | {"type": "number"} |
| vx_m_s | {"type": "number"} |
| vy_m_s | {"type": "number"} |
| vz_m_s | {"type": "number"} |

고유 키: satellite_id, time_s

## observation_windows

파일: `observation_windows.csv` · 형식: csv · 스키마: `observation_windows.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| window_id | {"type": "string", "minLength": 1} |
| satellite_id | {"type": "string", "minLength": 1} |
| facility_id | {"type": "string", "minLength": 1} |
| start_s | {"type": "number", "minimum": 0} |
| end_s | {"type": "number", "minimum": 0} |
| off_nadir_max_deg | {"type": "number", "minimum": 0, "maximum": 90} |
| sun_elevation_min_deg | {"type": "number", "minimum": -90, "maximum": 90} |
| cloud_fraction | {"type": "number", "minimum": 0, "maximum": 1} |

고유 키: window_id

## maneuver_estimates

파일: `maneuver_estimates.csv` · 형식: csv · 스키마: `maneuver_estimates.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| transition_id | {"type": "string", "minLength": 1} |
| satellite_id | {"type": "string", "minLength": 1} |
| from_window_id | {"type": "string", "minLength": 1} |
| to_window_id | {"type": "string", "minLength": 1} |
| reference_time_s | {"type": "number", "minimum": 0} |
| duration_s | {"type": "number", "minimum": 0} |
| energy_wh | {"type": "number", "minimum": 0} |
| peak_torque_nm | {"type": "number", "minimum": 0} |
| peak_momentum_nms | {"type": "number", "minimum": 0} |

고유 키: transition_id

## tracking_capability

파일: `tracking_capability.csv` · 형식: csv · 스키마: `tracking_capability.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| window_id | {"type": "string", "minLength": 1} |
| max_tracking_s | {"type": "number", "minimum": 0} |
| pointing_error_rad | {"type": "number", "minimum": 0} |
| peak_rate_rad_s | {"type": "number", "minimum": 0} |
| peak_torque_nm | {"type": "number", "minimum": 0} |
| peak_momentum_nms | {"type": "number", "minimum": 0} |

고유 키: window_id

## energy_budget

파일: `energy_budget.csv` · 형식: csv · 스키마: `energy_budget.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| satellite_id | {"type": "string", "minLength": 1} |
| time_s | {"type": "number", "minimum": 0} |
| generation_w | {"type": "number", "minimum": 0} |
| baseline_load_w | {"type": "number", "minimum": 0} |
| soc_fraction | {"type": "number", "minimum": 0, "maximum": 1} |
| usable_energy_wh | {"type": "number", "minimum": 0} |

고유 키: satellite_id, time_s

## observation_schedule

파일: `observation_schedule.csv` · 형식: csv · 스키마: `observation_schedule.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| observation_id | {"type": "string", "minLength": 1} |
| satellite_id | {"type": "string", "minLength": 1} |
| facility_id | {"type": "string", "minLength": 1} |
| window_id | {"type": "string", "minLength": 1} |
| start_s | {"type": "number", "minimum": 0} |
| end_s | {"type": "number", "minimum": 0} |
| mode | {"type": "string", "enum": ["inspection", "quantification"]} |
| priority_score | {"type": "number", "minimum": 0} |

고유 키: observation_id

## scheduling_decisions

파일: `scheduling_decisions.json` · 형식: json · 스키마: `scheduling_decisions.schema.json`

세부 필드와 null 허용 범위는 `contracts/schemas/scheduling_decisions.schema.json`에서 확인한다.

## power_timeline

파일: `power_timeline.csv` · 형식: csv · 스키마: `power_timeline.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| satellite_id | {"type": "string", "minLength": 1} |
| time_s | {"type": "number", "minimum": 0} |
| generation_w | {"type": "number", "minimum": 0} |
| load_w | {"type": "number", "minimum": 0} |
| soc_fraction | {"type": "number", "minimum": 0, "maximum": 1} |
| unserved_energy_wh | {"type": "number", "minimum": 0} |

고유 키: satellite_id, time_s

## power_assessment

파일: `power_assessment.json` · 형식: json · 스키마: `power_assessment.schema.json`

세부 필드와 null 허용 범위는 `contracts/schemas/power_assessment.schema.json`에서 확인한다.

## enhancement_grid

파일: `enhancement_grid.csv` · 형식: csv · 스키마: `enhancement_grid.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| row | {"type": "integer", "minimum": 0} |
| column | {"type": "integer", "minimum": 0} |
| enhancement_ppm_m | {"type": ["number", "null"]} |

고유 키: row, column

## grid_metadata

파일: `grid_metadata.json` · 형식: json · 스키마: `grid_metadata.schema.json`

세부 필드와 null 허용 범위는 `contracts/schemas/grid_metadata.schema.json`에서 확인한다.

## reference_mask

파일: `reference_mask.csv` · 형식: csv · 스키마: `reference_mask.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| row | {"type": "integer", "minimum": 0} |
| column | {"type": "integer", "minimum": 0} |
| is_plume | {"type": "boolean"} |

고유 키: row, column

## plume_mask

파일: `plume_mask.csv` · 형식: csv · 스키마: `plume_mask.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| row | {"type": "integer", "minimum": 0} |
| column | {"type": "integer", "minimum": 0} |
| is_plume | {"type": "boolean"} |

고유 키: row, column

## plume_candidates

파일: `plume_candidates.csv` · 형식: csv · 스키마: `plume_candidates.rows.schema.json`

| 열 | 타입과 범위 |
| --- | --- |
| scene_id | {"type": "string", "minLength": 1} |
| plume_id | {"type": "string", "minLength": 1} |
| centroid_row | {"type": "number", "minimum": 0} |
| centroid_column | {"type": "number", "minimum": 0} |
| pixel_count | {"type": "integer", "minimum": 1} |
| area_m2 | {"type": "number", "minimum": 0} |
| max_enhancement_ppm_m | {"type": "number"} |
| mean_enhancement_ppm_m | {"type": "number"} |

고유 키: scene_id, plume_id

## detection_summary

파일: `detection_summary.json` · 형식: json · 스키마: `detection_summary.schema.json`

세부 필드와 null 허용 범위는 `contracts/schemas/detection_summary.schema.json`에서 확인한다.
