# 독립 스케줄러 검증 기록 — 1.1.0

2026-11-12, Windows / Python 3.13.9 / scheduling 자체 가상환경에서 실행했다. 실행·분석은 Python 3.11+ 표준 라이브러리만 사용한다. 실제 위성·시설 데이터와 물리 시뮬레이터는 사용하지 않았다.

아래 초기 검증 수치와 실패 사례는 보완 전 코드의 기록이다. 독립 검증 피드백을 반영한 최신 변경·검증·통합 경계는 문서 끝의 **피드백 수용 후 검증**을 기준으로 확인한다. 기존 보고서와 산출물은 덮어쓰지 않는다.

## 실행

```powershell
python -m venv --without-pip .venv
.\.venv\Scripts\python.exe -X utf8 run.py --mode model --output outputs/final_model
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 scripts/generate_synthetic.py
.\.venv\Scripts\python.exe -X utf8 scripts/compare.py --output outputs/analysis_final --repeats 3
.\.venv\Scripts\python.exe -X utf8 scripts/package_standalone.py
.\.venv\Scripts\python.exe -X utf8 scripts/verify_distribution.py --output outputs/distribution_final
```

이미 존재하는 결과 경로에는 덮어쓰지 않으므로 재실행할 때 새로운 출력 이름을 사용한다. 처음 가상환경 생성의 ensurepip 단계가 실패한 환경에서는 `--without-pip`를 사용했다. 추가 패키지가 없어 pip는 필요하지 않으며, `sys.prefix != sys.base_prefix`로 가상환경 실행을 확인했다.

## 검증 결과

- 단위/회귀 테스트 42개 통과. 작은 무작위 5개 창 사례 8개를 모델과 별도로 작성한 순열 oracle과 대조했다. 소수 초의 추적 한도·엄격한 기동 간격·창 끝점·시간 해상도 경계 회귀도 포함한다.
- 별도 검토에서 중첩·방향별 비용·누락·에너지 한도를 가진 6개 창 무작위 사례 120개도 독립 재귀 oracle과 보상이 일치했다. 이 보조 검토는 상주 테스트 수에 포함하지 않는다.
- 12개 합성 사례, 47개 방법/사례 행, 반복 3회. 독립 제약 위반 0건, 보고서 검증 항목 11개 통과. 각 방법의 결과는 반복 실행에서 동일했다.
- 작은 사례 11개에서 transition_aware와 exact 보상이 일치했다. 120개 창 스트레스에서는 exact를 실행하지 않았고 gap을 null로 기록했다.
- 원본 examples/fixtures, run.py, docs/INTERFACE.md, _interface의 보호 대상 38개 파일은 변경 전 SHA-256와 일치한다. 실제 내용 기반 해시를 가진 새 요청은 synthetic/에만 생성했다.

| 사례 | fixed_order 보상 | greedy 보상 | transition_aware 보상 | exact 보상 |
| --- | ---: | ---: | ---: | ---: |
| transition_trap | 12 | 12 | 14 | 14 |
| missing_direction | 1 | 1 | 2 | 2 |
| replan_soc | 9 | 20 | 31 | 31 |
| stress_120_windows | 342.675 | 113.347 | 301.331 | 미실행 |

transition_trap은 첫 고보상 관측 뒤 비용/시간 때문에 후속 관측을 놓치는 의도적인 반례이다. 전환 기반 탐색은 3개 관측을 골라 14를 얻고 수리 확인 시설 요청을 충족한다. 이 사례를 평균적인 우월성의 증거로 해석하지 않는다. missing_direction은 역방향 행이 정방향 비용을 대신할 수 없음을 보여준다.

energy_snapshots와 energy_snapshots_dense는 3 Wh의 반복 잔량과 관측당 2 Wh 조건이다. 모든 방법이 1개 관측만 선택하며 잔량 행 증가로 가용 에너지가 늘지 않는다. 추적 0/요청보다 부족한 창과 서로 다른 모드를 별도로 검사한다.

## 재계획과 지연

사건 전 replan_base에는 미래 사건을 주지 않는다. 120초에 동일 스냅샷으로 구름 증가, 실패 창, SOC 잔량 변경 또는 전력 피드백을 각 방법에 공개한다. 이 사례의 관측창은 사건 시각 이후여서 실행 prefix의 물리 동작을 가정할 필요가 없다. 실제 실행 중 자세 인계는 검증하지 않는다.

| 전환 기반 사례 | 선택 수 | 보상 | 긴급 시설 충족 | 중앙 지연 ms | 최대 지연 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 사건 전 | 10 | 40 | 2/2 | 15.723 | 20.190 |
| 구름 갱신 | 8 | 26 | 1/2 | 21.931 | 42.754 |
| 실패 창 | 8 | 26 | 1/2 | 18.628 | 18.775 |
| SOC 잔량 변경 | 5 | 31 | 2/2 | 19.522 | 20.524 |
| 전력 검증 실패 피드백 | 5 | 20 | 1/2 | 24.965 | 28.863 |

