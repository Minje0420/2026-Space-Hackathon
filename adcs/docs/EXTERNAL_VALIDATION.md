# 우리 쿼터니언 제어기와 Basilisk 외부 plant 검증

최신 제공 증거의 판정: **공식 Basilisk 2.12.2 외부 동역학 대조 9/9개 고정 사례 통과, 추가 시험 포함 17/17개 대조 통과**. 7970X 서버의 실제 네이티브 실행으로 이전 설치 차단이 해소됐다. 아래의 0/9·blocked 기록은 원격 검증 전 로컬 시도의 이력이며 현재 종합 판정이 아니다. 이번 수정은 자세 전달 메타데이터의 세 문제만 보완하며 제어기·동역학·원시 수치 결과는 유지한다.

## 제공된 원격 실행 증거와 피드백 반영 (2026-11-13)

사용자가 회수한 원격 실행의 정본은 [독립 판정 JSON](../../docs/validation_evidence/adcs_remote_20261113/review_verdict.json), [실행·버전·해시 증거](../../docs/validation_evidence/adcs_remote_20261113/additional/runtime_native_library_evidence.json), [보고서·그래프](../../docs/validation_evidence/adcs_remote_20261113/README.md)다. 공식 `bsk==2.12.2` Linux wheel의 SHA256은 `9218d6c5fe99b77f470d6abe251dcbbefd77617f12c46f2e8dcdb327322d5302`이며 실제 `_spacecraft.so`와 `_reactionWheelStateEffector.so`의 로드 경로·해시가 실행 증거에 있다. 이는 단순 import나 로컬 함수 대조가 아니라 기존 `control()`과 실제 spacecraft·ReactionWheelStateEffector를 연결한 폐루프 실행이다. 이번 메타데이터 보정 작업에서 외부 동역학을 다시 실행하지는 않았다.

| 확인 항목 | 제공된 실제 외부 결과 |
|---|---|
| 고정 9개 사례 | 9/9 외부 모델 대조 통과 |
| 추가 시험 포함 | 17/17 대조 통과; 두 plant 간격 수렴 사례 포함 |
| 동결 650 km v4 | 정확한 4개×105초 독립 응시 구간 적격 |
| 원래 500 km·휠 토크/운동량 부족 | 기존 0.8°/s 목표·보수계수·휠 한계에 따라 부적격 처리 |
| 정지 기준 8° 전환 | hold를 포함한 정착 16.11초 |
| 60°·관성 2배 전환 | 정착 33.51초, 20초 목표 미달 유지 |

고정 사례의 최대 plant 간 차이는 자세 `1.22164e-14 rad`, body rate `1.33342e-15 rad/s`, 휠 운동량 `2.70443e-15 N·m·s`, 토크 `1.18108e-15 N·m`, 상대 휠 속도 `2.70468e-11 rad/s`다. 관성계 운동량 최대 drift는 `8.82627e-15 N·m·s`였다. 검토 범위에서 핵심 제어·좌표 매핑 결함은 발견되지 않았다. 이는 고정된 강체·balanced-wheel 조건과 수행된 수렴 시험의 결론이며 연속 시간 최대값의 엄밀한 전역 상한을 뜻하지 않는다. 원 검토 판정 `review_required`는 메타데이터 누락을 포함한 원본 기록으로 보존하며 이를 수동으로 통과로 바꾸지 않는다.

수정 범위는 다음 세 항목이다.

- `angular_rate_frame="body"`, `angular_rate_reference_frame="GCRS"` 및 `omega_BN_B` 정의를 명시한다. 이는 GCRS 관성계에 대한 body의 각속도를 body 좌표로 표현한 rad/s 값이다.
- `entry_assumption`을 시나리오별로 작성한다. 추적은 해당 기준을 사전 획득한 시작, 전환은 source를 획득한 뒤 destination으로 획득하는 시작, static/coast/constant_torque는 지정된 초기 상태에서 시작한다. 초기 `quaternion_wxyz`, `body_rate_rad_s`, `absolute_wheel_momentum_nms`도 함께 기록한다.
- 관측별 초기 상태 재설정, 완전 상태 피드백, 강체·balanced wheel, 미평가 항목을 `limitations[]`로 실제 파일에 넣는다. 모든 시나리오가 이미 목적 자세를 획득했다는 고정 문구를 제거한다.

