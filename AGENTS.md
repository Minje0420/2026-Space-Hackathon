> **part1,5 · 2026-11-16:** [Current orbit and methane AI source/results](docs/UPDATE_PART1_5_20261116.md). The current representative orbit is500km. LES methane scores are provisional validation results; final protected testing is incomplete. Large datasets, weights, caches and raw outputs are intentionally omitted.

> **Current source update:** Start with [UPDATE_2026_11_13](docs/UPDATE_2026_11_13.md), then each module's EXTERNAL_VALIDATION and handoff documents. The v4 archive below is a preserved baseline; do not treat it as the complete current source or assume blocked external runs passed.

# 다음 작업을 이어받는 AI와 개발자를 위한 안내

이 저장소 안의 코드·요청·검증 자료만으로 작업을 이어갈 수 있다. Notion 계정이나 별도 대화 기록은 필요하지 않다. 사용자 요청의 범위를 먼저 확인하고, 현재 모델과 검증 조건을 읽은 다음 수정한다. 이 프로젝트는 발표를 위한 5개 분야 구현이며 전체 위성의 실물 개발이 완료된 상태가 아니다.

## 먼저 읽을 순서

1. [README.md](README.md): 저장소 목적과 실행 입구.
2. [최신 관측 설계 v4](docs/QUALIFIED_OBSERVATIONS.md): 원래 설계의 실패 대조, 변경 설계의 결과·조건·한계. 현재 통합 결과를 이해할 때 가장 먼저 확인한다.
3. [레퍼런스 통합 문서](docs/REFERENCES.md)로 논문의 역할·코드 적용·단순화·미사용 후보를 확인한다.
4. [인터페이스](docs/INTERFACE.md), [산출물](docs/ARTIFACTS.md), [협업](docs/TEAMWORK.md): 계약·단위·ID·해시·분야별 경계.
5. 수정할 분야의 `docs/IMPLEMENTATION.md`, 아래 검증 보고서와 레퍼런스, `src/model.py`, `tests/` 및 사용할 요청 JSON.
6. 통합 작업이면 [궤도 전달 피드백](docs/ORBIT_HANDOFF_FEEDBACK.md), `run_pipeline.py`, `tools/run_qualified_observations.py`, `tools/validate_selected_observations.py`를 추가로 읽는다.

| 분야 | 현재 구현과 역할 | 확인할 검증 기록 | 레퍼런스 |
|---|---|---|---|
| `orbit/` | 2체/J2 수치 궤도전파, GCRS/ITRS 좌표, 관측 조건과 연속 시간창 | [VALIDATION](orbit/docs/VALIDATION.md), [FEEDBACK_REVISION](orbit/docs/FEEDBACK_REVISION.md) | [REFERENCES](orbit/docs/REFERENCES.md) |
| `adcs/` | 강체·반작용휠·쿼터니언 제어, 표적 추적과 전환 비용 | [VALIDATION](adcs/docs/VALIDATION.md), [FRAME_ALIGNMENT_VALIDATION](adcs/docs/FRAME_ALIGNMENT_VALIDATION.md) | [REFERENCES](adcs/docs/REFERENCES.md) |
| `power/` | 태양/식·부하·배터리 Wh/SOC, 일정 전 예산과 실제 일정 재검증 | [VALIDATION](power/docs/VALIDATION.md)의 피드백 반영 후 기록 | [REFERENCES](power/docs/REFERENCES.md) |
| `scheduling/` | 고정순서·탐욕·전환 기반 beam 탐색, 작은 문제 exact 대조, 제약과 사건 스냅샷 재계획 | [VALIDATION_RESULTS](scheduling/docs/VALIDATION_RESULTS.md)의 피드백 수용 후 기록 | [IMPLEMENTATION의 레퍼런스](scheduling/docs/IMPLEMENTATION.md) |
| `methane/` | 입력 컬럼 증가량 격자의 배경 평면·MAD 임계값·연결 성분·면적 필터 | [VALIDATION](methane/docs/VALIDATION.md), [FEEDBACK_UPDATES](methane/docs/FEEDBACK_UPDATES.md) | [IMPLEMENTATION의 레퍼런스](methane/docs/IMPLEMENTATION.md), [EMIT_SOURCES](methane/docs/EMIT_SOURCES.md) |

