from pathlib import Path
import hashlib, json, math, os, subprocess, sys

ROOT=Path(__file__).resolve().parents[1]

class IntegrationError(ValueError):
    def __init__(self,code,message):
        super().__init__(message)
        self.code=code

def require(condition,code,message):
    if not condition: raise IntegrationError(code,message)

def read(path):
    with Path(path).open(encoding='utf-8-sig') as f:
        return json.load(f,parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Non-finite JSON: '+value)))

def write(path,value):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def sha256(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def fresh(path):
    path=Path(path).resolve()
    require(not path.exists(),'OUTPUT_EXISTS',f'새 결과 경로를 지정하세요: {path}')
    return path

def run(command,cwd,timeout=3600):
    runtime=ROOT/'.runtime'
    for name in ('tmp','cache'): (runtime/name).mkdir(parents=True,exist_ok=True)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',OPENBLAS_NUM_THREADS='1',
             TEMP=str(runtime/'tmp'),TMP=str(runtime/'tmp'),XDG_CACHE_HOME=str(runtime/'cache'))
    try:
        p=subprocess.run(command,cwd=cwd,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout,shell=False)
    except subprocess.TimeoutExpired as e:
        raise IntegrationError('TIMEOUT',f'실행 제한 {timeout}초를 초과했습니다: {command}') from e
    except OSError as e:
        raise IntegrationError('PROCESS_FAILED',str(e)) from e
    return {'command':list(map(str,command)),'cwd':str(cwd),'returncode':p.returncode,'stdout':p.stdout,'stderr':p.stderr}

def python_for(module,python_map=None):
    mapping=read(python_map) if python_map else {}
    return mapping.get(module) or sys.executable

def finite(value,name):
    require(isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value),'BAD_GEOMETRY',f'{name}은 유한한 수여야 합니다.')
    return float(value)
