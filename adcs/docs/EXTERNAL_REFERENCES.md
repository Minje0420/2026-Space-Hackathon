# Basilisk 외부 동역학 검증: 출처와 적용 범위

확인일: 2026-11-13. 공식 문서·현재 소스·실제 설치/실행 근거를 구분한다. 이 문서는 자체 수치 적분을 Basilisk 실행으로 간주하지 않는다. 설치 경로·버전·배포 파일 해시·실제 실행 여부는 해당 실행의 `validation_summary.json`과 환경 기록이 정본이다. Notion은 읽기만 하며 기존 계약/과학 상태는 수정하지 않는다.

## 공식 배포와 Python 호환성

[공식 Install](https://avslab.github.io/basilisk/Install.html)은 PyPI 배포명 `bsk`를 안내하며, 선택 기능까지 포함한 `bsk[all]`과 코어만 설치하는 `bsk`를 구분한다. 본 검증에는 `spacecraft`, `reactionWheelStateEffector`, 메시지/태스크가 필요하며 광학 항법 추가 패키지는 필요하지 않다. Python import 네임스페이스는 공식 실행 예제의 `Basilisk`를 사용한다. 이름이 비슷한 다른 PyPI 패키지를 사용하지 않는다.

[PyPI bsk 2.12.2](https://pypi.org/project/bsk/2.12.2/)의 게시 메타데이터는 Python `>=3.9,<3.15`를 요구한다. Windows x86-64용 파일은 `bsk-2.12.2-cp39-abi3-win_amd64.whl`이며 ABI3 wheel이다. 따라서 기존 CPython 3.13 환경과 호환되는 배포 후보지만, 실제 DLL 로딩과 시뮬레이션 실행으로 별도 확인해야 한다. 공식 배포 파일의 SHA256은 `db43095b1bf3fdc484289eeca8fa2798cefae54b2200ae2aa5539c3d941027a4`다. PyPI provenance는 AVSLab/basilisk의 commit `dad700e8af0c0219c5cf0f46666f792c0e7af8a0`를 가리킨다. 기존 `.venv`와 전역 Python을 변경하지 않고 별도 `.venv-basilisk-external`를 사용한다.

GitHub 공식 API로 `refs/tags/v2.12.2`의 annotated tag 객체 `343d3d7dd2eddef6ce18eed99a33c3aca29e820e`와 그 대상 commit `dad700e8af0c0219c5cf0f46666f792c0e7af8a0`를 각각 확인했다. 따라서 tag 객체 SHA와 소스 commit SHA를 혼동하지 않는다. 아래 소스는 이 고정 tag에서 읽었고, 설치 바이너리를 아직 실행하지 않은 단계의 소스 검토다. 실제 설치 위치·메타데이터·로드된 모듈 경로는 각 실행의 환경 기록으로 추가 확인한다.

## 확인한 원문과 고정 소스

읽기 전용 Notion 기준 세 문서를 연결 도구로 읽었으며 원응답을 `validation/basilisk/sources/notion_{plan,adcs,interface}_20261113.json`에 보관했다. [추가 구현 계획](https://app.notion.com/p/41737b33a10d819397dcfa2ac6f9eea3), [자세제어](https://app.notion.com/p/41637b33a10d81689633f39a80e8ab98), [공통 규격](https://app.notion.com/p/41637b33a10d819a834bd1cae8ae4c67)을 구현 기준으로 대조했다. Notion을 수정하지 않았다.

| 공식 자료 | 고정 위치·함수와 확인한 범위 | Git blob SHA / 보관 파일 |
|---|---|---|
| `examples/scenarioAttitudeFeedbackRW.py` | `run()` L384, `Spacecraft()` L419, RW effector 연결 L472–474, `mrpFeedback()` L512, `rwMotorTorque()` L521. 연결·메시지·태스크의 기준 예제이며 우리 제어기 실행 결과가 아님 | `43fca5bdabebfb00a8ef429c846a442af127eacd`; `scenarioAttitudeFeedbackRW_v2_12_2.json` |
| `src/simulation/dynamics/spacecraft/spacecraft.cpp` | `updateSCMassProps()` L339–367, `equationsOfMotion()`의 effector back-substitution 누적 L535–562, `computeEnergyMomentum()` L736–752 | `5c7328c9cc00cd18aa7d5eb109094d08b34c8568`; `spacecraft_v2_12_2.json` |
| `src/simulation/dynamics/reactionWheels/reactionWheelStateEffector.cpp` | `updateEffectorMassProps()` L166–242, `updateContributions()` L252–353, `computeDerivatives()` L362–424, `updateEnergyMomContributions()` L433–459, `ConfigureRWRequests()` L614–664 | `0c6e44291ead7fd141f93582b265efbec4686227`; `reactionWheelStateEffector_v2_12_2.json` |
| 같은 경로의 `reactionWheelStateEffector.h` | safety clamp 기본값과 getter/setter L101–113 | `95eae342a708bc6945e0d4689b42079716fad172`; `reactionWheelStateEffector_header_v2_12_2.json` |
| `src/utilities/simIncludeRW.py` | `rwFactory.create()` L40, `Omega_max` RPM 변환 L222, 직접 `Js` 지정 L232, 초기 `Omega` RPM 변환 L275, `addToSpacecraft()` L322 | `f5b0913a343871b979bd4756b6e4d0c23e5745ab`; `simIncludeRW_v2_12_2.json` |

표의 보관 파일은 모두 `validation/basilisk/sources/`에 있으며 API 원응답 안의 `content`가 해당 파일 본문이다. 파일 경로·git blob SHA·tag commit을 함께 기록하며, 보관 파일 자체의 SHA256은 `sources_manifest.json`에서 확인한다. 현재 공식 예제와 소스를 2020 논문 실험 당시의 특정 commit 또는 원실험 재현 코드라고 부르지 않는다.

추가 API 검토와 9개 공식 소스 원응답은 `sources/api_verification_20261113.json`에 보관했다. `reactionWheelStateEffector.i`의 `RWConfigPayload` 재수출, factory의 `messaging.BalancedWheels`와 3×1 축 대입, 공식 예제의 개별 휠 `recorder()/u_current` 및 `wheelSpeeds` 사용이 plant와 일치한다. `SimulationBaseClass.AddModelToTask()`는 세 번째 정수 인자를 priority로 받고 큰 값을 먼저 실행한다. `ConfigureStopTime()/ExecuteSimulation()`은 재초기화 없이 다음 task 시점부터 계속 실행하는 구조다. Python 메시지 wrapper의 `write(payload,time=0,moduleID=0)`도 확인하여 두 번째 위치 인자가 timestamp임을 대조했다. 확인 범위에서 명백한 API 불일치는 없었으나, 설치본의 SWIG/DLL 로딩·실제 호출·폐루프 타이밍 검증을 대신하지 않는다.

## 공식 동역학과 시나리오

- [scenarioAttitudeFeedbackRW 설명](https://avslab.github.io/basilisk/examples/scenarioAttitudeFeedbackRW.html), [동일 예제 소스](https://avslab.github.io/basilisk/_modules/scenarioAttitudeFeedbackRW.html): spacecraft에 RW state effector를 연결하고, 휠 명령 메시지와 상태 출력 메시지를 태스크에서 실행하는 구성을 참고한다. 공식 예제의 기본 제어기는 MRP 피드백이다. 그 예제만 실행한 것을 본 프로젝트 쿼터니언 제어기 검증이라고 하지 않는다.
- [spacecraft 공식 모듈](https://avslab.github.io/basilisk/Documentation/simulation/dynamics/spacecraft/spacecraft.html): 강체 상태와 부착 state effector의 결합 적분을 담당한다. 본 외부 검증의 plant는 이 모듈과 실제 RW effector이며, `src.dynamics.simulate/step/rhs`를 외부 상태 적분기로 사용하지 않는다.
- [reactionWheelStateEffector 공식 모듈](https://avslab.github.io/basilisk/Documentation/simulation/dynamics/reactionWheels/reactionWheelStateEffector.html), [공식 상세 PDF §1.2.1](https://avslab.github.io/basilisk/_downloads/17eeb82a3f1a8e0b8617c8b8284303ed/Basilisk-REACTIONWHEELSTATEEFFECTOR-20170816.pdf): 균형 휠의 축방향 body 가속도 결합, 모터 토크와 상대 휠 속도의 관계, 보존량 검사를 대조한다.
- [고정 v2.12.2 RW C++ 소스](https://github.com/AVSLab/basilisk/blob/v2.12.2/src/simulation/dynamics/reactionWheels/reactionWheelStateEffector.cpp), [고정 v2.12.2 RW factory](https://github.com/AVSLab/basilisk/blob/v2.12.2/src/utilities/simIncludeRW.py): 실제 매개변수의 관성/질량 계상과 속도 단위를 확인한다. 웹 문서 제목과 설치된 바이너리의 버전을 별도로 기록한다.

## effective inertia와 휠 상태 매핑

`A`의 열은 body의 휠 축, `D=diag(Jspin)`이며 `Ω`는 body에 대한 실제 상대 휠 속도다. 공식 균형 휠 식의 관성은 잠긴 전체 조립체의 관성 `I_locked`다.

```
I_locked * ω_dot + A D * Ω_dot = -ω×(I_locked*ω + A D*Ω)
D * Ω_dot = u - D Aᵀ * ω_dot

J_effective = I_locked - A D Aᵀ
h_absolute = D (Ω + Aᵀ ω)

J_effective * ω_dot = -A u - ω×(J_effective*ω + A h_absolute)
h_absolute_dot = u
```

위 식은 외부 토크0 조건이며 내부 모터 토크는 결합 휠 방정식으로 들어간다. 마지막 두 식이 현재 단순 gyrostat의 상태와 대응한다. 동일한 숫자의 `J`를 잠긴 관성과 effective 관성에 각각 넣으면 같은 기체가 아니다.

중요한 구현 세부: 현재 v2.12.2 소스에서 `BalancedWheels`는 휠의 전체 관성/질량을 `effProps`에 다시 더하지 않는다. `updateEffectorMassProps()`의 휠 관성/질량 추가는 `JitterFullyCoupled` 분기이며, balanced의 `updateContributions()`는 `-A D Aᵀ`를 back-substitution에 제공한다. 따라서 해당 balanced plant의 `IHubPntBc_B`에는 본 모델의 `J + A D Aᵀ`를 넣어야 한다. 이것은 물리 입력 J를 맞추기 위한 명시적 표현 변환이며 성능을 맞추는 관성 조정이 아니다. `J_effective`를 그대로 `IHubPntBc_B`에 넣으면 축 관성항이 한 번 더 감산된다.

이는 단순한 수치 맞춤이 아니라, 무마찰·고정 축·균형 휠·동일한 실제 모터 토크 조건의 상태 변수 변환이다. Basilisk는 상대 축가속도 `Ω_dot=u/Js−Aᵀω_dot`를 직접 적분한다. 우리 `h_dot=u`는 이 항을 무조건 0으로 둔 상대 속도 방정식과 같지 않고, `h_absolute`를 상태로 정의할 때 위 변환과 대수적으로 대응한다. 초기 휠 상태도 `Ω_initial=h_initial/Js−Aᵀω_initial`로 바꿔야 한다. 매핑은 코드의 현재 `J_effective` 정의에만 적용하며, 실제 기체의 bare-hub 관성 또는 조립체 관성이 별도로 주어지면 그 의미를 먼저 확인해야 한다.

같은 변환으로 관성계 총 각운동량은 `R(q)(J_effective*ω+A*h_absolute)`, 회전 운동에너지는 `0.5*ωᵀJ_effective*ω+0.5*h_absoluteᵀD⁻¹h_absolute`가 된다. 공식 `updateEnergyMomContributions()`의 balanced 식 L447–449와 hub의 잠긴 관성 에너지를 합한 값이다. 무토크 보존 시험에서는 이 결합량을 사용하며 `DΩ`만을 우리 상태 `h`와 바로 비교하지 않는다.

실제 rotor의 횡관성을 가정할 경우, 예를 들어 얇은 원판 `Jt=Jg=Js/2`, 조립체와 bare hub의 관성은 구별해야 한다. 본 balanced 구현에서 횡관성은 잠긴 조립체 관성에 포함된 것으로 처리한다. zero COM, balanced wheel, 마찰 0 조건에서 검증하며, jitter/불균형/베어링 마찰·모터 전류·전압 plant를 검증하지 않는다. 외부 비교의 wheel momentum은 `h_absolute`와 상대 spin `DΩ`를 모두 구분해 기록한다. 기존 코드가 속도/손실에서 사용하는 `h/Js`는 상대속도와 `Aᵀω`만큼 다르며, 이 근사를 숨기지 않는다.

| 물리 표현 | 현재 모델과 외부 plant의 차이·판정 한계 |
|---|---|
| 횡관성·질량 | balanced 분기는 `Jt/Jg`와 휠 질량을 별도 상태효과로 누적하지 않는다. 잠긴 조립체 관성에 포함해야 하며, `Js/2` 설정만으로 bare-hub에서 조립체 관성을 자동 생성했다고 주장하지 않는다. |
| 마찰·불균형 | 공식 모델은 Stribeck/Coulomb/점성 마찰, simple/fully-coupled jitter를 지원한다. 본 비교는 해당 계수를 0·BalancedWheels로 고정하며 이 효과의 일치를 검증하지 않는다. |
| 휠 속도·운동량 한계 | 우리 한계는 `abs(h_absolute)`, native speed gate는 실제 `abs(Ω_relative)`다. `ConfigureRWRequests()` L651–656은 상대속도가 한계를 넘고 더 가속하는 명령이면 토크를 0으로 한다. 경계가 활성화되면 같은 숫자의 한계라도 다른 폐루프가 될 수 있으므로 실제 토크와 두 속도를 함께 판정한다. |
| 토크·전력 제한 | native `u_max>0`일 때 토크 포화, `u_min` deadband, `P_max>0`일 때 shaft-power 제한이 적용된다. `u_max<=0`는 0토크 강제값이 아닌 unlimited 의미다. 비교에서 사용한 설정과 실제 `u_current`를 기록한다. 전기적 손실 모델 검증은 별도다. |
| 수치 보호 | v2.12.2 헤더의 `maxWheelAcceleration=1.0e6 rad/s²`, `getMaxWheelAcceleration()`/`setMaxWheelAcceleration(double)`를 확인했다. C++ L397–405가 이 한계 초과시 가속도와 실제 토크를 바꾸므로 활성화되면 원래 reduced 식과의 동등성을 주장하지 않는다. `largeTorqueThreshold=10 Nm`는 unlimited 토크 경고 기준이며 가속도 clamp와 다르다. 실제 설치본의 조회값은 실행 전 기록하고, 소스 기본값을 실제 런타임 조회 결과로 대체 기재하지 않는다. |
| 단위 | factory `create(Omega,Omega_max)`는 RPM을 받아 `macros.RPM`을 곱한다. 직접 `RWConfigPayload`와 effector 상태는 rad/s다. `RPM=rad/s*60/(2π)` 변환과 body 각속도 기준을 별도 매핑 검사한다. |

## 논문 출처와 재현의 경계

[Kenneally, Piggott, Schaub (2020), DOI 10.2514/1.I010762](https://doi.org/10.2514/1.I010762), [Schaub 저자 사이트의 원문 PDF](https://hanspeterschaub.info/PapersPrivate/Kenneally2020a.pdf)는 알고리즘과 동역학의 모듈 분리, 메시지·태스크·로그 구조의 설계 근거다. DOI 랜딩 페이지는 이번 웹 도구에서 열리지 않았지만 저자 사이트의 13쪽 본문은 열어 확인했다. §III의 dynamics/state effector 분리, §IV 실행 순서, §V 상태·메시지 로그, §VI 반복 시험의 입력 기록을 참고했다. 2026 배포판을 2020 논문의 실험 판본과 동일하게 취급하지 않으며 논문의 예제 결과나 계산 성능을 재현했다고 주장하지 않는다.

[Grøtte 외 (2020), DOI 10.1016/j.ifacol.2020.12.1924](https://doi.org/10.1016/j.ifacol.2020.12.1924), [NTNU 저자 소속 출판본](https://tomgra.folk.ntnu.no/papers/Grotte_IFAC_WC_2020.pdf)의 8쪽 본문을 열어 확인했다. §2.5의 reference/body rate 좌표 운반, §2.6의 시간 변화 쿼터니언 reference, §3의 비선형 자세 추적·휠 속도 조절 구조를 시험 설계의 참고 근거로 삼는다. 본 코드는 자체 Hamilton 쿼터니언 PD와 rate/acceleration feedforward다. 논문의 PI 휠 속도 제어·자기토커·외란/센서·전체 실험 코드를 복제한 것이 아니며 6U 논문 결과를 50 kg 예시 기체에 그대로 적용하지 않는다.

두 논문의 원문 접근 성공과 DOI 랜딩 페이지 접근 실패를 `papers_web_access_20261113.json`에 구분해 보관했고, 관련 본문 추가 확인은 `papers_sections_20261113.json`에 기록했다. 이 기록은 읽은 근거이며 논문 실험이나 비행 컴퓨터 성능의 실제 재현 로그가 아니다. 논문 당시 실행 입력·고정 commit·전체 원실험 코드와의 수치 대조는 이번 작업에서 완료하지 않았다.

실제 외부 실행은 `validation_summary.json`의 status와 원본 Basilisk 로그로만 판정한다. 설치 실패, import 성공, skip, 원 C 함수 일부 래퍼 실행은 실제 spacecraft+RW plant 폐루프 완료가 아니다. 기본 MRP 제어기가 추가되더라도 별도의 기준안으로 표기한다.
