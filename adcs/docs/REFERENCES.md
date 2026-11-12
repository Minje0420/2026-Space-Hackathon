# 레퍼런스 검토와 사용 범위

확인일: 2026-11-12. 원문을 참고한 독립 Python 모델이며 Basilisk 실행 결과와 수치 대조한 구현은 아니다. 레퍼런스의 안정성 증명과 하드웨어 성능을 본 모델의 포화 제어기·입력값에 그대로 적용하지 않는다.

## Notion

- [분야 문서](https://app.notion.com/p/41637b33a10d81689633f39a80e8ab98?pvs=204)
- [공통 인터페이스](https://app.notion.com/p/41637b33a10d819a834bd1cae8ae4c67?pvs=204)

연결 도구로 두 페이지를 읽었다. 1.1.0, 창 쌍별 한 행, 추가 버스 전기에너지, 독립 실행 요구를 로컬 구현에 반영한다. Notion 페이지나 공통 규격은 수정하지 않았다.

## R03: Grøtte 외 (2020)

[DOI](https://doi.org/10.1016/j.ifacol.2020.12.1924), [저자 소속 NTNU의 출판본 PDF](https://tomgra.folk.ntnu.no/papers/Grotte_IFAC_WC_2020.pdf).

DOI 페이지 직접 조회는 실패했으나 NTNU 출판본은 열람했다. §2.3 식 (13a), (14)의 결합 운동량과 휠 작용·반작용 부호를 `src/dynamics.py`의 강체/휠 식과 대조한다. 시간 변화 기준 자세·각속도 추적과 휠 상태를 함께 평가하는 설계 근거다. 논문은 궤도 좌표계에 대한 자세와 수동 좌표변환을 사용하므로 본 구현의 능동 body→GCRS Hamilton 규약으로 부호·곱셈 순서를 다시 정의한다.

논문의 자기토커, 모터 속도 조절기, 운동량 기준 갱신은 구현하지 않았다. 본 구현은 자체 쿼터니언 PD와 feedforward의 비교이며 논문 제어기의 복제나 안정성 증명의 재현이 아니다. 논문의 6U 사례는 50 kg 위성의 관성이나 성능 검증을 제공하지 않는다.

## T02: Basilisk locationPointing

[공식 문서](https://avslab.github.io/basilisk/Documentation/fswAlgorithms/attGuidance/locationPointing/locationPointing.html), 열람 시 문서 버전 2.12.2.

위성에서 표적까지의 상대 위치를 정규화하는 LOS 유도와 대조한다. 공식 location pointing은 기본적으로 두 자유도만 정하므로, 본 모델에서 지정한 광축 주변 roll 기준은 독립적인 추가 가정이다. 기준축과 LOS가 평행해지는 특이점 처리 및 기준 자세의 연속성은 별도 검증 대상이다. Basilisk의 MRP 출력 규약을 그대로 사용하지 않는다.

## T03: Basilisk mrpFeedback

[공식 문서](https://avslab.github.io/basilisk/Documentation/fswAlgorithms/attControl/mrpFeedback/mrpFeedback.html).

시간 변화 기준 각속도·각가속도와 휠 자이로 효과를 고려해야 한다는 제어기 구성의 검토에 사용했다. 공식 구현은 MRP 비선형 피드백이며 적분항을 포함할 수 있다. 여기의 쿼터니언 PD와 수식·코드가 동일하지 않다. 문서의 휠 운동량은 body rate의 축방향 성분까지 포함하는 정의이므로, 단순 gyrostat 상태의 운동량/스핀 관성 정의와 구별한다.

## T04: Basilisk reactionWheelStateEffector

[공식 문서](https://avslab.github.io/basilisk/Documentation/simulation/dynamics/reactionWheels/reactionWheelStateEffector.html), [공식 상세 PDF](https://avslab.github.io/basilisk/_downloads/17eeb82a3f1a8e0b8617c8b8284303ed/Basilisk-REACTIONWHEELSTATEEFFECTOR-20170816.pdf).

균형 휠과 강체의 결합, 휠별 토크/속도 포화, 에너지·운동량 보존 검증 항목을 대조했다. 공식 PDF §1.2.1은 balanced wheel 식, §4는 보존량과 포화 시험을 기술한다. 본 모델은 단순 gyrostat이며 wheel imbalance, 베어링 마찰의 동역학적 영향, 탄성체 및 광학 지터를 포함하지 않는다. 본 모델의 수치 보존 시험은 이 모델 안의 일관성을 검사한다.

## T08: CubeSpace 공개 제품 범위

[제조사 제품 PDF](https://www.cubespace.co.za/uploads/ee37948b-0f02-4651-96e3-c6274f1d8797.pdf), 2쪽.

수치 규모 검토용 예: CW0500은 정격 운동량 0.05 N·m·s, 그 시점 토크 0.010 N·m, 정격 운동량 속도 5810 rpm을 표시한다. CW1200은 각각 0.12 N·m·s, 0.020 N·m, 5890 rpm을 표시한다. 이는 다른 모델의 값을 혼합해 한 실물 휠로 간주해도 된다는 뜻이 아니다.

표의 정상/가속 전력은 디지털 부하를 포함하며 가속 피크는 기동 돌입전류를 제외한다. 따라서 표기 전력을 본 모델의 기본 부하 제외 추가 전력으로 그대로 사용할 수 없다. 여기의 효율·손실·회생 설정은 설명 가능한 가정 모델이며 제조사 효율 곡선이나 실측 전력 검증 결과가 아니다. 4휠 배치·50 kg 플랫폼 적합성·열·수명·지터 검증은 제공하지 않는다.
