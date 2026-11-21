이 예시는 동결된 tval2_n200에서 인덱스 순 첫 25m 장면 하나다. 성공 여부나 오차로 고르지 않았다.
예측 속도장과 준비된 관측 질량 입력은 원래 Stage4의 8사례 배치 실행에서 선택한 장면 한 개만 그대로 복사했다. 내보내기 때 신경망을 다시 실행하지 않았고 다른 7사례의 영상도 이 예제에 넣지 않았다.

complete_25m_example.npz에는 원래 관측·깨끗한 지도, 참 중간 질량·속도·유효영역·전역속도·단면 플럭스, 최종 시드 7/17/27의 예측 속도장, 관측에서 준비한 질량 계산 입력이 함께 들어 있다. 예제 밖 영상 배열은 반환하지 않는다.
predictions.csv는 같은 장면에 대해 이미 저장된 Stage4의 31방법 추정값이다. 이 중 새 모델의 3질량 경로×3시드, 총 9개를 재생한다.

반환 폴더의 루트에서 다음 명령을 실행한다. Python, NumPy와 PyTorch가 필요하며 기본 CPU 실행에는 CUDA나 기존 M1/DN/RAFT 보조 가중치가 필요 없다.
python example/replay_mass_paths.py
결과를 CSV로 남기려면 다음처럼 새 출력 파일명을 준다.
python example/replay_mass_paths.py --output example/my_replayed_mass_paths.csv

재생 스크립트는 반환된 원래 model/evaluate_stage4.py의 new_emission_predictions, interval/scripts/gpu_mass.py, model/emission_paths.py를 그대로 호출한다. 다른 질량 물리식을 새로 구현하거나 보정 계수를 다시 맞추지 않는다.
준비 입력 prepared_gate, prepared_detected, prepared_area, prepared_gated, prepared_mass_general, prepared_source, prepared_gsd는 원래 prepare_observed_mass API가 관측으로 계산한 결과다. M1 탐지·gate와 DN_finetune 처리 결과를 이 장면에 한해 저장했으므로 재생 중 기존 보조 신경망을 실행하지 않는다. mass_emission_config_json과 mass_scalar_factors_json은 동결 설정과 계수다.
일반 배출량 계산은 이 준비 입력과 예측 속도장만 사용한다. 참 column·참 속도 배열은 재생 질량 함수에 입력하지 않는다. predictions.csv의 참 배출량 스칼라는 계산이 끝난 뒤 기존 7허용치 판정의 일치를 확인할 때만 사용한다.

replayed_mass_paths.csv와 MASS_REPLAY_VERIFIED.json은 내보내기 시점의 재생 확인 결과이며 실행 장치는 JSON에 기록했다. 각 추정값의 상대차 1e-4 이하, 미출력 양상과 ±10/15/20/25/30/40/50% 포함 판정의 일치를 확인한다. 위 명령의 기본 재생 장치는 CPU다. 미출력 장면을 다른 장면으로 바꾸지 않는다.
세 시드의 추가 질량 9방법, 기존 비교 10방법과 true_field 3진단의 숫자도 predictions.csv에 보존했다. 이 보조 스크립트의 재생 범위는 새 모델의 9개 경로다.

noisy/clean/prepared_gated/prepared_mass_general은 ppm·m, column은 kg/m², velocity와 predicted_velocity는 동·북 m/s, dt_s는 초, gsd_m/prepared_gsd는 m/pixel이다. source는 행·열 픽셀 좌표이며 gate는 0~1, area와 detected는 불리언이다.
모든 데이터는 시뮬레이션이며 실제 위성 성능이 아니다. 시차와 영상 정합 오차는 모형에 없다.
