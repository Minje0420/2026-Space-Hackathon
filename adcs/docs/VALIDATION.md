# ADCS 독립 모델 검증 — 계약 1.1.0

## 독립 검증 피드백 수용

`adcs_independent_verification_20261112/report.html`과 증거 ZIP의 판정을 수용한다. 초기 구조는 통과, 강체 유도·제어는 허용 가정에서 조건부 통과, 전체 임무 목표는 달성 미입증이다. 독립 검증의 25개 테스트와 실제 궤도 인계 추적4행·전환4행 재현은 당시 판본의 근거이며, 모든 임무 목표 충족을 뜻하지 않는다. 실제 인계에서 80초 이상인 창은 네 개 중 하나, 서로 다른 표적 전환 두 행은21.145초였다.

필요한 계산 변경은 `src/model.py`의 추적창 적합성 판정에 한정한다. 물리 추종과 임무 요구를 로컬 진단에서 분리하고, 공유 body 최대 각속도(지정 roll 및 안전계수 포함)가 임무 추적 목표를 초과하면 `max_tracking_s=0`으로 반환한다. 따라서 duration-only 일정 소비자가 목표 초과 창의80초 관측을 허용하는 경로를 차단한다. 0.8°/s를 기동 최고속도에 적용하지 않는다. 강체/휠 제어·전기 에너지·해결된 IAU 좌표변환·공통 규격과 실행기는 유지한다.

18.155초 비용은 설정 h0와 획득된 source 자세/각속도에 조건부다. 별도0.025 N·m·s 휠 한계에서 h=(0.015,0.015,-0.015,-0.015)의 진입 반례는18.8초 정착을 요구했다. 기존 비용을 무조건 올리거나 명목0.4 설정의 실패로 일반화하지 않는다. 연속 휠 이력·초기 획득과 공통 규격의 상태 전달은 [통합 요청 IR-01~03](INTEGRATION_REQUESTS.md)으로 남긴다. 원논문 전체 실험 코드 동등성, 실물 성능, 센서 정확도·노출 지터는 미평가다.

피드백 회귀 입력은 `examples/feedback_cases/`, 재검증 결과는 `outputs/feedback_acceptance_20261112/`에 별도로 기록한다. 아래 기존 좌표/수치 검증 기록과 독립 검증자의 원본 보고서·증거 묶음은 덮어쓰지 않는다.

수용 후 전체29개 unittest가 통과했다. fixture·500km 반례·700km 명목 model CLI도 통과했으며 `science=not_assessed`를 유지했다. 500km의 공유 추적 능력은0초이고, 독립 검증자가 보존한 일정기 판본에 이 출력을 다시 전달하면 해당80초 요청은 `tracking_duration` 사유로 거부되어 일정이 빈 목록이 된다. 700km 명목은80/80초와18.155초 전환을 유지했다. 일정기 소스는 수정하지 않았다. `_interface/`, `run.py`, 강체/휠·geometry·frames 코드32개를 독립 검증의 최신 동결본과 비교해 변경이 없음을 확인했다([실행·비교 기록](../outputs/feedback_acceptance_20261112/summary.json)).

```powershell
python -B -m unittest discover -s tests -v
python run.py --mode fixture --output outputs/feedback_fixture_new
python run.py --mode model --input examples/feedback_cases/request_rate_exceeded.json --output outputs/feedback_rate500_new
python run.py --mode model --input examples/model_cases/request_nominal.json --output outputs/feedback_nominal700_new
```

## 최신 좌표 정합 수정과 재검증

2026-11-12 검토에서 확인된 GMST-only/GCRS 혼용을 수정했다. 현재 기본값은 `iau2006_2000a`이며 `src/frames.py`가 오프라인 IERS-A의 UT1·극운동과 TT 세차·장동을 적용한다. **현재 소스의 검증 근거는 [FRAME_ALIGNMENT_VALIDATION.md](FRAME_ALIGNMENT_VALIDATION.md)**와 `outputs/frame_alignment_20261112_v3/frame_validation.json`, `outputs/model_frame_fix_20261112_v3/result.json`, [전체6개 사례 재검증](../outputs/validation_frame_fix_20261112_v4/summary.json)이다. 최신 전체 재검증은59개 CSV와19개 PNG를 포함한다. 기존 규격 검사를 포함한25개 unittest, fixture 및 새 명목 model CLI가 통과했다. `validation.science=not_assessed`는 유지했다.

