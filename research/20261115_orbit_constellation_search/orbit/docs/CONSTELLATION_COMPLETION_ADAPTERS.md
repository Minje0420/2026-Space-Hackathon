# 생산 기록을 완료 감사에 연결

`constellation_completion_adapters.py`는 이미 끝난 실제 서버 raw 감사와 정확 반환 manifest를 기존 완료 감사의 입력 shape로 연결한다. 전파를 다시 하지 않는다. 기존 생산 JSON·이름·해시·판정을 고치지 않는다.

```powershell
python -B tools/constellation_completion_adapters.py --root C:\SPACE\AI_server_runs\20261115_orbit_constellation_search --input control/STAGE3_EVIDENCE_ADAPTER_INPUT.json --output control/STAGE3_EVIDENCE_ADAPTERS/original
```

입력의 각 참조는 실제 추출된 `{path,sha256}` JSON이다. key는 server_raw_audit, return_manifest, return_receipt, maintenance_summary, coast_summary다. 원안의 입력은 다음 기록에 대응한다.

- `control/STAGE3_FINAL_RAW_AUDIT.json`
- `control/STAGE3_CORE_RETURN_MANIFEST.json`
- `control/STAGE3_CORE_RETURN_RECEIPT.json`
- `stage3/original/MAINTENANCE_FULL_GRID_SUMMARY.json`
- `stage3/original/COAST_FULL_GRID_SUMMARY.json`

최종 후보도 같은 완료 schema를 제공하면 재사용할 수 있다. 아직 끝나지 않은 schema를 추측해 완료로 표시하지 않는다. 기존 source/raw 감사의 연간 유지 아홉 조합, 실제 수명 스물일곱 위성·조건, 각 실제 CASE 기록과 원시 바이트 검사 수를 확인한다. 부풀린 시나리오 수나 서로 다른 반환 manifest는 거부한다.

출력은 maintenance.json과 coast.json이다. 두 파일 모두 실제 서버 수치 검증과 raw 전체 원본 inventory를 보존한다. 유지 가드가 실패했거나 수명이 benchmark를 못 맞춰도 실제 실행이 모두 끝났다면 수치 목표 미달을 숨기지 않고 별도 flag로 남긴다. 새로운 과학 실행으로 재명명하지 않는다.

출력의 artifacts는 adapter 파일 위치 기준 상대경로이며, original_path에 정규화한 NEW root 경로를 함께 기록한다. Windows의 명시된 pc_path와 서버의 원 path를 구분한다. 이후 기존 Audit 또는 ArchiveEvidence wrapper가 각 실제 파일/정확 archive member의 SHA를 확인한다. adapter를 만들었다는 이유로 PC에 파일이 존재한다고 주장하지 않는다.

현재 어댑터는 실제 source/return schema를 엄격히 검사한다. 다른 schema로 만든 후속 패키지는 별도 읽기 전용 adapter를 추가하거나 명시적으로 연결해야 한다. 원본을 이 schema에 맞추어 수정하지 않는다.
