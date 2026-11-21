# 완료 및 증거 감사

`tools/constellation_completion_audit.py`는 계산을 실행하지 않는 별도 감사 CLI다. 원본 프로젝트와 이전 결과를 수정하지 않는다. 목표 수치 미달은 작업 미완료와 다르다. 실제 시뮬레이션과 필요한 증거가 끝났다면 목표 미달이나 과학적 가드 실패도 유효한 결론이다. 반대로 필요한 실행·파일·계보가 없으면 `pending`, 손상·불일치는 `failed`다. 필수 항목이 모두 통과한 경우에만 `completion_eligible=true`다.

이 도구의 준비 완료는 전체 연구 완료를 뜻하지 않는다. 실행 중인 탐색, 아직 동결되지 않은 최종 후보, 미실행 2024 확인은 계속 pending으로 출력한다. 동결된 2025 선택 기록을 검증하기 전에는 2024 결과를 열지 않는다. 최초 9시간의 관측자 전용 태양 인증은 궤도 holdout 결과와 구별한다.

새 경로로 인덱스 초안을 만든다. 최종 생산이 끝난 뒤에는 변하는 진행 파일을 다시 해시한 별도의 최종 인덱스를 사용한다.

```powershell
python -B tools/constellation_completion_audit.py --root C:\SPACE\AI_server_runs\20261115_orbit_constellation_search --write-template --output control/COMPLETION_EVIDENCE_INDEX_PREVIEW_V2.json
python -B tools/constellation_completion_audit.py --root C:\SPACE\AI_server_runs\20261115_orbit_constellation_search --index control/COMPLETION_EVIDENCE_INDEX_FINAL.json --output control/COMPLETION_AUDIT_FINAL.json
python -B -m unittest discover -s tests -p test_constellation_completion_audit.py -v
```

종료 코드는 passed 0, pending 2, failed 1이다. 출력 경로가 이미 있으면 덮어쓰지 않는다. 서버에서는 `--root /home/kimminje/SPACE_AI/runs/20261115_orbit_constellation_search`를 사용한다. 현재 NEW root의 서버/PC 절대경로는 상대경로와 동일한 위치로 엄격히 해석한다. 이전 결과의 절대경로는 별도 portable alias가 없는 한 자동으로 신뢰하지 않는다.

인덱스의 참조는 `{path, sha256}`다. 새 요약 파일을 만드는 생산기를 수정할 필요는 없다. 읽기 전용 adapter receipt를 결과 폴더에 추가할 수 있다. 출처 JSON과 로그는 그대로 보존한다. 아직 정해지지 않은 생산 스키마는 근거 없이 완료로 간주하지 않고 pending으로 남긴다.

다음 범위를 확인한다.

- 동결 정의, 8개 궤도 × 5개 지점군의 Stage0, 기존 Claude 수치 25개와 일별·통과별·월별·4등급 CSV.
- Stage1의 조명 불가능 날짜, 월별 태양 허용 시간, 30/25/20도 상한. 느슨한 증명 상한과 탐색에서 얻은 최선은 구별한다.
- 실제 순차 탐색의 25회 이상·8회 연속 무개선·58개 starter·C3 진단. 계산 실패를 완료된 과학적 기각으로 세지 않는다.
- 2025만 이용한 최대 3개 A/B 후보 동결과 실제 supervisor 시작 시각. 2024 원안/후보, 양해의 30개 위상, 같은 고도·3기의 네 SSO × 실제 30개 분모, 6개 민감도.
- 각 원안/후보의 9개 실제 365일 유지 실험, 9×3개 실제 120km/25년 수명, 60/220/1000초 예시 추진기 연료. RAAN 유지와 위상 유지, 대표 운용상태 수명과 5년 유지 종료상태 폐기를 혼동하지 않는다.
- 무제어의 공학적 최초 경계와 접근 성능 가드 분석을 분리한다. 고도 경계를 연간 접근 성능의 최초 실패라고 바꾸지 않는다.
- 두 roll의 각속도·각가속도·표적 전환각 분포. 하드웨어 능력 판정이 아니다.
- 두 계절의 실제 90일 full-force GMAT와 네 같은 조건 SSO, J2 비교. 실제 원시 궤적은 실행 명령·종료 코드·해시·프레임·km/m·시간 간격·120km 종료 상태를 검사한다. gzip은 원본 해시를 복원 검증한다.
- 별도의 30일 여름/겨울 K63+N8 독립 기하. 전파 검증과 독립 관측 기하는 구별한다.
- 구름 0.3/0.5 × 독립/L3/L5 × 20회, 통과/단일 지점, 네 등급 공통 난수, 7KST와 정확 168시간, lookahead와 검열.
- 시작/종료 90개 시험과 새 시험, 수치 anchors, 공식 fixture/model CLI. 공식 결과와 CSV·mission/contract/parameters 해시를 별도로 읽어 확인하고 공통 `validation.science`를 변경하지 않는다.
- 보호 대상 223/5125/242개 해시, 한국어 보고서/CLAIMS, 한국어 그림 5개와 재생성 소스, overlay/diff/수정 이유, 미실행·실패 목록, 원본 8개 입력의 portable 복사.

유지·수명 raw 감사 receipt는 실제 사례/부모 상태/명령/원시 파일을 검사한 별도의 기록을 가리켜야 한다. 최소 필드는 유지 `{status,actual_force_scenarios:9,actual_days_per_scenario:365,artifacts}`, 수명 `{status,actual_satellite_cases:27,artifacts}`다. 이 receipt의 `artifacts`는 NEW root 기준 상대경로와 SHA다. 요약의 성공 boolean만으로 raw 감사가 대체되지 않는다.

보고서·그림은 기계 검사 외에 별도 해시된 실제 검토 기록이 필요하다. 원안/가드/분모/범위·합성 점/맑음 가정/위상 모집단 불변성·Class B/C 표현을 검토한다. 시각 검토 없이 PNG 파일이 있다는 이유만으로 한국어 축이 정상이라고 판정하지 않는다. 실제 각도 ±5도 강건성을 주장하면 `TRUE_GAP_SPACING_SUPPLEMENT_METHOD.json`의 여섯 실제 코너 증거도 필요하다. 여섯 코너는 연속 내부 전체의 증명이 아니다.

최종 audit 자신의 SHA를 자기 입력에 넣지 않는다. 먼저 원시 자료·보고서·코드의 preseal manifest를 검사하고 audit를 생성한 뒤, root가 audit까지 포함한 전역 delivery manifest를 생성·검증한다. 최종 봉인 단계는 순환 해시 없이 별도로 기록한다.
