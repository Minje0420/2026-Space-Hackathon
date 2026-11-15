# 동결 후보의 실제 GMAT 궤적 관측 기하 비교

`tools/constellation_native_finalists.py`는 동결된 후보 세 개만 분석한다. 기존 역학·좌표·관측창·통계·native 보간 구현을 변경하지 않고 호출한다. 결과는 공유 관측 기하를 사용한 외부 궤적 민감도 분석이다. 독립 관측 기하 검증은 별도 `constellation_independent_access.py` 실행으로 구분한다.

새 source manifest는 `status="passed"`, `cases=[{"force_completed_path": ..., "force_completed_sha256": ...}]`를 사용한다. 실제 FORCE/CASE/configuration/request/run_id·종료코드·원시 출력 SHA 검사는 기존 검증 함수를 그대로 적용한다. 후보의 초기상태 parent 요청은 `FINALISTS_FROZEN_2025.json`이 선택한 요청 SHA와 일치해야 한다. 두 계절과 같은 고도의 네 SSO가 모두 있어야 비교를 수행한다.

새 전파 자료의 초기상태 시각 필드는 `source_state_offset_s`이며 기존 분석 함수는 `offset_s`를 읽는다. 원래 검증 함수를 먼저 실행한 후, 실제 parent epoch와 TAI 경과초가 0.000001초 이내로 일치할 때만 메모리에서 이 키의 별칭을 제공한다. 실제 FORCE·요청·설정·원시 파일과 해시는 변경하지 않는다. `SOURCE_FIELD_COMPATIBILITY.json`에 별칭과 실제 값, parent 해시를 기록한다. 누락·충돌·비유한 값과 잘못된 epoch를 거부하며, 예외가 발생해도 기존 검증 함수 객체를 복원한다. 실패한 최초 실행은 보존하고 새 출력 폴더에서 재시도한다.

현재 선택에서는 후보 세 개의 두 계절 6건과 새 530 km SSO 8건을 준비한다. 기존 500 km SSO 8건은 기존 분석의 모든 산출물 SHA를 검사한 뒤 원시 바이트와 실제 run_id를 그대로 보존하여 재사용한다. 이를 새 GMAT 실행 또는 새 관측 기하 실행으로 보고하지 않는다. 재사용 근거는 각 폴더의 `REUSE_EVIDENCE.json`에 기록한다.

준비 명령:

```text
python -B tools/constellation_native_finalists.py --root <연구루트> --source-manifest <실제소스목록.json> --prepare-request <새요청.json> --export-base <새export폴더>
```

분석 명령:

```text
python -B tools/constellation_native_finalists.py --root <연구루트> --input <새요청.json> --output <새분석폴더> --workers 4
```

모든 새 native export가 기존 1 m·0.001 m/s의 고정 검사를 통과한 뒤 접근 분석을 수행한다. 같은 실제 종단 시각만 사용하고 상태를 외삽하거나 시각을 다시 붙이지 않는다. 기회율 분모는 90일이며 91개의 닿은 KST 날짜, 부분 날짜와 다음 기회 대기시간의 우측 검열을 보존한다.

분석 뒤 기존 `constellation_native_boundary.py`를 적용한다. 점 표적 P의 1800초, 위성별 통과의 600초, 방문 시작 간격의 1800초를 혼용하지 않는다. 경계 문맥이 불명확하면 원시 절단 구간의 횟수와 완전한 군집 횟수 범위를 구분한다. 배수는 지표별로 같은 고도·계절·힘모델의 네 SSO 중 최대 원횟수를 분모로 계산한다.

이 결과는 선택 후보의 채택, 유지기동 임무, ADCS 하드웨어, 실제 촬영, 메탄 검출 또는 일반적인 2.5배 성능을 인증하지 않는다. 원시 실행 자료와 기존 결과를 변경하지 않는다.
