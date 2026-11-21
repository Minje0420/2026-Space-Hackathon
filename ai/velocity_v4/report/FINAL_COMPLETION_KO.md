# v4 최종 완료 — 2026-11-17

PC 반환 검증이 **15:40:19 KST**에 완료됐다. 과학 감사, 보고서 검토, 과학 요구사항17개와 전달 요구사항6개를 모두 확인했고 `goal_complete_verified=true`다. 다음 수동 확인 일정은 없다.

실제 합격 LES는 train25/cal6/val12/test6, 총49흐름·147tracer다. 최종 모델은 승인된 동결24흐름·72tracer로 seed7/17/27을 각각24,000회 학습했다. cal2 선택 checkpoint는23,000/21,000/21,000회이며 primary seed7을 유지했다. 48개 수집·체크포인트는 승인된 예산/fixed24 예외로 미실행했으며 완료로 표시하지 않았다.

Stage4 검증11·시험17세트의31방법, IntervalB154세트의9방법, 새 validation83세트 정답 속도/동결 질량 진단을 완료했다. 17시험은 봉인 후 한 번 채점했다. 독립 검증은 paired summary2,046행·paired-case109,368행·배출량CSV527개·velocityCSV119개를 통과했다. 역사 참영역 기준과 새 모델의 동일 모집단82개·9,936행, 일곱 허용치 차이69,552개도 독립 대조를 통과했다.

주 시드7의 val2 질량 가중 픽셀 벡터 EPE는 전체1.1141m/s,25m1.3514m/s다. 자체 test2는 사전 공통 시간창 제외 후598건이며 전체EPE1.4863m/s, 속도20% 이내431/598이다. 배출량7허용치·25m·세시드·모든 비교 방법과 noise/pixel 진단은 전체 보고서와 부록에 있다. 모든 수치는 시뮬레이션이며 시차·영상 정합 오차와 실제 위성 성능을 나타내지 않는다.

물리 카드 시간 합집합은 **전체51.7240328/80, LES50.0630018/55 card-hours**다. 별도 mass6a–c는 명시된 독립10시간 예산이고, v4의6d는 v4원장에 포함했다. 마지막 공간 확인은 서버약191.3GB·PC D:약298.3GB였다.

PC archive는436,280,302byte이며13,177개 멤버를 모두 해시 검증했다. 최종 가중치3개와25m 소형 예제1개를 포함하고 다른 영상 배열·원시 LES 배열은 반환하지 않았다. 동결 입력1,261파일의 반환 전 검증도 통과했다. 기존 서버 프로그램에 종료 신호를 보내거나 살아 있는 제어기를 재시작·중복 실행하지 않았다. 자연 종료한 실패 작업은 원문·claim·로그를 보존하고 별도의 CPU 감사·보고·포장 작업으로 마무리했다.

확인할 파일은 다음과 같다.

- [전체 한국어 보고서](REPORT_KO.txt) 및 [부록](SUMMARY.json)
- [과학 감사](SCIENTIFIC_AUDIT_V4.json), [PC 전달 감사](DELIVERY_AUDIT_V4.json)
- [과학 요구사항17개](../REQUIREMENTS_SCIENTIFIC_VERIFIED.json), [최종 전달 요구사항6개](../REQUIREMENTS_FINAL_VERIFIED.json)
- [PC 반환 검증](../FINAL_RETURN_VERIFIED.json), [root 최종 교차검증](../control/FINAL_RETURN_ROOT_REVIEW_20261117.json)
- [과정 보고서](PROGRESS_REPORT_20261117_KO.md): 각 시점의 진행·실패·수리 이력

반환 archive와 과학 기록은 동결 상태로 보존했다. 이 완료 문서와 최종 요구사항 overlay는 반환 후 추가한 증거다.

Archive SHA256: `85643b109f790962786261369bc0186992dd20e87a3d2d65bcb80fdb02982d3d`

Scientific audit SHA256: `743dbd0ee9e1ce655923284fbc124da176b8f036b1ed309680f03a5148e4905e`

Delivery audit SHA256: `eebee3575da51612ad27196865d9bd48ab06654264969e7a71266b1d0749bca2`

Final requirement overlay SHA256: `dd9d3afea41038cea9f9584e9e152283a3c6659d01225b80c32f63c702e99a5a`
