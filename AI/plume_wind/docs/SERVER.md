# 서버 실행 안내 (7970X)

학습은 아직 시작하지 않았다. 아래 순서로 서버에서 진행한다.

## 1. 전송과 준비

```bash
sha256sum -c plume_wind_training_ready_v0.1.0.zip.sha256
unzip plume_wind_training_ready_v0.1.0.zip
cd plume_wind
bash scripts/setup_server.sh cu128     # CPU 서버는 cpu
```

`setup_server.sh`는 별도 `.venv`를 만들고 다음을 수행한다. 학습은 시작하지 않는다.

1. 고정 버전 설치 (torch 2.7.1 / torchvision 0.22.1, 다른 AI 모듈이 7970X에서 쓴 조합)
2. `verify_package.py`: 파일별 SHA-256 대조
3. `pytest`: torch 경로 포함 전체 테스트
4. `preflight.py --require-torch`: 데이터 해시, 평가 잡음 재현, RAFT 순전파·역전파 1회

`pretrained_weights_available`이 실패하면 공개 가중치를 받지 못한 것이다. 캐시를 넣거나 `--no-pretrained`로 학습한다(성능 비교 시 구분해서 기록).

`fixed_evaluation_noise_reproduces_on_this_machine`이 실패하면 NumPy 난수 스트림이 준비 PC와 다르다는 뜻이다. 해시를 다시 만들지 말고 보고한다.

## 2. 학습

```bash
. .venv/bin/activate
python train.py --device cuda
# 중단 후 이어서 (같은 --epochs 유지)
python train.py --device cuda --resume
```

- 출력: `outputs/raft_small_synthetic_v1/` 아래 `best.pt`, `last.pt`, `history.json`, `train.status.json`
- 기본 40 epoch × 2000쌍. 완료 시 `status: complete`. 업데이트가 0이면 완료로 기록하지 않는다.
- 손실이 비유한 값이 되면 저장하지 않고 중단한다.
- `raft_large`를 쓰려면 config의 `raft.variant`를 바꾼 사본으로 `--config`, `--output-dir`를 따로 지정한다.

## 3. 평가 (학습 후)

```bash
CK=outputs/raft_small_synthetic_v1/best.pt
for S in test stress_weak_signal stress_fast_flow stress_parallax; do
  python evaluate.py --method raft --checkpoint $CK --split $S --device cuda
done
```

같은 분할의 LK 기준 결과는 `outputs/evaluation/lk/<split>/metrics.json`에 이미 있다(준비 PC에서 실행).
RAFT 결과는 `outputs/evaluation/raft/<split>/`에 생긴다. 두 파일의 같은 항목을 비교한다.

TEST 결과를 본 뒤 임계값·설정·분할을 바꾸지 않는다. 바꿔야 하면 VAL로 정하고 새 버전으로 기록한다.

## 4. 실측 3프레임 (선택)

```bash
python scripts/fetch_aviris3.py --list-only      # 파일·체크섬 확인만
python scripts/fetch_aviris3.py --extract        # 약 1.76 GB
```

이후 절차와 주의점은 [REAL_DATA.md](REAL_DATA.md)를 따른다.

## 5. 단일 관측 추론

```bash
python predict.py --method raft --checkpoint $CK --frames f0.npy f1.npy f2.npy --meta meta.json --output-dir out
python predict.py --method lk --frames f0.npy f1.npy --meta meta.json --output-dir out   # checkpoint 없이 가능
```

`meta.json` 예:

```json
{"gsd_m": 32.5, "times_s": [0, 15, 30], "source_row": 80.2, "source_col": 41.7,
 "parallax": {"height_m": 300, "view_angles_deg": [-5, 0, 5], "track_bearing_deg": 12}}
```

`source_row/col`이 없으면 속도만 낸다. `parallax`가 없으면 시차를 빼지 않는다.
