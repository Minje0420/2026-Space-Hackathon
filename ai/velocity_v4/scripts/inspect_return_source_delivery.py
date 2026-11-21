"""Metadata-only inventory of actual native sources selected for the final return."""
from pathlib import Path
import hashlib, json, runpy, time

root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4').resolve()
assert root.name == '20261116_plume_wind_velocity_v4'
package = runpy.run_path(str(root / 'package_final_return.py'), run_name='v4_delivery_inventory')
plan = json.loads((root / 'control/FINAL_PLAN.json').read_text())
binary = set(plan['checkpoint_paths']) | {'example/complete_25m_example.npz'}
selected = package['select'](root, binary)
names = {p.relative_to(root).as_posix() for p in selected}
native = root / 'les/native_diag_prototype'
sources = sorted(p.relative_to(root).as_posix() for p in native.rglob('*')
                 if p.is_file() and p.suffix.lower() in {'.cu', '.cxx', '.cpp', '.diff'})
assert sources and set(sources).issubset(names)
assert not any(Path(name).suffix.lower() in {'.o', '.a', '.so', '.f32', '.npy', '.nc', '.zip'} for name in names)
assert all(Path(name).suffix.lower() not in {'.npz', '.pt'} or name in binary for name in names)
assert all(p.resolve().is_relative_to(root) for p in selected)
proof = {'time_unix': time.time(), 'source_delivery_inventory_passed': True,
    'selected_files': len(selected), 'selected_bytes': sum(p.stat().st_size for p in selected),
    'native_source_files_selected': sources, 'forbidden_array_or_binary_files_selected': [],
    'binary_present': sorted(names & binary), 'metadata_only_no_array_or_weight_payload_reads': True,
    'scientific_or_delivery_complete': False,
    'package_source_sha256': hashlib.sha256((root / 'package_final_return.py').read_bytes()).hexdigest()}
target = root / 'control/RETURN_SOURCE_DELIVERY_INVENTORY.json'
assert not target.exists()
target.write_text(json.dumps(proof, indent=2) + '\n')
print(json.dumps(proof))