17개 사례의 보정본을 `outputs/metadata_feedback_20261113/attitude_handoff/`에 별도로 생성했다. 파일별 원본·보정 해시와 범위는 [metadata_correction_summary.json](../outputs/metadata_feedback_20261113/attitude_handoff/metadata_correction_summary.json)으로 확인한다. `attitude_trace.csv`의 수치 바이트, `time_s`, `epoch_utc`, 위성 ID와 기존 입력 해시는 유지했고 초기 상태·기존 판정도 별도 복사했으며 원격 검증 원본 79개 파일의 전후 해시가 같음을 확인했다. 사례 판정은 기존의 passed16개/failed1개를 유지하며 60° 사례의 목표 미달을 바꾸지 않았다. 이 별도 전달은 계약1.1.0 출력 확장이 아니며 `science=not_assessed`도 유지한다.

새 출력 폴더로 메타데이터 보정본을 재생성하는 명령은 다음과 같다. 이 명령은 저장된 외부 실행 증거를 읽으며 plant를 적분하지 않는다.

```powershell
python -m validation.basilisk.refresh_metadata --evidence C:/SPACE/.review/external_validation/adcs/20261113T080651Z_independent_bsk/remote_followup/20261113T084547Z_7970X --output outputs/metadata_feedback_new
```

수정 후 로컬 회귀는 71개 통과했다. [회귀 실행 기록](../outputs/metadata_feedback_20261113/unittest_execution.json)과 [fixture 실행 기록](../outputs/metadata_feedback_20261113/fixture_execution.json)에 명령·종료코드를 보존했으며 fixture는 interface passed, science not_assessed를 유지했다. 이 회귀 숫자는 새 외부 적분 횟수가 아니다. 피드백 처리 범위와 보존 확인은 [feedback_resolution.json](../outputs/metadata_feedback_20261113/feedback_resolution.json)에 기록했다.

관측별 사전 획득·초기 휠 상태와 기존 18.155초 비용의 조건부 적용은 그대로다. 연속 운용, 획득·덤핑을 포함한 휠 이력, 임의 진입 상태의 비용 상한, 센서·추정기 정확도, 노출 지터, 실물·전기 성능, 독립 LOS/EOP 검증과 원 Grøtte 실험 동등성은 미평가다.

## 검증 대상과 판정

기존 계약 1.1.0의 `run.py`, `_interface/`, `src` 제어기와 모델을 유지한 별도 검증이다. 실행기는 `validate_external.py`이며 모든 외부 상태는 실제 `Basilisk.simulation.spacecraft`와 `reactionWheelStateEffector`가 적분해야 한다. `src.dynamics.control(config, state, reference, dt, mode)`를 재사용하지만 자체 `simulate/step/rhs`를 외부 plant로 포장하지 않는다. 내부 적분 결과는 비교 대상으로만 별도 저장한다.

판정의 정본은 각 실행 폴더의 `validation_summary.json`이다. `status=passed`는 사전에 고정한 외부 검증 기준의 통과이며 모든 임무 조건·하드웨어 성능 달성을 뜻하지 않는다. 500 km 반례가 예상대로 0.8°/s 추적 목표를 넘는 것은 부적격 판정을 확인하는 시험이다. 이를 성공한 관측으로 표시하지 않는다. 설치 실패/미실행/import/skip은 실제 외부 검증 완료가 아니며 `blocked/not_run` 또는 실제 실패 이유를 기록한다. 기존 `result.json`의 `science=not_assessed`는 변경하지 않는다.

## 실행 환경과 출처

로컬 설치 시도는 기존 ADCS `.venv`와 별도인 `.venv-basilisk-external`를 사용했다. 실제 원격 실행은 7970X의 격리된 `venv_remote_only`에서 수행됐으며 정확한 interpreter와 모듈 경로는 위 실행 증거에 보존돼 있다. 공식 배포는 `bsk`, Python namespace는 `Basilisk`다. 공식 설치 문서, 게시 Python 호환성, 배포 wheel의 해시와 소스 commit은 [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md)에 기록했다. 실행의 환경 자료에는 interpreter 경로, Python/플랫폼/배포 버전, `Basilisk.__file__`, spacecraft/RW 모듈 경로, 설치 파일의 출처·해시를 남긴다. `sys.path`에 검증용 대체 `Basilisk`를 만들어 사용하지 않는다.

