"""Extract a distribution inside outputs/ and test it without sibling imports."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def verify(archive_path, output):
    archive_path, output = Path(archive_path).resolve(), Path(output).resolve()
    if not archive_path.is_relative_to(ROOT / 'dist') or not output.is_relative_to(ROOT / 'outputs'):
        raise ValueError('Archive must be in scheduling/dist; extraction must be in scheduling/outputs')
    if output.exists():
        raise ValueError('Use a new extraction directory')
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Duplicate archive paths')
        for name in names:
            relative = PurePosixPath(name)
            if (relative.is_absolute() or '..' in relative.parts or '\\' in name
                    or relative.parts[0] != 'scheduling'):
                raise ValueError(f'Unsafe archive path: {name}')
        manifest = json.loads(archive.read('scheduling/PACKAGE_MANIFEST.json'))
        for name, digest in manifest['files_sha256'].items():
            if hashlib.sha256(archive.read('scheduling/' + name)).hexdigest() != digest:
                raise ValueError(f'Archive manifest hash mismatch: {name}')
        archive.extractall(output)
    extracted = output / 'scheduling'
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    env['PYTHONNOUSERSITE'] = '1'
    commands = [
        ['-m', 'unittest', 'discover', '-s', 'tests', '-v'],
        ['run.py', '--mode', 'fixture', '--output', 'outputs/zip_fixture'],
        ['run.py', '--mode', 'model', '--output', 'outputs/zip_example'],
    ]
    suite = json.loads((extracted / 'synthetic/suite.json').read_text(encoding='utf-8'))
    for case in suite['cases']:
        commands.append(['run.py', '--mode', 'model', '--input', 'synthetic/' + case['request'],
                         '--output', 'outputs/zip_' + case['name']])
    commands.append(['scripts/compare.py', '--output', 'outputs/zip_comparison', '--repeats', '1'])
    evidence = []
    for command in commands:
        process = subprocess.run([sys.executable, '-X', 'utf8', *command], cwd=extracted,
                                 env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
        evidence.append({'command': [sys.executable, '-X', 'utf8', *command],
                         'exit_code': process.returncode, 'stdout': process.stdout, 'stderr': process.stderr})
        if process.returncode:
            raise RuntimeError(json.dumps(evidence[-1], ensure_ascii=False))
    report = {'archive': str(archive_path.relative_to(ROOT)),
              'sha256': hashlib.sha256(archive_path.read_bytes()).hexdigest(),
              'manifest_files_verified': len(manifest['files_sha256']),
              'cwd': str(extracted), 'passed': True, 'commands': evidence,
              'scope': 'Standalone extraction, original example, every synthetic CLI, tests and comparison; physical flight validity unassessed.'}
    (output / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'passed': True, 'commands': len(evidence),
                      'report': str((output / 'verification.json').relative_to(ROOT))}))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=ROOT / 'dist/scheduling_scheduler_v1.1.0.zip')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/distribution_check')
    args = parser.parse_args()
    verify(args.archive, args.output)
