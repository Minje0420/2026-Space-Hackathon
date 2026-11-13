# 발표 그림 설명

- groundtrack.png: GMAT가 실제 전파한 위치에 자체 IAU2006/2000A GCRS→ITRS 변환을 적용한 지상 궤적이다. 위도는 지심 위도다. 검은 ×는 합성 점 표적이며 실제 시설이 아니다.
- state_errors.png: 같은 epoch 이후 실제 보고 시각에서 비교한 위치·속도 차이다. 궤도의 절대 예측 정확도나 실제 위성 위치 오차가 아니다. 수치와 통과 여부는 validation_summary.json을 함께 제시한다.
- observation_windows.png: 두 전파 결과에 같은 가림·off-nadir·태양 고도 함수를 적용했다. 전파 차이가 기하학적 창에 미치는 영향이며 독립 관측 기하 검증, ADCS 적합성, 촬영·메탄 검출 성공을 뜻하지 않는다.

J2 사례에서는 자체 고정 epoch CIP와 GMAT 시간별 지구 중력축의 차이를 configuration.json에서 확인한다. 500 km와 650 km v4는 별개 설계다. 맑음 가정이며 실제 기상 자료가 아니다.