앞의 3개는 물리·제어 모델이며, 일정기는 탐색 기반 계획 모델, 메탄은 통계 기반 검출 기준선이다. 현재 실행 경로에는 학습된 신경망·학습 가중치·학습 파이프라인이 없다. beam 탐색이나 통계 임계값을 학습 모델이라고 설명하지 않는다. 레퍼런스를 참고한 독립 구현과 원저자 코드 실행·동등성 검증을 구분한다.

## 문서와 실행 증거를 해석하는 법

일부 초기·역사 문서에는 `MODEL_NOT_IMPLEMENTED`나 당시의 미완료 상태가 남아 있다. 현재 5개 `src/model.py`의 `run_model(request, inputs)`에는 구현이 있다. 과거 테스트 수와 과거 결과는 해당 판본의 역사 기록이다. 최신 문장이라는 이유만으로 서로 다른 입력·소스의 결과를 합치지 않는다.

현재 상태는 실제 소스·요청·입력과 그 해시가 일치하는 `result.json`, 별도 검증 JSON/CSV, 테스트 로그를 대조해 판단한다. 동결 실행 트리의 결과는 그 동결 소스에 대한 증거다. 현재 소스를 바꿨다면 기존 성공을 그대로 승계하지 말고 새 경로에서 필요한 검사를 재실행한다. 문서와 코드가 다르면 차이를 보고하고 근거를 남긴다. 기존 실패 결과를 삭제하거나 성공처럼 고쳐 쓰지 않는다.

## 계약과 연결 순서

현재 계약은 **1.1.0**이다. `contracts/`가 계약·스키마 원본, `interface_sdk/`가 공통 실행·검증 원본이다. 분야의 `_interface/`와 `docs/INTERFACE.md`는 배포용 사본이다. 각 분야는 다른 분야의 Python 패키지를 import하지 않고 CLI와 파일로 교환한다.

```text
orbit.analyze → adcs.analyze → power.budget → scheduling.plan → power.verify
                                                             ↓
                                 별도 외부 관측 장면 → methane.detect
```

메탄 입력의 `enhancement_grid`는 외부에서 제공되는 관측 자료 또는 명시적인 합성 격자다. 궤도와 일정이 분광 영상을 자동 생성하지 않는다. 장면과 관측 일정을 연결할 때 observation ID와 시각·시설 등의 조건을 확인한다. 전체 실행기는 자동 재계획 반복기가 아니다. 전력 실패 피드백을 받아 새 계획을 만들 수 있지만 실행 prefix·현재 자세·연속 휠 상태를 이어받는 폐루프 운용은 미구현이다.

- 시간은 UTC epoch 이후 초, 시간창은 `[start_s,end_s)`, 위치·속도는 GCRS의 m·m/s, 지상은 ITRS/WGS84다.
- 자세는 Hamilton `wxyz`, 오른손 규약, body→GCRS 능동 회전이다. 출력 각도/각속도는 rad·rad/s이며 `_deg` 필드는 도다. 전력은 W, 에너지는 Wh, SOC는0..1이다.
- 입력 참조의 파일·mission·contract·run 해시와 ID를 유지한다. CSV 열·순서와 JSON 형식은 공통 계약을 따른다.
- `run_model(request, inputs)`는 계약 출력의 행 사전 목록/JSON 사전을 반환한다. 공식 산출물 검증·저장은 공통 실행기가 담당한다. 추가 그래프·시계열은 별도 진단 자료로 둔다.
- `fixture`는 사람이 만든 정적 프로토콜 예제를 내보낸다. 모델 계산이나 성능 근거가 아니다. `model`은 실제 `run_model`을 호출하며 실패 시 fixture로 자동 대체하지 않는다. 원래 기본 요청이 fixture용인 분야는 아래의 명시적 model 요청을 사용한다.
- `validation.interface=passed`는 연결·형식 검증 통과다. `validation.science=not_assessed`는 별도 수치 검증이 있어도 유지한다. 모델 계산 완료, 별도 과학 검증, 실제 관측·하드웨어 실증을 서로 구분한다.
- 전력 budget과 verify는 같은 하드웨어·부하·정책 parameters를 사용한다. 기동 Wh는 baseline 위 추가 버스 에너지이며, `usable_energy_wh`는 SOC 하한 위 시점별 전달 가능 버스 Wh다. 시간행을 합산하거나 baseline을 이중 차감하지 않는다.

