# 원안 GMAT 유지·수명 검증 결과

2026-11-15 새 작업 루트의 실제 실행 결과다. 원래 프로젝트, 이전 결과, 계약1.1.0 및 Notion은 수정하지 않았다. 세부 방법과 고정 기준은 `CONSTELLATION_GMAT_UPKEEP.md`, `control/UPKEEP_METHOD.json`, `UPKEEP_IMPLEMENTATION_ADDENDUM.json`에 있다.

## 파이프라인에서 담당한 역할

기존 궤도 전파·시설 접근 모델은 유지한다. 추가 도구는 공식 NASA GMAT R2026a를 실제 실행해 full-force 계절 궤적, 비최적 유지 기동 예산, 무추력 수명을 산출한다. 공식 `ephemeris`/`observation_windows` 출력 키와 `run.py`는 변경하지 않는다. 이 실험의 native/daily 상태와 검증 JSON은 별도 분석 자료이며, 30초 native 출력을 ADCS의 공식5초 ephemeris 입력으로 바로 전달하지 않는다.

## 세부 구현

실제 역학은 Earth EGM96 degree/order20, Sun/Moon, MSISE90, SRP이다. 질량50kg 고정, Cd2.2, Cr1.8, SRP면적0.5m², 항력면적0.15/0.25/0.5m²와 F107=F107A100/150/200sfu,Kp3의9조합을 사용했다. 고정 미래 space weather이며 실측·예측 기상이 아니다.

일일 평균 osculating a는 한 차례의 실제 no-drag full-force 하루 보정 기준을 쓴다. 오차3km에서 에너지 복원을 시도하며 ±5km를 검사한다. 초기 선택 RAAN 간격에서1.5° 오차 시 다음 위도 극값에서 직접 면 교정을 시도하고 ±2°를 검사한다. GCRS 물리Δv를 GMAT 자체 좌표변환으로 Local MJ2000Eq 기동 성분으로 바꾸어 실제 `Maneuver`를 실행했다. RAAN 제어는 along-track/u 위상 제어가 아니다.

수명은 실제120km native Earth geodetic altitude 사건까지 전파했다. 초기27개 실행 중21개의1년 상태에서 새 요청·새run_id로 실제 terminal Cartesian 상태와 epoch를 연결했다. 원래25-calendar-year 기한은2050-01-01이며 재시작일부터25년을 더하지 않았다. 원자료·부모SHA·run_id·정확한 재시작 시각을 보존했다.

## 실제 결과

| 항목 | 결과 |
|---|---:|
| 원안과500km SSO4배치의 두 계절90일 | 실제 GMAT10/10완료 |
| 유지 |9조합 각각 실제365일, 총3,633개 실제 GMAT구간 |
| 유지 평균a 최대오차 |3,269.551m, ±5km이내 |
| RAAN 간격 최대오차 |1.605014°, ±2°이내 |
| 유지 중 실제WGS84 높이 전체범위 |467.296~526.232km |
| 원안nominal 위성A/B/C 연간Δv |8.405074 /304.279961 /358.288838m/s |
|9조합의3기합 연간Δv |657.109477~765.738033m/s |
| 논리적 EOL9조합×3기 |27/27실제120km사건, 실제 GMAT프로세스48회 |
| 전체 실제 무추력 수명 |1.000859~16.745348년(365.2425일 정규화 표기) |
| 고정9조합의25-calendar-year 기준 |모두 통과 |
| 고정9조합의5-calendar-year 비교 |전체조합 보장 실패 |

Nominal A0.25/F150의 실제 수명은 위성A/B/C3.862059/3.862740/3.864596년이다. 저항력 A0.15/F100은16.745348/16.697473/16.648837년이다. 위성별 실제 terminal UTC와 사건고도는 `COAST_FULL_GRID_SUMMARY.json`에 있다.5년/25년은 비교 벤치마크이며 법규 인증이 아니다. 반올림한 년수가 아니라 실제 calendar 기한과 사건 시각으로 판정한다.

5년 이상 연료는 위성별 initial **WET** mass50kg에 연간Δv×5를 넣은 로켓식이다. Nominal Isp220초의 A/B/C 값은0.964529/25.299018/28.205113kg, Isp1000초는0.213811/7.185219/8.348119kg이다.9조합3기합 범위는 Isp60/220/1000초에서 각각94.430~109.141 /53.348~61.114 /15.425~17.886kg이다.50kg dry bus에 추가되는 연료량이나 실제5년 질량감소 실행 결과가 아니다.

