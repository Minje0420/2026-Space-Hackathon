# 군집 지표와 궤도측 자세 요구량 API

이 파일과 새 도구만 추가했다. 이전 결과와 원본 프로젝트의 코드·문서·산출물은 수정하지 않는다.

## Pass와 visit

`tools.constellation_metrics.analyze_constellation`은 기존 위성별·지점별 접근창을 입력받는다. 동역학이나 좌표 변환을 실행하지 않는다.

- Pass는 위성 하나의 모든 선택 지점 접근을 종료→다음 시작 공백이 **600초 미만**이면 연결한 것이다. 600초는 합치지 않는다.
- 가시 시간은 접근 구간 **합집합 길이**다. 처음 시작→마지막 종료의 span과 다르다.
- 크기는 통과 중 누적된 고유 지점 수다. 동시 가시 지점 수가 아니다.
- 63점의 any/25%/50%/75% 문턱은 1/16/32/48점이다. 먼저 pass를 만든 뒤 문턱으로 선별한다.
- Visit은 각 tier의 pass를 먼저 고른 뒤, 연속 pass 시작 간격이 **1800초 미만**인 것을 위성 구분 없이 전이적으로 연결한다. 더 작은 tier pass들을 합쳐 상위 tier로 승격시키지 않는다.
- 일별 횟수는 시작 시각의 KST 날짜에 배정한다. histogram의 `4`는 4회 이상이다.

```python
result = analyze_constellation(
    all_windows, facilities, "2025-01-01T00:00:00Z", 0, 365*86400,
    calendar_year=2025, available_end_s=444*86400,
    run_id=request["run_id"], site_set="K68_origin_lat0.0_lon0.0",
    candidate_class="A_original", known_no_access_intervals=[(-32400, 0)],
)
annual = result["statistics"]["year"]
any_pass = annual["tiers"]["any"]["passes"]
latency = annual["latency"]["pooled_equal_site_uniform_time"]
```

`statistics`는 year와 KST 월별 `m_01`~`m_12`를 가진다. 각 tier에 passes와 visits의 횟수·평균 가시 시간·크기·일별 분포·무기회 연속 날짜·공백을 함께 보존한다. `pass_rows`, `visit_rows`, `daily_rows`, `latency_rows`는 저장할 수 있는 dictionary 목록이다.

## 정확한 균일 도착 재방문 대기

- 주지표는 연속 시간에 균일하게 도착한 요청이 **다음 P 기회 시작**까지 기다리는 시간이다. 이미 열린 창 중간에 도착해도 0초로 바꾸지 않는다.
- 연간 도착 구간은 KST 2025년 전체다. epoch 기준 `[-32400, 365*86400-32400)`초다. 월별도 KST 달력 경계다.
- 첫 9시간은 전파하지 않았지만 이전 독립 태양 상한 증거가 30도 미만임을 보였다. 이 증거가 없으면 해당 prefix를 조용히 무기회로 처리하지 않고 오류를 낸다.
- 대기 시간의 균일 구간 혼합으로 CDF를 정확히 만들고 선형 조각을 역산한다. 시간 샘플이나 난수로 분위수를 추정하지 않는다.
- 444일 look-ahead를 사용해 연말 요청의 다음 기회를 확인한다. 미래 시작을 알 수 없는 도착 질량은 오른쪽 검열로 표시한다. 식별되지 않는 분위수·최댓값은 `None`이며 하한/상한을 함께 준다.
- 최댓값은 연속 균일 도착의 essential supremum이다. 확률 0인 정확한 기회 시작점은 분포를 바꾸지 않는다.
- pooled 주지표는 지점×시간에 같은 가중치를 둔 혼합 CDF다. 지점별 분위수의 평균과는 다르며 둘 다 저장한다.

## 원안 재집계

`tools/constellation_stage0.py`는 이전 8개 비교 궤도×5개 사이트군을 읽기만 한다. 요청·창·기존 통계·정의·첫 9시간 태양 증거의 해시를 검증한다. 출력 경로는 새 실행 루트 안의 새 폴더여야 한다. 25개 Claude 비교는 정수 횟수의 정확 일치와 원문에 제시된 소수 자리 반올림으로 확인한다. 결과 차이 때문에 정의를 바꾸지 않는다.

## 각속도 guard와 요구량

`tools.constellation_quality.rate_guard(windows, request, trajectory_eval, rotation_at)`는 모든 제공 접근에서 기존 `proposal_quality.tracking_geometry`와 같은 0.5초 표본·기존 peak refinement를 사용한다. 원시 fixed-north 최대 각속도와 60초 이상 비율을 반환한다. 1.15배는 별도 보고값이다. 빈 접근 목록은 `not_assessed`다.

`requirements_rows`는 같은 기존 quality 열에 두 roll의 각가속도를 더한다. 각가속도는 각속도 **벡터**의 시간 미분 크기이며, 각속도 크기의 미분이 아니다. 기본은 0.5초 표본과 ±0.25초 중앙 차분이다. 궤적 지평선에서만 2차 one-sided 차분을 사용하고 외삽하지 않는다. 0.25/0.125초 대조를 별도로 기록한다.

`slew_rows`는 각 pass의 처음 보이는 고유 지점을 시작 시각·시설 ID 순서로 고정한다. 모든 가시 합성점을 잇는 요구량 예시이며 4~5개를 선별한 실제 검사 스케줄이 아니다.

- 두 표적 시작 사이 시간은 노출을 0초로 둔 예시의 가용 시간이다.
- 앞 창 종료→다음 창 시작의 부호 있는 gap과 overlap을 별도 보존한다. 겹치는 전체 창을 순차 실행 가능하다고 바꾸지 않는다.
- Fixed-north는 두 시작 태도의 전체 회전각이다.
- 자유 optical roll 값은 두 LOS를 맞추는 기하학적 최소 정렬각이다. 고유한 실제 roll 이력이나 기동 프로파일이 아니다.
- 같은 handover 시각의 표적 LOS 각차도 따로 준다.
- 각도/시간은 필요한 평균 각속도의 기하학적 하한이다. 실제 제어기·휠·노출 안정성의 합격 판정이 아니다.

전체 요구시트 CLI는 `constellation_requirements_run.py --root <새ROOT> --input <analysis_requests/file.json> --output <새폴더> --workers 16`이다. 입력 경로는 원래 분석 JSON 위치 기준이다. 출력에 보존한 입력 사본은 raw provenance이며, 재실행에는 원래 `analysis_requests`의 JSON을 사용한다. Windows 관리환경의 named-pipe 제한이 있으면 Linux 서버에서 실행한다.

원안의 38,630개 K63+N8 접근을 서버에서 다시 계산한 기존 numeric quality 열은 이전 CSV와 정확히 일치했다. 새 각가속도와 slew는 자세 담당 부문에 전달할 요구량이며 하드웨어 능력·촬영·검출 성공을 입증하지 않는다.
