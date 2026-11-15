"""Additive future entry; original target main/argv performs all science."""
import argparse,hashlib,importlib,json,os,sys
from pathlib import Path
ROOT=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=ROOT/'plume_wind'
sys.path.insert(0,str(ROOT/'control'))
from readonly_input_verification_v1 import ImmutableVerificationSession,need,write
def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--target',required=True);ap.add_argument('--target-sha256',required=True);ap.add_argument('--verification-receipt',required=True);ap.add_argument('--raw-byte-manifest');ap.add_argument('--raw-byte-sha256');ap.add_argument('target_args',nargs=argparse.REMAINDER);a=ap.parse_args()
 target=Path(a.target).resolve();need(target.parent==P/'scripts'and target.suffix=='.py','Original target must be a project script');need(hashlib.sha256(target.read_bytes()).hexdigest()==a.target_sha256,'Original target source changed')
 args=a.target_args[1:]if a.target_args[:1]==['--']else a.target_args;oldargv=sys.argv;byte=None
 if a.raw_byte_manifest:
  path=Path(a.raw_byte_manifest);need(hashlib.sha256(path.read_bytes()).hexdigest()==a.raw_byte_sha256,'Byte manifest changed');manifest=json.loads(path.read_text())
  import les_eval_byte_guard_v1 as guard
  byte=guard.ByteSession(P,manifest['whitelist']);byte.__enter__()
 try:
  with ImmutableVerificationSession(P,Path(a.verification_receipt)):
   module=importlib.import_module(target.stem);need(Path(module.__file__).resolve()==target,'Original target module mismatch');sys.argv=[str(target),*args];module.main()
  need(hashlib.sha256(target.read_bytes()).hexdigest()==a.target_sha256,'Original target source changed at END')
 finally:
  sys.argv=oldargv
  if byte is not None:
   byte.__exit__(*sys.exc_info());write(Path(a.verification_receipt)/'BYTE_SESSION_END.json',byte.report())
if __name__=='__main__':main()
