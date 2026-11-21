# 구름 AI(OmniCloudMask) 실제로 돌리기

수환 님 메모(`구름AI_실행방법.txt`, 2026-11-16)를 레포에 맞게 옮긴 것이다. 코드는 이미 레포의 `adcs/`에 들어 있으므로 예전 2단계(zip 덮어쓰기)는 필요 없다.

## 인터넷 되는 컴퓨터에서

1. Python 3.10 이상을 설치한다.
2. 명령 프롬프트에서 레포의 `adcs` 폴더로 이동한다.
   ```
   cd 2026-Space-Hackathon\adcs
   ```
3. 필요한 패키지를 설치한다.
   ```
   pip install omnicloudmask pystac-client matplotlib astropy scipy
   ```
4. 실행한다.
   ```
   python -m scripts.run_cloud_ai --output outputs/cloud_ai_real --model-dir models/omnicloudmask
   ```
   - 처음 실행할 때 모델(약 60 MB)을 `models/omnicloudmask`에 받는다. 이 폴더가 위성에 미리 넣어 둘 모델이다.
   - 표적 6곳의 Sentinel-2 영상(맑은 날 1장, 흐린 날 1장)을 받아 구름을 판단하고, Sentinel-2 자체 구름 분류(SCL)와 비교한다.
   - 흐린 날 운량으로 스케줄러 한 통과를 돌린다.
5. 결과는 `outputs/cloud_ai_real/summary.json`과 표적별 그림(png)이다. 이 폴더를 팀에 공유한다. `outputs/`는 `.gitignore`에 들어 있어 GitHub에는 올라가지 않으니 압축해서 따로 보낸다.

## 인터넷 없이 흐름만 확인

```
python -m scripts.run_cloud_ai --output outputs/cloud_ai_fake --fake
```

가짜 영상과 가짜 모델로 동작 순서만 확인한다. 정확도는 확인되지 않는다.

## 참고

- 입력 순서는 Red, Green, NIR(Sentinel-2 B04, B03, B08)이고 해상도는 10~50 m다. 판단은 50 m로 줄여서 한다(12 km 범위 한 장에 CPU 한 코어로 약 0.2 s, 팀 측정).
- 우리 위성 카메라에 NIR 밴드가 없으면 NIR 자리에 0을 넣는다(`src/cloud_ocm.py`의 `to_ocm_input`, OmniCloudMask 공식 사용 안내).
- 출력은 0 맑음, 1 두꺼운 구름, 2 얇은 구름, 3 그림자다. 표적 주변 12 km 안의 (두꺼운 + 얇은) 비율을 운량으로 쓰고, 0.5를 넘으면 건너뛴다.
- 이 스크립트의 표적은 예전 합성 표적 6곳(인천, 평택, 삼척, 통영, 대구, 제주)이다. 매립지 20곳으로 돌리려면 `--request`에 매립지 요청 파일을 넣도록 고쳐야 한다(후속 작업).
- 출처: [PyPI omnicloudmask](https://pypi.org/project/omnicloudmask/), [사용 안내](https://omnicloudmask.readthedocs.io/en/latest/usage.html), Wright et al. (2025) Remote Sensing of Environment 322, 114694.