아래 본문·기존 출력 경로의 수치 표는 **최초 GMST-only 합성 벤치마크의 역사적 결과**다. 새 IAU 지향 모델이나 현재 재생성된 v2 입력으로 다시 실행한 결과라고 해석하지 않는다. 초기 결과는 삭제·덮어쓰지 않았으며, 실제 orbit→ADCS 연결 결과는 통합 검증 기록에서 별도로 확인해야 한다.

## 최초 검증 기록 — 이전 지구 회전 근사

검증일: 2026-11-12. 독립 루트는 압축을 푼 `adcs/`다. 실제 결과는 [분석 summary](../outputs/validation_20261112_v1/summary.json), [명목 CLI 결과](../outputs/model_nominal_final_20261112/result.json)에 있다. 실행기가 기록한 `science=not_assessed`는 변경하지 않았다. 아래는 단순화된 수치 모델의 검증 근거이며 실물 50 kg 위성의 성능 인증이 아니다.

## 구현과 입력

- `src/model.py`: `run_model(request, inputs)`는 `maneuver_estimates`, `tracking_capability` 두 행 dictionary 목록만 반환한다. 파일 저장은 실행기에 맡긴다. 별도 `analyze()`가 로컬 진단/시계열을 제공한다.
- `src/geometry.py`: 물리 궤도 보간, WGS84 지상점의 이동, LOS와 roll 기준, 기준 각속도·각가속도.
- `src/dynamics.py`: 강체/균형 휠, 쿼터니언 PD 및 feedforward, 휠 제한과 추가 버스 전기에너지.
- `scripts/generate_cases.py`, `examples/model_cases/`: 6개 사례와 실제 파일·mission·contract 해시/run ID. 기존 `examples/input`, `examples/fixtures` 및 요청은 보존했다.
- `scripts/validate_model.py`: 과학 분석 JSON, 시계열 CSV 59개, PNG 19개를 별도 저장한다. `tests/test_model.py`는 실제 모델 검증이며 기존 규격 테스트도 유지했다.

두 Notion 페이지를 연결 도구로 읽었다. 접근 제한으로 빠진 Notion 문서는 없다. 레퍼런스 사용 위치와 DOI 접근의 대체 출처는 [REFERENCES.md](REFERENCES.md)에 기록했다. Notion에는 쓰지 않았다. 배포 starter ZIP과 비교한 `_interface/`, `run.py`, 기존 입력/fixtures, 규격 테스트와 `docs/INTERFACE.md` 총 36개 파일은 모두 동일하다([비교 기록](../outputs/validation_20261112_v1/protected_files_check.json)). 형제 분야 소스 import는 없다.

입력은 700 km 적도 원궤도이며 `mu=3.986004418e14 m³/s²`, 반경 `7,078,137 m`, 정확한 2체 해의 위치·속도를 0.5초 간격으로 0–360초까지 제공한다. 표적은 적도상의 경도 0°, 0.75° 지상점이다. 2026-11-12T12:00:00Z를 epoch로 사용한다. 반경·에너지 일정성과 위치 차분/속도 일치를 시험했다. 기존 두 시점 fixture를 궤도로 해석하지 않으며 3개 미만 상태 또는 기본 최대 5초 간격을 거부한다. 궤도 외삽도 거부한다.

지구 회전은 WGS84 타원체 + GMST Z축 회전, UTC≈UT1의 명시적 근사다. ITRS→GCRS의 세차·장동·극운동/EOP는 생략했다. 궤도와 표적 생성은 이 동일한 합성 프레임에서 일관되지만 고정밀 GCRS 지상 지향 정확도를 검증한 것은 아니다. 입력의 일조/구름 조건은 합성 메타데이터이며 이 ADCS 모델이 환경을 재검증하지 않는다.