전력 검증 실패 사례에서 sat-A의 모든 창은 deferred이다. 다른 위성의 후보만 남으며 해결된 전력 검증이라고 표시하지 않는다. SOC 사례는 사건 시점의 새 가용 잔량 스냅샷으로 재계산한다.

지연은 perf_counter_ns로 모델 호출과 복사/입력 검증을 포함하여 측정하고 파일 저장·실제 위성 통신·power.verify 시간은 포함하지 않는다. 반복 3회와 합성 규모의 이 PC 측정이며 통과 중 실시간 운용 목표를 보장하지 않는다. 실제 성공 관측 수는 null이다. 별도 synthetic_conditional_success_count는 모든 제약 적합 후보가 성공한다고 놓은 조건부 합성 수에 불과하다.

## 보존한 실패와 한계

120개 창(위성 3대 × 40개)의 스트레스에서 기본 beam은 45개 관측, 보상 301.331을 얻어 고정 순서 342.675보다 낮았다. 최종 코드 측정 중앙 1304.002ms / 최대 1415.119ms였다. 제한된 beam에서 낮은 초기 보상 상태가 잘려 전역 보상을 놓칠 수 있으므로 최적성을 주장하지 않는다. 향후 과제는 beam 상태 다양성/우월 지배 검사와 기준 방법의 incumbent를 이용한 개선, 독립 대규모 최적화 대조이다. 현재 비교에는 이 실패를 그대로 남겼다.

소수 시간 검토에서는 시작/지속시간/기동 간격 조합 175개를 추가 실행해 엄격한 공통 검증을 통과했다. 이전 코드의 `.1+.2` 추적 한도 초과와 `.5-.4` 기동 간격 부족 오류는 ULP 끝점 보정으로 해결했다. 해당 회귀는 42개 상주 테스트에 포함했다. 최초 분석은 outputs/analysis에 보존하고, 코드 해시가 현재와 일치하는 최종 측정은 outputs/analysis_final을 사용한다. 시간 측정은 환경에 따라 달라진다.

초기 획득, 실제 추적 세부 구간, 예산 표본 사이 SOC 저점, 실제 자세 발전 손실, 전력 피드백의 일정 해시 바인딩을 검증하지 못한다. 모델의 보수적 에너지 상한과 power.verify의 물리 재계산은 구분한다. 자세·전력 전체 실행 가능성을 검증 완료했다고 해석하면 안 된다.

## 산출물과 추적성

- `outputs/analysis_final/comparison.json`: 최종 전체 47행·결정 이유·지연·자원·검증 항목·모델/감사기/생성기/분석기 해시
- `outputs/analysis_final/comparison.csv`, `comparison.svg`, `checks.json`: 비교표·독립 그래프·검증 요약; 최초 측정은 outputs/analysis/에 보존
- `synthetic/suite.json`: 시드 1729, 사례별 request 파일 해시와 계약 해시
- `protected_hashes.json`: 원본 보호 파일 SHA-256
- `dist/scheduling_scheduler_v1.1.0.zip`과 `.zip.sha256`: 새 독립 배포본, 원래 상위 dist ZIP은 변경하지 않음
- ZIP 내부 `PACKAGE_MANIFEST.json`: 모든 포함 파일의 SHA-256; 가상환경·캐시·로컬 시험 출력 제외
- `outputs/distribution_final/verification.json`: 최종 압축 해제본에서 테스트·예제 fixture/model·합성 12개 CLI·비교 실행을 검사한 기록

최초 문서와 생성기·검증은 scheduling 안에만 추가했고, 당시 Notion은 읽기만 했다. 후속 사용자 요청으로 Notion의 관련 구현·상태 문단도 갱신한다. 공통 계약 변경 제안은 INTEGRATION_REQUESTS.md에 기록했다.

## 피드백 수용 후 검증

독립 보고서 `C:\SPACE\scheduling_verification_20261112\REPORT.md`의 판정을 수용했다. 초기 구조 충족, 제한 모델의 후보 스케줄러 조건부 통과, 최종 운용 목표 부분 달성이다. 원문 알고리즘 코드의 직접 비교, 자동 운용 반복, 비행 컴퓨터 성능, 실제 성공 관측 수는 미평가를 유지한다. 기존 외부 보고서와 비교표는 보완 전 코드의 증거로 보존했다.

변경은 `src/model.py`의 기준 후보 생성과 beam 초기 최선해, 관련 회귀 테스트, 비교 검증 항목 및 문서·배포 증거에 한정했다. 창·추적·방향별 기동·정착·에너지·전력 피드백 제약, 입출력 2종, exact 탐색과 명시적 한도 오류, 기본값은 유지한다. 동일 입력의 fixed_order·greedy 결과를 보존해 제한된 beam이 기준 방법보다 낮은 보상을 반환하지 않도록 했다. 위성별 목적이 독립·가산인 현재 모델에서 두 기준 방법 이상의 전체 보상도 성립한다. 이는 최적해 보장이나 새로운 물리 검증이 아니다.

