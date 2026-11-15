"""Preserve scientific bytes in private, verifiable NEW-study raw archives.

Pack and verification are streaming. Every regular source file is represented
by its original relative path, byte count and SHA256 in the final tar member.
The manifest excludes itself and the archive, avoiding circular hashes. A
separate descriptor binds the archive bytes. Selected extraction creates a
fresh directory and never rewrites the scientific originals.
"""
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
import argparse, gzip, hashlib, io, json, os, tarfile, time

MANIFEST = '__RAW_ARCHIVE_MANIFEST__.json'

def sha(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(8 << 20), b''):
            value.update(block)
    return value.hexdigest()

def safe_relative(name):
    path = PurePosixPath(name)
    if (not name or '\\' in name or ':' in name or path.is_absolute() or
            any(part in ('', '.', '..') for part in path.parts) or str(path) != name):
        raise ValueError('Unsafe raw member path: ' + name)
    return path

def owned(root, path):
    root, path = Path(root).resolve(), Path(path).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ValueError('Only a descendant of this NEW-study root is writable')
    return path

class HashReader:
    def __init__(self, stream):
        self.stream, self.value, self.size = stream, hashlib.sha256(), 0
    def read(self, count=-1):
        data = self.stream.read(count)
        self.value.update(data)
        self.size += len(data)
        return data

def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')

