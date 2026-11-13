# Basilisk 외부 전력 검증의 출처와 재현 범위

확인일: 2026-11-13. 이 문서는 이번 추가 검증의 근거다. 기존 `docs/REFERENCES.md`, `docs/VALIDATION.md` 및 v2.12.2 공식 계산 함수를 분리 실행한 감사 기록을 대체하지 않는다. 설치·import·함수 분리 실행과 실제 모듈 연결 런타임 실행은 별개이며, 실행 결과는 `EXTERNAL_VALIDATION.md`와 해당 `validation_summary.json`을 따른다.

## 출처별 적용 위치

| 출처 | 이번 적용 | 재현 범위와 제외 |
| --- | --- | --- |
| Kenneally, Piggott, Schaub (2020), *Basilisk: A Flexible, Scalable and Modular Astrodynamics Simulation Framework*, DOI [10.2514/1.I010762](https://doi.org/10.2514/1.I010762), [저자 공개 논문](https://hanspeterschaub.info/PapersPrivate/Kenneally2020a.pdf) | `validation/basilisk/runtime.py`의 모듈·태스크·메시지·기록 구조를 선택한 근거 | Python에서 구성한 C++ 전력 모듈의 실제 메시지 연결과 실행을 검사한다. 논문의 자세제어 예제 전체, 비행 소프트웨어·하드웨어 실증을 재현하는 시험은 아니다. |
| Vega Martinez et al. (2021), *An Integrated Thermal-Electrical Model for Simulations of Battery Behavior in CubeSats*, DOI [10.3390/app11041554](https://www.mdpi.com/2076-3417/11/4/1554) | 정상/식 중 소비/집중 부하/용량 부족/초기 SOC 등 환경과 수요를 함께 바꾸는 사례 설계 | R05 식(49)의 Ah 전류 적분 SOC 및 식(50)–(51)의 전압·RC 모델은 Wh/명목용량 SOC와 일반적으로 동등하지 않다. 다이오드·온도·히터 피드백·배터리 RC·MPPT와 논문의 원 실험 프로그램 전체는 구현·재현하지 않는다. |
| [공식 `scenarioPowerDemo`](https://avslab.github.io/basilisk/examples/scenarioPowerDemo.html), [공식 예제 코드](https://avslab.github.io/basilisk/_modules/scenarioPowerDemo.html) | eclipse→panel, panel/sink→battery 연결, 네이티브 메시지 기록과 SimulationBaseClass 실행 API | 이 프로젝트의 궤도·패널·부하·초기 저장량으로 별도 시나리오를 구성한다. 예제의 6U 부품값이나 SPICE 궤도를 임무 사양으로 복사하지 않는다. |
| [`simpleSolarPanel` 공식 문서](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleSolarPanel/simpleSolarPanel.html) | 외부 패널 모듈이 거리·입사·식·면적·효율에서 발전 W를 계산 | 입사계수1의 공통 실험과 body 고정 패널의 자세 실험을 구분한다. 패널 열화·버스 전달은 명시한 상수 유효효율로 매핑할 수 있으나 열화 동역학을 외부 모듈이 검증한 것은 아니다. 자체 그림자는 이 모듈에도 없다. |
| [`simplePowerSink` 공식 문서](https://avslab.github.io/basilisk/Documentation/simulation/power/simplePowerSink/simplePowerSink.html) | baseline·관측·통신·기동 추가 소비를 합친 시간 구간별 음수 W 노드로 연결 | 모듈의 상수 소비 속성을 부하 경계에서 변경한다. 관측·획득/기동의 추가 Wh는 각 구간의 W로 한 번만 배분한다. 시간별 수요를 주는 것은 허용 입력이며 자체 발전·SOC 재생과 구분한다. |
| [`eclipse` 공식 문서](https://avslab.github.io/basilisk/Documentation/simulation/environment/eclipse/eclipse.html) | 외부 모듈이 태양·지구·위성 위치에서 태양 원반의 가림 비율0..1 계산 | Basilisk의 유한 태양 원반/반영과 기존 구형 지구·점태양의 이진 가림은 서로 다른 물리 근사다. raw shadow factor와 반영 시간대를 보존한다. |
| [`simpleBattery` 공식 문서](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleBattery/simpleBattery.html), [`powerStorageBase`](https://avslab.github.io/basilisk/Documentation/simulation/power/_GeneralModuleFiles/powerStorageBase.html) | 외부 배터리의 J 순전력 적분, 0..capacity 제한, 저장량 메시지 | 충방전 효율·전압/전류·온도·노화 모델이 아니다. 운용 reserve는 아래 좌표 변환으로 별도 매핑하며 clip된 에너지의 미공급/폐기를 기록한다. |

## 설치 버전과 배포물 확인

[공식 설치 문서](https://avslab.github.io/basilisk/Install.html)는 PyPI의 `bsk` wheel 설치를 지원한다. 전력 모듈만 필요한 경우 core `bsk`를 쓸 수 있고, optional optical navigation까지 설치하는 `bsk[all]`과 구분한다. 전역 환경을 변경하지 않고 `power` 내부 별도 환경에 정확한 버전을 설치한다. 소스 빌드나 외부 C++ 모듈을 추가하지 않는 실행이다.

[PyPI `bsk==2.12.2`](https://pypi.org/project/bsk/2.12.2/)의 명시 조건은 CPython **3.9 이상, 3.15 미만**이다. Windows x86-64용 ABI3 배포물 `bsk-2.12.2-cp39-abi3-win_amd64.whl`을 확인했으므로 현재 Python3.13 환경은 배포물의 명시 지원 범위에 들어간다. 실제 import 및 런타임 성공 여부는 별도 실행 로그로 확인해야 한다. 이 문서만으로 설치 성공을 주장하지 않는다.

PyPI가 표시한 해당 Windows wheel의 SHA-256은 `db43095b1bf3fdc484289eeca8fa2798cefae54b2200ae2aa5539c3d941027a4`, 게시 소스 커밋은 `dad700e8af0c0219c5cf0f46666f792c0e7af8a0`이다. 실제 취득 파일의 바이트 해시·설치 버전·의존성 목록은 설치 산출물과 비교해야 한다. 태그 또는 현재 `develop` 링크만으로 버전을 대체하지 않는다. [PyPI 배포물·provenance](https://pypi.org/project/bsk/2.12.2/#files)

## 배터리 reserve-window 매핑의 근거

명목 용량을 `C`, 기존 운용 하한·상한 에너지를 `F=C×SOC_floor`, `U=C×SOC_ceiling`로 두면, 기존 모델은 `[F,U]`에서 저장량을 제한한다. 외부 배터리는 `[0,U−F]`에 설정하고 다음과 같이 좌표를 옮긴다:

```text
E_BSK[J] = (E_actual[Wh] − F[Wh]) × 3600
capacity_BSK[J] = (U[Wh] − F[Wh]) × 3600
E_actual[Wh] = E_BSK[J]/3600 + F[Wh]
SOC_nominal = E_actual[Wh]/C[Wh]
```

공통 효율1에서 `clip(E+ΔE,F,U)−F = clip(E−F+ΔE,0,U−F)`이므로 동일한 순전력을 넣으면 두 제한 적분이 동등하다. **효율을1로 맞추기만 하고 기존 floor/ceiling을 무시하면 동등하지 않다.** 예를 들어120 Wh·floor .3·ceiling .95는 외부 용량78 Wh, 초기 .8은 외부60 Wh이며, 복원 SOC는 외부 저장률60/78이 아니라 `(60+36)/120=.8`이다. J↔Wh는 정확히1 Wh=3600 J로 변환한다.

초기 에너지가F 아래라면 이 변환의 초기 외부 에너지가 음수이므로 공통 reserve-window 시험에 그대로 넣을 수 없다. 해당 사례는 별도로 미실행/차단 이유를 기록하고 기존 모델의 초기 위반·미공급을 보존한다. 외부 초기값을0으로 올려 원래 에너지를 복구한 것으로 표현하지 않는다. 상한 위 초기 에너지 역시 잘못된 입력이다.

native `simpleBattery`는 효율을 모델링하지 않는다. 따라서 eta1 공통 실험과 기존 eta.9 등의 손실 실험을 분리한다. 후자의 손실을 외부 native 배터리가 확인했다고 쓰지 않는다. 외부 순전력과 저장량 변화의 차이로 clip 손실을 구하고 양수 surplus의 거절은 폐기, 음수 deficit의 미전달은 미공급으로 분류하여 수지를 보존한다. 초기 상태·예약 에너지와 효율 손실을 같은 항으로 숨기지 않는다.

## 점태양과 유한 태양 원반을 비교하는 범위

기존 모델은 태양 중심의 각분리`c`가 지구의 겉보기 각반경`b`보다 작은지로 이진 식을 정한다. Basilisk는 태양 각반경`a`와 겹침 원반을 사용하여 반영에서 연속 가림 비율을 계산한다. 공개 API에는 custom 행성 반경`rEqCustom`이 있으며, 이를 태양 반경을 바꾸는 설정으로 해석하지 않는다. 태양 반경695000 km는 공식 설명의 값이다. [공식 식 모델·가정·API](https://avslab.github.io/basilisk/Documentation/simulation/environment/eclipse/eclipse.html)

공통 비교는 우선 이상적 추적, 효율1, 같은 reserve 정책·기하·부하를 맞춘다. `|c−b|>a`인 반영 밖의 외부 발전 W는 같은 이진 가림과 직접 대조할 수 있다. 전체 기간의 point/finite Wh 차이는`|c−b|≤a` 영역에서 가능한 발전 에너지의 사전 상한과 시간 해상도 예산을 함께 보고한다. 반영을 없앤 자체 shadow CSV를 외부에 주입하여 외부 식 검증으로 처리하지 않는다. 유한 원반의 독립 해석식을 비교기에 구현해도 그것은 예상값 계산이며 외부 런타임의 입력 발전량을 대체해서는 안 된다.

검증 허용오차·범위는 본 시험 전에 [criteria.json](../validation/basilisk/criteria.json)에 고정한다. 가림 접촉 셀의 발전 상한×시간으로 수치/물리 차이 예산을 유도하고, 실제 차이와 예산 항을 함께 남긴다. 이 예산 통과는 정밀 행성력·실제 위성의 식 시각 정확도를 인증하지 않는다.

## 자세 실험과 현재 계약

공통 대조의 ideal Sun tracking과, 별도 quaternion 입력에 따른 body 고정 패널 발전 실험을 나눈다. 외부 자세 파일을 사용하면 epoch·위성·시간범위·단위·Hamilton wxyz body→GCRS 규약·입력/파일 해시를 검사해야 한다. ADCS의 실제 파일이 아닌 독립 자세 입력이라면 그 출처를 명시하고 ADCS 연계 완료로 쓰지 않는다. 발전 변화가 있어도 기존1.1.0의 `ideal_sun_tracking`/`not_modelled` 의미를 변경하지 않는다.
