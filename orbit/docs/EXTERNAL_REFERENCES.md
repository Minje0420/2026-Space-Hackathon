# GMAT 외부 검증의 원자료와 적용 범위

2026-11-13. 기존 궤도·재방문 레퍼런스와 사용 구분은 [REFERENCES.md](REFERENCES.md)를 유지한다. 아래 자료는 추가한 외부 검증의 방법·실행 문법·좌표/중력 설정을 확인하는 근거다. 논문의 과거 검증 이력을 현재 임무의 인증으로 사용하지 않는다.

## 논문: Hughes et al. (2014)

Hughes, S. P., Qureshi, R. H., Cooley, D. S., Parker, J. J. K., Grubb, T. G., *Verification and Validation of the General Mission Analysis Tool (GMAT)*, AIAA/AAS Astrodynamics Specialist Conference, 2014. NASA NTRS 문서번호 **20140017798**, GSFC-E-DAA-TN15870. [NASA 원문 정보](https://ntrs.nasa.gov/citations/20140017798), [PDF 원문](https://ntrs.nasa.gov/api/citations/20140017798/downloads/20140017798.pdf).

| 원문 부분 | 이번 적용 코드·시험 | 실제 재현 범위 | 재현하지 않은 부분 |
|---|---|---|---|
| §II 시험 분류·자동 비교/회귀 방법 | `validate_external.py`, `validation/gmat/criteria.json`, 입력/소스/산출 해시, 실패 검출 시험 | 사전 고정한 판정 기준, 실제 도구 실행·종료 코드, 반복 가능한 비교 CSV/JSON | 원논문의 전체 회귀 모음·GUI 시험 |
| §III.A Dynamics Models, Tables 3–5 | `generator.generate_script`, `comparison.compare_states` | 동일 Cartesian 초기 상태·epoch·단위·지구 GM/반경/계수·생략 힘을 명시하고, 현재 자체 DOP853과 실제 GMAT RungeKutta89 궤적의 위치/속도 RSS 차이를 시간별 대조 | 논문 당시 R2013a와 STK/FreeFlyer/MATLAB의 원래 입력·수치 재현; 항력·조석·SRP·상대론·행성간 사례 |
| §III.B Numerical Integrators, Tables 8–9 | 실제 GMAT 최대 적분 간격 5/2.5초의 별도 실행과 비교 | 적분/보간 수렴을 분리해 보고 | 원논문의 순방향→역방향 closure 시험 전체와 6종 적분기의 성능 순위 |
| §III.C Coordinate Systems, Table 10 | `physics.py`, GMAT `EarthGCRS`의 `Axes=ICRF`와 native `Origin=Earth` 또는 고정축 비교의 `Origin=FrozenEarth` 설정, 초기 상태/프레임/단위 검사 | GMAT의 기본 FK5/MJ2000Eq와 GCRS 축을 무조건 같다고 두지 않고 GMAT 내부 변환을 사용한다. 고정축 시험은 동일한 custom-body 상대 원점에서 입력·출력한다. | 논문의 약 450개 좌표 변환 전부; 현장 지향 정확도·정밀 EOP 인증 |

논문은 독립 기준 데이터와 조건 정합, 힘 모델별 시험, 오차·회귀 시험 설계를 차용한 자료다. 논문에서 다룬 최종 배포는 R2013a이며 본 실행 배포는 R2026a다. 논문에 나타난 도구 간 정합 결과를 본 사례의 결과 대신 인용하지 않는다. 허용오차는 본 비교 전에 `criteria.json`으로 고정하며 실제 초과 시 기준을 넓히지 않는다.

## NASA 공식 배포·해당 버전 매뉴얼

- [NASA Software Catalog GSC-19640-1](https://software.nasa.gov/software/GSC-19640-1)의 Download Now가 가리키는 공식 SourceForge 배포에서 포터블 R2026a Windows 패키지를 확보했다. 실제 URL·다운로드/실행 파일 sha256·버전·도움말·실행 명령은 `validation/gmat/install_evidence/`에 기록한다.
- 해당 설치본의 `validation/gmat/vendor/docs/help/html/`와 `docs/GMAT_UsersGuide.pdf`, `docs/GMATMathSpec.pdf`를 실행 문법/수학 모델의 기준으로 읽었다. `ForceModel.html`, `Propagator.html`, `Propagate.html`, `ReportFile.html`, `CoordinateSystem.html`, `SpacecraftOrbitState.html`, `CelestialBody.html`을 사용한다. 설치 경로가 바뀌면 `vendor` 대신 실제 배포 루트를 적용한다.
- 실제 `GmatConsole.exe --help`에서 `--run`, `--exit`, `--startup_file`, `--logfile` 인자를 확인했다. GUI 및 선택 Python/MATLAB 플러그인이 없어도 코어 전파와 ReportFile은 별도 실행할 수 있으며, 경고와 실제 종료 코드를 함께 보존한다.

## R2026a 공식 소스와 설정 대응

[NASA 공식 저장소 R2026a](https://github.com/nasa/GMAT/tree/R2026a), 태그 커밋 `08c2a2aae0b5fed077b2e7b4fda992ff54386c60`. 읽은 원본과 경로·전체 sha256는 `validation/gmat/install_evidence/official_sources/source_manifest.json`에 있다. 이 소스 검토는 설치 실행 파일을 직접 재빌드했다는 뜻이 아니다.

| 공식 소스·함수 | 이번 설정/코드 | 확인한 의미·한계 |
|---|---|---|
| `ICRFAxes.cpp::CalculateRotationMatrix`, `CoordinateConverter.cpp::Convert/RotationMatrixFromICRFToFK5` | `physics.gcrs_to_gmat_icrf`, `physics.gmat_icrf_to_gcrs`; `EarthGCRS.Origin=Earth`, `.Axes=ICRF` | Earth 중심의 ICRS 평행축으로 입력/보고. GMAT 내부 FK5 변환은 설치 ICRF 회전 자료를 사용한다. 단순 고정 ERFA frame-bias를 GMAT의 변환이라고 대체하지 않는다. 본 비교는 비상대론적 지구중심 동역학이며 BCRS 원점 변환 시험이 아니다. |
| `TimeSystemConverter.cpp`, Spacecraft epoch 처리 | `physics.tai_mod_julian` | UTC epoch를 Astropy의 2분할 TAI JD에서 GMAT의 JD−2430000.0으로 변환한다. 일반 MJD의 2400000.5를 쓰지 않는다. GMAT은 내부 A1로 변환하고, 비교 시각은 실제 출력 `ElapsedSecs`다. |
| `HarmonicGravity.cpp::LM_LoadCof`, `GravityFileUtil.cpp` | `generator.write_gravity_file` | COF `POTFIELD`의 SI GM/반경, 완전 정규화 `C20=-J2/sqrt(5)`와 degree2/order0을 사용한다. COF 고정 열 폭을 지킨다. 자체 계수는 WGS84 **기하학적 J2geo=1.082629821313e-3**이며 JGM2·EGM2008 기본 파일을 그대로 사용하지 않는다. |
| `GravityField.cpp::Calculate/GetDerivatives`, `BodyFixedAxes.cpp::SetForGravityUpdate/CalculateRotationMatrix` | native Earth J2 대조의 `ForceModel`/메타데이터 | GMAT Earth 중력축은 고유 지구 고정 변환을 따른다. 자체 모델은 epoch CIP를 GCRS에 고정하므로 축 모델이 완전히 같지 않다. degree/order/계수만 맞았다고 같은 힘 모델로 판정하지 않는다. |
| `CelestialBody.cpp::SetStringParameter` 및 `BodyFixedAxes` | `generator.generate_script(axis_policy='frozen_cip', gmat_root=...)`, `physics.write_frozen_cip_kernel` | 기본 Earth의 orientation을 임의 덮어쓰지 않는다. `FrozenEarth`는 NAIF399·설치본 DE405 SPK를 쓰는 별도 중앙체이며 입력·출력·힘 모델 모두 같은 상대 원점이다. FK의 z축은 자체 모델의 epoch CIP를 직접 계산한 값이며 결과를 보고 맞춘 축이 아니다. 별도 custom-body 설정·FK·SPK 해시를 보존한다. |

## SPICE 고정 프레임 정의의 근거

[NAIF/JPL 공식 Frames Required Reading](https://naif.jpl.nasa.gov/pub/naif/toolkit_docs/C/req/frames.html), 특히 *ICRF vs J2000*, *TK Frames*, *Defining a TK Frame Using a Matrix*를 사용한다. 현대 JPL SPK에서 SPICE의 `J2000` 표기는 ICRF 데이터 축을 지칭하며 GMAT의 FK5 `MJ2000Eq`와 이름만으로 동일시하지 않는다. 고정 FK의 행렬은 TK→RELATIVE 변환이고 텍스트 배열은 **열 우선 순서**다. 이 설정을 사용한 결과는 해당 FK/원점/계수로 제한되며, 실제 지구의 고차 중력이나 축 운동까지 구현했다는 뜻이 아니다.

고정축 생성기는 해당 epoch의 `erfa.c2i06a(TT)[2]`를 z축으로 쓰고 GCRS x축의 수직 투영과 외적으로 나머지 두 축을 만든다. 축대칭 degree2/order0이므로 극 주위 회전은 중력 결과에 영향을 주지 않는다. 입력과 결과는 모두 `Origin=FrozenEarth, Axes=ICRF`이며 기본 Earth와 custom-body의 서로 다른 원점을 빼서 숨은 초기 위치 보정을 만들지 않는다. 태양을 custom body의 ephemeris 부모로 선언하는 것은 태양 중력을 켠다는 뜻이 아니며 `PointMasses={}`로 제3체 힘을 제외한다.

## 관측창 대조의 독립성

GMAT가 실제 출력한 궤적을 자체 `AccessAnalysis`에 넣는 비교는 **외부 전파 차이가 자체 관측창에 미치는 영향**이다. 가림·off-nadir·태양고도·WGS84·UTC 기준을 공유하는 이 시험을 GMAT의 독립 관측 기하 검증으로 부르지 않는다. 별도의 GMAT ContactLocator/독립 태양고도·시선 모델 실행이 없으면 독립 관측 기하의 상태는 `not_run`으로 둔다. 기하학적 관측창 정합은 ADCS 임무 적합성, 촬영 또는 메탄 검출 성공의 인증이 아니다.