## 모델식과 규약

`q=[w,x,y,z]`는 우수계 Hamilton, 능동 body→GCRS 회전이며 `v_I=R(q)v_B`다. `ω`는 body 성분 rad/s다.

```
q_dot = (1/2) q ⊗ [0, ω]
H_B = J ω + A h
J ω_dot = -A u - ω × H_B
h_dot = u,   Ω_i = h_i / Jspin_i
H_I = R(q) H_B
```

`A`의 열은 body 좌표의 휠 단위 회전축이며 파라미터의 `wheel_axes_body`는 N×3 행 배열이다. `u`는 휠을 가속하는 모터 토크라서 body 토크 부호는 반대다. 균형 휠 gyrostat 근사를 사용하며 축방향 body 가속도에 대한 작은 휠 관성 보정, 휠 불균형·동역학 마찰·유연체는 제외했다. `Jspin≪J` 가정이다. 자기토커/외부 토크/운동량 덤핑은 없다. 모터 토크를 유지한 RK4에 중간시점 제어를 적용하고 매 적분 단계에서 q를 정규화한다.

궤도는 위치/속도의 cubic Hermite 보간을 사용한다. 카메라 **+Z=표적 LOS**, **+X=LOS에 수직 투영한 GCRS 북극축**, `+Y=+Z×+X`로 roll을 고정한다. 북극 기준과 LOS가 평행한 특이점은 거부한다. 현재 유도는 +Z 광축만 지원한다. 시간 연속 q의 짧은 상대 회전으로 관성 각속도를 구한 후 기준 body 성분으로 변환한다. 이를 다시 차분한 관성 각가속도를 기준 body로 옮긴다. 기준 표 간격은 0.1초이며 조회 시 부호를 일치시킨 정규화 선형 보간을 사용한다.

```
q_e = conjugate(q) ⊗ q_ref,  q_e.w ≥ 0 (π 부근 부호도 정규화)
ω_rB = R(q_e) ω_ref
τ_PD = 2 Kp q_e.xyz - Kd (ω - ω_command)
τ_gyro = ω × (Jω + Ah)
τ_FF = J [R(q_e) α_ref - ω × ω_rB]
u_requested = -pinv(A) τ_command
```

`pd`는 `ω_command=0`, `rate_ff`는 `ω_command=ω_rB`, `full_ff`는 여기에 `τ_FF`를 추가한다. 동일 자이로 보상은 세 모드에서 기본 활성화하며 `gyro_compensation`으로 설정한다. `coast`는 무토크 검사용이다. 이것은 자체 쿼터니언 PD이며 Basilisk의 MRP 비선형/적분 제어기와 다르다. Grøtte의 결합 운동량·시간 변화 기준 추적 개념을 참고했으나 논문의 제어기·자기토커·안정성 증명을 재현했다고 주장하지 않는다.

의사역행렬 배분 후 휠별 토크와 다음 상태의 운동량을 제한한다. 실효 운동량 한계는 `min(momentum_limit, Jspin*speed_limit)`다. 포화와 미달 body 토크를 기록하며 포화만으로 모든 기동을 실패 처리하지는 않는다. 포화 뒤 오차/정착 또는 운동량 여유가 실패하면 비용을 생략한다. 여분 휠 nullspace를 최적화하는 배분기는 아니다.

## 설정과 평가 영역

| 항목 | 명목 설정 |
|---|---|
| 관성 | diag(2, 2.5, 3) kg·m²; full symmetric tensor도 입력 가능 |
| 휠 배치 | 피라미드형: +Z축 기준 54.74° 기울임, 방위각 45/135/225/315° = 정규화한 (1,1,1), (-1,1,1), (-1,-1,1), (1,-1,1). (2026-11-15 이전 정사면체 (1,1,1), (1,-1,-1), (-1,1,-1), (-1,-1,1)에서 변경. 축 직선이 같아 물리적으로 동일) |
| 휠별 토크/운동량/속도 | 0.05 N·m / 0.4 N·m·s / 6000 rad/s |
| 휠 spin 관성 | 1e-4 kg·m² |
| Kp / Kd | (0.5,0.625,0.75) N·m/rad / (2,2.5,3) N·m·s/rad |
| 초기 q/ω/h | (1,0,0,0) / (0,0,0) / 4휠 모두 0 |
| 오차/정착 조건 | full attitude ≤0.001 rad, rate error ≤0.0005 rad/s, 마지막까지 유지되는 2초 hold |
| 기본 dt / 기준 표 / 출발·진입 표본 | 0.1초 / 0.1초 / 최대20초 |
| 비용 여유 | 시간·에너지·요구량 15%, 시간에 dt 추가 |

