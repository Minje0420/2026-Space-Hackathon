# 새 실행의 궤적 캐시 정리

`tools.constellation_cache_policy.prune_trajectory_cache`는 새 루트의 `cache/trajectories`만 관리한다. 원본 프로젝트, 이전 실행 루트, 완료 case 폴더, requests/windows/daily/quality 결과는 삭제 대상으로 받지 않는다. 현재 실행 이름과 보호 경로 prefix를 확인하고, cache 경로 안의 symlink/junction을 거부한다.

```python
result = prune_trajectory_cache(
    ROOT,
    {
        key: {
            "completed": True,
            "owner": "constellation_search",
            "cache_metadata_sha256": metadata_sha256,
            "request_paths": ["requests/candidate.json"],
            "regenerate_command": ["python", "producer.py", "--input", "requests/candidate.json"],
            "last_used_unix": last_use_time,
        }
    },
    active_keys=current_active_keys,
    pinned_keys=original_nominal_sso_finalist_keys,
)
```

- 기본 high water는 35 GiB, 목표는25 GiB다. high water를 넘었을 때만 완료한 자기 캐시를 LRU로 정리한다.
- `last_used_unix`는 controller의 `time.time()` 기반 최근 사용 시각이다. 없으면 metadata mtime을 명시적인 대용값으로 쓴다. filesystem atime을 LRU로 간주하지 않는다.
- 완료·owner·metadata SHA 증거가 없거나, 실제 state bytes가 producer metadata의 SHA와 다르면 삭제하지 않는다.
- active/pinned는 집합 또는 현재 집합을 반환하는 callable이다. 이동과 삭제 직전에 다시 읽는다.
- Controller는 새 캐시 claim을 직렬화하고, 모든 작업의 `with ProcessPoolExecutor`가 끝난 반복 경계에서 호출해야 한다. 진행 중 prep/engine 코드는 이 정책이 수정하지 않는다.

## 원본 메타데이터 보존 후 제거

- 모든 cache JSON/meta 등 state 이외 원본 파일을 `cache_metadata_archive/<key>/<metadataSHA>`에 raw bytes 그대로 보존한다.
- 원래 requests 파일은 그대로 두고 아카이브 사본과 실제 SHA를 기록한다.
- `ARCHIVE_COMPLETE.json`에는 원 metadata 파일 해시, state 파일 해시, owner, 요청 경로와 재생성 명령을 저장한다. 재생성 명령을 정책이 실행하지는 않는다.
- `cache_policy/evictions.jsonl`에 의도를 먼저 기록한다. 그 뒤 새 cache 내부의 고유한 quarantine 경로로 원 폴더 전체를 옮긴다.
- 이동 전 두 절대 경로, 삭제 전 최종 절대 경로를 다시 확인한다. `.npy`만 없애고 JSON을 남기지 않는다. 다음 producer는 없는 원 cache 폴더에서 정상적으로 다시 생성할 수 있다.
- 삭제 중 실패하면 quarantine와 pending 기록을 남긴다. 다음 호출은 아카이브 원본·잔여 캐시 bytes·owner·active/pin을 재검증해 안전한 정리만 재시도한다.

## 반환 상태와 자원 의미

- `below_high_water`: 삭제가 필요하지 않다.
- `pruned`: 안전하게 목표 이하로 정리했다.
- `pending`: 잠금·격리 정리·부분 정리 등이 남았다.
- `resource_blocked`: 삭제 가능한 완료 자기 캐시가 없다. 이전 루트를 대신 삭제하지 않는다.

논리적 cache 파일 bytes와 실제 filesystem free bytes를 모두 기록한다. 열린 mmap이나 다른 작업의 파일 쓰기로 실제 디스크 반환 시점은 다를 수 있다. 따라서 pool이 닫힌 경계에서 정리하며, 논리 bytes 감소를 실제 사용 가능 공간 증가로 단정하지 않는다.

새 시험은 작은 가짜 state 파일만 사용한다. Linux 서버에서11개 시험을 모두 통과했고 실제 symlink를 외부로 따라가지 않는 사례도 확인했다. 이 시험은 실제 연구 궤적 캐시를 삭제하지 않았다.
