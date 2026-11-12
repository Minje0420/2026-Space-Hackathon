# 독립 검증 피드백 반영

계약은 **1.1.0**을 유지한다. 확정된 정답 누출·지표 산술 오류를 고치는 변경은 아니다. 기존 기준선의 적용 한계를 드러내고, 배경 선택·물리 면적 설정·평가 그룹을 명시하는 변경이다. 실제 EMIT·독립 실측·실제 Rasterio 재투영은 계속 미평가다.

## 피드백과 보존 근거

사용자가 제공한 독립 감사 보고서 `C:/SPACE/methane_verification_20261112/verification_report.txt`와 `runtime/split_overlap.json`을 읽었다. 전자의 SHA256은 `77563c3831a7d83fcfe397ebea585d340a7ea7fb787effb52b3b9c38b501e9c6`, 후자는 `875090ad5fa1309adf83e5ebb4ee3d7ef09a69c4ea29469318b51a7ac22704df`다. 감사 폴더는 수정하지 않았다.

기존 조정 양성 3개와 평가 양성 6개에서 같은 185픽셀 정답 형상으로 18쌍이 반복됐다. 기존 17장면은 하나의 UTM 영역이므로 새 잡음/신호에 대한 회귀검사로 표현한다. 정답을 탐지에 사용하지 않는 성질과 평가 그룹의 독립성은 구별한다. 기존 예제와 `outputs/synthetic_validation_v3`는 보존했다. `FEEDBACK_BASELINE.json`의 모델 외 기존 입력·결과 225개 해시가 동일하며, 보호된 실행기·인터페이스·기존 fixture 37개도 동일하다.

## 배경 영역과 적용 조건

새 선택적 parameter는 다음과 같다. 끝 인덱스는 포함하지 않는다.

```json
{
  "background_regions": [
    {"row_start": 0, "row_end": 7, "column_start": 0, "column_end": 72}
  ]
}
```

위 값은 특정 56×72 합성 사례의 사전 지정 배경이다. 실제 다른 장면에 그대로 복사하지 않는다. 원래 enhancement에서 영역 합집합의 유효 표본만 평면 적합·clipping·MAD에 사용하고 모든 유효 셀의 잔차를 검사한다. 범위·정수·표본 유효성·평면 축의 추정 가능성을 검사하며, clipping 후 필요한 축 지지가 사라져도 거부한다. NoData와 원래 인덱스를 유지한다. reference_mask, 예측 마스크, 평가 결과에서 배경 영역을 역으로 선택하지 않는다.

영역을 생략하거나 null로 두면 기존 전체 유효 격자 배경과 같다. 기존 17장면의 mask·후보·지표는 이전 저장 결과와 정확히 같다. 기본 parameter의 min_pixels=4/min_area_m2=0도 기존 실행 호환성을 위해 유지한다. 공식 출력 키와 CSV 열을 추가하지 않았다. 새 진단은 분석 스크립트의 coordinates.json에만 저장하고, 적용 가정은 summary.note에도 기록한다.

운영 적용 조건은 다음과 같다.

- 전체 격자 적합은 충분한 청정 배경이 ROI에 있고 배경이 평면으로 근사될 때 사용한다. 넓은 플룸이 배경에 흡수될 수 있으므로 무검출이 플룸 부재를 입증하지 않는다.
- 외부 근거로 청정 배경이 확인되면 ROI를 확대하거나 background_regions를 사전에 지정한다. 지정만으로 배경의 청정성·대표성이 인증되지는 않는다. 잘못된 배경 지정은 편향을 만들 수 있다.
- 곡면 표면 artifact·상관 잡음·배경 오염이 확인되거나 청정 배경 가정을 확인할 수 없는 외부 장면은 운영 판단을 보류하고 추가 검토한다. 현재 모델에는 이를 자동 인증/탐지하는 품질 분류기가 없다. 문서의 보류 절차를 자동 해결 기능이라고 주장하지 않는다.
- 약한 신호와 작은 면적은 미탐될 수 있다. k를 단순히 낮춰 실패가 해결됐다고 선언하지 않는다. 새 배경/임계값을 제안하면 별도의 고정된 양성·음성 그룹에서 다시 검증한다.

## 물리 면적 설정

`config/detection_physical_area.json`은 기존 조정의 k=2.5를 유지하고 min_area_m2=14400, min_pixels=1을 명시한다. 14,400 m²는 기존 60 m 4픽셀을 물리 단위로 보존한 예제 기준이며 하드웨어 감도나 임무 요구값으로 측정된 값이 아니다.

| 픽셀 간격 | 최소 선택 수 | 경계 검증 |
|---|---:|---|
| 25 m | 24 | 23×625=14,375 m² 제거, 24×625=15,000 m² 선택 |
| 60 m | 4 | 3×3,600=10,800 m² 제거, 4×3,600=14,400 m² 선택 |
| 120 m | 1 | 1×14,400=14,400 m² 선택 |

