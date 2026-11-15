# 동결 후보의 무제어 연간 관측 분석

`tools/constellation_annual_candidate_access.py`는 새 관측 후처리기다. 기존 전파, 보간, 관측 기하, 자세 요구량, 통계와 보존 조건 코드를 수정하지 않고 호출한다. 2024 선택이나 탐색을 실행하지 않는다.

- 입력: `stage3/finalist_annual_coast30_diagnostics_v1/SUMMARY.json`의 완료된 27조건 진단과 `qualified` 목록.
- 통과 조건만 입력: 고정된 1 m·0.001 m/s 표현 검사, 실제 첫 365일, 세 위성의 서로 다른 실제 원시 전파 계보, 상태 파일 SHA를 확인한다. 실패·부분 자료를 관측 계산에 넣지 않는다. 통과한 조건을 유리하게 골라 누락하는 것도 거부한다.
- 조건 일치: 해당 후보의 J2 요청·시간창과 비교한다. 보존 조건의 기준은 원안이다. 실제 설계 고도 500/530 km를 사용한다. 위성 3기·각 50 kg·태양 고도 30°·off-nadir 30°를 유지한다.
- 분류: 원시 `candidate_class/source_class`는 실행 당시 값을 보존한다. 최신 `reported_class`는 별도 보고 분류 맵의 해시로 연결한다. 분류 변경으로 동결 선택이나 수치를 고치지 않는다.
- 시간: 첫 KST 날짜의 누락된 9시간은 해당 연도·모든 지점을 포함한 엄격한 태양 증거로만 보완한다. 365일 이후 위성 상태를 만들지 않는다. 연간 대기 시간의 우측 검열과 경계 통과의 미식별 범위를 보존한다.
- 산출물: 후보/힘 조합별 원시 접근 CSV, J2 대조 CSV, 일별·통과별·월별 통계, 봄·여름 90일 지표, 응시/각속도 요구량, 원안 대비 보존 조건을 쓴다. 실제 부모 run ID와 원래 창 ID·입력 해시를 남긴다.
- 높이: 샘플에서 확인되는 위반은 실패다. 샘플이 통과하더라도 연속 높이 인증으로 바꾸지 않는다. 별도 보간곡선 높이 증거는 후속 작업이다.
- 완료 범위: `actual_access_cases/qualified_export_cases`와 전체 `planned_force_conditions`를 구분한다. 통과가 0개이면 상태는 `not_run`이다. 처리가 완료되어도 성능 조건은 실패 또는 대기일 수 있다. 이를 운용 채택으로 표현하지 않는다.

명목 조건의 새 실제 실행을 쓰는 경우에는 원래 27조건 진단을 수정하지 않는다. 별도 replacement SUMMARY의 `source_artifacts.source_kind="fresh_joint_native15s"`는 면적 0.25 m²·태양활동 150 sfu인 조건에만 허용한다. 이때 실제 부모는 세 위성을 함께 전파한 **한 실행**이며, `actual_parent_runs` 한 행의 `satellite_ids` 세 개와 상태 파일 세 개를 확인한다. `superseded_source={path,sha256}`로 동일 후보·동일 조건의 실패한 옛 진단을 확인한다. 한 실행을 세 실행으로 복제 집계하지 않는다. 나머지 24조건의 관측 미실행과 기존 실패는 유지한다. 공학적 최초 보존 조건 위반 9그룹과 명목 연간 관측 성과 1그룹을 혼동하지 않는다.

재현 명령은 새 출력 폴더를 사용한다.

```text
python -B tools/constellation_annual_candidate_access.py --root <새 실행 루트> --input stage3/finalist_annual_coast30_diagnostics_v1/SUMMARY.json --output stage3/finalist_annual_access_v1 --workers 3
python -B -m unittest tests.test_constellation_annual_candidate_access -v
```

시험은 원안과 후보 고도의 불일치, source_run_id 불일치, 표현 기준 완화, 부분 시간 범위, 누락/손상 상태, 계보 중복, 미선택 후보, 분류 소급 변경, 진단 격자 누락과 유리한 통과 조건 누락을 검출한다. 이 시험은 실제 외부 전파나 실제 관측 실행을 대신하지 않는다.