## 물리 상태와 좌표 매핑

프로젝트는 Hamilton scalar-first `q=[w,x,y,z]`, 우수계 능동 body→GCRS 회전이다. Basilisk MRP/DCM은 관성→body 성분 변환 규약과 연결되므로 변환 함수의 이름만 보고 쿼터니언을 뒤집지 않는다. 알려진 +Z90° 회전의 +X→+Y, q/−q 동등성, MRP/쿼터니언/행렬 왕복을 수치 검사한다. `ω_BN_B`는 body 성분 rad/s이고 기준 `ω_RN_R`, `α_RN_R`는 기존 Reference의 기준 body 성분이다. 기존 control의 수송 항을 유지한다.

휠 축 `A`, spin 관성 `D=diag(Js)`, 유효 관성 `J`를 원 입력 그대로 사용한다. balanced Basilisk plant에서는 잠긴 조립체 관성을 `I_locked=J+A D Aᵀ`로 명시적으로 변환하고, 초기 실제 상대 휠 속도는 `Ω_relative=h0/Js−Aᵀω0`로 설정한다. 상태를 제어기로 전달할 때 `h_absolute=Js(Ω_relative+Aᵀω)`로 되돌린다. 원 입력의 `J`를 성능 조절 목적으로 바꾸지 않는다. 실제 설정된 hub 관성·wheel config·축·모터 한계·초기 상태를 원 입력과 나란히 저장한다.

현재 Basilisk `BalancedWheels`의 hub 필드 관성 계상은 이름만 보고 bare bus 관성으로 해석하지 않는다. v2.12.2 소스의 back-substitution과 mass-property 분기를 확인한 매핑이며 상세 유도는 REFERENCES 문서에 있다. 마찰·불균형·유연체는 0/비활성 조건이다. 휠 횡관성, 상대 회전과 absolute 축운동량의 차이, body 축가속도 결합의 포함 여부를 메타데이터에 남긴다. 기존의 `h/Js` 속도/전기손실 근사와 정확한 상대 속도를 구분해 비교한다. RPM↔rad/s는 `RPM=rad/s*60/(2π)`다.

## 샘플링 정책과 비교 기준

외부 제어기는 Basilisk에서 읽은 현재 상태를 사용해 명령을 생성한다. 동일 제어 시각에서 기준 q/rate/alpha를 평가하고 그 명령을 다음 제어 시점까지 유지하는 인과적 zero-order hold 정책이다. 실제 태스크 순서와 각 주기·기록 주기는 실행 메타데이터로 남긴다. 기존 `src.dynamics.simulate`의 중간시점 제어 평가와 서로 다른 샘플링 정책임을 숨기지 않는다.

공정한 외부 plant 대조는 같은 초기 상태·같은 인과 제어/hold 시각을 쓰는 내부 비교와 수행한다. 기존 native midpoint 결과는 추가 비교이며 별도의 수치 차이로 보고한다. 외부 제어기에 기존 midpoint의 자체 예측 상태를 공급해 외부 검증이라고 하지 않는다. Basilisk가 상태를 적분하고, 제어기는 외부 상태만 피드백해야 한다.

본 시험 전에 `validation/basilisk/criteria.json`을 고정하고 해시를 기록한다. 적용 기준은 아래와 같으며 실행 JSON에 저장된 버전/해시가 정본이다. 시험 결과에 맞춰 입력이나 기준을 조용히 완화하지 않는다.