min_pixels와 min_area_m2는 모두 만족해야 한다. 다른 물리 기준을 원하면 명시적으로 설정한다. 픽셀 크기 변경이 센서 정보 해상도의 개선을 뜻하지 않는다. 재투영 CLI에는 `--parameters config/detection_physical_area.json`을 전달할 수 있다.

## 새 평가의 고정 조건과 분리 감사

`examples/generalization_cases`에 22개 수학적 장면을 별도로 추가했다. 기존 결과로 고른 k=2.5·원시값 100 ppm·m 및 새 물리 면적 설정을 배열 생성 전에 parameter_lock.json에 저장했다. 평가 결과로 파라미터를 다시 선택하는 루프는 없다. profile SHA256은 `b9213b3ac5323a1ad8a8eb6799ab8ab9fb29b46f08da33fba4ad9a35d56806ce`다. 원본 조정 lock·profile·parameters의 해시를 검사하고 요청별 입력·mission·contract·run을 검증한다.

회전 타원·테이퍼·굽은 관·여러 성분·가장자리·L자·결측·약한 신호와 음성 장면을 포함한다. 기존과 다른 격자 크기·UTM 영역·합성 시설 ID를 사용한다. 정답은 잡음 전에 정의한 기하 지지집합이며 enhancement 임계값으로 만들지 않는다. split_audit.json은 다음을 검사한다.

- 기존/신규 양성의 정확한 지지집합 해시와 평행이동 정규화 형상 해시 중복 0개.
- 기존/신규 UTM 격자 bounding box 중첩과 합성 시설 ID 재사용 0개.
- 신규끼리도 같은 검사를 하며, 넓은 플룸의 전체 격자/배경 지정 비교 쌍만 의도적 재사용으로 명시한다. 이 쌍의 완화 결과는 성능 집계에서 제외한다. 빈 정답은 형상 식별 대상에서 제외한다.

12개 형상·영역 평가, 4개 한계 스트레스, 5개 면적 oracle, 1개 조건부 완화 비교다. 각 그룹은 평가 전 정의됐다. 기존 감사에서 실패 유형을 이미 보았으므로 맹검 시험이라고 표현하지 않는다. 합성 시설 ID와 영역 분리는 실제 시설·촬영·시각이 독립인 관측 실험을 입증하지 않는다. 코드·suite·요청·입력의 추가 source_snapshot_after_review.json은 실행 후 확보한 스냅샷이라고 명시했다.

## 결과 — 실패를 포함한 집계

근거: [report.md](../outputs/generalization_validation_v1/report.md), [report.json](../outputs/generalization_validation_v1/report.json), [split_audit.json](../outputs/generalization_validation_v1/split_audit.json), [고정 설정](../outputs/generalization_validation_v1/parameter_lock.json).

| 그룹 | 장면 수 | 모델 F1 / IoU | 원시값 100 기준 F1 / IoU |
|---|---:|---:|---:|
| 새 형상·영역, 평면 배경 (약한 신호 포함) | 12 | 0.8926 / 0.8060 | 0.6015 / 0.4301 |
| 넓은 플룸·곡면·줄무늬 배경 스트레스 | 4 | 0.0802 / 0.0418 | 0.9020 / 0.8215 |
| 최소 면적 oracle | 5 | 0.6905 / 0.5273 | 0.6905 / 0.5273 |
| 전체 평가, 완화 쌍 제외 | 21 | **0.4234 / 0.2686** | **0.7802 / 0.6396** |

전체 평가에서 TP=1534, FP=996, FN=3182, TN=65982, precision=0.6063, recall=0.3253이다. 원시값 기준보다 나쁜 전체 결과를 숨기지 않는다. 새 형상·영역 12장면만 보면 TP=1338, FP=4, FN=318, TN=45154, precision=0.9970, recall=0.8080, 양성 장면 7/8 검출, 음성 0/4 오탐이다. 이 부분집합의 좋은 수치를 모든 장면에 일반화하지 않는다. 면적 oracle은 의도적으로 제거되는 작은 정답도 FN으로 세므로 F1이 1이 아니며, 5개 모두 정의한 통과/제거 동작과 일치했다.

넓은 플룸 장면의 정답은 2,838픽셀로 ROI의 70.39%다. 전체 격자 배경은 전부 놓쳤다. 동일 입력에 사전 지정한 위쪽 7행 배경을 사용하는 별도 완화 비교는 TP=2838, FP=1, F1=0.9998이었다. 이 배경 띠는 합성 장면 설계에 포함된 외부 가정이며, 알고리즘이 자동으로 찾아낸 결과가 아니다. 손계산 40×60/69.33% 회귀검사에서는 전체 격자 0픽셀, 사전 지정한 위쪽 4행에서는 1,664픽셀을 정확히 검출했다.

곡면 양성 장면 FP=315, 곡면 음성 FP=335, 줄무늬 음성 FP=342가 남았다. 새 약한 테이퍼 장면은 316픽셀을 전부 놓쳤다. 신규 배경 선택 기능이 이 한계들을 일반적으로 해결한 것은 아니다. 어떤 기준선도 모든 장면에서 우월하다고 주장하지 않는다.

