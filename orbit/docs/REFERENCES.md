# 궤도 모델의 출처와 해석 범위

확인일: 2026-11-12. 원문 링크를 직접 열어 확인했다. 프로젝트 Notion의 분야 문서와 공통 인터페이스도 접근 가능했다. Notion은 읽기만 했으며 이 문서는 orbit 폴더 안의 구현 근거다.

## R01 — Crisp, Livadiotti, Roberts (2018)

[논문 원문 PDF](https://arxiv.org/pdf/1807.02021) · [HTML](https://arxiv.org/html/1807.02021v1) · [서지정보](https://arxiv.org/abs/1807.02021)

*A Semi-Analytical Method for Calculating Revisit Time for Satellite Constellations with Discontinuous Coverage*. 저자들은 관측 영역과 불연속 접근을 이용해 재방문 지표를 계산한다. 사용 위치는 §2.1의 관측 기하, §2.2의 J2와 지구 자전에 따른 지상궤적 변화, §2.3의 군집 배치, §2.4의 접근 시작·종료와 최대 공백이다. Kepler 주기는 식 (10), RAAN 세차의 1차 항은 식 (12), 지상궤적 경도 이동은 식 (13)을 참조한다. 논문의 타원 근사 자체를 재현했다고 주장하지 않으며, 이번 구현은 시설별 3차원 선분과 연속 시간의 조건을 직접 평가한다.

논문의 STK 비교는 그 논문의 궤도·센서·기간에 대한 검증이다. 우리 구현의 정확도나 한국 시설의 하루 기회 수를 보증하지 않는다. 특히 논문의 *최소 지상 관측 고도각 30°*와 이번 임무의 *최대 위성 off-nadir 30°*는 다른 조건이다. 논문의 주간 여부 없는 기하학 표를 태양 고도 30° 필터가 있는 결과와 직접 비교하면 안 된다.

아래는 해당 식을 이번 구현에 적용하기 위한 정의다.

\[
n=\sqrt{\mu/a^3},\qquad T=2\pi/n,
\qquad \dot\Omega=-\frac32 nJ_2(R/p)^2\cos i,
\quad p=a(1-e^2).
\]

마지막 식은 1차 평균 요소의 근사다. Cartesian J2 수치 적분으로 얻는 순간 RAAN에는 단주기 진동이 있으므로, 한 시점의 미분 대신 여러 궤도에 걸친 경향을 비교한다. 원궤도 초기 상태에 대한 이 식의 정확한 일치를 강제하지 않는다.

## R02 — Vallado 외 (2006), 실제 TLE에 한정

[저자 제공 논문·시험 자료](https://celestrak.org/publications/AIAA/2006-6753/)

*Revisiting Spacetrack Report #3*, AIAA 2006-6753. TLE의 평균 요소는 그 요소에 맞는 SGP4 이론과 함께 써야 한다. 신규 설계의 순간 Kepler 요소를 임의의 TLE 문자열로 옮겨 기존 위성의 추적 정확도를 얻었다고 간주할 근거가 없다. 이번 설계 계산에는 TLE/SGP4를 쓰지 않는다. 향후 실제 위성을 검증할 때는 원본 TLE, 취득 시각·출처, SGP4 버전, 유효기간을 보존하고 TEME 출력을 GCRS/ITRS로 명시적으로 변환한다.

[Astropy 공식 위성 좌표 예제](https://docs.astropy.org/en/stable/coordinates/satellites.html)도 SGP4의 출력이 TEME임을 명시하며, TEME를 GCRS와 같은 좌표로 취급하지 않는다.

## T01 — NASA GMAT과 독립 대조

[NASA 공식 GMAT 배포 안내](https://software.nasa.gov/software/GSC-19640-1)

공식 안내에서 Windows/Linux/macOS와 스크립트·Python 인터페이스 지원을 확인했다. 이 작업 환경의 PATH와 `C:\SPACE` 파일 검색에서는 GMAT 실행 파일을 찾지 못했다. 따라서 GMAT을 실행했거나 GMAT과 일치했다고 보고해서는 안 된다.

현재 가능한 독립 대조는 같은 초기 Cartesian 상태·같은 \(\mu,R,J_2\)·같은 극 방향·같은 경과 시간을 두고 다른 적분 알고리즘으로 궤적을 계산하는 것이다. 2체에서는 폐형식 원궤도 해와 수치해를 비교할 수 있다. J2에서는 별도로 작성한 고정 간격 RK4와 DOP853을 비교하고, 간격 축소에 따른 차이 감소를 확인할 수 있다. 이는 적분·구현 교차검사이며 독립 중력장 데이터나 외부 운용 소프트웨어에 의한 검증과는 범위가 다르다.

GMAT 후속 대조 시에는 다음을 맞춘다.

- 초기 상태를 m/m/s와 km/km/s 사이에 정확히 변환하고, GCRS와 GMAT의 MJ2000Eq 등 프레임을 같은 것으로 가정하지 않는다.
- 지구 중심 2체 또는 degree/order 2/0의 J2 전용 중력장을 선택한다. drag, SRP, 제3체, 조석은 비교 구현과 동일하게 둔다.
- UTC epoch의 절대 시각과 적분 경과 초를 일치시킨다. 프레임 변환·세차 모델·상수의 차이는 전파 오차와 분리한다.
- 일정 간격의 위치·속도 오차, RAAN 추세, 에너지와 대칭축 각운동량 보존을 함께 기록한다.

## T02 — GCRS/ITRS, IERS와 시간

[IERS Conventions 2010, Chapter 5](https://iers-conventions.obspm.fr/content/chapter5/icc5.pdf) · [Astropy IERS 공식 문서](https://docs.astropy.org/en/stable/utils/iers.html) · [Astropy GCRS 정의](https://docs.astropy.org/en/stable/api/astropy.coordinates.GCRS.html)

IERS 식 (5.1)은 ITRS에서 GCRS로의 변환을 극의 천구 운동, 지구 자전, 극운동의 행렬 곱으로 기술한다. ERFA/SOFA의 IAU 2006/2000A 변환을 사용할 때도 TT, UT1, 극운동 xp/yp의 입력과 출처를 명시해야 한다. 단일 GMST 또는 상수 지구 자전 각속도만 적용하는 모델은 이 전체 변환과 동일하지 않다.

Astropy의 `auto_download=False`는 배포 패키지에 포함된 IERS 자료를 사용하게 한다. 패키지와 자료 파일의 버전·해시·MJD 범위, 계산 시각에서 관측값인지 예측값인지를 결과에 기록해야 재현 가능하다. 배포 자료를 고정하는 것은 재현성 정책이며 미래 예측값의 정확도 보증은 아니다. EOP 범위 밖을 단순히 묵인하거나 경고를 숨겨 정밀 계산이라고 부르지 않는다. 오프라인 실행의 자료 부족·예측 사용 여부는 검증 보고서에 기록한다.

UTC ISO epoch는 절대 시각의 표기다. `mission.epoch_utc`에서 SI 초를 더할 때 Astropy `Time`과 `TimeDelta`를 사용하면 윤초의 처리를 라이브러리에 맡길 수 있다. 회전각에는 UT1, 세차·장동에는 TT를 사용한다. 이 임무의 뉴턴 역학 전파는 상대론 항·TCG/TT 스케일 차이를 모델링하지 않는 공학적 근사이며, GCRS 방향의 Cartesian 위치·속도를 사용한다.

지구 중력장의 대칭축을 GCRS의 z축으로 고정하면 epoch의 지구 극과 어긋난다. epoch의 천구중간극을 구해 고정하는 방식도 전 기간의 극 변화를 무시하는 근사다. 좌표 변환에 전체 IAU 모델을 사용하더라도 중력장 방향의 이 근사는 별도로 공개해야 한다.

## T03 — 태양 방향

[Astropy `get_sun` 공식 문서](https://docs.astropy.org/en/stable/api/astropy.coordinates.get_sun.html)

`get_sun(Time)`은 GCRS 태양 좌표를 반환하며 ERFA의 간략 VSOP2000 알고리즘을 사용한다. 문서의 1900–2100년 태양–지구 벡터 약 4 km 정확도 설명은 태양 위치 알고리즘에만 해당한다. 위성 궤도·시설 위치·EOP·굴절을 합친 시스템 정확도로 해석하지 않는다. 시설에서 태양으로 향하는 방향과 WGS84 지오데틱 법선으로 지상 태양 고도를 계산하고, 굴절·산악 지형·인공 장애물은 별도의 모델이 없으면 제외한다.

## 구현 검산용 직접 유도식과 해석

이 절은 이번 구현의 독립 검산식이다. 구면 검산은 WGS84 타원체 계산을 대체하지 않는다.

원궤도 500 km는 \(a=R_{eq}+500000\) m로 정의하며 모든 위도에서 지오데틱 고도가 일정하다는 뜻이 아니다. 위성 off-nadir 각 \(\psi\)의 구면 지상 반경각은 가까운 교점에서

\[
\theta=\arcsin\left(\frac{R+h}{R}\sin\psi\right)-\psi.
\]

500 km, 30°에서는 반경이 대략 293 km다. 이는 기체 지향으로 도달 가능한 영역의 규모다. 센서 순간 시야 10–12 km를 그 넓이만큼 확장했다는 뜻도, 그 전체 영역을 한 번에 촬영한다는 뜻도 아니다. 기회 시간창은 지향 가능한 점 표적에 대한 연속 기하학 조건이며 센서 지향 속도·촬영 자원·SNR·구름·메탄 농도 조건은 추가로 평가해야 한다.

대칭축 단위벡터 \(k\), \(z=r\cdot k\), \(q=z/|r|\)에 대해 J2 검산용 퍼텐셜과 가속도는

\[
 U=-\frac\mu r\left[1-J_2(R/r)^2\frac{3q^2-1}{2}\right],
\]
\[
a=-\frac\mu{r^3}r+
\frac{3J_2\mu R^2}{2r^5}\left[(5q^2-1)r-2z k\right].
\]

고정 축 J2에서는 \(|v|^2/2+U\)와 \((r\times v)\cdot k\)의 보존을 검사한다. 2체 에너지와 전체 각운동량 벡터는 J2에서 일반적으로 일정하지 않다. 2체 보존법칙을 그대로 J2 통과 조건으로 쓰면 안 된다.

SSO 경사각의 1차 설계값은 \(\dot\Omega=2\pi/(365.2422\times86400)\) rad/s를 위 RAAN 식에 대입해 구한다. 500 km에서는 약 97.4°다. 이는 평균 요소에 대한 시작값이며 순간 원궤도에 넣었다고 정확한 장기 LTAN을 유지하는 것은 아니다. LTAN은 태양 적경과 RAAN의 차이로 정하며, RAAN 120° 간격인 세 궤도면의 LTAN은 8시간씩 다르다. 모든 면의 LTAN을 10:30으로 적으면 같은 배치가 아니다. 기본 LTAN·위상·계절은 결과를 보고 조정하지 말고 요청 파일에 먼저 고정한다.

통계는 위성별 시간창 개수와 시설별 시간창 합집합의 구간 수를 구분한다. 공백은 합집합의 끝에서 다음 시작까지, 재방문 시작 간격은 시작에서 다음 시작까지로 정의해 혼용하지 않는다. 분석 시작·끝에 잘린 공백은 검열된 경계값임을 표시한다. 7일 확보율은 시설 집합의 성공 비율인지, 90일의 이동 7일 구간 중 성공 시간 비율인지 분모를 적는다. 구름 자료가 없으면 `cloud_fraction=0`은 맑음 가정이며 실제 날씨의 측정이 아니다.

## 수치 적분 도구

[SciPy `solve_ivp` 공식 문서](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_ivp.html)

DOP853은 8차 명시적 Runge–Kutta와 연속 출력 보간을 제공한다. solver의 국소 오차 허용치가 곧 전체 궤적 오차의 상한은 아니다. 이벤트 탐지는 한 간격 안에서 여러 번 교차하는 조건을 놓칠 수 있으므로, 적분 오차 수렴과 관측 기회 탐색 간격 수렴을 따로 검사한다. 경계 근 찾기만 정밀하게 해도 최초 탐색에서 놓친 짧은 시간창이 자동 복구되지는 않는다.

## T04 — WGS84 상수의 구체적인 선택

[NGA 공식 WGS84 정의](https://earth-info.nga.mil/index.php?action=wgs84&dir=wgs84) · [NGA 표준 등록부](https://nsgreg.nga.mil/doc/view?i=4085) · [NGA.STND.0036_1.0.0_WGS84 원문 보존본](https://w3.uch.edu.tw/ccchang50/NGA.STND.0036_1.0.0_WGS84.pdf)

NGA 표준 *Department of Defense World Geodetic System 1984*, 2014-07-08, Table 3.1의 적도반경 \(a=6378137\) m, 대기 질량 포함 \(GM=3.986004418\times10^{14}\) m³/s², 역편평률 \(1/f=298.257223563\)을 채택한다. 구현의 \(J_2=1.082629821313\times10^{-3}\)은 Table 3.5의 **J2geo**, 즉 정상 타원체에서 유도한 기하학적 형상 계수다. 이름에 dynamical form factor가 있어도 EGM2008의 관측 중력장 계수 J2dyn과 동일한 값으로 취급하지 않는다. 이 작업은 WGS84 정상 타원체의 J2만 넣은 설계 분석이며 EGM2008 전파라고 주장하지 않는다.

NGA 공식 웹페이지의 정의 상수와 해당 NGA 원문 표의 검색 색인 추출을 확인했다. 확인 시점에는 공식 표준 등록부·이전 NGA PDF 주소·보존 PDF의 직접 열기가 timeout이어서 전체 문서 다운로드는 하지 못했다. 문서명·표 번호·원문 보존 링크를 함께 남겨 재검토할 수 있게 했다.