| 항목 | 기준과 근거 |
|---|---|
| 표현/단위 왕복 | q 부호 불변 회전·rate·RPM 매핑 오차 1e-12 수준. 적분을 거치지 않는 대수 변환 검사 |
| 무토크 관성계 운동량 | 최대 drift ≤1e-8 N·m·s. double precision balanced 모델의 독립 적분 일관성 검사 |
| 같은 제어/hold 정책의 자세 | 최대 회전거리 ≤1e-4 rad. 관측 자세 기준0.001 rad보다 한 단계 작음 |
| 같은 정책의 body rate | 최대 norm 차이 ≤1e-5 rad/s. rate 정착 기준0.0005 rad/s의2% |
| 같은 정책의 휠 운동량 | 휠별 최대 차이 ≤1e-5 N·m·s. 소형 wheel 한계보다 충분히 작고 축방향 매핑 오류 탐지 가능 |
| 같은 정책의 명령 토크 | 최대 차이 ≤1e-4 N·m. 예시0.05 N·m의0.2%; 표현/태스크 지연 오류를 구분 |
| 같은 정책의 상대 휠 속도 | 최대 차이 ≤0.1 rad/s. 1e-5 N·m·s / 예시 Js=1e-4 kg·m²와 대응 |
| 정착 시각 | 차이 ≤0.2초. 제어 주기0.1초의2배이며 시간 격자 양자화와 hold 포함 |
| native midpoint 비교 | 차이 수치를 별도로 기록하며 위 matched plant 동등성의 통과 판정에 사용하지 않음 |
| 임무 판정 | 기존0.8°/s 응시 목표, 원 입력의 보수계수, full attitude/rate/hold/휠 한계를 유지 |

plant 적분 간격0.01초와 제어0.1초를 기본 후보로 두며 정확한 요청 설정을 기록한다. 더 작은 적분 간격의 민감도 시험은 numerical convergence 근거이지 원 입력·관성을 바꾼 성능 보정이 아니다. 기준을 넘으면 수치·일정·모델 표현 차이를 분리해 실제 실패로 남긴다.

## 시험 범위와 원시 근거

시험에는 무토크 보존, 지정 휠 토크, 정지 기준 전환/가속·감속·정착, 이동 표적 추적, 기존500 km 부적격 사례, 동결650 km v4의 정확한 네105초 구간을 포함한다. 원 요청·입력·mission/parameters·관측시각·파일 해시와 v4 출처를 보존한다. 정확한 v4를 확보하지 못하면 비슷한 궤도나 새 창을 v4라고 부르지 않는다.

동결 v4는 `validation/basilisk/cases/v4_650km.json`과 그 아래 `v4_650km/adcs_request.json`으로 독립 복사했다. 원본 출처는 `outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/design_650km`다. 51,843행 ephemeris의 SHA256은 `8fd86825f761ec70abb60db41cd47a70c45a941a3fabf21b5c314e6d760c8c14`, 부모 창 입력은 `614b1d234a6ef394788a4465b4b637658ead7aea900ff2459691d0559d4b453d`로 원본 바이트를 유지한다. 원 mission/run/parameters를 유지하고 경로만 독립 루트 안으로 바꿨다. `parallel_transport`, reference step0.5초 및 전체 부모 창의 Reference 시간 범위를 보존하며 임의 부분 ephemeris로 gauge를 다시 설정하지 않는다.

| v4 관측 | 위성 / 부모 창 | 시작 time_s | 끝 time_s | 길이 |
|---|---|---:|---:|---:|
| 001 | sat-A / qualified:sat-A:handoff-syn-1:000001:1 | 6941.592197151401 | 7046.592197151401 | 105초 |
| 002 | sat-A / qualified:sat-A:handoff-syn-1:000002:1 | 19316.54095906132 | 19421.54095906132 | 105초 |
| 003 | sat-B / qualified:sat-B:handoff-syn-2:000007:1 | 6940.548809368007 | 7045.548809368007 | 105초 |
| 004 | sat-B / qualified:sat-B:handoff-syn-2:000008:1 | 19313.057113724495 | 19418.057113724495 | 105초 |

각 관측은 해당 창 시작에서 사전 획득된 기준 자세·각속도와 요청의 초기 휠 상태를 사용한 독립 시험이다. 관측별 상태 재설정은 연속 운용 또는 실제 운동량 덤핑 검증이 아니다. 초기 자세 획득 시간, 창 사이 대기·연속 휠 이력, 비용의 전역 상태 상한 문제는 기존 미해결 범위다.

원본 상태·토크·wheel speed·운동량·q/rate 오차·정착 판정과 Basilisk task/module 정보를 CSV/JSON으로 남긴다. 그래프는 저장된 원시 로그에서 재생성하며, 설치된 실제 모듈 경로·버전·출처가 없으면 외부 실행 완료로 표시하지 않는다. 기본 MRP 제어기의 시험을 추가할 경우 별도의 기준안이고 본 쿼터니언 제어기의 검증을 대신하지 않는다.

