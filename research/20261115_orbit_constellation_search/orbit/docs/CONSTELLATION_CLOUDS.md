# 구름 가정 후처리와 Stage4 API

이 도구는 새 작업 사본의 기하학적 접근창을 후처리한다. 궤도, 관측 기하,
ADCS, 계약 1.1.0 출력과 기존 `proposal_metrics.simulate_clouds`를 바꾸지 않는다.
맑음 확률 0.3/0.5는 합성 가정이며 실제 기상, 촬영·검출 성공을 뜻하지 않는다.

## 결과 전에 고정한 방법

`control/CLOUD_METHOD.json`의 SHA256는
`3a79e1508bf2698a91a34b4328c6611402c1fe3b7f9e27f1756b2845f544e5da`이다.
생산 계산은 seed 20261115와 20회 반복을 사용한다. 원안 G 회귀만 기존 seed
20261114와 기존 기간별 재시작 규칙을 그대로 재현한다.

지역 pass 모형은 `start_s, satellite_id, pass_id`로 정렬한 ANY pass에 난수를
하나씩 적용한다. 25/50/75% tier는 같은 ANY 실현의 부분집합이다. 후보 ID나
분류에 따라 유리한 seed를 고르지 않는다. 월별 결과도 같은 연간 실현의
부분집합이며 월마다 난수를 다시 시작하지 않는다.

지역 pass의 독립 Bernoulli와 KST 일별 Markov, 시설별 P 기회의 독립
Bernoulli와 별도 시설별 Markov를 구분한다. 일별 Markov는 정상 맑음 확률
p에서 시작하고 cloudy→clear=1/L, clear→cloud=(1-p)/(pL), L=3/5일을 쓴다.
p=0.3, L=3에서는 일별 자기상관이 음수이므로 모든 Markov 사례의 공백이
항상 더 커진다고 주장하지 않는다. 지역 전체에 같은 상태를 적용하는 가정과
각 시설에 독립 일별 상태를 적용하는 가정은 서로 다른 공간 상관 모형이다.

## 입력과 실행

ROOT가 확정한 후보 manifest만 실제 Stage4 생산에 사용한다. 자체적으로
새 후보를 골라 생산 계산을 실행하지 않는다. CLI는 다음과 같다.

```text
python -B tools/constellation_clouds.py --root <새 ROOT> --input <cloud_manifest.json> --output <새 출력 경로>
```

manifest는 `cloud_method_sha256`와 `cases` 목록을 갖는다. 각 case 필수 항목:

```json
{
  "case_id": "새 cloud 사례 ID",
  "source_case_id": "실제 geometry receipt의 case_id",
  "source_run_id": "원본 request.json의 실제 run_id",
  "candidate_class": "A",
  "comparison_role": "finalist",
  "site_set": "K68_origin_lat0.0_lon0.0",
  "year": 2025,
  "calendar_year": 2025,
  "epoch_utc": "2025-01-01T00:00:00Z",
  "primary_start_s": 0,
  "primary_end_s": 31536000,
  "normalization_days": 365,
  "available_end_s": 38361600,
  "source_request": {"path": "요청 기준 상대경로", "sha256": "실제 SHA256"},
  "source_windows": {"path": "전체 horizon windows.csv 상대경로", "sha256": "실제 SHA256"},
  "source_result": {"path": "GEOMETRY_COMPLETED.json 또는 RUN_COMPLETED.json 상대경로", "sha256": "실제 SHA256"},
  "site_file": {"path": "시설 JSON 상대경로", "sha256": "실제 SHA256"},
  "initial_kst_solar_certificate": {"path": "해당 연도 Stage1 solar certificate 상대경로", "sha256": "실제 SHA256"}
}
```

위 JSON은 형식 설명이며 실행 결과나 해시가 아니다. 2024 사례는 실제 366일
count 범위와 445일 source horizon, 해당 연도의 태양 증명을 따로 지정한다.
요청 위치 기준 경로와 실제 SHA를 검증한다. receipt의 request/windows SHA,
request.run_id, epoch, 실제 mission.duration과 명시 horizon을 대조한다.
receipt에 run_id가 있으면 추가 대조한다. research case_id와 actual run_id를
서로 대신 쓰지 않는다.

연간 `passes.csv`를 미래 lookahead 자료로 사용하지 않는다. 전체 444/445일
`windows.csv`에서 기존 Stage0 `build_passes`로 pass를 재구성한다. 관측 기회가
없는 미래도 가능하므로 마지막 pass 시각으로 자료 끝을 추정하지 않는다.

## 시간 범위와 지표

기회 수, 맑은 기회/일, 기존 7KST-date 지표의 count 범위는 원래 규칙을 유지한다.
365/366개 연도 날짜의 7-date 묶음은 359/360개이다. 부분 날짜를 표시하고,
온전한 7KST 날짜만의 값과 정확한 168시간 sliding-start 비율도 별도 제공한다.
168시간 값의 분모는 이산 날짜 개수가 아니라 허용 시작시간 영역의 초이다.

지연은 다음 맑은 기회 START까지의 대기로 정의한다. 균등 도착 범위는
온전한 KST 연도/월이며, 연도 첫 UTC epoch 이전 9시간은 각 연도의 Stage1
해석적 상한 증명이 모든 해당 시설에서 태양고도 30도 불가임을 확인해야만
포함한다. count 범위를 미래 lookahead로 늘리지 않는다. 미래 기회가 없으면
중앙값·p90의 CDF 경계와 우측 검열 비율을 기록하고 미확정 값을 null로 둔다.

pass의 공백은 맑은 pass의 실제 visible interval 합집합으로 계산한다.
하나의 pass의 outer span이나 다른 위성과의 겹침이 가시 시간을 부풀리지
않는다. pass START 사이 공백은 가시 구간 조각의 START 공백과 별개이다.
시설 P 공백은 변경하지 않은 기존 P-group 정의를 유지한다.

원시 CSV/JSON에 case/class/role/시설 또는 지역/tier/가정/반복/seed/분모,
실현 해시, 첫날 부분 구간, latency 도착 범위와 실제 horizon을 남긴다.
ANY pass의 전체 clear flag도 JSONL로 보존한다. 비율의 0 분모는 null이다.

## 실제 완료된 회귀와 남은 실행

2026-11-15에 기존 원안 G를 읽기 전용 데이터로 재계산했다. K63/N8의 연간과
4개 90일 범위, 총 10개 CSV·42,600행이 기존 CSV와 SHA256까지 일치했다.
실제 종료코드 0, 실행시간 136.757초였다. 실행 당시 새 helper 소스 snapshot,
원래 seed, 입력 SHA, stdout/stderr는 새 ROOT의
`stage4_cloud_legacy_regression_v1/`와
`control/CLOUD_LEGACY_REGRESSION_EXECUTION.json`에 있다. 이 회귀는 새 궤도
실행이나 후보 Stage4 생산으로 표시하지 않는다.

전용 단위시험은 공통 난수/tier 중첩, 후보 ID 독립 seed, 일별 지역 상태,
7KST/168h 분모, full-KST 도착 범위, lookahead와 검열, 원본 시설 모형 prefix,
가시 구간 합집합, source 계보 및 연도별 첫 9시간 증명을 검사한다.
확정 후보·SSO 입력이 전달되면 별도 새 출력 폴더로 실제 생산을 실행한다.
