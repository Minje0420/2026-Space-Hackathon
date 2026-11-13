# 궤도 GMAT 외부 검증 인계

2026-11-13. 이번 기능은 기존 궤도 모델을 교체하지 않는 별도 검증 CLI다. 공통 규격 변경 요청은 없다. 계약·스키마 버전은 **1.1.0**, 기존 `run.py --mode model --input ... --output 새폴더`와 공식 `ephemeris`, `observation_windows` 출력은 그대로다. 공통 실행기가 기록하는 `validation.science=not_assessed`도 유지한다. GMAT 비교의 별도 판정은 `validation_summary.json`에만 기록한다.

## 인계할 구현과 자료

- `validate_external.py`, `validation/gmat/`의 Python 구현과 사전 고정 `criteria.json`.
- `examples/external_validation/`: 모델·외부 요청, 새 입력의 실제 mission/parameters/contract/file 해시, 보존된 500/650 km 동결 입력 사본과 생성 provenance. 입력의 상대경로는 각 요청 JSON 위치 기준이다.
- `tools/generate_external_cases.py`: 자체 사례 재생성. `tools/run_external_suite.py`가 있으면 순서 실행에 사용하며 개별 실행 CLI는 `validate_external.py`다.
- `outputs/gmat_external_final_20261113_v2/`: 최종 새 실행의 사례별 `validation_summary.json`, 실제 명령·종료 코드·버전, 원본 GMAT 스크립트·COF·FK·위치/속도 출력·로그, 실행한 소스 사본, 비교 CSV/JSON 및 PNG/SVG·한국어 설명. 최종 숫자는 [EXTERNAL_VALIDATION.md](EXTERNAL_VALIDATION.md)의 표와 각 summary를 함께 확인한다.
- `validation/gmat/install_evidence/`: 공식 배포 출처·실행 파일/ZIP/설치 자료 해시·실제 도움말·버전·설치 smoke, 독립 연속 전파 시험, 고정축 확인 및 원자료 manifest.
- `outputs/gmat_external_audit_20261113_v2/`, `outputs/gmat_standalone_20261113_v1/`: 독립 해시·수치 재감사와 다른 네 분야 없는 새 소스 사본의 실제 650 km 외부 실행 결과. `tools/audit_external_outputs.py`, `tools/run_external_standalone_smoke.py`로 재현한다.
- [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md), [EXTERNAL_VALIDATION.md](EXTERNAL_VALIDATION.md), [INSTALLATION.md](../validation/gmat/INSTALLATION.md).

설치된 `validation/gmat/vendor/bin/GmatConsole.exe` 또는 별도 공식 설치를 사용한다. 별도 실행 파일은 외부 요청의 `gmat.executable` 상대경로나 현재 프로세스의 `GMAT_EXECUTABLE`로 지정한다. 전역 PATH·Python 환경 변경은 필요 없다. 고정 CIP 비교에는 해당 공식 설치의 `data/planetary_ephem/spk/DE405AllPlanets.bsp`가 필요하며 실제 사용 파일의 SHA256을 사례 설정에 기록한다. 설치본 없이 스크립트만 생성한 결과를 외부 검증 완료로 취급하지 않는다.

## 판정과 사용 범위

1. **동일 단순화 힘 모델 대조:** 고정 CIP 모드는 GMAT `FrozenEarth` custom Planet의 NAIF399·DE405 위치 kernel과 고정 SPICE FK를 사용한다. 입력/보고 원점도 `FrozenEarth`, 축은 ICRF다. FK z축은 자체 모델의 epoch `erfa.c2i06a(TT)[2]`와 동일한 값이다. 원래 Cartesian 상태·GM·반경·WGS84 기하학적 J2를 그대로 사용하며 결과에 맞춘 상태/축 보정을 하지 않는다. 항력·J3 이상·비축대칭항·제3체·SRP·조석·상대론을 양쪽에서 제외한다. 이 정합은 실제 시간별 지구 중력장을 검증했다는 의미가 아니다.
2. **native 지구축 차이 대조:** `outputs/gmat_external_20261113/02_j2_probe_v2/validation_summary.json`의 연속 전파는 native GMAT Earth 축과 자체 고정 CIP를 비교했다. 위치 최대차 약 **1.429355 m**, 속도 약 **0.00158211 m/s**로 사전 기준 1 m·0.001 m/s를 초과해 **failed**다. 계수와 차수만 맞춘 native 설정을 동일 힘 모델로 인증하지 않는다. 이 기록을 고정축 정합 사례의 성공 수치와 섞지 않는다.
3. **관측창 대조:** GMAT가 실제 계산한 궤적에 기존 자체 `AccessAnalysis`를 적용한다. 같은 가림·WGS84·off-nadir·태양고도·시간/EOP 정책을 사용하므로 전파 차이가 관측창에 미치는 영향을 검사한다. **GMAT 독립 관측 기하 검증은 `not_run`**이며 GMAT ContactLocator나 별도 태양·가림 구현과의 검증이라고 표현하지 않는다.
4. **임무 적합성:** 기하학적 부모 시간창만 대조한다. ADCS 추적·105초 노출·전력·일정·실제 촬영·메탄 검출을 이번 GMAT 검사로 재인증하지 않는다. 500 km 원래 배치와 650 km v4 지역 집중 배치는 별도 입력·별도 사례다. 기존 동결 v4 결과는 읽기만 했고 이름/해시만 바꾼 재실행 결과를 만들지 않았다.

## 부분 창과 공통 출력

이번 검증기는 기존 관측창을 잘라 새 적격 부분 창을 만들지 않는다. 자체 창과 GMAT 궤적의 창은 검증 전용 JSON/비교 CSV로만 저장하고 공식 공통 CSV 대신 후속 분야에 주입하지 않는다. 따라서 ADCS·스케줄러에 전달할 공식 창 ID/부모 계보/입력 해시는 기존 통합 절차를 따른다. 나중에 부분 창을 만들면 새 ID, 부모 ID, 사용한 입력 해시·시작/종료를 보존하고 관련 분야의 실제 재계산을 다시 수행해야 한다.

## 실패와 재현 기록

반복 `Propagate` 정지/재시작 방식의 초기 실행은 초단위 epoch 반올림을 누적해 2체 위치 약 8.5 m 오차를 만들었다. 실패 기록은 `outputs/gmat_external_20261113/01_two_body_v1/` 등에 보존했다. 단일 연속 `Propagate`와 실제 적분 시각의 ReportFile 출력으로 수정했으며, 허용오차는 넓히지 않았다. 이 실패를 자체 모델의 물리 오류 또는 GMAT 코어의 정확도 한계로 일반화하지 않는다.

최종 결과를 인용할 때 사례 ID·run ID·입력/기준/실행 파일 해시·실제 출력 경로를 함께 전달한다. 상태가 `failed`, `blocked`, `not_run`인 결과를 `passed`로 집계하지 않는다. 동결 기록·공통 문서·다른 분야·Notion은 이번 작업에서 수정하지 않았고, GitHub push나 공용 배포 ZIP도 생성하지 않았다.
