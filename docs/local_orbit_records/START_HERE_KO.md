# 결과 안내

- 먼저 읽기: [한국어 요약](REPORT_KO.md). 전체 수치는 [상세 보고서](REPORT_DETAILS_KO.md)에 있다.
- 발표 문장: CLAIMS.json. 각 문장의 실행·표적·기간·가정·입증 상태를 함께 보존했다.
- 비교 자료: COMPARISONS.csv/JSON, report_data/, figures/의 한국어 PNG5종.
- 실제 실행: 연간/민감도273사례와 GMAT90일22사례. 독립 관측창605개와 원본 입력/출력 해시를 검사했다.
- 최종 시험: 90개 통과. 원본223개 입력/소스 해시 동일. Notion과 원본 프로젝트를 수정하지 않았다.
- 기준63개 합성 점의 맑음 가정 연간 평균은34,418회/22,995지점일=1.497회/일이다. 최상 SSO와의 비율은34,418/15,568=2.211배(221.08%)다.
- 하루2회 이상은22,995지점일 중11,368개,49.44%였다. 이 결과로 전국 시설 하루2회나 일반적인2.5배를 보장하지 않는다.
- 여름90일과 연간 결과는 다르다. 구름 가정의7KST날짜 묶음과 정확168시간 보충값도 구분했다.
- raw: requests/, runs/, stageC/, stageE/, stageF/, stageG/. 실제 GMAT원본 출력도 stageE/에 있다.
- 재실행: control/RUN_LOG.md. 과거 실행계획의 서버 절대경로를 다른PC에서 그대로 재사용하지 말고 새ROOT에서 계획을 생성한다.
- 코드: overlay/, changes.diff, CHANGED_FILES.md. 원래 궤도 모델과 공통 인터페이스는 그대로다.
- 제안만 한 설정 해석: proposed_mission_constraints.md. 원본mission.json에는 적용하지 않았다.
- 검증: control/FINAL_REQUIREMENTS_AUDIT.json, control/SERVER_COMPLETION_RECEIPT.json, control/DELIVERY_RECEIPT.json.
- 중간 캐시: baseline8/회귀 배열은PC에 있다. 재계산 가능한 민감도 전용state배열과 접근shard는 서버에 남겼으며 locator/SHA는 control/CACHE_RETENTION_MANIFEST.json 및 각 windows_manifest.json에 있다.
- 전체 전달 해시: DELIVERY_MANIFEST.json 및 .sha256. 삭제하거나 덮어쓰지 않은 초기 초안/실패 기록도 control/에 보존했다.
