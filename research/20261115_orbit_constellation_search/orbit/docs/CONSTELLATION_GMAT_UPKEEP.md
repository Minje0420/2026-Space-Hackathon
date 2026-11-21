# 새 군집 탐색의 GMAT 유지·폐기·계절 비교

이 문서는 새 실험 폴더에 추가한 도구의 실행 범위와 해석 방법이다. 기존 궤도 모델·계약 1.1.0·공통 실행기 및 이전 결과는 수정하지 않는다. 수치 결과의 최종 권위는 해당 새 실행의 JSON과 원본 GMAT 로그/출력이다. 실행 중 사례를 완료 결과로 인용하지 않는다.

## 역할과 파일

- `tools/constellation_gmat.py`: 공식 R2026a 실행, 실제 초기 Cartesian 상태·기동·native/daily/terminal 출력 생성과 엄격 파싱. Earth-origin ICRF, 입력 SI→GMAT km/km/s→파싱 SI를 명시한다. `source_run_id`·부모 JSON SHA·실제 terminal 상태가 다르면 거부한다.
- `tools/constellation_coast.py`: 9개의 항력 면적/태양활동 조건 × 위성 3기의 초기 실제 무추력 전파. 첫 365일은 native 최대 30초 상태를 남긴다. 초기 계획 중 21개는 1년만 실행하므로 그 자체는 25년 수명 통과가 아니다.
- `tools/constellation_coast_extend.py`: 그 21개의 실제 1년 terminal 상태·epoch에서 새 GMAT 실행을 이어 간다. 끝 시각은 원래 배치일 2025-01-01의 25 calendar years 뒤인 2050-01-01이며, 재시작부터 25년을 더하지 않는다. 원래 출력·입력·run_id·해시는 보존한다.
- `tools/constellation_maintenance.py`: 실제 GMAT Impulsive Maneuver를 실행하는 비최적 일일 피드백 제어기. 일일 평균 osculating semimajor axis와 후보의 선택 초기 RAAN 간격을 유지한다. 위성별 연간 실행 Δv와 이상적인 5년 로켓 방정식 연료를 별도로 산출한다.
- `tools/constellation_stage4.py`: 원안과 500 km SSO 네 배치의 6월 21일/12월 21일 90일 실제 full-force 전파. 새해 초기 상태를 다시 놓지 않고 읽기 전용 연속 J2 궤적의 해당 날짜 Cartesian 상태에서 분기한다. 관측 기하/군집 통계는 별도의 새 분석 도구가 계산한다.

## 고정한 모델과 판정

새 실행의 공식 GMAT R2026a binary SHA256는 `f7cf5b3188902353ed4245bb21c22c1afa0451efdd221b7e19f6a74dc7ed1d93`이다. 실행별 startup·중력장·스크립트·실제 명령·종료 코드는 각 사례에 보존한다. 기존 runtime은 읽고 복사만 하며 모든 새 실행/임시 파일은 새 작업 루트에 쓴다.

Full-force 모델은 native Earth EGM96 degree/order 20, Sun/Moon, MSISE90 항력, SRP이다. 질량은 50 kg 고정, Cd=2.2, Cr=1.8, SRP 면적 0.5 m², 항력 면적 0.15/0.25/0.5 m², F107=F107A=100/150/200 sfu, Kp=3이다. 미래의 실제 기상을 예측한 자료가 아니다. 자체 J2의 WGS84 geometric J2·고정 epoch CIP와 native 고차 중력/지구축이 동일하다고 가정하지 않는다.

`control/UPKEEP_METHOD.json`은 수치 비교 전에 고정했고 그 SHA는 `01db1f8ed28b3fe24d9ae159a9e25b9466f13c85bfc980be2639ffbbfa59febe`이다. preflight에서 확인한 기동 축/출력 세부 구현과 all-nine 실제 수명 확대는 별도 `UPKEEP_IMPLEMENTATION_ADDENDUM.json`에 기록했다. 원래 기준 파일을 소급 수정하지 않는다.

일일 평균 a의 기준값은 선택한 초기 상태에서 항력만 끈 하루 full-force 실행의 시간 가중 평균이다. J2 주기 진동과 항력 감쇠를 구분하기 위한 사전 정의이며 성능이 좋아지도록 고도를 이동하는 최적화가 아니다. 평균 a 오차 3 km에서 에너지 복원 기동을 시도하고 ±5 km를 판정한다. 실제 WGS84 높이 450~550 km의 상·하한은 별도 지표이며 native 구간의 모든 국소 극값을 수치 정밀화한다.

면 간격은 선택 초기 RAAN 간격이며 원안에서만 120°이다. 1.5°에서 다음 VZ=0 시점에 비최적 직접 면 교정을 시도하고 ±2°를 판정한다. RAAN 유지 비용은 along-track u/위상 유지 비용이 아니다. 촬영 중 기동 가용성·하드웨어 추력기/휠 용량은 자동 검증되지 않는다.

25년 수명은 실제 120 km native Earth geodetic altitude 사건 또는 원래 25-calendar-year 기한까지 전파한다. 기한까지 살아남은 것은 right-censored이며 ≤25년 통과로 세지 않는다. 모든 9개 조합의 실제 결과가 없으면 all-grid 수명은 pending이다. 5년/25년은 비교 벤치마크이며 법규 준수 인증이 아니다. 현재 무추력 시작 상태는 선택한 운용 상태의 대표값이며 실제 5년 유지 후 terminal 상태로 표현하지 않는다.

