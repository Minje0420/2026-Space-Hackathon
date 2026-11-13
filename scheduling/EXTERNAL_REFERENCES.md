# 외부 대조와 운영 환류의 출처

확인일: 2026-11-13. 논문에서 채택한 문제 구조, 공식 solver API, 이번에 실행한 검증을 구분한다. 원논문·CASPER 원코드 이식이나 원실험 재현 완료를 주장하지 않는다.

| 출처 | 이번 구현에서 쓰는 내용 | 범위와 한계 |
| --- | --- | --- |
| Lemaître, Verfaillie, Jouhaud, Lachiver, Bataille (2002), *Selecting and scheduling observations of agile satellites*, Aerospace Science and Technology 6(5), 367–381. [DOI](https://doi.org/10.1016/S1270-9638(02)01173-2) | 선택 관측, 시간창, 순서와 전환 비용, 가중 보상 비교 | 현재 1.1.0은 방향별 창 쌍의 시간 불변 보수적 비용이다. 논문의 모든 촬영 대안·시간 의존 기동·면적 보상을 재현하지 않는다. |
| Chien et al. (2000), *Using Iterative Repair to Improve the Responsiveness of Planning and Scheduling*, AIPS 2000, AIPS00-032. [AAAI 공식 PDF](https://cdn.aaai.org/AIPS/2000/AIPS00-032.pdf) | 사건·실행 결과를 반영하는 계획 수정의 배경. 운영 메시지를 기존 우선순위로 변환해 다시 호출 | 논문의 repair는 계획의 충돌을 수정하는 개념이며 현장 누출 수리를 뜻하지 않는다. 우리 운영층의 현장 조치·수리는 모의 보고이고 CASPER의 전체 상태 전파/실행기를 구현한 것은 아니다. |
| Perron, Didier, Gay (2023), *The CP-SAT-LP Solver (Invited Talk)*, LIPIcs CP 2023, 3:1–3:2. [공식 문서·DOI](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.CP.2023.3) | 정수 CP·SAT·LP 결합 solver 구조의 배경 | 2쪽 초청강연 자료이다. 위성 일정의 검증 논문이나 우리 모델의 정확성 증명이 아니다. |
| Google, [CP-SAT Solver](https://developers.google.com/optimization/cp/cp_solver) | 정수 제약, Python cp_model API, OPTIMAL/FEASIBLE/INFEASIBLE/MODEL_INVALID/UNKNOWN의 의미 | OPTIMAL은 이번에 명시한 정수화 문제 안의 최적성이다. FEASIBLE·시간초과·검색 한도를 최적성 증명으로 바꾸지 않는다. |
| Google, [Job Shop](https://developers.google.com/optimization/scheduling/job_shop) | optional interval/구간·중복 금지 모델 작성 참고 | NoOverlap 외에 방향별 인접 전환과 추가 Wh를 직접 모델링해야 하며 일반 예제를 위성 스케줄러 전체로 보지 않는다. |
| Google, [OR-Tools 9.15.6755 공식 배포](https://pypi.org/project/ortools/9.15.6755/) | 별도 환경의 고정 외부 solver 버전 | 기존 스케줄러의 런타임 의존성은 유지한다. 설치·실행·문제 변환·독립 검사를 각각 기록한다. |

공식 API와 고정 버전 배포 정보를 직접 확인했다. 정확한 설치 환경·패키지 목록·입력/코드 해시와 실제 solver 상태는 새 실행의 validation_summary.json 및 validation/ortools 기록을 기준으로 한다. 기존 독립 Decimal 대조는 별도로 보존한다.

Notion 추가 계획과 스케줄링·공통 규격 세 문서를 연결 도구로 읽는 데 성공했다. 이번 작업에서는 Notion을 수정하지 않았다. 읽은 계획의 제안 위치보다 이번 사용자 지시가 우선하므로 공통 운영 코드는 루트 tools가 아닌 scheduling/operations_demo에 둔다.
