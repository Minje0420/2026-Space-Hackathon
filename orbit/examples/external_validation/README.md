# GMAT 외부 검증 입력

이 폴더의 입력과 생성기는 다른 분야 폴더 없이 실행할 수 있다. `*_model.json`은 기존 계약 1.1.0의 `orbit.analyze` 요청이고, 번호만 붙은 JSON은 별도 `validate_external.py` 요청이다. 파일 경로는 각 요청 JSON의 위치를 기준으로 해석한다.

| 순서 | 사례 | 구성 | 힘 모델 |
|---|---|---|---|
| 01 | `01_two_body` | 500 km, 40°, sat-A 1기 | 중심 지구 2체 |
| 02 | `02_j2_frozen_cip` | 500 km, 40°, sat-A 1기 | 자체 epoch CIP 고정축과 맞춘 GMAT J2 |
| 03 | `03_original_500km` | 500 km, 40°, 3기, RAAN 0/120/240°, u=0 | epoch CIP 고정축 J2 |
| 04 | `04_changed_650km_v4` | 650 km, 40°, 3기, RAAN 0/1/2°, u=0 | epoch CIP 고정축 J2 |

최종 순서는 `01_two_body → 02_j2_frozen_cip → 03_original_500km → 04_changed_650km_v4`다. `02_j2_frozen_cip.json`은 기존 `02_j2_probe_model.json`의 동일 초기 상태·상수·임무 해시를 참조하며, 외부 GMAT의 `gmat.axis_policy="frozen_cip"`만 명시한다. 자체 과학 모델은 바꾸지 않는다. Custom FrozenEarth 중심 ICRF 상대 상태와 SPICE 고정 FK로 현재 모델의 epoch CIP 축을 표현하며, 실제 지구축 운동을 재현했다고 주장하지 않는다.

기존 `02_j2_probe.json`은 `native_earth` 기본값을 사용하는 별도 진단 사례로 보존한다. GMAT 기본 지구 중력축과 자체 고정 CIP는 다르다. 실제 1일 native 대조의 위치 최대차 약 1.429 m·속도 최대차 약 0.001582 m/s는 사전 고정 기준 1 m·0.001 m/s를 넘었으며, 최종 정합 시험의 성공 근거로 쓰지 않는다. 원본 요청과 실패 출력은 바꾸지 않는다.

모두 epoch `2025-06-21T00:00:00Z`, 기간 86,400 SI초다. 두 합성 점 표적은 (36°N, 127°E)와 (36.5°N, 128°E)이며 실제 시설 자료가 아니다. Off-nadir 최대 30°, 지상 태양 고도 최소 30°, `cloud_fraction=0`의 맑음 가정을 유지한다. 모델 ephemeris는 5초 간격이다.

`sources/`의 두 JSON은 기존 qualified design v4 동결 실행의 원본 요청을 바이트 단위로 복사한 자료다. 별도 계산을 새 실행으로 보이게 하기 위해 원본의 이름·해시를 바꾸지 않았다. `provenance.json`에 원본 파일·임무 해시와 새 요청의 실제 해시를 각각 기록한다. 650 km 원본의 `assumptions.orbit`에 남아 있던 과거 500 km 설명은 새 요청에서 실제 위성 배열에 맞게 바로잡았다. 원본 사본은 그대로 보존한다.

```powershell
.venv/Scripts/python.exe tools/generate_external_cases.py --force
.venv/Scripts/python.exe validate_external.py --input examples/external_validation/01_two_body.json --output outputs/new_external_01
.venv/Scripts/python.exe validate_external.py --input examples/external_validation/02_j2_frozen_cip.json --output outputs/new_external_02
.venv/Scripts/python.exe validate_external.py --input examples/external_validation/03_original_500km.json --output outputs/new_external_03
.venv/Scripts/python.exe validate_external.py --input examples/external_validation/04_changed_650km_v4.json --output outputs/new_external_04
.venv/Scripts/python.exe run.py --mode model --input examples/external_validation/03_original_500km_model.json --output outputs/new_500km_model
.venv/Scripts/python.exe run.py --mode model --input examples/external_validation/04_changed_650km_v4_model.json --output outputs/new_650km_model
```

기준을 먼저 `validation/gmat/criteria.json`에 고정한 뒤 생성해야 외부 요청에 그 파일의 실제 SHA256이 들어간다. `--force`는 명시적 재생성 전용이며 이미 저장된 실행 결과를 다시 쓰지 않는다. GMAT 실행 파일 경로가 `null`이면 CLI의 정해진 탐색 정책을 사용한다. 특정 설치를 선택하려면 요청의 `gmat.executable`을 해당 JSON 기준 경로로 지정한 새 요청을 만들고 파일 해시를 새로 기록한다.

이 입력으로 비교하는 관측창은 기하학적 부모 창이다. ADCS 적격 부분 창이나 105초 촬영 성공을 새로 증명하지 않는다. 다른 궤적을 같은 자체 관측 기하 함수에 넣는 비교는 전파 차이의 영향 검사이며, 독립적인 관측 기하 구현 검증과 구분한다.