## 재현 명령

```powershell
# 기존 ADCS CLI/회귀는 기존 환경에서 유지한다.
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
.\.venv\Scripts\python.exe run.py --mode model --input examples/model_cases/request_nominal.json --output outputs/model_after_external_new

# 외부 검증은 별도 환경을 사용한다. 정확한 설치 pin은 validation/basilisk에 둔다.
.\.venv-basilisk-external\Scripts\python.exe validate_external.py --input validation/basilisk/cases/basic_suite.json --output outputs/external_basic_new
.\.venv-basilisk-external\Scripts\python.exe validate_external.py --input validation/basilisk/cases/original_500km.json --output outputs/external_500_new
.\.venv-basilisk-external\Scripts\python.exe validate_external.py --input validation/basilisk/cases/v4_650km.json --output outputs/external_v4_new
```

기존 출력 디렉터리를 덮어쓰지 않는다. 개별 실행의 정확한 입력 경로·허용오차·case별 판정·아티팩트 경로는 `validation_summary.json`에 기록한다.

## 과거 로컬 초기 실행 기록 (원격 검증 전; 이력 보존)

이 절의 blocked·실행 0건·당시 재개 계획은 이전 로컬 시도에만 해당한다. 이후 실제 원격 실행 결과는 문서 첫 절에 별도로 기록했다.

2026-11-13 판정은 **blocked — 실제 Basilisk 동역학 실행 0건**이다. 연결기·입력 변환·비교기·직렬화·판정 경로는 구현했지만 실제 설치 모듈로 실행 검증하지 못했다. 런타임 API 보정이 추가로 필요할 가능성도 남는다. 내부 결과를 Basilisk 결과로 포장하지 않는다.

공식 `bsk==2.12.2`는 현재 Windows64/Python3.13.9와 게시 호환 범위가 맞지만 설치하지 못했다. 환경 기본 `PIP_NO_INDEX=1`을 확인했고, 별도 `.venv-basilisk`에 명시적 PyPI index로 설치를 시도해도 배포를 받지 못했다. 직접 HTTPS 진단은 `URLError(ConnectionRefusedError(10061))`다. 설치 probe는 `ModuleNotFoundError: No module named 'Basilisk'`이며 실제 설치 버전·module path는 존재하지 않는다. 전역 Python·기존 ADCS 환경·다른 분야 환경은 변경하지 않았다.

- [설치 명령·stdout/stderr·probe 기록](../validation/basilisk/installation_attempt_20261113.json)
- [직접 PyPI 연결 진단](../validation/basilisk/network_diagnostic_20261113.json)
- [공식 GitHub wheel 확보/로컬 전달 실패 기록](../validation/basilisk/wheelhouse/acquisition.json)
- [전체 실행 요약](../outputs/external_basilisk_20261113/validation_summary.json)

공식 GitHub `Publish Wheels` 실행의 Windows artifact는 연결 도구에서 내려받았지만, 반환된 클라우드 파일을 로컬 Windows로 저장하는 요청도 실패했다. 클라우드 artifact 확보는 로컬 설치·import·동역학 실행 성공이 아니다. wheel ZIP의 공식 출처·commit·SHA는 위 acquisition 기록에 보존했다.

| 실행 요청 | 준비/실행한 내부 비교 | 외부 판정 |
|---|---|---|
| basic_suite | 무토크30초·지정 휠 토크10초·정지8° 전환30초·명목80초 추적 | 4건 모두 blocked, 외부 적분0건 |
| original_500km | 원래80초 입력을 유지, 내부에서 추적 속도 목표 미달 유지 | blocked, 외부 부적격 대조 미완료 |
| frozen_v4_650km | 정확한 네105초 구간, 내부 causal/native 시계열과 동결 원본 대조 | 4건 모두 blocked, 외부 추적 검증 미완료 |

9개 구간의 내부 준비 로그가 생성됐으며50개 회귀/어댑터 단위시험이 통과했다. 이 중 unavailable-runtime 시험은 의도적인 import 실패를 주입해 `blocked`·외부 호출0회·외부 전달 파일0개를 확인하는 소프트웨어 시험이다. mock·import·skip을 실제 외부 검증 통과로 세지 않았다. 전체 테스트 로그는 [regression_tests.log](../outputs/external_basilisk_20261113/regression_tests.log)에 있다.

