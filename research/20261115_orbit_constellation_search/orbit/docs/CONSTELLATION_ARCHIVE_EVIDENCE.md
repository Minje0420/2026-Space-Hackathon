# 압축 원시 증거 연결

`tools/constellation_archive_evidence.py`는 root의 `constellation_raw_archive.py` descriptor와 실제 전체 스트림 검증 receipt를 읽는다. 원본 상대경로·bytes·SHA, archive SHA, sidecar SHA, manifest 원본 바이트 SHA, 실제 검증한 파일 수를 연결한다. archive가 검증 뒤 변경됐거나 원래 파일과 다른 SHA를 제시하면 거부한다.

```python
from constellation_archive_evidence import ArchiveEvidence, storage_aware_audit_class
from constellation_completion_audit import Audit

storage = ArchiveEvidence(root, [
    {"path": "control/SEARCH_RAW_RETURN_VERIFIED_V1.json", "sha256": "actual-receipt-sha256"}
])
AuditWithStorage = storage_aware_audit_class(Audit)
audit = AuditWithStorage(root, evidence_index, archive_storage=storage)
result = audit.run()
storage.current_archives()
```

`locate(original_relative_path, expected_sha256)`는 `extracted_file`과 `archive_member`를 명시적으로 구분한다. archive member는 `extracted=false`다. 존재하지 않는 파일을 존재하는 Path로 위장하지 않는다. 이미 있는 실제 파일이 잘못됐으면 정상 archive로 조용히 우회하지 않고 오류를 낸다.

`artifacts`는 원본이 실제 파일에 있든 검증된 archive member에 있든 정확한 SHA를 확인한다. `open_binary`는 요청한 member를 실제로 스트리밍하고 bytes와 SHA를 다시 확인한다. wrapper의 CSV 검사는 이 스트림을 실제로 파싱한다. 원본 위치에 가짜 파일을 만들지 않는다.

보고서 수치의 JSON은 `require_extracted_json`과 기존 report builder의 일반 파일 검사를 통과해야 한다. 선택 추출 경로가 다르면 `{original_path: {path,sha256}}` 형식의 명시적 alias를 제공할 수 있다. 실제로 추출된 바이트가 archive의 원래 SHA와 같아야 한다. 역사적 요청·설정·메타데이터를 고치지 않는다.

전송 검증과 과학 수치 검증은 다른 기록이다. 이 adapter는 서버에서 수행한 GMAT 수치 파싱을 PC에서 다시 수행했다고 주장하지 않는다. 기존 감사 파일은 변경하지 않는다. 대용량 GMAT가 archive에만 있을 때는 실제 서버 사례별 수치 감사 certificate와 정확 archive member 증거를 연결한다. certificate가 없거나 원시 바이트가 반환되지 않았으면 pending이다. archive가 있다는 이유로 과학 검증을 자동 통과시키지 않는다.

서버에서 실제 frozen Audit를 실행한 뒤, 같은 프로세스의 실제 gmat_cache만 내보낸다. 독립적인 전파나 과거 사례의 실행 이름을 새로 만드는 기능이 아니다. 비어 있는 cache, 반환된 PC certificate의 재수출, 원시 바이트 변경은 거부한다.

```python
from constellation_archive_evidence import export_gmat_cases
audit = Audit(root, evidence_index)
result = audit.run()
export_gmat_cases(audit, root / 'control/GMAT_SERVER_CASE_CERTIFICATE.json')
```

PC에서는 이 certificate의 실제 추출 파일/SHA를 명시한다.

```python
audit = AuditWithStorage(root, evidence_index, archive_storage=storage,
    server_gmat_certificate={
        'path': 'control/GMAT_SERVER_CASE_CERTIFICATE.json',
        'sha256': 'actual-certificate-sha256'
    })
```

certificate는 실제 strict parser를 통과한 개별 사례만 포함한다. 이것만으로 요청한 전체 범위가 완료됐다는 뜻은 아니다. 요청한 사례가 누락되거나 실제 종료 시간이 짧으면 검사를 통과하지 못한다. CASE/configuration/request/execution JSON은 실제로 추출돼 있어야 한다. 원래 raw SHA와 원래 lossless gzip SHA에 대한 transport 증거를 각각 연결한다. 반환값은 `raw_numerical_validation_location="server"`, `local_raw_numerical_reanalysis=false`다. 서버 수치/시간/단위 검사와 PC 원본 바이트 반환 검증을 분리해 보여 준다.

기존 완료 감사·물리·전파·관측·선택·보고 조립기는 수정하지 않았다. 검증 범위가 모두 끝난 서버 과학 감사와 PC의 정확 압축 반환 검증을 최종 완료 기록에서 각각 표시한다. 전역 봉인은 이 두 증거와 실제 추출된 최종 수치 JSON을 포함해야 한다.

```powershell
python -B -m unittest discover -s tests -p test_constellation_archive_evidence.py -v
```

시험은 실제 작은 tar/gzip을 생성해 검증한 후 원본을 지워 archive-only 상태를 만든다. archive/sidecar 손상, 잘못된 과학 source SHA, 부풀린 receipt 수, 누락 member, 실제 JSON 미추출, alias 원본 일치, CSV 실제 스트림 파싱을 검사한다. 실제 합성 GMAT 출력의 strict parser를 실행한 certificate도 시험한다. 원시 미반환, 종료 시간 부족, 실제 파싱 미수행이 완료로 바뀌지 않는지 확인한다.
