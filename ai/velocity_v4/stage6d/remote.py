import sys,subprocess,base64,io,tarfile
from pathlib import Path
LOCAL=Path(__file__).resolve().parent
REMOTE='/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4/stage6d'
def run(code):return subprocess.run(['C:/Windows/System32/OpenSSH/ssh.exe','-o','BatchMode=yes','-o','ClearAllForwardings=yes','7970X','python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
if sys.argv[1]=='put':
 code='import pathlib,base64\n'
 for rel in sys.argv[2:]:
  p=(LOCAL/rel).resolve();assert p.is_relative_to(LOCAL);dest=REMOTE+'/'+p.relative_to(LOCAL).as_posix()
  code+=f'p=pathlib.Path({dest!r});p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode({base64.b64encode(p.read_bytes()).decode()!r}))\n'
 r=run(code);sys.stdout.buffer.write(r.stdout);sys.stderr.buffer.write(r.stderr);sys.exit(r.returncode)
elif sys.argv[1]=='sync':
 code=f'''import pathlib,tarfile,sys
r=pathlib.Path({REMOTE!r})
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz') as t:
 for p in sorted(r.rglob('*')):
  if p.is_file() and p.suffix in ('.json','.jsonl','.csv','.md','.log'):
   t.add(p,arcname=p.relative_to(r),recursive=False)
'''
 r=run(code)
 if r.returncode:sys.stderr.buffer.write(r.stderr);sys.exit(r.returncode)
 with tarfile.open(fileobj=io.BytesIO(r.stdout),mode='r:gz') as t:
  for m in t:
   p=(LOCAL/m.name).resolve();assert p.is_relative_to(LOCAL) and m.isfile();p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(t.extractfile(m).read())
 print('Returned stage6d text artifacts:',len(r.stdout),'compressed bytes')