분야 작업에서는 `_interface/`, 공통 규격 사본, 공통 실행기를 임의 수정하지 않는다. 필요한 필드·단위·새 가정은 자기 분야 `docs/INTEGRATION_REQUESTS.md`에 소비자·미제공 시 동작·호환 영향을 적는다. 공통 변경을 승인받은 작업에서만 원본 규격/SDK와 버전을 함께 수정하고 `tools/sync_interfaces.py`로 배포 사본을 동기화한다. 같은1.1.0 이름으로 서로 다른 계약을 만들지 않는다.

## 현재 v4 결과와 범위

원래 대조는 **3기·500km·경사각40°·RAAN0/120/240°·투영 GCRS 북극 roll**이며, 강화된 조건에서80초 적합 일정이0개다. 이를 달성한 결과로 바꾸어 설명하지 않는다.

v4는 **650km·RAAN0/1/2°·평행이동 자유roll**로 변경했다. epoch2025-06-21, 하루, 합성 점 표적2개(위도36/36.5°·경도127/128°), 맑음, sat-A/표적1·sat-B/표적2·sat-C/예비의 사전 할당이다. 추적 제한0.8°/s·보수계수1.15·off-nadir30°·최소 태양고도30°는 유지했다. 각 표적의 서로 다른 접근2회씩 **총4회×105초**를 배치하고 정확한 관측 시작/끝을 ADCS로 재계산했으며 같은 설정의 power verify가 통과했다.

이 결과는 두 합성 표적·하루·변경 설계에 한정한다. 전국 실제 시설 하루2회, 일반적 SSO 대비2.5배, 원래 설계의 평균105초, 실제 영상·메탄 검출 성공을 입증하지 않는다. 고도변경 후 같은 광학계의25m 표본은 약32.5m가 되며,25m 유지와 자유roll의 실제 탑재체 적합성은 미입증이다. ADCS는 관측별 사전 획득 상태와 지정 초기 휠 상태에서 시작하며 실제 최초 획득·관측 사이 연속 휠 이력을 검증하지 않았다. 전력은 이상적 태양추적 입사계수1 기준으로 촬영자세·패널결합 발전손실을 미모델링한다.

최종 근거와 실행 소스는 `dist/qualified_observation_v4_final.zip`의 동결 실행 트리와 `docs/QUALIFIED_OBSERVATIONS.md`에 연결된 JSON/CSV/그림에 있다. v4는5개 실제 작업(orbit/ADCS/budget/plan/verify)의 증거이며 전체6단계 모델 통합 또는 실제 메탄 관측 실증의 완료 근거가 아니다.

## 실행과 검증

Python3.11 이상을 대상으로 작성됐고 직접 검증 환경은 Windows/Python3.13.9다. 다른 OS·Python 버전은 직접 확인했다고 쓰지 않는다. 가상환경은 저장소에 포함하지 않으며 필요한 환경을 새로 만든다. 아래 `NEW` 출력명은 실행할 때마다 새 이름으로 바꾼다. 결과가 있는 폴더를 덮어쓰지 않는다.

