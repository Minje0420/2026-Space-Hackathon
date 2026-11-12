# 실제 적분용 합성 입력 (계약 1.1.0)

`python scripts/generate_cases.py`로 재생성한다. 표준 라이브러리만 필요하며
`examples/request*.json`, `examples/input`, `examples/fixtures`는 수정하지 않는다.

| 요청 | 범위 | 운용 |
| --- | --- | --- |
| `request_24h_budget_baseline.json` | 0–86400 s | 기본 부하 및 동일 설정의 통신 이벤트 |
| `request_24h_verify_sufficient.json` | 0–86400 s | 80 s inspection 16회, 전환 15회 |
| `request_24h_verify_shortage.json` | 0–86400 s | 1500 s quantification 30회, 전환 29회 |
| `request_one_orbit_budget_baseline.json` | 0–5676.9780285258585 s | 기본 부하 및 통신 |
| `request_one_orbit_verify_sufficient.json` | 0–5676.9780285258585 s | 80 s inspection 1회 |

각 budget/verify 묶음은 **동일한 mission과 parameters**를 공유한다. 24시간 묶음과
한 궤도 묶음은 평가 시간과 통신 이벤트 수가 달라 해시가 다르다. 정확한 식별자,
요청 목록, 해시는 `case_metadata.json`과 각 요청의 입력 참조에서 확인한다.

궤도는 구형 지구 반지름 6378137 m, 고도 500000 m,
μ=3.986004418×10¹⁴ m³/s²의 해석적 원궤도다. 경사각 40°, RAAN 0°,
초기 위도인수 0°로 GCRS 방향의 관성좌표에 위치·속도를 생성한다.
J2, 항력, 기동에 의한 궤도 변화는 생략한다. 30 s마다 표본을 만들고
정확한 임무 끝점을 추가하므로 짧은 fixture를 연장하지 않는다.

촬영 창과 일정은 **전기부하 검증을 위한 합성 스트레스 사례**다.
지상 표적 가시성, 일조 고도, 구름, ADCS 추적, 실제 분광 관측 가능성을
입증하지 않는다. 창의 off-nadir·일조·구름 값과 기동 토크·각운동량도
계약 형식에 맞춘 가정이다. 기동 에너지는 baseline 위의 버스 측 추가
0.3 Wh를 20 s에 배분하며, 최초 포착 가정은 0.1 Wh/15 s다.

패널 면적·효율·열화·변환효율·배터리·모드 부하의 수치는 선정된 하드웨어
사양이 아니다. 태양 거리와 식은 전력 모델이 ephemeris에서 계산한다.
충분/부족 명칭의 실제 판정과 에너지 수지는 실행 결과 및
`docs/VALIDATION.md`를 따른다.
