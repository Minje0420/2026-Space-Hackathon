"""Strict provenance and small standalone validation artifacts."""
import csv
import hashlib
import json
from pathlib import Path
from _interface.validation import load_json


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def write_csv(path, rows, columns=None):
    rows = list(rows)
    columns = columns or (list(rows[0]) if rows else [])
    with Path(path).open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def reference(base, ref):
    """Resolve and hash-check a file; optional source_run_id names its producer.

    When provided, source_run_id must match the referenced JSON's run_id,
    rather than the enclosing external-validation case's separate run_id.
    References without source_run_id retain the existing hash-only behavior.
    """
    path = (Path(base).resolve().parent / ref['path']).resolve()
    if not ref.get('sha256') or digest(path) != ref['sha256']:
        raise ValueError('Referenced input SHA256 missing/mismatched: '+str(path))
    if 'source_run_id' in ref:
        source_id = ref['source_run_id']
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError('Referenced source_run_id must be a nonempty string: '+str(path))
        target = load_json(path)
        target_id = target.get('run_id') if isinstance(target, dict) else None
        if not isinstance(target_id, str) or not target_id.strip():
            raise ValueError('Referenced source_run_id requires a target JSON with a nonempty run_id: '+str(path))
        if source_id != target_id:
            raise ValueError(f'Referenced source_run_id mismatch: declared {source_id!r}, target run_id {target_id!r}: {path}')
    return path


def artifacts(root):
    root = Path(root)
    return [{'path': p.relative_to(root).as_posix(), 'sha256': digest(p)}
            for p in sorted(root.rglob('*')) if p.is_file() and p.name != 'validation_summary.json']
