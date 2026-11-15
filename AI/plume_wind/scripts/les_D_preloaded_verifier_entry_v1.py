"""Same original entry/arguments; import D loader definitions before byte hooks."""
import hashlib, importlib, sys
from pathlib import Path

R = Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les')
P = R/'plume_wind'
sys.path[:0] = [str(P/'src'), str(P/'scripts'), str(R/'control')]
PINS = {
 P/'src/plume_wind/les_raft.py': 'f1b536ca30845c61d91ee96a627bdab9af91993cf6c4b6ae8aebd30be8f3f7af',
 P/'src/plume_wind/les_nets.py': 'd65e38bca9aa8db87913a2c6e19aa55472f623ca85d688a950ab7d2ba100f564',
 P/'scripts/les_immutable_verifier_entry_v1.py': '4971df1fc06b709115e6e8537413e7ca2c78684bf20aa6db88f1509568860d98',
 R/'control/readonly_input_verification_v1.py': 'b7de8ff976c668ce9ca61cb85cde02c102c39af445754c87f803a7bce5c66c82',
 R/'control/les_eval_byte_guard_v1.py': '43df42645a4eae055848c122ca37ee3f8de1ef7067e153dbb1afc2af9bf0ee2f',
 R/'control/M3_PRIMARY7_BYTE_CAL66_REPLAY_ROOT_GO_v1.json': '5c279dae778016a077eb5caded63f71f42b39eacea5eb7af9f35a5390955fb6b',
 R/'control/VERIFIER_CAL300_PARITY_actual_v1/PARITY_VERIFIED.json': '501585c74c5cd0449dd302dd1af2d8e3826499f794d467501830095e41d496dd',
}


def check():
 for path, expected in PINS.items():
  if path.is_symlink() or path.resolve()!=path or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
   raise RuntimeError('Immutable original D entry dependency changed: '+str(path))


def main():
 check()
 # Definition imports only: no model construction, weights, arrays or forward.
 for name, relative in [('plume_wind.les_nets','src/plume_wind/les_nets.py'),
                        ('plume_wind.les_raft','src/plume_wind/les_raft.py')]:
  module=importlib.import_module(name)
  if Path(module.__file__).resolve()!=P/relative:
   raise RuntimeError('Original D loader path mismatch')
 original=importlib.import_module('les_immutable_verifier_entry_v1')
 try:
  original.main()
 finally:
  check()


if __name__=='__main__':main()
