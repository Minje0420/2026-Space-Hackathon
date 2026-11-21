"""Runtime-only EMPTY metadata view; original arrays, bindings and scorer stay held.

Frozen empty generation stores dt1_s/dt2_s. The original pipeline expects
frame_times_s. Derive chronological observation times from those same rows,
without editing either the source metadata or the original EmptySplit class.
"""
from contextlib import contextmanager
import copy,math,threading
from types import MappingProxyType
import les_runtime as runtime
_LOCK=threading.Lock()

def need(ok,message):
 if not ok:raise RuntimeError(message)

@contextmanager
def empty_observation_times():
 """Enter around original execute, including protected journal-before-observe."""
 need(_LOCK.acquire(blocking=False),'Nested EMPTY timing contexts are forbidden')
 original=runtime.EmptySplit
 if original.__module__!='les_runtime'or original.__name__!='EmptySplit':
  _LOCK.release();raise RuntimeError('Expected the unchanged original EmptySplit binding')
 reports=[]
 class TimedEmptyView(original):
  def __init__(self,*args,**kwargs):
   super().__init__(*args,**kwargs)
   need(self.name in runtime.EMPTY_SPLITS,'Timing adapter is only for original registered EMPTY populations')
   binding=copy.deepcopy(self.binding);raw_meta=self.meta
   need(runtime.digest_json(raw_meta)==binding['sample_order_sha256'],'Original frozen EMPTY ordering differs')
   rows=[]
   for row in raw_meta:
    dt1,dt2=row.get('dt1_s'),row.get('dt2_s')
    need(type(dt1)in(int,float)and type(dt2)in(int,float)and math.isfinite(dt1)and math.isfinite(dt2)and dt1>0 and dt2>0,'Each frozen EMPTY interval must be finite and positive')
    times=(0.,float(dt1),float(dt1)+float(dt2));need(math.isfinite(times[2])and times[0]<times[1]<times[2],'Chronological EMPTY observation times required')
    if 'frame_times_s'in row:need(tuple(row['frame_times_s'])==times,'Existing explicit EMPTY times disagree with original intervals')
    derived=copy.deepcopy(row);derived['frame_times_s']=times;rows.append(MappingProxyType(derived))
   # Only the process-local view changes. Binding was built from raw metadata
   # by the original constructor; no identity or expected hash is refreshed.
   self.meta=tuple(rows)
   need(self.binding==binding and len(self.meta)==runtime.COUNTS[self.name],'EMPTY original binding/fullN changed')
   self.verify_held()
   reports.append({'split':self.name,'samples':len(self),'original_binding':binding,'original_sample_order_sha256':runtime.digest_json(raw_meta),'derivation':'frame_times_s=(0, original dt1_s, original dt1_s+original dt2_s)','original_metadata_mutated':False,'immutable_runtime_rows':True,'original_false_alarm_scorer':True})
 try:
  runtime.EmptySplit=TimedEmptyView
  yield reports
  need(runtime.EmptySplit is TimedEmptyView,'EMPTY timing adapter binding changed while active')
 finally:
  runtime.EmptySplit=original
  _LOCK.release()