현재 native midpoint 재실행은 동결 v4 네 구간의 시간·각속도·휠 운동량·토크와 정확히 일치했다. q 회전거리 비교의 최대 차이는7.86e-17 rad 이하다([원본 대조](../outputs/external_basilisk_20261113/frozen_v4_local_replay_comparison.json)). 이는 같은 내부 모델과 정확 입력의 재현 확인이며 독립 외부 물리 검증이 아니다. 내부 causal 비교에서는 네105초 구간이 기존 기준에 적합하고 원래500km는 부적격이다. 이 결과를 외부 판정으로 승격하지 않는다.

오차·body rate·휠 토크·운동량의 내부 샘플링 비교 그래프7개는 각 구간의 `local_sampling_only.png`에 있다. 제목에 **Basilisk NOT executed**를 표시했다. 다음 명령은 저장된 CSV에서 그래프와 동결 원본 비교를 재생성한다.

```powershell
.\.venv\Scripts\python.exe -B -m validation.basilisk.render_saved --output outputs/external_basilisk_20261113
.\.venv\Scripts\python.exe -B -m validation.basilisk.summarize --output outputs/external_basilisk_20261113
```

기존 standalone nominal CLI도 exit0 / interface=passed / science=not_assessed로 실행됐다. v4 동결 소스와 비교한 기존 `src/`, `_interface/`, `run.py`, requirements 총36개 파일은 바뀌지 않았다([보존 확인](../outputs/external_basilisk_20261113/protected_source_check.json)). 테스트를 통과시키기 위해 기존 제어기·기하·관성·입력·제약을 바꾸지 않았다. Notion에는 읽기만 했고 GitHub push·공용 배포도 하지 않았다.

설치 가능한 환경 또는 공식 wheel과 모든 의존성의 로컬 wheelhouse를 확보하면 다음 순서로 실제 외부 검증을 재개한다. 이 명령은 기존 출력과 별개의 새 경로를 사용한다.

```powershell
python validation/basilisk/install_environment.py --report outputs/basilisk_install_new.json
# 오프라인 wheelhouse가 있는 경우:
# python validation/basilisk/install_environment.py --wheelhouse validation/basilisk/wheelhouse --report outputs/basilisk_install_offline_new.json
python validate_external.py --input validation/basilisk/cases/basic_suite.json --output outputs/external_basic_actual_new
python validate_external.py --input validation/basilisk/cases/original_500km.json --output outputs/external_500_actual_new
python validate_external.py --input validation/basilisk/cases/v4_650km.json --output outputs/external_v4_actual_new
```

현재는 `basilisk_control_trace.csv`, `basilisk_native_state_and_torque.csv`, 외부 `attitude_trace.csv`와 metadata가 **생성되지 않았다**. 전력 담당에게 실제 Basilisk 자세 로그를 넘겼다고 주장하지 않는다. 출력기와 형식 검사는 준비했으며, 실제 런타임 실행 후 해당 파일 해시·구간별 비교 기준·통과/실패를 추가해야 한다.

## 과거 로컬 재실행 결과 (2026-11-13, 원격 검증 전)

이하 0/9·미완료·외부 파일 미생성이라는 서술과 당시 발표 범위는 로컬 설치 차단 당시의 기록이다. 현재 외부 실행 여부와 전달 파일은 위 원격 증거·메타데이터 보정 절 및 [INTEGRATION_HANDOFF.md](INTEGRATION_HANDOFF.md)를 따른다. 이력의 원 판정·수치·실패 로그는 변경하지 않는다.

외부 검증은 **blocked, Basilisk 적분 실행 0/9**다. 기존 `.venv`와 `.venv-basilisk`를 보존하고 새 `.venv-basilisk-external`을 생성해 실제 import probe를 수행했으나 `ModuleNotFoundError: No module named 'Basilisk'`가 발생했다. 관리 설정 `CODEX_SANDBOX_NETWORK_DISABLED=1`, `PIP_NO_INDEX=1`을 유지했으며 온라인 설치를 우회하지 않았다. 기존 Python 환경·로컬 캐시·Downloads·wheelhouse 검색에서도 사용 가능한 런타임/공식 wheel이 없었다. 공식2.12.2 게시 정보와 설치 후보 wheel 해시는 확인했지만 실제 설치 모듈 경로·바이너리 버전·외부 상태/토크 로그는 확보하지 못했다.