이 수치는 가정값이다. 제조사 제품의 선정 규모는 REFERENCES.md에 따로 기술했으며 이 조합이 검증된 50 kg 하드웨어라는 뜻이 아니다. `mass_kg=50`은 임무 라벨이고 관성은 질량으로 자동 유도하지 않는다. 관성, 휠 배열, spin 관성, 토크/운동량/속도 한계, 초기 상태, 효율·손실, 이득·수치 간격은 parameters로 설정한다. 각도/각속도는 `_deg`와 그래프의 명시적 도 단위를 제외하고 rad/rad/s다. **0.8°/s는 추적 목표이고 최대 기동 속도 제한이 아니다.** 별도 body 최대 slew 속도 제한은 구현하지 않았다.

관측창 추적은 이미 LOS 자세·각속도를 획득했고 휠 운동량은 설정 `h0`라는 진입 가정이다. 창 시작과 이후 20초 간격의 진입 각각에서 남은 창 끝까지 시뮬레이션한다. 모든 평가에서 오차 기준·15% 운동량 여유·지평선/최대 off-nadir 조건을 만족하면 창 길이를, 아니면 **0초**를 반환한다. 좋은 부분 구간의 길이를 창 전체 능력으로 승격하지 않는다. 다른 시작 시각의 더 작은 잔여 창은 일정기가 창 경계로 제한해야 한다. 이 표는 평가한 acquired entry 상태의 수치적 능력이며, 임의 미획득 자세나 이전 관측의 휠 이력을 보장하지 않는다.

명목 창은 A=[130,210), B=[150,230)이며 각각 80초, 30° 범위다. 두 80초 관측을 동시에 일정에 넣을 수 있는 사례가 아니다. sequential 사례는 A=[100,180), B=[200,280), **60°** 진단 조건으로 기본 30° 임무 달성으로 해석하지 않는다.

전환은 source 창 전체의 출발 시각을 양 끝 포함 최대20초 간격으로 평가한다. source의 acquired q/ω와 **설정 휠 상태 h0**에서 목적 표적을 즉시 추적하여 가속·감속·안정화를 적분한다. 목적창 끝, ephemeris 끝 또는 최대60초 평가시간 전에 정착해야 한다. 모든 출발 표본의 최대 정착시간×1.15+dt를 공유 시간으로 쓰며 이 값도 각 평가 horizon 안에 들어야 한다. 목적 관측창 시작까지 필요한 대기 자체를 slew 시간으로 더하지 않는다. 관측은 창 시작과 획득 이후에 가능하며 대기/추적 유지 전력은 별도 분담 대상이다.

각 `(satellite_id,from_window_id,to_window_id)`는 한 행만 반환한다. `reference_time_s=170` 같은 값은 대표 출발 시각 설명이고 선택·보간에 사용하지 않는다. 반대 방향은 별도 평가하며, 전체 출발 범위에 목적창이 이미 닫히는 경우나 어느 표본이든 실패한 경우는 행을 생략한다. 사유와 실패 시계열은 로컬 JSON/CSV에 남겼다.

**상한의 의미:** 표본 최대값에 여유를 더한 공학적 보수 추정이다. 유한 표본만으로 연속 시간 전 구간의 수학적 상한을 보장하지 않는다. 아래 수렴 결과는 이 입력·상태·기간·제어기의 근거이며 다른 관성/배치/표적/임무로 확장되지 않는다. 휠 상태는 시험마다 h0로 초기화하므로 실제 장시간 일정에 그대로 합성할 수 없다. 사전 획득, 시작시각/진입상태, 시간별 비용·운동량 승계의 표현은 [통합 요청 IR-01~03](INTEGRATION_REQUESTS.md)에 남겼다. 실제 덤핑을 구현한 것으로 해석하면 안 된다.