유지하지 않은 원안nominal은 RAAN 간격2°를93.1142일에 처음 벗어났고, 일평균a±5km는 위성A/B/C107/105/109일에 처음 벗어났다. 실제450km 하강은nominal의 첫365일에는 관측되지 않았다. 고항력 A0.5/F200의 가장 이른 실제450km 하강은 위성C134.1984일이었다.9조합 RAAN 최초 이탈 범위는90.5571~93.5576일이다. 이들은 engineering guard의 관측 시각이며, 완료된 calendar기간에서 검사해야 하는 연간 관측성능 guard의 실패시각이 아니다.

## 결과 분석과 검증 범위

유지 기동 비용은 실증한 비최적 직접 제어의 예산이다. 최소 필요Δv나 하드웨어 추진계의 실현성을 뜻하지 않는다. 최대 단일 이상 impulsive 기동은99.125496m/s였다. 실제 유한 추력 일정·추진제 탱크·전력·기동 후 안정화·촬영 가용성을 별도로 설계해야 한다.

초기 GCRS 기울기40°는 epoch CIP/native Earth축에 대한 동일한 물리 기울기를 뜻하지 않는다. 초기 축 차이에 따른 상대 세차 차이는 실제 RAAN drift와 큰 면 교정 비용의 설명 단서다.1차 세차식으로 실제 GMAT비용을 대체하거나 정확히 분해하지 않았다. 상태나 고정축을 결과에 맞추어 바꾸지 않았다.

원안 자유J2 관측 성능, 자유full-force90일 관측 성능, controlled 유지 예산은 세 가지 별도 자료다. 유지 밴드 통과가 기존 기하학적 위상 이득의 기동 후 보유를 보장하지 않는다. 실제5년 유지 후 terminal 상태에서 시작한 폐기 수명도 아니다. 현재 수명은 선택 운용상태의 대표 무추력 실험이다. 이 한계를 실제 촬영·검출 성공이나 운용채택 완료로 강화하지 않는다.

최종 읽기 전용 감사는 실제 GMAT3,681구간의 입력/명령/종료코드·원출력21,921건의 bytes SHA/압축해제 SHA·부모run_id/epoch/상태 계보를 확인했다.3기합 Δv를 저장된 실제 기동 벡터에서 독립 합산해 일치시켰다. 초기 사본242파일의 SHA도 그대로였다. `control/STAGE3_FINAL_RAW_AUDIT.json`이 근거다.

## 완료 범위와 남은 작업

원안의9조합 연간 유지·9조합3기 실제 무추력 수명·원안/500km SSO4배치 두 계절90일 전파를 완료했다. 첫365일 engineering 이탈 시각도9조합에서 산출했다. 원본 코드의 전파나 기하를 수정한 작업은 없다.

군집 최종후보의 선정·명시된30위상/2024holdout·연간 관측성능 및 fair SSO비교는 별도의 탐색/관측 분석 산출물을 사용한다. 최종 physical 후보가 선택되면 그 후보의 전체 운용 검증과 실제5년 유지 terminal 상태의 폐기 검증이 추가로 필요하다. 추진계 용량·전력·phaseholding·controlled 관측성능도 별도 남은 문제다.

두 후처리 오류는 보존한 실패기록과 구분했다. 명시적으로 꺼 둔 native 보고서를 압축하려는 분기는 실제전파가 모두 끝난 뒤에만 고쳤다. 실제 실행 source snapshot과 SHA를 보존했고 GMAT 재전파는0회였다. 첫1년 engineering helper의 변수/JSON/마지막날 반올림 문제는 새 helper만 수정하고 새v3 CSV로 다시 계산했다. 이전 실패CSV/log를 최종 성능 근거로 사용하지 않는다.

## 재현 자료

- `tools/constellation_stage3_summary.py`: 실제9조합 유지·27위성 수명 최종표 집계.
- `tools/constellation_stage3_audit.py`: 실제입력·raw/gzip 원bytes·부모계보·Δv합 검증.
- `tools/plot_constellation_upkeep.py`: 새 출력 폴더에 PNG/SVG4종과 한국어 설명을 재생성.
- `stage3/original/MAINTENANCE_FULL_GRID_SUMMARY.json`, `COAST_FULL_GRID_SUMMARY.json`, `STAGE3_COMBINED_SUMMARY.json`: 최종 수치.
- `stage3/original/NO_CONTROL_ENGINEERING_FIRSTYEAR.json`, `NO_CONTROL_DAILY_MEAN_A_v3.csv`: 첫1년 engineering 분석.
- `stage3/figures_v1/FIGURES.json`: 그림과 원입력SHA.

```text
python work/orbit/tools/plot_constellation_upkeep.py --root . --output stage3/figures_reproduced_새이름
```

실제 GMAT 재전파는 새 서버 루트의 전용Python환경에서 방법 문서의 명령을 사용한다. 이미 끝난 결과를 이름/해시만 바꾸어 새 실행으로 표시하지 않는다.