이전 설치기의 index 설정 변경과 기존 환경 재사용 동작은 수정했다. 현재 설치기는 관리 제한을 유지하고, 새 소유 환경만 생성/명시적으로 재개하며, 오프라인 공식 wheel의 이름·SHA256·배포 메타데이터를 검사한다. 최신 설치 및 검색 근거는 `validation/basilisk/installation_recovery_20261113.json`, `runtime_compatibility_20261113.json`, `runtime_local_search_20261113.json`이다. 실제 Basilisk 폐루프·보존·지정 토크·전환·추적 외부 판정은 모두 미완료이며 API 소스 검토가 바이너리 실행을 대신하지 않는다.

| 실행 | 실제 출력 경로 (`adcs/` 기준) | CLI 종료코드 | 판정 |
|---|---|---:|---|
| 기본4사례 | `outputs/external_basilisk_20261113_verified/basic/validation_summary.json` | 2 | blocked, 외부0/4 |
| 원래500 km | `outputs/external_basilisk_20261113_verified/original_500km/validation_summary.json` | 2 | blocked, 외부0/1 |
| 동결650 km v4 | `outputs/external_basilisk_20261113_verified/v4_650km/validation_summary.json` | 2 | blocked, 외부0/4 |
| 기존 model CLI | `outputs/external_basilisk_20261113_followup/model_nominal/result.json` | 0 | interface passed, science not_assessed |
| 전체 로컬 회귀 | `outputs/external_development_20261113/commands/regression_final.json` | 0 | 69 tests / 45.316초 / OK |

외부 CLI는 기존 `.venv`에서 실제 호출했다. 설치된 전용 환경이 있으면 그 interpreter로 전환하며, 현재는 설치가 없으므로 로컬 준비 결과와 차단 상태만 남겼다. 정확한 subprocess 인자·UTC 시각·소요시간·stdout·stderr는 `outputs/external_development_20261113/commands/{basic,original_500km,v4_650km}_verified.json`에 있다. Astropy 사용자 캐시 읽기 권한 경고가 있었으며 사용자 전역 설정은 수정하지 않았다. 실행 시간은 비행 컴퓨터 성능 측정이 아니다.

### 실행한 로컬 준비 결과

동일 원 입력의 인과적 제어/hold 비교 모델(plant0.01초, control0.1초)에서 얻은 수치다. 응시 목표0.8°/s와 보수계수1.15를 유지했다.

| 사례 | 최대 body rate °/s | ×1.15 °/s | 최대 자세오차 rad | 최대 토크 N·m | 최대 h N·m·s | 로컬 임무 판정 |
|---|---:|---:|---:|---:|---:|---|
| 원래500 km | 1.019245 | 1.172132 | 1.95349e-6 | 3.83954e-4 | 0.0173494 | tracking_rate 실패 |
| v4 001 | 0.607274 | 0.698365 | 1.95576e-6 | 9.83664e-5 | 0.00350211 | 적격 |
| v4 002 | 0.632931 | 0.727871 | 1.97380e-6 | 8.81117e-5 | 0.00365550 | 적격 |
| v4 003 | 0.619103 | 0.711968 | 2.04222e-6 | 1.01458e-4 | 0.00399002 | 적격 |
| v4 004 | 0.635864 | 0.731244 | 1.84046e-6 | 1.06231e-4 | 0.00449273 | 적격 |

기존 midpoint 재실행과 동결 v4 CSV 대조는 네 구간 모두 q 회전거리 최대7.86e-17 rad, body rate·h·명령 토크·파생 상대 휠 속도 차이0으로 원본을 재현했다. 로컬 인과 제어와 midpoint 사이의 v4 최대 자세 차이는4.82e-7 rad 이하였다. 이 정책 차이 비교는 진단값이며 외부 plant 통과 판정에 쓰지 않는다. 정지 기준8° 전환의 로컬 hold 포함 정착은16.2초다. 외부 정착시간은 측정하지 않았다.

