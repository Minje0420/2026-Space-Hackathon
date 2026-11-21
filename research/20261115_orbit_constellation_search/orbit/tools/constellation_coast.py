"""Actual no-thrust GMAT decay grid, with physical nominal/worst25-year censoring."""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constellation_gmat as g
import numpy as np


def _sha_decompressed(path):
    digest = hashlib.sha256()
    with gzip.open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(4*1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def compress_native(root, meta, completion):
    """Lossless new-root-only compression after actual GMAT exits and parsing passes."""
    root = Path(root).resolve()
    output = Path(meta['script_path']).parent
    records = []
    expected = {item['path']: item['sha256'] for item in completion['raw_outputs']}
    for raw_path in meta['native_reports'].values():
        raw = Path(raw_path).resolve()
        if not raw.is_relative_to(root) or raw.is_symlink():
            raise ValueError('Only regular reports under the new root can be compressed')
        wanted = expected[raw.relative_to(output).as_posix()]
        if g.sha256(raw) != wanted:
            raise ValueError('Native report changed after parsing')
        archive = raw.with_suffix(raw.suffix+'.gz')
        if archive.exists():
            raise FileExistsError('Preserve existing compressed raw output')
        with raw.open('rb') as source, archive.open('xb') as target:
            with gzip.GzipFile(filename=raw.name, fileobj=target, mode='wb', compresslevel=1, mtime=0) as zipped:
                for block in iter(lambda: source.read(4*1024*1024), b''):
                    zipped.write(block)
        if _sha_decompressed(archive) != wanted:
            raise ValueError('Lossless compressed-byte verification failed')
        records.append({'raw_path':raw.name,'raw_size_bytes':raw.stat().st_size,'raw_sha256':wanted,
                        'gzip_path':archive.name,'gzip_size_bytes':archive.stat().st_size,'gzip_sha256':g.sha256(archive),
                        'member':raw.name,'extract_command':'gzip -dk -- '+archive.name,
                        'parser':'constellation_gmat._read_text accepts either original path or its .gz companion'})
        raw.unlink()
    manifest = {'status':'passed','lossless':True,'scope':'Only completed reports created under this new root; original bytes are exactly recoverable.',
                'files':records}
    g.save_json(output/'RAW_COMPRESSION.json',manifest)
    return manifest


def _coast_job(job):
    root = Path(job['root'])
    g.configure_environment(root)
    folder = Path(job['folder'])
    marker = folder.parent/'COAST_COMPLETED.json'
    if marker.exists():
        saved = json.loads(marker.read_text())
        if saved['job_hash'] != g.canonical(job):
            raise ValueError('Changed coast request; do not relabel old output')
        for entry in saved['artifacts']:
            if g.sha256(folder.parent/entry['path']) != entry['sha256']:
                raise ValueError('Changed completed coast artifact')
        return saved
    mission = deepcopy(job['mission'])
    sat = next(x for x in mission['satellites'] if x['satellite_id']==job['satellite_id'])
    mission['satellites'] = [sat]
    mission['duration_s'] = job['duration_s']
    sid = sat['satellite_id']
    states = {sid:job['initial_states'][sid]}
    source_before = {'constellation_gmat.py':g.sha256(Path(g.__file__)), 'constellation_coast.py':g.sha256(__file__)}
    meta, reports, _, result = g.run_case(root, mission, states, folder, output_mode='daily_terminal',
                                         stop_mode='reentry', native_dense_days=365,
                                         area_m2=job['area_m2'],flux_sfu=job['flux_sfu'], timeout_s=172800,
                                         parent={'scope':'Satellitewise subdivision of a three-satellite design; no satellite was added or removed from headline comparisons.',
                                                 'design_path':job['design_path'],'design_sha256':job['design_sha256']})
    t, y = reports[sid]
    terminal = np.loadtxt(meta['terminal_reports'][sid]['path'],skiprows=1)
    native_120 = float(terminal[7])
    if source_before != {'constellation_gmat.py':g.sha256(Path(g.__file__)), 'constellation_coast.py':g.sha256(__file__)}:
        raise ValueError('Coast implementation changed while the external run was active')
    reached = abs(native_120-120.)<=.001
    full_life = job['calendar_year_limit']==25
    if full_life:
        life_status = 'reentered_120km' if reached else 'censored_at_25_calendar_years'
        guard25 = reached
        guard5 = reached and float(t[-1])<=job['five_year_s']
    else:
        life_status = 'reentered_120km' if reached else 'one_year_sensitivity_only'
        guard25 = True if reached else None
        guard5 = True if reached else None
    compression = compress_native(root,meta,result)
    output = {'status':'passed','case_id':result['case_id'],'run_id':result['run_id'],'job_hash':g.canonical(job),
              'design':job['design'],'class':job['class'],'satellite_id':sid,'area_m2':job['area_m2'],'flux_sfu':job['flux_sfu'],
              'role':job['role'],'elapsed_s':float(t[-1]),'elapsed_years_365_2425':float(t[-1]/(365.2425*g.DAY)),
              'initial_epoch_utc':mission['epoch_utc'],'terminal_epoch_utc':g.add_elapsed_epoch(mission['epoch_utc'],t[-1]),
              'native_terminal_geodetic_altitude_km':native_120,'lifetime_status':life_status,
              'lifetime_guard_25y':guard25,'secondary_5y_comparison':guard5,
              'benchmark_scope':'5and25years are modeled comparison benchmarks, not legal/disposal-compliance certification.',
              'end_state_scope':'Representative selected operating state with no thrust; not a propagated five-year maintained terminal state.',
              'native_first_year_raw':compression['files'],
              'case_completed_path':str((folder/'CASE_COMPLETED.json').relative_to(folder.parent)),
              'source_hashes':source_before,
              'artifacts':[]}
    for path in sorted(folder.rglob('*')):
        if path.is_file():output['artifacts'].append({'path':path.relative_to(folder.parent).as_posix(),'sha256':g.sha256(path)})
    g.save_json(marker,output)
    return output


def _identity(pid):
    try:
        fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
        return {'state':fields[0],'start_tick':fields[19]}
    except OSError:return None


def run(root, label='original', request_path=None, workers=8):
    root=g.verify_gates(root);g.configure_environment(root)
    if not re.fullmatch(r'[A-Za-z0-9_-]+',label):raise ValueError('Unsafe design label')
    if request_path:
        request_path=Path(request_path).resolve();design=json.loads(request_path.read_text())
        request=design.get('request',design);mission=deepcopy(request['mission']);states=deepcopy(design.get('initial_states',request.get('initial_states')))
        if states is None:raise ValueError('Explicit Cartesian initial states are required')
        cls=design.get('class','B')
    else:
        request,states=g.original_request(root,365);mission=deepcopy(request['mission']);cls='A'
    if len(mission['satellites'])!=3:raise ValueError('This upkeep grid requires three satellites')
    if len({s['inclination_deg'] for s in mission['satellites']})!=1:raise ValueError('Adoptable designs must share one inclination')
    epoch=g.Time(mission['epoch_utc'],scale='utc');dt=epoch.utc.datetime
    if dt.year!=2025 or dt.month!=1 or dt.day!=1:raise ValueError('Upkeep begins at the selected Jan1,2025 state')
    long_stop=g.Time(dt.replace(year=2050),scale='utc');five_stop=g.Time(dt.replace(year=2030),scale='utc')
    limit25=float((long_stop.tai-epoch.tai).to_value('sec'));limit5=float((five_stop.tai-epoch.tai).to_value('sec'))
    base=root/'stage3'/label;base.mkdir(parents=True,exist_ok=True)
    design_record={'design':label,'class':cls,'mission':mission,'initial_states':states,
                   'main_definitions_sha256':g.sha256(root/'control/CONSTELLATION_DEFINITIONS.json'),
                   'upkeep_method_sha256':g.sha256(root/'control/UPKEEP_METHOD.json')}
    design_path=base/'DESIGN.json'
    if design_path.exists():
        if g.canonical(json.loads(design_path.read_text()))!=g.canonical(design_record):raise ValueError('Changed existing design')
    else:g.save_json(design_path,design_record)
    lock=base/'COAST_CONTROLLER.lock'
    if lock.exists():
        old=json.loads(lock.read_text());current=_identity(old['pid'])
        if current and current['state']!='Z' and current['start_tick']==old['start_tick']:raise RuntimeError('Coast controller is still live')
        lock.rename(base/('COAST_CONTROLLER.stale.'+str(time.time_ns())+'.json'))
    identity=_identity(os.getpid())
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644),'w') as stream:
        json.dump({'pid':os.getpid(),'start_tick':identity['start_tick'] if identity else None},stream)
    try:
        jobs=[]
        for area in [.15,.25,.5]:
            for flux in [100,150,200]:
                long=(area,flux) in [(.15,100),(.25,150)]
                for sat in mission['satellites']:
                    sid=sat['satellite_id']
                    if not re.fullmatch(r'[A-Za-z0-9_-]+',sid):raise ValueError('Unsafe satellite ID')
                    folder=base/'coast'/f'A{area:g}_F{flux:g}'/sid/'attempt_001'
                    jobs.append({'root':str(root),'folder':str(folder),'mission':mission,'initial_states':states,'satellite_id':sid,
                                 'area_m2':area,'flux_sfu':flux,'duration_s':limit25 if long else 365*g.DAY,
                                 'five_year_s':limit5,'calendar_year_limit':25 if long else 1,
                                 'role':'nominal_physical' if (area,flux)==(.25,150) else 'presumed_worst_physical' if long else 'nine_grid_sensitivity',
                                 'design':label,'class':cls,'design_path':str(design_path),'design_sha256':g.sha256(design_path)})
        jobs.sort(key=lambda j:(j['calendar_year_limit']!=25,j['area_m2'],j['flux_sfu'],j['satellite_id']))
        g.save_json(base/'COAST_PLAN.json',{'jobs':jobs,'expected_cases':27,'long_physical_cases':6,'workers':workers})
        completed=[]
        with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
            pending={pool.submit(_coast_job,job):job for job in jobs}
            for future in as_completed(pending):
                job=pending[future]
                try:record=future.result()
                except Exception as exc:record={'status':'failed','folder':job['folder'],'error':str(exc)}
                completed.append(record)
                g.save_json(base/'COAST_PROGRESS.json',{'completed':len(completed),'total':len(jobs),
                    'passed':sum(c['status']=='passed' for c in completed),'failed':sum(c['status']!='passed' for c in completed),'records':completed})
                print(json.dumps({'stage':3,'experiment':'coast','completed':len(completed),'total':len(jobs),'status':record['status'],'folder':job['folder']}),flush=True)
        summary={'status':'passed' if len(completed)==27 and all(c['status']=='passed' for c in completed) else 'failed',
                 'design':label,'class':cls,'cases':completed,'physical_25year_cases':6,
                 'lifetime_guard_pending_worst_grid_review':True,
                 'limitations':['Seven area/flux combinations stop at one year unless earlier120km. They are not automatically25year passes.',
                                'Physical nominal/low-drag coasts require all three satellite cases; future weather is prescribed, not forecast.',
                                'The low-drag worst assumption must be reviewed against the full nine-grid first-year decay measurements.']}
        g.save_json(base/'COAST_SUMMARY.json',summary)
        return summary
    finally:
        if lock.exists() and json.loads(lock.read_text())['pid']==os.getpid():lock.unlink()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True)
    parser.add_argument('--label',default='original');parser.add_argument('--request');parser.add_argument('--workers',type=int,default=8)
    args=parser.parse_args();result=run(args.root,args.label,args.request,args.workers)
    raise SystemExit(0 if result['status']=='passed' else 1)