| 항목 | 피드백 전 | 보완 후 |
| --- | --- | --- |
| 120개 창 기본 전환 방법 보상 | 301.331, 고정 순서보다 12.07% 낮음 | 342.675, 고정 순서와 같음, 60개 관측 |
| 기존 fixed_order / greedy 보상 | 342.675 / 113.347 | 동일 |
| 생산 단위/회귀 테스트 | 42개 | 46개 통과 |
| 표준 합성 비교 | 12개 사례, 47개 행 | 동일 입력, 47개 행, 35개 검증 항목 통과, 위반 0 |
| 원본 독립 비교 재검사 | 36개 사례, 140개 행 | 140개 재실행 위반 0, 35개 bounded Decimal oracle 재계산 일치 |
| 원본 무작위 100문제 재검사 | exact 100/100 oracle 일치 | 4개 방법 총 400회 위반 0, exact 100/100·전환 방법 100/100 oracle 일치 |

독립 재검사는 기존 검증기의 순수 `independent_audit`와 Decimal `oracle`을 재사용하되 원본 main·저장 함수를 호출하지 않고 새 결과를 scheduling/outputs/feedback_independent에만 기록했다. 원본 증거 639개 파일의 전후 해시가 동일하다. 기존 기준 방법과 exact의 산출 일정도 원본과 동일했다. 무작위 입력의 새 보상 보호 검사 200개와 기존 비교의 보호 검사 70개가 통과했다. 임의의 큰 문제에 대한 최적성으로 일반화하지 않는다. 이 외부 개발 검사는 기존 jsonschema 환경과 보존한 외부 증거를 사용하며, 독립 배포 모델·비교 실행의 표준 라이브러리 의존성은 유지한다.

최종 코드 SHA-256: `353598381be2c077f34ab9c9e37b0444cf2ed686be8b1ecbb4cf109633564447`. 새 합성 보고서와 독립 재검사 보고서의 소스 해시는 현재 파일과 일치한다. 기본 전환 방법의 스트레스 중앙/최대 지연은 이번 실행에서 445.449/456.768ms였고, 사건 재계획 중앙 지연은 5.209~5.937ms, 최대 7.001ms였다. PC의 제한된 합성 측정으로 비행 컴퓨터 실시간 성능을 주장하지 않는다.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 scripts/compare.py --output outputs/analysis_feedback --repeats 3
.\.venv\Scripts\python.exe -X utf8 scripts/package_standalone.py
.\.venv\Scripts\python.exe -X utf8 scripts/verify_distribution.py --output outputs/distribution_feedback
```

최신 비교는 `outputs/analysis_feedback/comparison.json`, `comparison.csv`, `comparison.svg`, `checks.json`이다. 독립 재검사 요약은 `outputs/feedback_independent/summary.json`, 배포 추출 검사는 `outputs/distribution_feedback/verification.json`에 기록한다. 이전 analysis/analysis_final과 distribution_final은 이전 코드의 증거로 유지한다.

### 통합 피드백의 현재 상태

외부 보고서의 F01(기본 궤도력 60초/ADCS 5초 불일치)과 F02(기본 power 설정 누락)는 당시 유효한 차단 결함이다. 현재 orbit 기본값은 5초이고 model 통합기는 `power/config/model_parameters.json`의 명시적 설정을 budget/verify 양쪽에 전달한다. 해당 코드는 다른 분야의 기존 수정으로, 이번 스케줄링 보완에서 다시 변경하지 않았다.

기존 새 실행 `power/outputs/feedback_pipeline_model/integration_failure.json`에서는 orbit→ADCS→budget→scheduling→verify가 완료됐다. 궤도력 최대 간격은 5초이고 budget/verify 설정은 현재 power 설정과 동일하며 가정 해시는 `201da4f4d5578a4ad17793c0929a881230630287e0a150044c4bfb99e5c3dbbb`이다. 관측 1개의 전력 검증 뒤 methane의 `Scene does not match a scheduled observation`에서 중단됐으므로 전체 통합 성공은 아니다. 별도 `outputs/orbit_handoff_feedback_v2/handoff_verification.json`도 현행 orbit·ADCS·power 소스 해시와 세 단계 연결 통과 범위만을 기록한다. 이들은 이번 변경 전의 기록된 실행이며, 변경 후 전체 통합을 다시 실행한 결과로 집계하지 않는다.

남은 사항은 실제 장면과 선택 관측 ID의 연결, 초기 획득·실행 prefix/휠 상태 인계, 자세와 발전 결합, 현재 상태를 반영한 잔량 및 검증 해시 바인딩이다. 관련 없는 장면이나 다른 모듈 코드를 맞춰 바꾸지 않았다. 공통 계약·run.py·SDK·원본 examples/fixtures를 유지했다. Notion에는 상세 스케줄링 및 직접 관련된 계획·상태 문단만 같은 근거로 갱신한다.
