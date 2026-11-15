# 원시 자료의 압축 보관과 재추출

이 연구의 큰 원시 출력은 `raw_archives/`의 비공개 tar.gz에 정확한 바이트로 보관한다. 이는 공개 배포 ZIP이 아니다. 실제 추출 파일과 압축 내부 파일을 구분한다. 압축에만 있는 상대경로를 디스크에 추출된 파일로 간주하지 않는다.

각 descriptor JSON은 archive SHA256, gzip manifest SHA256, 압축 전 manifest SHA256을 고정한다. Manifest는 원래 상대경로·바이트 수·SHA256을 나열한다. `constellation_raw_archive.py verify`는 전체 원본 member를 실제 스트림으로 읽고 해시·누락·중복·링크·안전 경로를 검사한다. 내부 마지막 manifest도 sidecar와 바이트가 같아야 한다. 순환 해시를 피하기 위해 manifest 자신과 archive는 member 목록에서 제외한다.

예를 들어 연구 루트에서 다음 명령으로 전체를 검증하고 한 사례만 새 폴더에 복원할 수 있다. 출력 receipt와 복원 폴더는 매번 새 이름을 사용한다.

```powershell
python work/orbit/tools/constellation_raw_archive.py --root . verify --descriptor raw_archives/search_results_2025_v1.json --output control/raw_recheck_example.json --extract restored/example_search_case --prefix cases/search_a_combined_abbb1e1395cf --prefix requests/search_a_combined_abbb1e1395cf.json
```

단순 압축·전송·복원 검증은 과학 수치 검증과 별개다. 전파/기하/통계에 대한 실제 서버 실행·원시 파싱·계보 검사 영수증을 함께 읽어야 한다. 서버의 재생성 가능한 중간 캐시를 정리한 경우에도 요청·방법·소스·상태 해시·정리 기록을 보존한다. 과거 프로젝트와 과거 연구 결과는 정리 대상에 포함하지 않는다.