## 추가 버스 전기에너지

```
Pextra = Σ [max(u_i*Ω_i,0)/η
            + kT_i*u_i²
            + kΩ_i*max(Ω_i²-Ω0_i²,0)
            + Pactive_i*I(|u_i|>0)]
Eextra_Wh = ∫ Pextra dt / 3600
```

명목 `η=0.8`, `kT=50 W/(N·m)²`, `kΩ=1e-7 W/(rad/s)²`, `Pactive=0`이다. 회생 크레딧은 0이며 감속 shaft 에너지는 버스에 돌려주지 않고 소산한다. 동역학 토크 마찰과 별개인 현상론적 전기손실 모델이다. 기본 전자부/대기 부하 및 최초 휠 속도 유지 전력은 **power baseline에 포함**한다고 가정해 제외한다. 한 구간에서 일정한 u와 선형 h의 전기손실을 zero-speed/초기속도 경계로 분할하여 Gauss 적분한다. 구간 내 전력 최대는 양 끝을 비교한다.

공유 `energy_wh`는 `max(표본 적분에너지×1.15, 표본 구간최대 추가W×공유시간/3600×1.15)`다. 명목 실제 기동 적분값은 약0.0025 Wh지만 공유 비용은 약0.047 Wh로 더 보수적이다. 몸체의 `τ·ω`를 휠 전기에너지로 대체하지 않았다. body 정지 상태에서도 nullspace 휠 가속이 전력을 소비하는 별도 시험이 있다. 이 손실식은 제조사 전력 맵으로 교정되지 않았고 전원 최대 출력 제약도 없다. 초기 대각도 기동의 수백 W 계산치를 실제 버스가 공급 가능하다고 주장하지 않는다. 관측 추적/대기의 추가 에너지는 1.1.0 공유 표에 별도 칸이 없으므로 [IR-04](INTEGRATION_REQUESTS.md)에 기록했다.

## 실제 결과

표의 추적 오차/요구량은 공유 출력의 15% 여유 포함값이다. 토크와 운동량은 **휠별 절댓값 중 최대**, rate는 body 벡터 norm이다.

| 조건 | A/B 추적 능력 | 최대 추적 오차 rad | 최대 추적 rate rad/s | A→B 공유 비용 | 결과 |
|---|---:|---:|---:|---|---|
| nominal J=(2,2.5,3), 0.05 N·m/0.4 N·m·s | 80/80초 | 9.10e-8 | 0.0115644 (0.663°/s) | **18.155초, 0.0469366 Wh** | 80초·≤0.8°/s·≤20초 충족 |
| high inertia J=(8,10,12), 0.01/0.08 | 80/80초 | 9.35e-8 | 0.0115644 | 생략 | 출발 표본 정착37.9–39.1초, 마지막 표본 불가 |
| saturated 2e-5 N·m·s /0.2 rad/s | 0/0초 | 0.11343 | 0.0114938 | 생략 | 휠 포화·오차 기준 실패 |
| sequential 60° 진단 | 80/80초 | 9.34e-8 | 0.0115644 | 18.155초, 0.0473703 Wh | 60° 진단만 통과 |
| short windows 2초 | 2/2초 | 1.13e-8 | 0.0115556 | 생략 | 80초 목표 미달; 창 밖 길이를 생성하지 않음 |
| slow gains Kp=.6, Kd=2.8 | 80/80초 | 9.61e-8 | 0.0115644 | 생략 | 20.2–21.1초, 마지막 출발 정착 불가 |

명목 공유 전환의 최대 휠 토크는 0.0280388 N·m, 운동량 0.0216965 N·m·s다. 130/150/170/190/210초 출발의 실제 정착+hold는 15.1/15.5/15.7/15.7/15.6초다. B→A는 최신 출발에 미래 목적창이 없어 생략됐다. 미평가·불가 비용을 0초나 가짜 유한값으로 만들지 않았다.

