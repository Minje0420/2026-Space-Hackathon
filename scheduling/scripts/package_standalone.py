"""Build a reproducible standalone ZIP inside this module; never package a venv."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.validation import file_hash


def build(output):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT / 'dist'):
        raise ValueError('ZIP destination must remain inside scheduling/dist')
    protected = json.loads((ROOT / 'protected_hashes.json').read_text(encoding='utf-8'))
    for name, digest in protected.items():
        if file_hash(ROOT / name.replace('\\', '/')) != digest:
            raise ValueError(f'Protected starter file changed: {name}')
    paths = []
    for path in ROOT.rglob('*'):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if any(part in {'.venv', '.venv_ortools', '__pycache__', 'dist', '.git',
                        '.pytest_cache', '.pip_cache', '.tmp', '.tmp_inherited'} for part in rel.parts):
            continue
        # Preserve comparison evidence, not local CLI/test runs or extractions.
        if rel.parts[0] == 'outputs' and (len(rel.parts) < 3 or rel.parts[1] not in {
                'analysis', 'analysis_final', 'analysis_feedback', 'feedback_independent'}):
            continue
        if path.suffix in {'.pyc', '.pyo'}:
            continue
        paths.append((rel.as_posix(), path))
    content = {name: file_hash(path) for name, path in sorted(paths)}
    manifest = {
        'schema_version': '1.1.0',
        'archive_root': 'scheduling/',
        'runtime': 'Python >=3.11 standard library only',
        'files_sha256': content,
        'note': 'Source integrity only; scheduling candidates still need power/attitude verification.',
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, path in sorted(paths):
            info = zipfile.ZipInfo('scheduling/' + name, date_time=(2026, 11, 12, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
        info = zipfile.ZipInfo('scheduling/PACKAGE_MANIFEST.json', date_time=(2026, 11, 12, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        archive.writestr(info, json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(output.suffix + '.sha256').write_text(digest + '  ' + output.name + '\n', encoding='utf-8')
    print(json.dumps({'zip': str(output.relative_to(ROOT)), 'sha256': digest, 'files': len(paths) + 1}))
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'dist/scheduling_scheduler_v1.1.0.zip')
    build(parser.parse_args().output)