def pack(root, files, archive, descriptor, *, scope):
    root = Path(root).resolve()
    archive, descriptor = owned(root, archive), owned(root, descriptor)
    if archive.exists() or descriptor.exists():
        raise FileExistsError('Use a new raw archive and descriptor')
    sources = sorted({Path(path).resolve() for path in files})
    names = []
    for source in sources:
        if not source.is_relative_to(root) or source.is_symlink() or not source.is_file():
            raise ValueError('Only existing regular files under the NEW study may be archived')
        name = source.relative_to(root).as_posix()
        safe_relative(name)
        if name == MANIFEST or source in [archive, descriptor]:
            raise ValueError('Archive self-inclusion')
        names.append(name)
    if not sources:
        raise ValueError('Empty scientific raw source set')
    archive.parent.mkdir(parents=True, exist_ok=True)
    descriptor.parent.mkdir(parents=True, exist_ok=True)
    rows, started = [], time.monotonic()
    with archive.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=3, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode='w|', format=tarfile.PAX_FORMAT) as handle:
                for index, (source, name) in enumerate(zip(sources, names), 1):
                    before = source.stat()
                    with source.open('rb') as stream:
                        hashing = HashReader(stream)
                        info = handle.gettarinfo(str(source), arcname=name)
                        if not info.isfile():
                            raise ValueError('Non-regular raw source')
                        handle.addfile(info, hashing)
                    after = source.stat()
                    if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                        raise RuntimeError('Raw source changed while archiving: ' + name)
                    if hashing.size != before.st_size:
                        raise RuntimeError('Incomplete raw member')
                    rows.append({'path': name, 'bytes': hashing.size, 'sha256': hashing.value.hexdigest()})
                    if index % 10000 == 0:
                        print(json.dumps({'packed_files': index, 'total_files': len(sources),
                                          'elapsed_s': time.monotonic() - started}), flush=True)
                manifest = {'raw_archive_schema_version': '1.0', 'scope': scope,
                            'created_at_utc': datetime.now(timezone.utc).isoformat(), 'files': rows,
                            'self_hash_policy': 'Manifest and archive excluded from member list; external descriptor binds both.'}
                data = (json.dumps(manifest, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
                info = tarfile.TarInfo(MANIFEST)
                info.size = len(data)
                handle.addfile(info, io.BytesIO(data))
    manifest_copy = descriptor.with_suffix('.manifest.json.gz')
    if manifest_copy.exists():
        raise FileExistsError('Use a new sidecar manifest')
    with manifest_copy.open('xb') as raw:
        with gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=3, mtime=0) as compressed:
            compressed.write(data)
    result = {'status': 'packed', 'raw_archive_schema_version': '1.0', 'scope': scope,
              'archive': archive.relative_to(root).as_posix(), 'sha256': sha(archive),
              'archive_bytes': archive.stat().st_size, 'raw_files': len(rows),
              'uncompressed_member_bytes': sum(row['bytes'] for row in rows),
              'manifest_member': MANIFEST, 'manifest_bytes_sha256': hashlib.sha256(data).hexdigest(),
              'manifest_gzip': manifest_copy.relative_to(root).as_posix(),
              'manifest_gzip_sha256': sha(manifest_copy), 'elapsed_s': time.monotonic() - started}
    write_json(descriptor, result)
    return result

def verify(root, descriptor, *, output=None, extract=None, prefixes=()):
    root, descriptor = Path(root).resolve(), Path(descriptor).resolve()
    if not descriptor.is_relative_to(root):
        raise ValueError('Use a NEW-study descriptor')
    specification = json.loads(descriptor.read_text(encoding='utf-8-sig'))
    archive = owned(root, root / specification['archive'])
    manifest_copy = owned(root, root / specification['manifest_gzip'])
    if sha(archive) != specification['sha256'] or sha(manifest_copy) != specification['manifest_gzip_sha256']:
        raise ValueError('Raw archive or sidecar transfer SHA mismatch')
    with gzip.open(manifest_copy, 'rb') as stream:
        manifest_bytes = stream.read()
    if hashlib.sha256(manifest_bytes).hexdigest() != specification['manifest_bytes_sha256']:
        raise ValueError('Raw manifest bytes SHA mismatch')
    manifest = json.loads(manifest_bytes)
    expected = {}
    for row in manifest['files']:
        safe_relative(row['path'])
        if row['path'] in expected or row['path'] == MANIFEST:
            raise ValueError('Duplicate or reserved raw manifest member')
        expected[row['path']] = row
    destination = None
    if extract is not None:
        destination = owned(root, extract)
        if destination.exists():
            raise FileExistsError('Extract into a fresh directory')
        destination.mkdir(parents=True)
    for prefix in prefixes:
        safe_relative(prefix.rstrip('/'))
    seen, extracted, seen_manifest, started = set(), 0, False, time.monotonic()
    with tarfile.open(archive, 'r|gz') as handle:
        for member in handle:
            safe_relative(member.name)
            if not member.isfile():
                raise ValueError('Raw archives permit only regular files')
            stream = handle.extractfile(member)
            if member.name == MANIFEST:
                if seen_manifest or stream.read() != manifest_bytes:
                    raise ValueError('Internal raw manifest differs')
                seen_manifest = True
                continue
            if member.name in seen or member.name not in expected:
                raise ValueError('Duplicate or unlisted raw member: ' + member.name)
            row = expected[member.name]
            if member.size != row['bytes']:
                raise ValueError('Raw member size mismatch: ' + member.name)
            should_extract = destination is not None and (not prefixes or any(
                member.name == prefix.rstrip('/') or member.name.startswith(prefix.rstrip('/') + '/') for prefix in prefixes))
            target, output_stream = None, None
            if should_extract:
                target = owned(destination, destination / member.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                output_stream = target.open('xb')
            value, count = hashlib.sha256(), 0
            try:
                for block in iter(lambda: stream.read(8 << 20), b''):
                    value.update(block); count += len(block)
                    if output_stream is not None:
                        output_stream.write(block)
            finally:
                if output_stream is not None:
                    output_stream.close()
            if count != row['bytes'] or value.hexdigest() != row['sha256']:
                raise ValueError('Raw member byte SHA mismatch: ' + member.name)
            seen.add(member.name)
            if should_extract:
                extracted += 1
            if len(seen) % 10000 == 0:
                print(json.dumps({'verified_members': len(seen), 'total_members': len(expected),
                                  'elapsed_s': time.monotonic() - started}), flush=True)
    if seen != set(expected) or not seen_manifest:
        raise ValueError('Missing raw member or internal manifest')
    if sha(archive) != specification['sha256']:
        raise ValueError('Raw archive changed during verification')
    result = {'status': 'passed', 'raw_archive_schema_version': '1.0',
              'storage': 'verified_archive_members', 'scope': manifest['scope'],
              'archive': specification['archive'], 'archive_sha256': specification['sha256'],
              'descriptor': descriptor.relative_to(root).as_posix(), 'descriptor_sha256': sha(descriptor),
              'manifest_gzip': specification['manifest_gzip'],
              'manifest_bytes_sha256': specification['manifest_bytes_sha256'],
              'verified_members': len(seen), 'verified_uncompressed_bytes': sum(row['bytes'] for row in expected.values()),
              'extracted_members': extracted, 'extraction_output': str(destination) if destination else None,
              'elapsed_s': time.monotonic() - started,
              'interpretation': 'Every original member streamed and hashed; an archived path is not asserted to be an extracted file.'}
    if output is not None:
        receipt = owned(root, output)
        if receipt.exists():
            raise FileExistsError('Use a new raw verification receipt')
        write_json(receipt, result)
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    packing = commands.add_parser('pack')
    packing.add_argument('--plan', required=True)
    checking = commands.add_parser('verify')
    checking.add_argument('--descriptor', required=True)
    checking.add_argument('--output', required=True)
    checking.add_argument('--extract')
    checking.add_argument('--prefix', action='append', default=[])
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if args.command == 'pack':
        plan_path = Path(args.plan).resolve()
        plan = json.loads(plan_path.read_text(encoding='utf-8-sig'))
        files = [owned(root, root / name) for name in plan.get('files', [])]
        for name in plan.get('folders', []):
            folder = owned(root, root / name)
            files.extend(p for p in folder.rglob('*') if p.is_file())
        result = pack(root, files, root / plan['archive'], root / plan['descriptor'], scope=plan['scope'])
    else:
        result = verify(root, args.descriptor, output=args.output, extract=args.extract, prefixes=args.prefix)
    print(json.dumps(result, ensure_ascii=False))

if __name__ == '__main__':
    main()
