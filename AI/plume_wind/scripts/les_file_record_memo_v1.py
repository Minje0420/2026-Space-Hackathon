"""Exact immutable file-record reuse inside one original ByteSession.

Only actual request-held non-array files are eligible. No model, tensor,
prediction, verification result, role, score or selection result is cached.
"""
import copy,hashlib,inspect,json,os,sys,threading
from pathlib import Path
_LOCK=threading.Lock()

def need(ok,msg):
 if not ok:raise RuntimeError(msg)
def record(p):
 with Path(p).open('rb')as f:return{'sha256':hashlib.file_digest(f,'sha256').hexdigest(),'bytes':os.fstat(f.fileno()).st_size}

class FileRecordMemo:
 def __init__(self,project,authority,byte_session):
  self.project=Path(project).absolute();self.run=self.project.parent;self.authority=copy.deepcopy(authority);self.byte=byte_session
  self.owner=os.getpid();self.thread=threading.get_ident();self.entries={};self.calls=0;self.hits=0;self.first=0;self.end_checks=0;self.aliases=[];self.wrappers={};self.originals={};self.status='not_started';self.poison=None;self.restored=False;self.late=[]
 def identity(self,path):
  fd,sig,chain=self.byte.safe_open(path)
  try:return sig,chain,os.fstat(fd).st_uid
  finally:os.close(fd)
 def fail(self,msg):
  self.entries.clear();self.poison=msg;raise RuntimeError(msg)
 def state(self):
  need(self.owner==os.getpid()and self.thread==threading.get_ident()and self.status=='active'and self.poison is None,'Inactive/cross-process/thread/failed file memo')
  if self.identity(self.request)!=self.request_identity:self.fail('Actual request inode/mtime/ctime changed')
  if self.identity(Path(__file__).absolute())!=self.self_identity:self.fail('File-record memo source changed')
 def call(self,key,path):
  self.state();self.calls+=1;original=self.originals[key];raw=Path(os.path.abspath(os.fspath(path)))
  if '..'in Path(os.fspath(path)).parts or str(raw)not in self.held or raw.suffix in('.npy','.npz'):return original(path)
  if self.identity(self.function_sources[key])!=self.function_source_identities[key]:self.fail('Original file-record source changed')
  entrykey=(key,str(raw));entry=self.entries.get(entrykey);before=self.identity(raw)
  if entry is not None:
   if before!=entry['identity']:self.fail('Immutable file identity/bytes metadata changed')
   self.hits+=1;return dict(entry['value'])
  try:value=original(path)
  except BaseException:raise # Original failures never enter the memo.
  if not(isinstance(value,dict)and set(value)=={'sha256','bytes'}and type(value['bytes'])is int):self.fail('Original record API changed')
  if value['sha256']!=self.held[str(raw)]or before!=self.identity(raw)or value['bytes']!=before[0][2]:self.fail('FIRST original record differs from actual request or stable inode')
  self.entries[entrykey]={'path':str(raw),'identity':before,'value':dict(value)};self.first+=1;return dict(value)
 def _modules(self):
  for module in tuple(sys.modules.values()):
   if module is None:continue
   try:items=tuple(vars(module).items())
   except TypeError:continue
   yield module,items
 def __enter__(self):
  need(_LOCK.acquire(blocking=False),'Nested file-record memo is forbidden')
  try:
   need(self.byte.entered and self.byte.owner==self.owner,'Enter INSIDE the actual active original byte context')
   self.request=Path(self.authority['path']).absolute();need(self.request.is_relative_to(self.run/'control')and not self.request.is_symlink(),'Actual ordinary CONTROL request required')
   need(record(self.request)=={k:self.authority[k]for k in('sha256','bytes')},'Actual request changed');q=json.loads(self.request.read_text());need(q.get('approved')is True,'Only an actual approved request may declare immutable file records')
   self.held=dict(q.get('input_files',{}))
   for p,h in q.get('source_files',{}).items():need(p not in self.held,'Actual source/input roles must stay disjoint');self.held[p]=h
   own=Path(__file__).absolute();need(q.get('source_files',{}).get(str(own))==record(own)['sha256'],'Declare the exact file-record helper as an actual request SOURCE')
   need(all(Path(p).is_absolute()and Path(p).is_relative_to(self.run)for p in self.held),'Memo inputs must stay in the actual run')
   self.request_identity=self.identity(self.request);self.self_identity=self.identity(own)
   self.source_identities={p:self.identity(p)for p in q['source_files']}
   # Only these known exact file-record APIs. Alias scanning follows identity,
   # never arbitrary functions with a convenient name.
   candidates=[('les_runtime','file_record'),('plume_wind.detector','record'),('plume_wind.les_nets','record')]
   byte_hooks={id(h['wrapper']):h for h in self.byte.hooks if h['target'].kind=='record'}
   self.byte_originals={};self.byte_locations={}
   for module_name,attribute in candidates:
    module=sys.modules.get(module_name)
    if module is None:continue
    fn=getattr(module,attribute);key=id(fn)
    if key in self.originals:continue
    source=Path(inspect.getsourcefile(inspect.unwrap(fn))).absolute()
    if q.get('source_files',{}).get(str(source))!=record(source)['sha256']:continue
    self.originals[key]=fn
    hook=byte_hooks.get(key)
    if hook:
     self.byte_originals[key]=hook['original'];self.byte_locations[key]=(hook['target'].module,hook['target'].attribute)
    def wrapper(path,_key=key):return self.call(_key,path)
    self.wrappers[key]=wrapper
   # Include all six existing reviewed ByteSession record wrappers, whose
   # separate original FIRST/END checks retain their actual exact API values.
   for key,hook in byte_hooks.items():
    if key in self.originals:continue
    self.originals[key]=hook['wrapper'];self.byte_originals[key]=hook['original'];self.byte_locations[key]=(hook['target'].module,hook['target'].attribute)
    def wrapper(path,_key=key):return self.call(_key,path)
    self.wrappers[key]=wrapper
   self.function_sources={k:Path(inspect.getsourcefile(inspect.unwrap(fn))).absolute()for k,fn in self.originals.items()}
   self.function_source_identities={k:self.identity(p)for k,p in self.function_sources.items()}
   need(self.originals,'No actual held original record API loaded')
   for module,items in self._modules():
    if module is sys.modules.get(__name__):continue
    for name,value in items:
     key=id(value)
     if key not in self.originals or value is not self.originals[key]:continue
     if key in self.byte_locations:need((module,name)==self.byte_locations[key],'Preexisting original byte alias escape must fail; never normalize it')
     filename=getattr(module,'__file__',None)
     if filename and Path(filename).absolute().is_relative_to(self.run):self.aliases.append((module,name,key));setattr(module,name,self.wrappers[key])
   self.status='active';return self
  except BaseException:
   self.restore();_LOCK.release();raise
 def restore(self):
  original_positions={(id(m),n):k for m,n,k in self.aliases}
  for module,items in self._modules():
   if module is sys.modules.get(__name__):continue
   for name,value in items:
    for key,wrapper in self.wrappers.items():
     if value is not wrapper:continue
     initial=original_positions.get((id(module),name))==key
     replacement=self.originals[key]if initial else self.byte_originals.get(key,self.originals[key])
     if not initial:self.late.append(module.__name__+'.'+name)
     setattr(module,name,replacement)
  self.restored=True
 def __exit__(self,kind,error,tb):
  failure=None
  try:
   self.state()
   # Restore every own alias BEFORE original byte END and forced record reads.
   for m,n,key in self.aliases:need(getattr(m,n,None)is self.wrappers[key],'An original memo alias was overwritten')
   self.restore()
   for p,identity in self.source_identities.items():need(self.identity(p)==identity,'Declared immutable source changed during file-record reuse')
   for(key,path),entry in self.entries.items():
    need(self.identity(path)==entry['identity'],'Immutable cached path changed before END')
    value=self.originals[key](path)
    need(value==entry['value']and self.identity(path)==entry['identity'],'Forced ORIGINAL file-record END differs from FIRST')
    self.end_checks+=1
   need(self.identity(self.request)==self.request_identity and record(self.request)=={k:self.authority[k]for k in('sha256','bytes')},'Actual request changed during forced END')
   need(self.identity(Path(__file__).absolute())==self.self_identity,'File-record source changed during END')
   self.status='verified'if error is None else'verified_body_raised'
  except BaseException as exc:failure=exc;self.status='failed_preserved';self.poison=repr(exc)
  finally:self.restore();_LOCK.release()
  if failure is not None:raise failure
  return False
 def report(self):
  return{'schema':'plume_wind_actual_held_file_record_memo_v1','status':self.status,'pid':self.owner,'original_FIRST_checks':self.first,'forced_original_END_checks':self.end_checks,'hits':self.hits,'calls':self.calls,'cached_path_accessor_pairs':len(self.entries),'aliases_restored':self.restored,'restored_late_own_aliases':sorted(set(self.late)),'failure':self.poison,'raw_npy_npz_memoized':False,'model_tensor_prediction_score_role_or_verifier_result_cached':False,'actual_request_only':True,'source_changes_fail':True,'original_byte_END_still_mandatory':True}