8° **정지 기준** 기동은 별도로 시험했다. 명목 조건은 hold 포함16.1초, 최대 rate0.0256599 rad/s(1.47°/s), 토크0.0358572 N·m, 운동량0.0277777 N·m·s, 에너지0.00542951 Wh다. 0.8°/s를 기동 제한으로 쓰지 않았음을 보여준다. 큰 관성·약한 휠은 40초에서도 정착하지 못했고, 포화 조건도 실패했다. 느린 이득은20.6초로 목표를 넘었다. 실패 결과를 삭제하지 않았다.

설정 초기 상태에서 첫 지상 표적의 **이동 LOS 획득**은 hold 포함33.6초다. 최대 휠 토크0.05 N·m, 운동량0.4 N·m·s 경계에 도달했으며, 120초 분석구간의 추가 에너지는0.752706 Wh다. 이것은 공유 창쌍 비용에 포함하지 않은 별도 진단이다. 따라서 공유 표만으로 초기 관측을 무상 획득할 수 있다고 해석하면 안 된다.

동일 이득·80초 이동표적·acquired entry에서 feedforward만 바꾼 결과:

| 제어 | 최대 LOS/full attitude 오차 rad | 최대 rate error rad/s | 0.001 rad 오차 기준 |
|---|---:|---:|---|
| PD | 0.0402029 | 0.00621756 | 실패 |
| PD+rate FF | 0.000208915 | 0.0000414262 | 통과 |
| PD+rate/acceleration FF | 7.49433e-8 | 1.31136e-8 | 통과 |

작은 full FF 오차는 완전한 상태 정보·동일 동역학·매끄러운 합성 입력의 결과다. 센서 추정 정확도·항법 정확도·실제 지터 성능이 아니다.

## 수렴과 검사

| dt s | 대표 전환 정착+hold s | 전환60초 적분 Wh | 80초 추적 최대오차 rad |
|---:|---:|---:|---:|
| 0.2 | 15.80 | 0.00246459 | 7.26593e-8 |
| 0.1 | 15.70 | 0.00247187 | 7.49433e-8 |
| 0.05 | 15.65 | 0.00247345 | 7.10134e-8 |

0.1→0.05초의 정착 차이는0.05초, 에너지 차이는약0.064%다. 추적 미세 오차는 기준표 차분/보간 영향으로 dt에 단조 수렴하지 않으며, 기준표 간격0.1→0.05초에서 최대 추적 오차는7.49e-8→1.75e-8 rad로 감소했다. 현재 dt가 실제 센서 노이즈보다 작다는 판단은 하지 않았다.

출발 간격20→10초에서 공유 시간은18.155초로 같았고, 전기에너지는0.0469366→0.0473703 Wh(+0.924%), 토크0.0280388→0.0281503 N·m, 운동량0.0216965→0.0218190 N·m·s로 증가했다. 따라서 20초 표본이 연속 최대를 찾았다고 주장하지 않는다. 15% 여유는 이 변화보다 크지만 전역 증명은 아니다. 추적 진입 표본도 같은 stride로 정밀화된다.

`python -m unittest discover -s tests -v`: **18개 통과**. 검사는 q 정규화, q/−q 동등성, +Z 90° 회전 방향, 무토크 관성계 운동량 보존, 정지기동/이동추적 분리, 휠 토크/운동량/속도 제한, 잘못된 휠 배열/초기상태 거부, 전기 에너지·무회생·nullspace, dt 수렴, 물리 입력/해시/규격과 짧은 창 출력, 다른 reference time의 같은 창쌍 중복 거부를 포함한다. 무토크100초 RK4 sanity의 최대 관성계 운동량 오차는3.19e-13 N·m·s, 최대 정규화 오차는2.22e-16이다([측정값](../outputs/validation_20261112_v1/invariants.json)). 단위시험에서는30초의 별도 초기조건으로 운동량 오차2e-10 이내를 확인한다.

