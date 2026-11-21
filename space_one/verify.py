"""Check the source and small fixtures distributed together in SPACE_ONE."""

import hashlib
from pathlib import PurePosixPath

from .common import ROOT, read, require


def verified_path(name):
    relative = PurePosixPath(name)
    require(not relative.is_absolute() and '\\' not in name and
            all(part not in ('', '.', '..') for part in name.split('/')),
            'MANIFEST_PATH', f'배포 목록의 경로가 잘못됐습니다: {name}')
    path = (ROOT / relative).resolve()
    require(path.is_relative_to(ROOT), 'MANIFEST_PATH', f'배포 경로가 프로젝트 밖을 가리킵니다: {name}')
    return path


def blob_sha(path):
    with path.open('rb') as content:
        digest = hashlib.sha1(f'blob {path.stat().st_size}\0'.encode())
        for block in iter(lambda: content.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def verify():
    manifest = read(ROOT / 'provenance/SPACE_ONE_MANIFEST.json')
    require(manifest.get('schema') == 'space_one_source_release_v1', 'MANIFEST_SCHEMA', 'SPACE_ONE 배포 목록이 필요합니다.')
    files = manifest['files']
    require(isinstance(files, dict) and bool(files), 'MANIFEST_SCHEMA', '배포 목록에 파일이 없습니다.')
    failures = []
    for name, expected in files.items():
        path = verified_path(name)
        if not path.is_file():
            failures.append({'path': name, 'reason': 'missing'})
        elif blob_sha(path) != expected:
            failures.append({'path': name, 'reason': 'changed'})
    return {'passed': not failures, 'files_checked': len(files),
            'upstream_snapshots': manifest['upstream_snapshots'], 'failures': failures}
