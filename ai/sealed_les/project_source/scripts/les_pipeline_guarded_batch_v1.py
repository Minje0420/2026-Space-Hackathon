"""Candidate explicit byte-guard entry; ordinary batch main performs all science."""
import argparse
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les')
sys.path.insert(0, str(ROOT/'control'))
import les_eval_byte_guard_v1 as guard

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--byte-guard-go', required=True); parser.add_argument('--byte-guard-sha256', required=True)
    parser.add_argument('batch_args', nargs=argparse.REMAINDER); args = parser.parse_args(argv)
    batch_args = args.batch_args[1:] if args.batch_args[:1] == ['--'] else args.batch_args
    authority = guard.validate_go(args.byte_guard_go, args.byte_guard_sha256)
    guard.need(batch_args == authority['original_batch_argv'], 'Exact reviewed original batch arguments required')
    receipt = ROOT/authority['receipt_directory']
    guard.need(receipt.parent == ROOT/'control' and not receipt.exists(), 'Fresh independent byte-guard receipt required')
    receipt.mkdir(); guard.new_json(receipt/'START.json', {'pid':os.getpid(), 'GO_sha256':args.byte_guard_sha256,
                    'original_batch_argv':batch_args, 'kind':'explicit original nonprotected batch wrapper'})
    session = None
    try:
        session = guard.ByteSession(guard.PROJECT, authority['whitelist'])
        with session:
            # fixed_targets already loaded this original module before hooks.
            original_batch = sys.modules['les_pipeline_batch']
            original_batch.main(batch_args)
        guard.validate_go(args.byte_guard_go, args.byte_guard_sha256)
        guard.need(session.status == 'verified' and session.restored, 'Full original END/FD checks required')
        guard.new_json(receipt/'END_VERIFIED.json', {'status':'complete', 'GO_sha256':args.byte_guard_sha256,
                       'byte_session':session.report(), 'training_or_protected_inference':False})
    except BaseException as exc:
        guard.new_json(receipt/'FAILED_PRESERVED.json', {'error':repr(exc), 'traceback':traceback.format_exc(),
                       'byte_session':session.report() if session is not None else {'status':'constructor_failed'},
                       'automatic_retry':False})
        raise

if __name__ == '__main__': main()