## 기동·출력 preflight

공식 GMAT `Burn.cpp`의 일반 ICRF 기동 경로는 고정한 1e-6 m/s 기준에서 약 7.3e-6 m/s 잔차로 실패했다. 이를 숨기거나 허용치를 늘리지 않았다. 실제 구현은 Earth-origin Local MJ2000Eq 기동이며, 의도한 GCRS post-burn 상태를 가진 비전파 reference 객체와 GMAT 자체 좌표변환으로 Δv 성분을 계산한다. 실제 spacecraft에는 `Maneuver`를 실행한다. 사후 상태를 직접 대입하거나 경험 행렬을 맞춘 방식이 아니다. 같은 물리 Δv의 실제 잔차는 1.2484e-12 m/s이다.

2일 native 최대 30초 대 OEM 보간에서 300초는 최대 위치 20.393 m, 150초는 1.23548 m로 고정 1 m 기준을 실패했다. 60초는 0.02638396 m·3.26419e-5 m/s로 통과했다. 관측 비교에는 native 최대 30초 상태를 보존하며, 긴 폐기 수명의 첫 1년 이후 daily 상태를 관측창 보간에 사용하지 않는다.

daily checkpoint와 단일 구간의 2일 대조는 0.02221897 m·3.16573e-5 m/s로 통과했다. 검증 전용 130 km 시작의 실제 120 km 종료는 1636.892478656955초, terminal 고도 119.99999999327065 km이다. 유효 설계 후보의 고도 조건을 바꾼 실험이 아니다. 별도 유한 추력 20초 실험의 질량 감소는 0.009270147390708416 kg이며 로켓 식과 2.255e-17 kg 차이였다. 이 실험과 50 kg 고정 운용 예산은 구분한다.

배치 오차 stress 검증은 위성 B의 실제 초기 RAAN에 +1.8°를 넣은 validation-only 3일 실험이다. 실제 GMAT 기동 후 평균 a 오차 최대 126.05 m, RAAN 간격 오차 최대 1.81525°, 실제 WGS84 높이 약 485.907~503.571 km로 고정 밴드 검사를 통과했다. 후보의 관측 성능 결과로 인용하지 않는다.

## 재현과 원자료

```text
python -B tools/constellation_coast.py --root <새ROOT> --label original --workers 8
python -B tools/constellation_coast_extend.py --root <새ROOT> --workers 6
python -B tools/constellation_maintenance.py --root <새ROOT> --design <새ROOT>/stage3/original/DESIGN.json --workers 1 --days 365 --only-area .25 --only-flux 150
python -B tools/constellation_stage4.py --root <새ROOT> --workers 4
```

이 명령은 출력이 비어 있는 새 실험용 디렉터리에서만 실제 GMAT를 시작한다. 기존 완료 결과는 동일 요청·run_id·해시인 경우에만 재사용하며 새 전파로 부르지 않는다. 실행 중 PID/start tick/orphan GMAT를 먼저 확인해 중복 시작을 막는다.

원자료의 lossless gzip은 새 루트에 생성한 완료 출력만 대상으로 한다. 압축 전에 원래 bytes SHA, 압축 후 gzip SHA 및 해제 bytes SHA를 모두 비교한 뒤 새 원본만 제거한다. `RAW_COMPRESSION.json`에 원래 member·두 SHA·크기·해제 명령을 남기며 파서는 `.gz`를 직접 읽는다. 기존 루트의 원본은 압축·삭제·수정하지 않는다.

전체 연간 성능 guard 판정은 calendar2025의 완료된 고정 기간에서만 한다. 월별·누적 추세는 진단이고 최초 연간 실패 시각을 소급해 만들지 않는다. 물리적인 mean-a/RAAN/450 km 높이 최초 이탈은 별도 실제 사건이다. 아직 미래 궤적이 없는 관측 지연 꼬리는 명시적으로 right-censored이다.

## 출처와 한계

공식 R2026a 배포와 포함 매뉴얼의 ImpulsiveBurn/Maneuver/FiniteBurn/ReportFile/EphemerisFile 항목, 공식 `Burn.cpp`, `ImpulsiveBurn.cpp`, `EopFile.cpp`를 구현 근거로 사용한다. 공식 일반 ICRF 기동 경로의 차이는 상기 preflight 범위에 한정해 기록한다. 미래 2050 실행은 실제 성공했지만 ERFA 미래 윤초 경고와 GMAT EOP 끝값 정책이 존재한다. 이 모델은 정밀 미래 EOP/태양활동 예측이 아니다.

- NASA GMAT R2026a: https://github.com/nasa/GMAT/releases/tag/R2026a
- 기동 변환 공식 소스: https://raw.githubusercontent.com/nasa/GMAT/R2026a/src/base/burn/Burn.cpp
- 기동 실행 공식 소스: https://raw.githubusercontent.com/nasa/GMAT/R2026a/src/base/burn/ImpulsiveBurn.cpp
- EOP 공식 소스: https://raw.githubusercontent.com/nasa/GMAT/R2026a/src/gmatutil/util/EopFile.cpp
- Hughes et al. (2014), NASA NTRS 20140017798: 조건 정합·독립 출력·오차·회귀시험 설계에 적용한다. 논문의 검증 이력이 현재 설정·관측 기하·운용 성능을 자동 인증하지 않는다.