기본 입력은 J=diag(2,2.5,3) kg·m², 휠4개 축은 각 성분 ±1/√3인 사면체 배치, 각 Js=1e-4 kg·m², 토크0.05 N·m, 운동량0.4 N·m·s, 상대속도6000 rad/s 한계다. v4 제어 모드는 full_ff이며 gains·원 요청을 변경하지 않았다. 이는 예시 가정으로 검증된50 kg 하드웨어 사양이 아니다. Basilisk 가속도 보호 기본값1e6 rad/s²는 공식 소스 근거이고 실제 getter는 런타임 실행 시 기록하도록 구현했다.

고정 기준 파일 SHA256은 `18c9ea9a3486859acb25cc83425289852e1166073901512d4f84025e0eaf04d2`이며 완화하지 않았다. 외부 관측 판정은 native task grid로 수행하도록 보강했지만 실제 실행되지 않았다. task 사이 연속 최대값의 엄밀한 상한·수치 수렴성 시험도 미완료다. v4 각 구간은 선택된 관측 시작에서 사전 획득된 q/ω와 원 요청 h0로 독립 시작한다. 연속4회 운용 또는 초기 획득 검증이 아니다.

### 설치 재개와 그래프 재현

공식 `bsk==2.12.2` Windows wheel과 모든 의존성 wheel을 확보한 뒤 아래 명령을 사용한다. 기존 디렉터리/설치 보고서를 덮어쓰지 않는다. 다른 분야 폴더는 필요하지 않다.

```powershell
.\.venv\Scripts\python.exe -B validation/basilisk/install_environment.py --resume-existing --wheelhouse validation/basilisk/wheelhouse --report validation/basilisk/installation_offline_new.json
.\.venv-basilisk-external\Scripts\python.exe -B validate_external.py --input validation/basilisk/cases/basic_suite.json --output outputs/external_basic_actual_new
.\.venv-basilisk-external\Scripts\python.exe -B validate_external.py --input validation/basilisk/cases/original_500km.json --output outputs/external_500_actual_new
.\.venv-basilisk-external\Scripts\python.exe -B validate_external.py --input validation/basilisk/cases/v4_650km.json --output outputs/external_v4_actual_new
# 저장 raw CSV에서만 그림 재생성하며 동역학을 새로 실행하지 않는다.
.\.venv\Scripts\python.exe -B -m validation.basilisk.plot_results --output outputs/external_basilisk_20261113_verified/v4_650km
```

### 전달 및 발표 범위

전달 가능한 것은 어댑터 코드, 동결 입력, 로컬 상태/명령 CSV, 로컬 전용 그래프, 설치 차단 로그, 입력·소스 해시와 검증 요약이다. 실제 `basilisk_*.csv`, 전력용 `attitude_trace.csv` 및 `attitude_trace_metadata.json`은 생성하지 않았다. [INTEGRATION_HANDOFF.md](INTEGRATION_HANDOFF.md)의 형식과 차단 상태를 전달하며 외부 자세 시계열 확보 완료로 표시하지 않는다.

발표 가능한 표현은 “기존 제어기 재사용 어댑터 구현, 공식 소스 기반 상태 매핑 검토, 동결 v4 로컬 재현 및 회귀69개 통과, 외부 실행은 설치 제약으로 미완료”다. Basilisk 검증 완료, 연속4회 운용 입증, 논문 기체 성능 재현, 실제 하드웨어·비행 컴퓨터 성능 달성은 주장할 수 없다.

최종 산출물 점검에서 요약 파일이 자기 자신의 이전 checkpoint 해시를 artifact로 선언하는 문제를 수정했다. 이후 외부 어댑터 시험24개를 다시 실행해20.171초에 모두 통과했고 세 요청도 위 `verified` 출력으로 다시 실행했다. 이 마지막 수정은 상태 적분이나 제어기를 바꾸지 않는다. 전체69개 회귀는 해당 manifest 수정 전 결과이며, 수정 후24개에는 실제 선언 artifact의 SHA256·크기 검사가 포함된다. `src/`, `_interface`, 기존 실행기·requirements 및 공통 읽기 전용 파일 총66개의 전후 해시는 변경이 없다. 합산 요약은 `outputs/external_basilisk_20261113_verified/validation_summary.json`, 보존 근거는 `outputs/external_development_20261113/protected_verified.json`이다.