fixture와 6개 request의 model CLI는 exit0, `validation.interface=passed`, `validation.science=not_assessed`다. 물리적 실패가 있는 사례도 빈 기동표/0 추적 능력을 반환하는 정상 분석이므로 CLI exit0은 목표 달성의 뜻이 아니다.

## 그래프와 원시 근거

각 4단 그래프는 오차·body rate·휠별 토크·휠별 운동량을 포함한다. 적색0.8°/s 선은 추적 목표를 표시하며 기동 제한선이 아니다.

![명목 추적](../outputs/validation_20261112_v1/plots/nominal_tracking_window-A.png)

![명목 이동표적 전환](../outputs/validation_20261112_v1/plots/nominal_transition.png)

![피드포워드 비교](../outputs/validation_20261112_v1/plots/feedforward_comparison.png)

![포화 추적 실패](../outputs/validation_20261112_v1/plots/saturated_tracking_window-A.png)

![큰 관성 정지 기동 실패](../outputs/validation_20261112_v1/plots/static_high_inertia_weak_wheels.png)

나머지 그래프와 전체 상태는 [plots](../outputs/validation_20261112_v1/plots), [traces](../outputs/validation_20261112_v1/traces), [summary.json](../outputs/validation_20261112_v1/summary.json)에 있다. JSON의 `diagnostics.transitions[].omitted_reason`와 개별 출발 이유로 생략된 행을 추적할 수 있다.

## 재현 명령과 배포

Python≥3.11용 코드이며 실제 검증은 Windows Python3.13.9, numpy2.3.5, matplotlib3.10.6에서 실행했다. 패키지는 이 폴더의 requirements.txt로 고정했다. 현재 제한 환경에서는 ensurepip bootstrap이 실패하여 로컬 `.venv`를 `--without-pip --system-site-packages`로 만들고, `python -m pip --python .venv install --no-index -r requirements.txt`로 기존 고정 버전의 만족을 확인했다. 현재 검증 가상환경은 설치된 시스템 패키지를 공유한다. 배포 ZIP에는 가상환경을 넣지 않으며 아래 일반 설치로 재구성한다. 오프라인 설치에는 별도 wheel 캐시가 필요하다.

```powershell
cd <압축을 푼 adcs>
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python scripts/generate_cases.py
python run.py --mode fixture --output outputs/fixture_new
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/request_nominal.json --output outputs/model_nominal_new
python run.py --mode model --input examples/model_cases/request_high_inertia_weak_wheels.json --output outputs/model_weak_new
python run.py --mode model --input examples/model_cases/request_saturated.json --output outputs/model_saturated_new
python run.py --mode model --input examples/model_cases/request_short_windows.json --output outputs/model_short_new
python run.py --mode model --input examples/model_cases/request_sequential.json --output outputs/model_sequential_new
python run.py --mode model --input examples/model_cases/request_slow_gains.json --output outputs/model_slow_new
python scripts/validate_model.py --output outputs/validation_new
python scripts/package_model.py
```

출력에는 기존 결과를 덮어쓰지 않는 새 디렉터리를 사용한다. `scripts/package_model.py`는 `adcs/dist/adcs_model_v1.1.0.zip`에 코드·규격·예제·검증 근거를 함께 묶는다. 상위 `methane_project/dist/adcs_starter_v1.1.0.zip`은 보존한다.

## 남은 한계와 통합 요청

명목 목표는 특정 가정에서 달성했고 약한 휠/큰 관성·포화·짧은 창·느린 이득의 미달도 보존했다. 실물 관성/휠/버스 검증, 환경 교란·유연체·추정기/센서 잡음·노출 지터, 고정밀 지구좌표 변환, 최적 휠 배분·덤핑, 실제 일정에서의 휠 상태 승계와 자세/태양광 발전 결합은 남았다. `INTEGRATION_REQUESTS.md`에 초기 획득(IR-01), 시간·상태별 비용(IR-02), 진입 조건/시작구간(IR-03), baseline/추적전력(IR-04), 기준 변환 정확도(IR-05)를 제안했다. 현 표를 무조건적인 전체 임무 성능 보장으로 사용하지 않는다.