다음은 저장소 루트에서 공통 검사와 최신 변경 설계를 재현하는 명령이다. v4 도구는 자식 CLI에도 실행 중인 Python을 전달하므로 궤도/ADCS 의존성이 있는 환경에서 실행해야 한다. 아래 설치는 v4의 물리 계산용이며 선택적 메탄 GeoTIFF 의존성을 설치하지 않는다.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r orbit/requirements.txt
python -B tools/sync_interfaces.py --check
python -B -m unittest discover -s tests -v
python -B run_demo.py --output outputs/fixture_NEW
python -B tools/run_qualified_observations.py --output outputs/design_NEW --altitude-km 650 --raan-deg 0 1 2 --roll-reference parallel_transport --balanced-tasking --exposure-s 105 --reference-step-s .5
python -B tools/validate_selected_observations.py --input outputs/design_NEW/qualified_observation_result.json --output outputs/exact_NEW
```

공통 `run_pipeline.py --mode model`의 기본 요청·장면을 바로 실행하는 것을 검증된 v4 재현 절차와 혼동하지 않는다. 모델 통합에는 유효한 분야별 parameters와 실제 선택 관측에 맞는 장면이 필요하다. 전력 설정은 `power/config/model_parameters.json` 또는 `--power-parameters`로 선택한다. 서로 다른 분야 가상환경을 연결할 때는 `--python-map`과 `config/module_python.example.json` 형식을 사용하고 실행 파일 경로를 실제 환경에 맞춘다.

각 분야 단독 개발에서는 그 분야 폴더로 이동한 뒤 자신의 가상환경을 만들고 `requirements.txt`를 사용한다. 분야별 의존성 버전이 다를 수 있으므로 모든 requirements를 하나의 환경에 섞어 설치하지 않는다.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -v
python -B run.py --mode fixture --output outputs/fixture_NEW
```

전력·일정·메탄의 핵심 모델은 표준 라이브러리로 실행 가능하다. 전력 requirements는 주로 분석 그림용, 메탄의 numpy/rasterio는 선택적 GeoTIFF 전처리용이며 jsonschema는 독립 스키마 검사에 사용한다. 선택 의존성이 없어 skip된 검사는 성공한 실제 래스터 검증으로 기록하지 않는다. 현재 메탄 보고서에는 실제 EMIT·Rasterio 재투영 미검증이 명시돼 있다.

다음 명령은 **각 분야 폴더 안에서**, 그 분야 환경의 Python으로 실행한다.

| 분야 | 대표 model 실행 |
|---|---|
| orbit | `python -B run.py --mode model --input examples/model_cases/baseline_40_1d.json --output outputs/model_NEW` |
| adcs | `python -B run.py --mode model --input examples/model_cases/request_nominal.json --output outputs/model_NEW` |
| power budget | `python -B run.py --mode model --input examples/proposal_cases/request_budget.json --output outputs/budget_NEW` |
| power verify | `python -B run.py --mode model --input examples/proposal_cases/request_verify.json --output outputs/verify_NEW` |
| scheduling | `python -B run.py --mode model --input synthetic/transition_trap/request.json --output outputs/model_NEW` |
| methane | `python -B run.py --mode model --input examples/generalization_cases/new_rotated_ellipse.json --output outputs/model_NEW` |

비교·분석도 각 분야 안에서 실행한다: 전력 `python -B scripts/analyze_proposal.py --output outputs/analysis_NEW`, 일정 `python -B scripts/compare.py --output outputs/analysis_NEW --repeats 3`, 메탄 `python -B scripts/validate_generalization.py --output outputs/validation_NEW`. 다른 조건·실패·수렴 검사는 각 분야 검증 문서의 명령을 따른다. 병렬 개발 가능성과 실제 파이프라인 실행 순서는 별개다.

수정 후에는 영향받은 분야 테스트, 공통 규격 동기화 검사와 필요한 통합 재실행을 수행한다. 완료 보고에는 변경 목적·실제 명령·입력/소스 버전·통과/실패/skip·수치/그림 경로·남은 가정을 적는다. 성능 수치의 분모·표적·기간·조건을 유지한다.

## 공개 자료 범위

개인 평가 점수·비공개 검토 기록·토큰·개인용 비공개 Notion 링크는 커밋/배포/공개 보고서에 넣지 않는다. 새 안내는 저장소 상대경로와 공개 기술 출처를 사용한다. 기존 검증 산출물의 원래 로컬 경로는 출처 정보이며, 그 경로에 접근할 수 있어야 재현된다고 가정하지 않는다. 저장소 밖의 개인 평가를 검증 원본이나 실행 의존성으로 삼지 않는다. 기존 문서에 외부 개인 작업 기록이 있어도 공개 자료로 복사하거나 접근을 요구하지 않는다. 기술 출처는 저장소의 레퍼런스 문서와 공개 논문/공식 문서 링크로 설명한다.