22개 장면 모두 공식 CLI를 실행하고 독립 지표와 후보/마스크/요약의 수·면적·중심·raw 최대/평균을 대조했다. 정답 제거와 반전에서도 후보·예측은 동일했다. 참조가 없으면 네 지표 모두 null이고 분모가 0이면 해당 지표는 null이다. SVG 22개의 XML을 파싱했다. [넓은 플룸 미탐](../outputs/generalization_validation_v1/stress_broad_allgrid/analysis/panels.svg), [같은 입력의 조건부 완화](../outputs/generalization_validation_v1/mitigation_broad_clean_strip/analysis/panels.svg), [곡면 음성 오탐](../outputs/generalization_validation_v1/stress_curve_blank/analysis/panels.svg)을 함께 보존한다.

## 재현·테스트·배포

```powershell
python run.py --mode fixture --output outputs/fixture_NEW
python -m unittest discover -s tests -v
python run.py --mode model --input examples/generalization_cases/new_rotated_ellipse.json --output outputs/model_NEW
python scripts/validate_generalization.py --output outputs/generalization_NEW
python scripts/generate_generalization.py --output examples/generalization_NEW --source-lock outputs/synthetic_validation_v3/parameter_lock.json
```

재생성 시 기존 폴더를 덮어쓰지 않으며, 새 suite를 평가하려면 `--suite examples/generalization_NEW`를 전달한다. 검증 요청은 상대경로로 보존해 독립 ZIP에서도 재현한다.

최종 `.venv` 테스트는 37개 중 **32개 통과, 5개 skip, 실패 0**이다. Rasterio 4개와 jsonschema 1개가 skip이며, 시스템 Python에서 같은 37개 중 **33개 통과, Rasterio 4개 skip**으로 독립 Draft202012 검사도 통과했다. 새 9개 회귀검사가 배경 영역·정답 불변성·물리 면적·남은 곡면 오탐을 검사한다. fixture와 새 형상/넓은 플룸 완화 CLI 모두 종료 코드 0이었다. 로그는 [FEEDBACK_EXECUTION_LOG.txt](FEEDBACK_EXECUTION_LOG.txt)에 있다.

독립 ZIP은 `dist/methane_implemented_v1.1.0_feedback.zip`으로 새로 생성한다. 기존 17장면과 결과, 새 22장면과 결과·그림·lock을 포함하고 가상환경·캐시·임시 디렉터리는 제외한다. 구 starter ZIP과 기존 구현 ZIP은 보존한다.

```powershell
python scripts/package_standalone.py --evidence outputs/synthetic_validation_v3 outputs/generalization_validation_v1 --output dist/methane_implemented_v1.1.0_feedback.zip
```

## Notion 및 남은 범위

사용자 요청에 따라 [세부 구현 5번 메탄 문서](https://app.notion.com/p/41637b33a10d817db257e8598ae3cf91)에 새 설정·검증·실패·미평가 범위를 반영했다. 연관 문서는 필요한 부분만 수정했다.

- [세부 구현 계획](https://app.notion.com/p/41637b33a10d817d9eb4fa6ee8ccad03): 메탄 통합 조건에 회귀/새 평가 구분, 물리 면적·배경 적용 조건을 반영했다.
- [구현 상태와 검증 기록](https://app.notion.com/p/41637b33a10d81ab88b0c3b5d99049a1): 메탄 행만 최신 테스트·평가 범위로 갱신했다.
- [PPT 정리 및 발표 대본](https://app.notion.com/p/41637b33a10d817dba4bc74295933b4b): 메탄 설명의 빈칸을 실제 합성 결과·전체 실패·미평가 범위로 교체했다. 통합 상태의 미확정 빈칸은 유지했다.
- [공통 인터페이스 설명](https://app.notion.com/p/41637b33a10d819a834bd1cae8ae4c67): 모든 모델이 현재 미구현이라는 오래된 문장 두 곳을 초기 starter 상태와 최신 분야 상태의 구분으로 정정했다. 계약 필드와 규칙은 바꾸지 않았다.

메인 개요·이번 범위·예상 질문은 이미 적절한 구현/실측 구분이 있어 수정하지 않았다. 다른 분야의 수치·완료 상태와 공통 계약·로컬 SDK·실행기·schemas는 변경하지 않았다. Notion 도구의 저장 성공을 확인했으며 사용한 스킬은 notion-knowledge-capture다.

R08 원저자 코드와의 동등성/우위, 실제 EMIT 분할, 실제 재투영 성공, 독립 현장 정답, 자체 25 m·100~200 kg/h 센서 성능은 계속 미입증이다. 외부 감사의 논문 설명 재구성은 저자 코드 실행과 구별한다. ppm·m를 지표면 ppm이나 kg/h로 변환하지 않는다.
