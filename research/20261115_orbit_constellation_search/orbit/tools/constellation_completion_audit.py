"""Independent completion/evidence audit. Never executes science producers.

Unmet numerical aims are allowed. Missing mandatory execution, schema or raw
evidence remains pending and can never produce completion_eligible=True.
"""
from pathlib import Path,PureWindowsPath,PurePosixPath
from datetime import datetime,timezone
from collections import Counter,defaultdict
import argparse,csv,gzip,hashlib,json,math,re,struct,sys

NAME='20261115_orbit_constellation_search';DAY=86400.
GOOD={'passed','completed','completed_confirmation_analysis'}
class PendingEvidence(Exception):pass
class InvalidEvidence(Exception):pass
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()
def canonical(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def finite(x):return isinstance(x,(int,float)) and math.isfinite(x)
def require(test,message):
    if not test:raise InvalidEvidence(message)
def need(data,key):
    if key not in data:raise PendingEvidence('Unfinished/unsupported schema: '+key)
    return data[key]
def utc(value):return datetime.fromisoformat(value.replace('Z','+00:00'))

def completion_status(checks):
    mandatory=[c for c in checks if c.get('mandatory',True)]
    status='failed' if any(c['status']=='failed' for c in mandatory) else 'pending' if any(c['status']=='pending' for c in mandatory) else 'passed'
    return {'status':status,'completion_eligible':status=='passed','mandatory_checks':len(mandatory),
            'passed':sum(c['status']=='passed' for c in mandatory),'pending':sum(c['status']=='pending' for c in mandatory),'failed':sum(c['status']=='failed' for c in mandatory)}

def execution_complete(summary,*,expected_cases=None):
    """A scientific guard failure is not an incomplete actual execution."""
    status=summary.get('execution_status',summary.get('status'))
    if status in {'pending','not_run','blocked','running'}:raise PendingEvidence('Actual producer execution is '+status)
    require(status in GOOD,'Execution did not complete successfully')
    if expected_cases is not None:require(len(need(summary,'cases'))==expected_cases,'Actual scenario count does not match fixedgrid')
    return {'execution_complete':True,'scientific_status':summary.get('status'),'unmet_guard_is_allowed':summary.get('status')=='failed'}

class Audit:
    def __init__(self,root,index=None):
        lexical=Path(root).absolute();require(not lexical.is_symlink(),'Linked audit root is forbidden');self.root=lexical.resolve()
        require(self.root.name==NAME and not any(p.casefold().startswith(('methane_project','20261114_orbit_proposal_check')) for p in self.root.parts),'Audit only NEW root')
        self.orbit=self.root/'orbit' if (self.root/'orbit').is_dir() else self.root/'work/orbit'
        self.index=index or {};self.checks=[];self.target_outcomes=[];self.gmat_cache={};self.frozen=None
    def path(self,value,base=None):
        value=str(value);base=Path(base or self.root)
        p=Path(value)
        if p.is_absolute() and p.resolve().is_relative_to(self.root):target=p
        elif p.is_absolute() or PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute():
            parts=PureWindowsPath(value).parts if PureWindowsPath(value).drive else PurePosixPath(value).parts
            if NAME not in parts:raise PendingEvidence('External historical locator needs an explicit portable alias: '+value)
            target=self.root.joinpath(*parts[parts.index(NAME)+1:])
        else:target=base/p
        require(target.resolve(strict=False).is_relative_to(self.root),'Audit locator escapes NEW root')
        for node in [target,*target.parents]:
            if node==self.root:break
            require(not node.is_symlink() and not getattr(node,'is_junction',lambda:False)(),'Linked audit artifact')
        return target
    def json(self,value,base=None):
        p=self.path(value,base)
        if not p.is_file():raise PendingEvidence('Missing artifact: '+str(p.relative_to(self.root)))
        try:return json.loads(p.read_text(encoding='utf-8'))
        except (ValueError,UnicodeError) as exc:raise InvalidEvidence('CorruptJSON: '+str(p)) from exc
    def ref(self,record,base=None):
        if not record or not record.get('path') or not record.get('sha256'):raise PendingEvidence('Evidence path/SHA not yet published')
        p=self.path(record['path'],base)
        if not p.is_file():raise PendingEvidence('Missing hashed artifact: '+str(p.relative_to(self.root)))
        require(sha(p)==record['sha256'],'SHA mismatch: '+str(p.relative_to(self.root)))
        return p
    def indexed(self,*keys):
        value=self.index
        for key in keys:value=need(value,key)
        return value
    def artifacts(self,items,base=None):
        require(isinstance(items,list) and bool(items),'Empty required artifact inventory')
        for item in items:self.ref(item,base)
        return {'files_verified':len(items)}
    def check(self,identity,description,function,mandatory=True):
        try:details=function();status='passed'
        except PendingEvidence as exc:status='pending';details={'reason':str(exc)}
        except (InvalidEvidence,OSError,ValueError,TypeError,KeyError,IndexError) as exc:
            status='failed';details={'reason':str(exc),'exception':type(exc).__name__}
        self.checks.append({'id':identity,'description':description,'mandatory':mandatory,'status':status,'evidence':details})
    def manifest(self,path,base=None):
        p=self.path(path);data=self.json(p);return self.artifacts(need(data,'files'),base or p.parent)
    def gmat_case(self,folder,expected_duration_s=None):
        folder=self.path(folder);cache_key=(str(folder),expected_duration_s)
        if cache_key in self.gmat_cache:return self.gmat_cache[cache_key]
        case=self.json(folder/'CASE_COMPLETED.json');config=self.json(folder/'configuration.json');execution=self.json(folder/'execution.json');request=self.json(folder/'request.json')
        require(case['status']=='passed' and execution['exit_code']==0 and case['execution']['exit_code']==0,'GMAT actual execution failed')
        require(canonical(execution)==canonical(case['execution']),'CASE and actual execution record disagree')
        require(case['run_id']==request['run_id']==config['run_id'],'GMAT run_id lineage mismatch')
        require(canonical(request)==case['request_canonical_sha256'],'GMAT canonical request hash mismatch')
        require(config['report_frame']=='EarthGCRS' and config['report_units']=='km,km/s','GMAT frame/units are not explicit EarthGCRS km and km/s')
        require(case['epoch_utc']==config['epoch_utc']==request['mission']['epoch_utc'],'GMAT epoch lineage mismatch')
        require(PureWindowsPath(case['case_id']).as_posix()==folder.relative_to(self.root).as_posix(),'GMAT case_id locator mismatch')
        for name,key in [('request.json','request_sha256'),('configuration.json','configuration_sha256')]:
            require(sha(folder/name)==case[key],'GMAT serialized input hash mismatch')
        require(sha(folder/'propagate.script')==execution['script_sha256'],'Actual GMAT script changed')
        require(bool(execution.get('command')) and re.search(r'gmatconsole(?:-r[0-9a-z]+)?(?:\.exe)?$',str(execution['command'][0]),re.I),'Actual command is not GMATConsole')
        require(re.fullmatch('[a-f0-9]{64}',execution['executable_sha256']) is not None,'GMAT binary fingerprint absent')
        raw={row['path']:row for row in case['raw_outputs']};compression={}
        if (folder/'RAW_COMPRESSION.json').is_file():
            for row in self.json(folder/'RAW_COMPRESSION.json')['files']:compression[row['raw_path']]=row
        def raw_file(locator):
            path=self.path(locator,folder);relative=path.relative_to(folder).as_posix();expected=raw.get(relative)
            require(expected is not None,'Required raw report absent fromCASE record: '+relative)
            if path.is_file():require(sha(path)==expected['sha256'],'Raw GMAT report hash mismatch');return path,False
            item=compression.get(relative)
            if item is None:raise PendingEvidence('Raw GMAT report/compression not returned: '+relative)
            zipped=self.path(item['gzip_path'],folder)
            if not zipped.is_file():raise PendingEvidence('Compressed raw report missing')
            require(sha(zipped)==item['gzip_sha256'] and item['raw_sha256']==expected['sha256'],'Compressed GMAT report identity mismatch')
            h=hashlib.sha256()
            with gzip.open(zipped,'rb') as stream:
                for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
            require(h.hexdigest()==expected['sha256'],'Decompressed raw report differs fromoriginal bytes')
            return zipped,True
        def rows(locator,columns):
            p,zipped=raw_file(locator);opener=gzip.open if zipped else open;count=0;first=last=None;maximum_step=0.;previous=None
            with opener(p,'rt',encoding='utf-8-sig') as stream:
                header=next((line.split() for line in stream if line.strip()),None);require(header==columns,'GMAT raw time/frame/column layout mismatch')
                for line in stream:
                    if not line.strip():continue
                    vals=[float(v) for v in line.split()];require(len(vals)==len(columns) and all(math.isfinite(v) for v in vals),'Invalid raw numerical state')
                    require(abs(vals[-1]-50.)<1e-8,'NativeGMAT mass differs fromfixed50kg')
                    if previous is not None:require(vals[0]>=previous-.001,'Native time reverses');maximum_step=max(maximum_step,vals[0]-previous)
                    previous=vals[0];first=vals if first is None else first;last=vals;count+=1
            require(count>0,'Empty actualGMAT output');return {'first':first,'last':last,'rows':count,'maximum_step_s':maximum_step}
        parsed={}
        for sid,terminal in config['terminal_reports'].items():
            end=rows(terminal['path'],terminal['columns']);require(end['rows']==1 and len(end['last'])==9,'Explicit native terminal report malformed')
            value=end['last'];saved=case['terminal_states'][sid];require(abs(value[0]-saved['elapsed_s'])<=.001,'Terminal clock differs fromCASE')
            require(max(abs(value[i+1]*1000.-saved['state_gcrs_m_m_s'][i]) for i in range(6))<.011,'Terminal km/m orvelocity frame mismatch')
            if expected_duration_s is not None:require(abs(value[0]-expected_duration_s)<=.001,'ActualGMAT horizon is not requested duration')
            mode=config['output_mode'];native_limit=config.get('native_dense_limit_s',config['duration_s'])
            if mode in {'native','dual'} or mode=='daily_terminal' and native_limit>0:
                native=rows(config['native_reports'][sid],config['native_columns'][sid])
                expected=min(value[0],native_limit)
                require(abs(native['first'][0])<=.001 and abs(native['last'][0]-expected)<=.001,'Actual native coverage incomplete')
                require(native['maximum_step_s']<=config['max_step_s']+.001,'Native integration/report gap exceeds configured step')
            if mode=='daily_terminal':
                daily=rows(config['lifetime_daily_report']['path'],config['lifetime_daily_report']['columns'])
                require(abs(daily['first'][0])<=.001 and abs(daily['last'][0]-value[0])<=.001,'Daily lifetime coverage incomplete')
                require(daily['maximum_step_s']<=DAY+.001,'Lifetime daily report gap exceeds1day')
            parsed[sid]={'elapsed_s':value[0],'terminal_height_km':value[7],'terminal_state_m_m_s':saved['state_gcrs_m_m_s']}
        answer={'status':'passed','case_id':case['case_id'],'run_id':case['run_id'],'epoch_utc':case['epoch_utc'],'config':config,'request':request,
                'terminal':parsed,'execution_exit_code':0,'raw_reports':len(raw),'source_case_sha256':sha(folder/'CASE_COMPLETED.json')}
        self.gmat_cache[cache_key]=answer;return answer

    def indexed_json(self,*keys):
        p=self.ref(self.indexed(*keys));return self.json(p),p
    def csv(self,path):
        p=self.path(path)
        if not p.is_file():raise PendingEvidence('Missing raw CSV: '+str(p.relative_to(self.root)))
        with p.open(encoding='utf-8-sig',newline='') as stream:return list(csv.DictReader(stream))
    def require_frozen(self):
        if self.frozen is None:raise PendingEvidence('No audited immutable 2025 finalist freeze; holdout outputs deliberately not read')
        return self.frozen
    def definitions(self):
        current,p=self.indexed_json('definitions');previous,q=self.indexed_json('previous_definitions')
        require(sha(p)=='e832e7910c44a29de0d3d09a52112d4fba88b7a5df0f276ff16c81bca12d9011','Frozen new definitions differ')
        require(sha(q)=='33a8fa9f5cee69a948d49c97aaa5079fea6a0462af08b71c1212402aad19c43a','Frozen predecessor physics differ')
        return {'new_sha256':sha(p),'previous_sha256':sha(q),'definitions_not_retuned':True}
    def stage0(self):
        d,p=self.indexed_json('stage0','summary');require(d['status']=='completed' and d['scope_count']==d['expected_scopes']==40,'Stage0 expected eight orbits times five site sets')
        reproduction=d['reproduction'];require(reproduction['status']=='passed' and reproduction['compared_values']==25,'Claude reproduction not complete')
        require(len(reproduction['tests'])==25 and all(x['match'] for x in reproduction['tests']),'Claude count/rounding comparison failed')
        folders=sorted((p.parent/'cases').glob('*/*/SCOPE_COMPLETED.json'));require(len(folders)==40,'Stage0 raw scopes missing')
        site_sets=set();orbits=set()
        for marker in folders:
            v=self.json(marker);self.artifacts(v['artifacts'],p.parent);folder=marker.parent;stats=self.json(folder/'statistics.json')
            require(set(stats)=={'year',*[f'm_{m:02d}' for m in range(1,13)]},'Stage0 annual/month scope missing')
            site_sets.add(v['site_set']);orbits.add(v['case_id'])
            for period in stats.values():
                require(set(period['tiers'])=={'any','25_percent','50_percent','75_percent'},'Four pass tiers missing')
                for tier in period['tiers'].values():
                    for kind in ['passes','visits']:
                        row=tier[kind];need(row,'count');need(row,'per_day');need(row,'visible_time_s')
                    require(set(tier['passes']['daily_histogram'])=={'0','1','2','3','4'},'KST histogram missing')
                latency=need(period,'latency');need(latency,'per_site');need(latency,'pooled_equal_site_uniform_time')
            for name in ['daily_counts.csv','passes.csv','visits.csv','latency.csv']:
                require(bool(self.csv(folder/name)),'Empty Stage0 raw '+name)
        require(len(orbits)==8 and len(site_sets)==5,'Stage0 comparison architecture or shifted-grid scope incomplete')
        return {'scopes':40,'comparison_orbits':8,'site_sets':5,'periods_per_scope':13,'Claude_values_reproduced':25}
    def bounds(self):
        d,p=self.indexed_json('stage1','summary');require(d['status']=='passed','Bounds execution failed')
        manifest=self.ref(self.indexed('stage1','manifest'));self.artifacts(self.json(manifest)['files'],p.parent)
        require(d['year']==2025 and d['site_counts']=={'K63':63,'N8':8},'Bounds primary site/year mismatch')
        rows=d['winter_bounds'];require(len(rows)==72,'Winter month/site/tier/solar-limit bounds missing')
        require({v['sun_threshold_deg'] for v in rows}=={20,25,30},'Sun sensitivity limits missing')
        require(all(v.get('threshold_role')==('headline' if v['sun_threshold_deg']==30 else 'sensitivity_only') for v in rows),'Relaxed Sun bounds incorrectly labelled')
        require(d['daily_solar_rows']>0 and d['monthly_latitude_rows']>0 and d['daily_tier_bound_rows']>0,'Solar raw scope absent')
        need(d,'bound_proof');require(bool(d['limitations']),'Loose mathematical bound limitations absent')
        return {'daily_solar_rows':d['daily_solar_rows'],'winter_bounds':72,'mathematical_bound_is_not_empirical_best':True}
    def portable(self):
        d,p=self.indexed_json('portable','manifest');require(d['historical_case_count']==8 and len(d['cases'])==8,'Eight predecessor input snapshots required')
        require(d['historical_duration_days']==444 and not d['historical_configs_rewritten'] and d['no_new_science_execution'],'Historical inputs were relabelled as new execution')
        require(d['original_file_count']==112 and len(d['files'])==112,'Portable baseline inventory incomplete')
        self.artifacts(d['files'],self.root)
        aliases=d['aliases'];require(len(aliases)>=112,'Portable aliases missing')
        for row in d['cases']:require(row['source_run_id']=='proposal-'+row['case_id'] and row['schema_version']=='1.1.0','Historical run/contract lineage changed')
        receipt,_=self.indexed_json('portable','receipt');require(receipt['status']=='passed' and receipt['all_returned_files_SHA_verified'],'Portable copy receipt incomplete')
        return {'original_files_SHA_verified':112,'historical_cases':8,'input_copy_only':True,'manifest_sha256':sha(p)}
    def search(self):
        record=self.indexed('search','state')
        if not record.get('path'):raise PendingEvidence('Search state not published')
        p=self.path(record['path']);d=self.json(p)
        if d['status']=='running' or d.get('active'):raise PendingEvidence('Sequential search is still running; no completion claim')
        self.ref(record)
        require(d['status']=='search_stopped_by_frozen_rule_confirmations_pending','Search did not stop at frozen rule')
        history=d['history'];require(len(history)>=25 and d['no_improvement_streak']>=8,'Required actual rounds and no-improvement stopping streak absent')
        coverage=d['coverage'];require(coverage['complete'] and coverage['required_unique_physical_starters']==58 and coverage['completed_unique_physical_starters']==58,'Starter 58-case coverage incomplete')
        require(not coverage['remaining_keys'],'Unexecuted required starters remain')
        require(len({r['case_id'] for r in history})==len(history),'Repeated case counted as a new round')
        require([r['round_number'] for r in history]==list(range(1,len(history)+1)),'Actual round numbering is not contiguous')
        hashes=[];future=[];executed=0
        for row in history:
            folder=p.parent/'search_rounds'/f"{row['round_number']:04d}";result=self.json(folder/'RESULT.json');raw=self.json(folder/'MEASUREMENTS.json')
            require(result==row and sha(folder/'MEASUREMENTS.json')==row['measurements_sha256'],'Actual round checkpoint differs from source measurement')
            self.artifacts(row['artifacts'],self.root);spec=row['spec'];need(spec,'hypothesis');need(spec,'parent_case_id')
            digest=spec['canonical_design_sha256'];require(digest not in hashes,'Duplicate physical design inflated actual round count');hashes.append(digest)
            if spec['candidate_class']=='C_future':future.append(spec['starter_key'])
            require(row.get('status') not in {'failed_attempt','execution_failed'},'Execution failure incorrectly counted as scientific round')
            nominal=need(raw,'nominal');require(nominal['year']==2025,'Holdout influenced search round')
            if row.get('guard',{}).get('nominal',{}).get('status')=='passed' and spec['candidate_class'] in {'A','B'}:
                phase=need(raw,'phase30');require(len(phase)==30,'Feasible candidate phase30 incomplete')
                require(all(v['year']==2025 for v in phase),'Search phase bank includes holdout')
                need(row['guard']['median30'],'matched_ratio_difference_guards')
            executed+=1
        require(set(future)>={'mixed_inclinations','one_noon_SSO_mixture','four_satellites'},'Three structural future diagnostics missing')
        for key in ['log','current']:
            file=self.ref(self.indexed('search',key));text=file.read_text(encoding='utf-8');require(bool(text.strip()),'Search progress log empty')
        require(not d.get('adopted_candidates'),'Geometry-only archive presented as adopted')
        return {'actual_distinct_rounds':executed,'streak':d['no_improvement_streak'],'starter_coverage':58,'future_diagnostics':3,'scientific_failures_are_allowed':True}
    def freeze(self):
        d,p=self.indexed_json('selection','frozen');companion=p.with_suffix('.sha256')
        if not companion.is_file():raise PendingEvidence('Frozen finalist SHA companion missing')
        require(companion.read_text().split()[0]==sha(p),'Immutable finalists altered')
        require(d['selection_year']==2025 and d['never_read2024_outcomes'] and not d['holdout_used_for_selection'],'Selection consumed holdout')
        selected=d['selected'];require(len(selected)<=3 and len({r['case_id'] for r in selected})==len(selected),'Too many or duplicate finalists')
        require(all(r['candidate_class'] in {'A','B'} for r in selected),'Class C future option promoted as finalist')
        self.artifacts(d['input_artifacts'],self.root)
        for item in d['input_artifacts']:require('_2024' not in item['path'],'Frozen selection input includes 2024 outcome')
        state=self.json('control/SEARCH_STATE.json');require(sha(self.root/'control/SEARCH_STATE.json')==d['search_state_sha256'],'Search state changed after finalist freeze')
        require(state['status']=='search_stopped_by_frozen_rule_confirmations_pending' and not state.get('active'),'Freeze before search completion')
        self.frozen=d;return {'frozen_at_utc':d['frozen_at_utc'],'sha256':sha(p),'selected':[r['case_id'] for r in selected],'no_finalist_is_an_acceptable_outcome':True}
    def confirmation_launch(self):
        frozen=self.require_frozen();d,p=self.indexed_json('confirmation','execution')
        require(d['exit_code']==0 and d.get('command'),'Actual confirmation supervisor failed')
        started=d.get('started_at_utc',d.get('started_utc'));ended=d.get('ended_at_utc',d.get('ended_utc'))
        if not started or not ended:raise PendingEvidence('Confirmation supervisor timestamps schema not published')
        require(utc(frozen['frozen_at_utc'])<=utc(started)<=utc(ended),'2024 confirmation began before immutable 2025 selection')
        require(d['frozen_finalists_sha256']==sha(self.root/'control/FINALISTS_FROZEN_2025.json'),'Supervisor launched against another finalist freeze')
        require(bool(need(d,'source_hashes')),'Actual confirmation source identity absent')
        return {'actual_start_utc':started,'actual_end_utc':ended,'selection_precedes_holdout':True}
    def geometry_case(self,case,quality=False):
        folder=self.path(case['folder']);request_path=self.path(case['request_path']);request=self.json(request_path);g=self.json(folder/'GEOMETRY_COMPLETED.json')
        require(g['case_id']==case['case_id'] and request['run_id']=='constellation-'+case['case_id'],'Geometry source_run_id/case_id mismatch')
        require(sha(request_path)==g['request_sha256'] and sha(folder/'summary.json')==g['summary_sha256'] and sha(folder/'windows.csv')==g['windows_sha256'],'Geometry request/raw/summary changed')
        mission=request['mission'];require(mission['position_frame']=='GCRS' and mission['ground_frame']=='ITRS','Frame convention changed')
        require(mission['constraints']['off_nadir_max_deg']==30 and mission['constraints']['min_sun_elevation_deg']==30,'Headline thresholds relaxed')
        require(all(s['mass_kg']==50 for s in mission['satellites']),'Fixed spacecraft mass changed')
        if quality:
            guard=self.json(folder/'KINEMATIC_GUARDS_COMPLETED.json')
            require(sha(folder/'quality_guards.json')==guard['quality_sha256'] and sha(folder/'altitude_guards.json')==guard['altitude_sha256'],'Kinematic evidence changed')
        return request
    def confirmation(self):
        frozen=self.require_frozen();d,p=self.indexed_json('confirmation','summary');require(d['status']=='completed_confirmation_analysis','Confirmation remains incomplete')
        require(d['finalist_selection_sha256']==sha(self.root/'control/FINALISTS_FROZEN_2025.json') and set(d['year_scopes'])=={2025,2024},'Wrong confirmation freeze/year')
        records=d['original_and_finalists'];expected={frozen['original_spec']['case_id'],*[r['case_id'] for r in frozen['selected']]}
        # Producer summary rows contain paths; read only after the immutable selection gate.
        if not records:raise PendingEvidence('Confirmation design records not yet published')
        if not all(isinstance(r,dict) and ('source_case_id' in r or 'case_id' in r) and 'year' in r for r in records):raise PendingEvidence('Confirmation record-index schema needs adapter')
        seen=set();detail=[]
        for row in records:
            record=self.json(row['path'],p.parent) if 'path' in row else row if 'source_case_id' in row else self.json(p.parent/f"{row['case_id']}__{row['year']}.json")
            key=(record['source_case_id'],record['year']);require(key not in seen,'Duplicate confirmation scope');seen.add(key)
            require(key[0] in expected and key[1] in {2025,2024},'Unexpected confirmation design/year')
            self.geometry_case(record['nominal_case'],True)
            require(len(record['phase30_cases'])==30,'Candidate/original phase30 missing')
            require(sorted(r['phase_index'] for r in record['phase30_cases'])==list(range(1,31)),'Matched phase IDs are not 1..30')
            for case in record['phase30_cases']:self.geometry_case(case,True)
            variants=record['SSO_phase_cases'];require(len(variants)==4,'Four true phase-matched SSO denominators missing')
            for cases in variants.values():
                require(len(cases)==30,'SSO paired phase bank missing')
                for case in cases:self.geometry_case(case)
            require(len(record['SSO_nominal_cases'])==4,'Four nominal SSO denominators missing')
            robust=record['robust_SSO'];require(robust['status']=='completed' and len(robust['paired_rows'])==30,'True paired ratios incomplete')
            require(len(record['all_site_views'])==5,'All four grid origins plus N8 absent')
            require(record['adoption_status']=='not_adopted','Confirmation helper overclaims physical adoption')
            detail.append({'case_id':key[0],'year':key[1],'geometric_guard_status':record['geometric_preservation_status']})
            self.target_outcomes.append({'source':'confirmation','case_id':key[0],'year':key[1],'targets':record['targets'],'robust_SSO_summaries':robust['summaries']})
        require(seen=={(sid,year) for sid in expected for year in [2025,2024]},'Original/finalist holdout comparison incomplete')
        sensitivities=self.json(self.ref(self.indexed('confirmation','sensitivity')));require(len(sensitivities)==6*len(expected),'Six exact sensitivity cases per design missing')
        for sid in expected:
            rows=[r for r in sensitivities if r['source_case_id']==sid];require(Counter(r['sensitivity']['parameter'] for r in rows)=={'inclination':2,'altitude':2,'spacing':2},'Sensitivity axes incomplete')
            for row in rows:self.geometry_case(row['case'],True)
        manifest=self.ref(self.indexed('confirmation','manifest'));self.artifacts(self.json(manifest)['files'],self.root)
        return {'designs':len(expected),'year_scopes':len(seen),'sensitivity_cases':len(sensitivities),'target_misses_are_not_execution_failures':True,'records':detail}

    def maintenance(self,design):
        d,p=self.indexed_json('designs',design,'maintenance');execution_complete(d,expected_cases=9)
        require(d['days']==365 and d['actual_completed_force_scenarios']==9 and not d['missing'],'Annual upkeep execution incomplete')
        grid={(r['area_m2'],r['flux_sfu']) for r in d['cases']};require(grid=={(a,f) for a in [.15,.25,.5] for f in [100,150,200]},'Upkeep 3x3 force grid incomplete')
        summary_files=[]
        for row in d['cases']:
            execution_complete(row);require(row['days']==365 and not row['partial_duration_prototype'] and row['segments']>=365,'Partial upkeep mislabelled annual')
            v=self.json(self.ref({'path':row['summary_path'],'sha256':row['summary_sha256']}));require(v['job_hash']==row['job_hash'],'Upkeep lineage mismatch')
            for sid,dv in row['delta_v_per_satellite_m_s'].items():
                require(finite(dv) and dv>=0,'Invalid annual delta-v')
                for isp in [60,220,1000]:
                    expected=50.*(-math.expm1(-5.*dv/(9.80665*isp)));actual=row['ideal5year_propellant_kg'][sid][str(isp)]
                    require(abs(actual-expected)<1e-9,'Five-year example propellant equation or wet-mass convention differs')
            summary_files.append(row['summary_path'])
        audit,ap=self.indexed_json('designs',design,'maintenance_raw_audit')
        require(audit['status']=='passed' and audit['actual_force_scenarios']==9 and audit['actual_days_per_scenario']==365,'Actual segment/parent/raw audit incomplete')
        self.artifacts(need(audit,'artifacts'),ap.parent)
        require(not d['phase_holding_tested'] and not d['minimum_delta_v_claim'],'RAAN feedback overclaimed as optimal or along-track phase control')
        return {'actual_scenarios':9,'days_each':365,'raw_audit_sha256':sha(ap),'annual_guard_status':d['status'],'propellant_model':'constant-50kg actual annual forces; ideal five-year wet-mass equation only'}
    def coast(self,design):
        d,p=self.indexed_json('designs',design,'coast');execution_complete(d,expected_cases=27)
        require(d['actual_complete_satellite_cases']==27 and not d['missing'],'Actual 27 lifetime cases incomplete')
        grid=set();terminals=[]
        for row in d['cases']:
            grid.add((row['area_m2'],row['flux_sfu'],row['satellite_id']))
            require(row['status']=='passed' and row['lifetime_status'] in {'reentered_120km','censored_at_25_calendar_years'},'Lifetime extrapolation or unexecuted status')
            require(finite(row['elapsed_s']) and row['elapsed_s']>0,'Missing actual lifetime clock')
            if row['lifetime_status']=='reentered_120km':require(abs(row['native_terminal_geodetic_altitude_km']-120)<.001,'Lifetime is not an actual 120 km event')
            else:require(utc(row['terminal_epoch_utc']).year-utc(row['initial_epoch_utc']).year>=25,'Early lifetime censor called 25 years')
            # Artifact inventory preserves original failed postprocessing and actual recovered continuation as separate evidence.
            self.artifacts(row['artifacts'],self.path(row['case_id']).parent)
            terminals.append({'run_id':row['run_id'],'lifetime_status':row['lifetime_status'],'guard25':row['lifetime_guard_25y'],'benchmark5':row['secondary_5y_comparison']})
        require(len(grid)==27 and {(a,f) for a,f,s in grid}=={(a,f) for a in [.15,.25,.5] for f in [100,150,200]},'Lifetime full 9x3 grid incomplete')
        raw,ap=self.indexed_json('designs',design,'coast_raw_audit');require(raw['status']=='passed' and raw['actual_satellite_cases']==27,'Lifetime actual raw/parent audit missing')
        self.artifacts(need(raw,'artifacts'),ap.parent)
        return {'actual_satellite_cases':27,'actual_120km_or_25y_censor_required':True,'end_state_is_representative_operating_state_not_five_year_maintained_terminal':True,'terminals':terminals}
    def no_control(self,design):
        d,p=self.indexed_json('designs',design,'no_control_engineering');execution_complete(d)
        require(bool(need(d,'cases')),'No-control engineering crossing data absent')
        self.artifacts(need(d,'artifacts'),p.parent)
        access,ap=self.indexed_json('designs',design,'no_control_access');execution_complete(access)
        require(need(access,'actual_source_duration_days')>=365,'No-control performance based on partial year')
        require(need(access,'shared_geometry') is True,'No-control access geometry scope absent')
        require(need(access,'performance_guard_interpretation') in {'completed_period_guard_comparisons','first_failure_bracketed_or_right_censored'},'Engineering crossing incorrectly substituted for access-performance guard evaluation')
        self.artifacts(need(access,'artifacts'),ap.parent)
        return {'engineering_and_access_performance_scopes_separate':True,'performance_guard_interpretation':access['performance_guard_interpretation']}
    def attitude(self,design):
        d,p=self.indexed_json('designs',design,'attitude');execution_complete(d);require(len(d['site_sets'])==2,'Attitude K63/N8 scope absent')
        count=0
        for scope,row in d['site_sets'].items():
            require(row['access_count']>0,'Empty attitude access requirements');count+=row['access_count'];dist=row['tracking_distributions']
            for roll in ['fixed_north','min_rotation']:
                for quantity in ['body_rate_deg_s','angular_acceleration_deg_s2']:
                    value=dist['peak_'+roll+'_'+quantity];require(value['count']==row['access_count'] and all(finite(value[k]) for k in ['minimum','median','p90','maximum']),'Attitude roll/rate/acceleration distribution incomplete')
            transitions=row['transition_distributions'];require('fixed_north_start_attitude_slew_deg' in transitions and 'free_optical_roll_minimum_alignment_deg' in transitions,'Both-roll slew angle requirements missing')
        self.artifacts(d['artifacts'],p.parent)
        return {'access_requirements':count,'two_roll_references':True,'hardware_capability_tested':False}
    def fullforce(self,design):
        d,p=self.indexed_json('designs',design,'fullforce_propagation');execution_complete(d,expected_cases=10)
        require(d['actual_GMAT_cases']==10,'Actual two seasons times original/finalist+four SSO cases incomplete')
        scopes=set();hashes=set()
        for row in d['cases']:
            scopes.add((row['architecture'],row['season']));require(row['mission']['duration_s']==90*DAY,'Full-force case shorter than 90 days')
            for sat in row['mission']['satellites']:require(sat['mass_kg']==50,'Full-force fixed mass changed')
            actual=self.gmat_case(row['case_id'],90*DAY);hashes.add(canonical(actual['config']['force_model']))
            require(actual['run_id']==row['run_id'],'Full-force summary run_id differs from actual GMAT')
        require(len(scopes)==10 and len(hashes)==1,'Full-force comparison season/force mismatch')
        for season in ['2025-06-21','2025-12-21']:require(len([x for x in scopes if x[1]==season])==5,'Season lacks all four SSO comparisons')
        analysis,ap=self.indexed_json('designs',design,'fullforce_analysis');execution_complete(analysis,expected_cases=10)
        require(analysis['actual_analyzed_force_cases']==10,'Native propagation has no complete access analysis')
        self.artifacts(analysis['artifacts'],ap.parent)
        comparisons=analysis['force_matched_comparisons'];require(bool(comparisons),'Force-matched ratios missing')
        for row in comparisons:
            require(len(row['all_four_SSO_counts'])==4,'A weakened/single SSO denominator was used')
            best=max(row['all_four_SSO_counts'].values());require(row['best_SSO_count']==best,'Force-matched strongest SSO denominator wrong')
            if best:require(abs(row['candidate_over_best_SSO']-row['candidate_count']/best)<1e-12,'Force-matched count ratio wrong')
        require(all(r['shared_geometry'] and not r['independent_geometry'] for r in analysis['cases']),'Shared geometry mislabeled independent')
        return {'actual90day_GMAT_cases':10,'force_matched_ratio_rows':len(comparisons),'independent_geometry':False}
    def independent(self,design):
        d,p=self.indexed_json('designs',design,'independent');execution_complete(d)
        require(d['independent_geometry'] and not d['independent_propagation'],'Independent access/propagation distinction changed')
        rows=d['results'];require(len(rows)==142,'Independent 30-day summer/winter K63+N8 scope incomplete')
        require({r['season'] for r in rows}=={'2025-06-21','2025-12-21'},'Independent seasons incomplete')
        self.artifacts(d['artifacts'],p.parent)
        mismatches=0
        for row in rows:
            folder=p.parent/row['path'];meta=self.json(folder/'metadata.json');start,end=meta['time_range_s']
            require(abs(end-start-30*DAY)<1e-6,'Independent window shorter than 30 days')
            require(meta['constraints']=={'off_nadir_max_deg':30.,'min_sun_elevation_deg':30.},'Independent thresholds changed')
            require(meta['source_run_id']==d['source_run_id'] and meta['source_case_id']==d['case_id'],'Independent source lineage mismatch')
            mismatches+=len(row['mismatches'])
            if row['mismatches']:raise PendingEvidence('Independent differences require per-mismatch investigation, not automatic completion')
            require(row['status']=='passed' and row['reference_count']==row['independent_count'],'Independent count differs')
            require(row['maximum_boundary_difference_s']<=d['criteria']['boundary_tolerance_s'],'Independent timing tolerance exceeded')
        return {'site_season_jobs':142,'days_each':30,'mismatches':mismatches,'independent_geometry_only':True,'shared_astronomy_backend_remains_a_limitation':True}

    def clouds(self,design):
        group=self.indexed('designs',design,'clouds');require(isinstance(group,list),'Cloud evidence index must list year/site cases')
        require(len(group)>=2,'Cloud K63/N8 cases missing');scopes=set();total=0
        for entry in group:
            p=self.ref(entry);d=self.json(p);execution_complete(d);case=d['case'];scopes.add((case['year'],case['site_set']))
            require(case['candidate_class'] in {'A_original','A','B','SSO_reference'},'Cloud class label absent')
            require(case['available_end_s']>=case['primary_end_s']+70*DAY,'Cloud lookahead source horizon insufficient')
            for field in ['source_request','source_windows']:
                # These locators are relative to the historical analysis request under control, not to output SUMMARY.
                self.ref(case[field],self.root/'control')
            passrows=self.csv(p.parent/'pass_repetition_rows.csv');siterows=self.csv(p.parent/'site_repetition_rows.csv')
            require(len(passrows)==d['raw_pass_repetition_view_rows']==6240,'Cloud pass repetition/scope count incomplete')
            require(len(siterows)==d['raw_site_repetition_view_rows'],'Cloud single-site repetition count incomplete')
            scenarios={(r['model'],float(r['clear_probability']),r['mean_cloudy_run_days']) for r in passrows}
            expected={('independent_opportunity',q,'') for q in [.3,.5]}|{('daily_markov',q,str(float(length))) for q in [.3,.5] for length in [3,5]}
            require(scenarios==expected,'Cloud .3/.5 independent/L3/L5 grid incomplete')
            reps=defaultdict(set);common=defaultdict(set)
            for row in passrows:
                key=(row['period_id'],row['model'],row['clear_probability'],row['mean_cloudy_run_days'],row['tier']);reps[key].add(int(row['repetition']))
                common[(row['period_id'],row['model'],row['clear_probability'],row['mean_cloudy_run_days'],row['repetition'])].add(row['realization_sha256'])
                require(int(row['seed'])==20261115,'Cloud seed changed')
                require(int(row['seven_KST_successes'])<=int(row['seven_KST_trials']),'Invalid seven-KST denominator')
                require(float(row['continuous168h_covered_start_seconds'])<=float(row['continuous168h_start_domain_seconds'])+.001,'Invalid continuous 168h denominator')
                need(row,'latency_bounds_json');need(row,'max_censored_gap_h')
            require(all(v==set(range(20)) for v in reps.values()),'Cloud repetitions are not the fixed 20 realizations')
            require(all(len(v)==1 for v in common.values()),'Pass tiers used favorable independent random streams')
            require(len({r['period_id'] for r in passrows})==13 and len({r['tier'] for r in passrows})==4,'Cloud period/tier coverage incomplete')
            for row in siterows:require(int(row['repetition']) in range(20) and int(row['seed'])==20261115,'Single-site realization identity invalid')
            total+=len(passrows)+len(siterows)
        require({(2025,'K68_origin_lat0.0_lon0.0'),(2025,'N8_sites')}<=scopes,'Original/finalist primary cloud scopes missing')
        return {'year_site_scopes':sorted(scopes),'raw_rows_checked':total,'weather_data':False,'seven_KST_and_168h_separate':True}
    def unit_log(self,record,expected=None):
        d,p=self.indexed_json(*record);require(d['exit_code']==0,'Unit command failed')
        log=self.ref({'path':d['log'],'sha256':d['log_sha256']});text=log.read_text(encoding='utf-8')
        match=re.search(r'Ran (\d+) tests? in',text);require(match is not None,'Actual unittest count absent')
        count=int(match.group(1));require(expected is None or count==expected,'Inherited 90-test count changed')
        require(re.search(r'^OK\s*$',text,re.M) is not None and not re.search(r'\bskipped\b|\bFAILED\b|\bERROR\b',text),'Skipped/failed tests cannot count as passing regression')
        return {'tests':count,'actual_log_sha256':sha(log),'skipped':0}
    def anchors(self):
        d,p=self.indexed_json('regression','initial_anchors');require(d['passed'] and d['definitions_sha256']=='33a8fa9f5cee69a948d49c97aaa5079fea6a0462af08b71c1212402aad19c43a','Start numerical anchors failed or definitions changed')
        rows={r['days']:r for r in d['anchors']};require(set(rows)=={1,90},'Original one/90-day anchors missing')
        require(rows[90]['satellite_windows']==432 and rows[90]['counts']=={'syn20':66,'syn36':168,'syn40':198,'syn50':0,'syn70':0},'Original numerical counts differ')
        require(rows[1]['satellite_windows']==4 and all(r['counts_match'] and r['boundary_max_s']<.01 for r in rows.values()),'Original boundary/count anchors failed')
        return {'one_day_windows':4,'ninety_day_windows':432,'actual_anchor_sha256':sha(p)}
    def postflight(self):
        d,p=self.indexed_json('regression','final');require(d['status']=='passed','Final regression incomplete')
        checks={r['name']:r for r in d['checks']};require(set(checks)>={'inherited90','new_constellation','anchors','fixture_cli','model_cli'},'Final tests/anchors/official CLI missing')
        for key in ['inherited90','new_constellation']:
            row=checks[key];require(row['status']=='passed' and row['errors']==row['failures']==row['skipped']==0,'Final suite failed/skipped')
            if key=='inherited90':require(row['tests']==90,'Original test count changed')
            log=self.path(row['log']);require(log.is_file() and re.search(r'^OK\s*$',log.read_text(encoding='utf-8'),re.M),'Final actual unit log absent')
        for key in ['anchors','fixture_cli','model_cli']:
            row=checks[key];require(row['exit_code']==0 and row.get('command'),'Final command did not execute successfully');self.ref({'path':row['log'],'sha256':row['log_sha256']})
        require(d['anchors']['passed'],'Final numerical anchors failed')
        official=[]
        for mode in ['fixture_cli','model_cli']:
            folder=p.parent.parent/'regression/end_postflight_v1'/mode
            result=self.json(folder/'result.json');require(result['schema_version']=='1.1.0' and result['module']=='orbit','Official CLI contract changed')
            require(set(result['artifacts'])=={'ephemeris','observation_windows'},'Official output keys changed')
            command=checks[mode]['command'];request_path=command[command.index('--input')+1] if '--input' in command else self.orbit/'examples/request.json'
            official.append(self.official_result(folder,request_path,'fixture' if mode=='fixture_cli' else 'model'))
        require(d['source_before']['all_sha256_identical'] and d['source_after']['all_sha256_identical'],'Final regression changed inherited source')
        return {'inherited90':90,'new_tests':checks['new_constellation']['tests'],'anchor_and_both_official_CLI':True,'common_science_flag_not_patched':True,'independent_official_output_checks':official}
    def official_result(self,folder,request_path,mode):
        result=self.json(folder/'result.json');request=self.json(request_path);contract=self.json(self.orbit/'_interface/contract.json')
        paths=[self.orbit/'_interface/contract.json',*sorted((self.orbit/'_interface/schemas').glob('*.json'))]
        contract_hash=canonical({q.relative_to(self.orbit/'_interface').as_posix():sha(q) for q in paths})
        require(result['run_id']==request['run_id'] and result['mode']==mode and result['status']=='completed','Official CLI request/result run or mode mismatch')
        require(result['mission_sha256']==canonical(request['mission']) and result['contract_sha256']==contract_hash,'Official mission/contract hash wrong')
        require(result['parameters_sha256']==canonical(result['parameters']) and result['parameters']==request['parameters'],'Official parameters snapshot/hash mismatch')
        require(result['validation']=={'interface':'passed','science':'not_assessed'},'Common validation.science was altered')
        counts={};mission=request['mission'];valid_sids={s['satellite_id'] for s in mission['satellites']};seen=set();last={}
        for kind,descriptor in result['artifacts'].items():
            artifact=self.ref(descriptor,folder);rows=self.csv(artifact);schema=contract['artifacts'][kind];counts[kind]=len(rows)
            require(len(rows)>=schema['min_rows'],'Official artifact shorter than contract minimum')
            for row in rows:
                require(set(row)==set(schema['columns']),'Official CSV headers differ from contract')
                for key,rule in schema['columns'].items():
                    val=row[key]
                    if rule['type']=='number':
                        val=float(val);require(math.isfinite(val),'Nonfinite official CSV');require(val>=rule.get('minimum',-math.inf) and val<=rule.get('maximum',math.inf),'Official cell outside bounds')
                    if 'const'in rule:require(val==rule['const'],'Official frame/constant changed')
                    if 'minLength'in rule:require(len(val)>=rule['minLength'],'Official string empty')
                require(row['satellite_id'] in valid_sids,'Official artifact unknown spacecraft')
                if kind=='ephemeris':
                    sid=row['satellite_id'];time=float(row['time_s']);require((sid,time) not in seen,'Duplicate official ephemeris row');seen.add((sid,time))
                    require(time<=mission['duration_s']+.001,'Official ephemeris outside mission')
                    if sid in last:require(time>last[sid] and (mode!='model' or time-last[sid]<=5.001),'Official model ephemeris gap/reversal')
                    last[sid]=time
                else:require(0<=float(row['start_s'])<float(row['end_s'])<=mission['duration_s']+.001,'Official access boundary outside mission')
        return {'mode':mode,'run_id':result['run_id'],'counts':counts,'mission_sha256':result['mission_sha256'],'contract_sha256':contract_hash}
    def protected(self):
        d,p=self.indexed_json('protected','final');require(d['status']=='passed','Protected-file audit failed')
        scopes=need(d,'scopes')
        if isinstance(scopes,list):scopes={r['name']:r for r in scopes}
        expected={'original_project_known223':223,'previous_delivery_known5125':5125,'working_copy_initial242':242}
        for name,count in expected.items():
            scope=need(scopes,name);require(scope['checked']==count and scope['unchanged']==count,'Protected inventory changed or incomplete: '+name)
            require(len(scope['files'])==count,'Protected per-file evidence absent')
            for row in scope['files']:require(row['expected_sha256']==row['actual_sha256'],'Protected source/result differs')
        return {'known_protected_file_inventories':expected,'does_not_claim_unlisted_vendor_or_global_environment':True}
    def report(self):
        report_path=self.ref(self.indexed('delivery','report'));text=report_path.read_text(encoding='utf-8')
        require(not re.search(r'^\s*\|.*\|\s*$',text,re.M),'Report contains forbidden Markdown table')
        for token in ['P1','P2','P3','P4','P5','원안에서 달라지지 않은 것','입증된 것','입증되지 않은 것','모델 한계']:
            require(token in text,'Report required section absent: '+token)
        claims,cp=self.indexed_json('delivery','claims');rows=claims if isinstance(claims,list) else need(claims,'claims');require(bool(rows),'Empty claims inventory')
        for row in rows:
            for key in ['sentence','number','run','scope','class','status']:need(row,key)
            require(row['status'] not in {'proved_universal','hardware_certified','real_weather','real_facility_coverage'},'Prohibited performance scope claim')
        qc,qp=self.indexed_json('delivery','report_qc');require(qc['status']=='passed','Human report/figure scope QC pending')
        require(need(qc,'universal_daily_two_not_claimed') and need(qc,'synthetic_approximate_clear_sky_named') and need(qc,'class_B_C_not_called_original') and need(qc,'phase_population_invariance_disclosed'),'Scientific report scope safeguards not independently checked')
        self.artifacts(need(qc,'artifacts'),self.root)
        if qc.get('claims_true_gap5_robustness'):
            supplement,sp=self.indexed_json('delivery','true_gap5_supplement');execution_complete(supplement)
            require(supplement['method_sha256']=='1ded665120a6222bd179cbd92c0116fd9ae3d70eb45c3ce6edc410057e369a68','True-gap supplement criteria differ')
            frozen=self.require_frozen();expected={frozen['original_spec']['case_id'],*[r['case_id'] for r in frozen['selected']]};cases=need(supplement,'cases')
            require(len(cases)==6*len(expected),'All-gap +/-5 claim lacks six actual corners per design')
            for row in cases:
                require(row['source_case_id'] in expected and max(abs(v) for v in row['circular_gap_deviations_deg'])<=5+1e-9,'True-gap corner scope invalid')
                self.geometry_case(row['case'],True)
            require(not supplement['interior_continuum_robustness_proved'],'Six corners overclaimed as continuous-region proof')
        return {'report_sha256':sha(report_path),'claims':len(rows),'content_scope_QC_sha256':sha(qp),'numerical_target_misses_allowed':True}
    def figures(self):
        entries=self.indexed('delivery','figures');expected={'monthly_passes','daily_histogram','latency','winter_bound','guards'}
        require(set(entries)==expected,'Five mandatory presentation figures missing')
        result=[]
        for role,row in entries.items():
            p=self.ref(row);data=p.read_bytes();require(data[:8]==b'\x89PNG\r\n\x1a\n' and len(data)>1000,'Missing/corrupt PNG figure')
            width,height=struct.unpack('>II',data[16:24]);require(width>=640 and height>=360,'Presentation figure too small')
            qc=need(row,'visual_review');require(qc['status']=='passed' and qc['korean_labels_checked'] and qc['axes_units_and_scope_checked'],'Actual Korean figure/axis visual inspection pending')
            regenerate=self.ref(need(row,'regenerator'));result.append({'role':role,'sha256':sha(p),'pixels':[width,height],'regenerator_sha256':sha(regenerate)})
        return {'figures':result}
    def delivery(self):
        overlay=self.ref(self.indexed('delivery','overlay_manifest'));inventory=self.json(overlay);files=need(inventory,'files');require(bool(files),'Source overlay empty');self.artifacts(files,self.root)
        require(all(row['path'].startswith('overlay/') and '/_interface/' not in row['path'] for row in files),'Overlay includes forbidden contract/other-field mutation')
        diff=self.ref(self.indexed('delivery','diff'));require(diff.stat().st_size>0,'Source diff empty')
        reasons=self.ref(self.indexed('delivery','change_reasons'));require(reasons.stat().st_size>0,'One-line source change reasons absent')
        failures,fp=self.indexed_json('delivery','not_run_or_failed');require(isinstance(failures,list),'Explicit not-run/failure inventory schema required, empty list allowed')
        preseal=self.ref(self.indexed('delivery','preseal_manifest'));self.artifacts(need(self.json(preseal),'files'),self.root)
        return {'overlay_files':len(files),'unrun_or_failed_entries':len(failures),'preseal_manifest_sha256':sha(preseal),'global_manifest_including_this_audit_is_a_subsequent_nonrecursive_seal':True}

    def run(self):
        self.check('D00','Frozen previous physics and new metrics/bounds/search definitions',self.definitions)
        self.check('S00','Stage0 all 40 scopes, 25 Claude values and raw month/tier metrics',self.stage0)
        self.check('S10','Stage1 solar windows/no-window dates and proven loose winter bounds at 30/25/20 degrees',self.bounds)
        self.check('I00','Exact-byte portable eight predecessor inputs with original run IDs and hashes',self.portable)
        self.check('S20','Actual sequential >=25 rounds, 8 no-improvement streak, all 58 starters and C3 diagnostics',self.search)
        self.check('S21','Immutable <=3 A/B finalists selected using 2025 only after search stop',self.freeze)
        self.check('S22','Supervisor records 2025 freeze before actual 2024 execution',self.confirmation_launch)
        self.check('S23','2025/2024 nominal/allviews and 30 phases, true 4x30 SSO, exact six sensitivities',self.confirmation)
        designs=self.index.get('designs',{})
        expected=['original']
        if self.frozen:
            expected_ids={self.frozen['original_spec']['case_id'],*[r['case_id'] for r in self.frozen['selected']]}
            supplied_ids={v.get('source_case_id') for v in designs.values()}
            self.check('S24','Every frozen original/finalist has all physical confirmation stages',lambda:(require(supplied_ids==expected_ids,'Physical-stage evidence index does not match frozen designs') or {'source_case_ids':sorted(expected_ids)}))
            expected=sorted(designs) if supplied_ids==expected_ids else ['original',*[r['case_id'] for r in self.frozen['selected']]]
        else:self.check('S24','Every frozen original/finalist has all physical confirmation stages',self.require_frozen)
        for design in expected:
            for code,label,method in [('S30','Actual nine-grid 365-day upkeep and example propellant',self.maintenance),('S31','Actual nine-grid x three-satellite 120km/25y end of life',self.coast),('S32','No-control engineering and actual completed-period performance guards',self.no_control),('S33','Both-roll attitude requirement distributions and per-target slew angles',self.attitude),('S40','Actual full-force summer/winter 90d plus four matched SSO and J2 metrics',self.fullforce),('S41','Independent 30d summer/winter K63+N8 access geometry',self.independent),('S42','Pass/site clouds .3/.5 x independent/L3/L5 x20 common tier realizations',self.clouds)]:
                self.check(code+':'+design,label+' ['+design+']',lambda m=method,s=design:m(s))
        self.check('R00','Actual inherited 90 unittest tests before science, zero skips',lambda:self.unit_log(('regression','initial_tests'),90))
        self.check('R00b','Actual one/90-day numerical regression anchors before science',self.anchors)
        self.check('R01','Final inherited90/new tests, anchors, official fixture/model and independent output hashes',self.postflight)
        self.check('R02','Known protected source223/prior5125/initial242 byte hashes unchanged',self.protected)
        self.check('O00','Korean report and scoped claims; target misses not confused with missing work',self.report)
        self.check('O01','Five reproducible PNG figures with Korean/units/scope visual QC',self.figures)
        self.check('O02','Source overlay/diff/reasons, failed/not-run list and complete preseal hashes',self.delivery)
        status=completion_status(self.checks)
        return {'audit_schema_version':'1.0','module':'orbit','created_at_utc':datetime.now(timezone.utc).isoformat(),**status,
                'audit_source_sha256':sha(Path(__file__)),'evidence_index_canonical_sha256':canonical(self.index),'checks':self.checks,'target_outcomes':self.target_outcomes,
                'scope':'Completion/evidence gate only; does not create new science or turn target misses into execution failures.',
                'limitations':['An unfinished producer schema is pending, never inferred complete from intent.','Content/figure review requires a separate hashed review record; machine checks cannot certify scientific prose alone.',
                    'Known protected-file inventories do not claim unlisted global/vendor files were audited.','Global delivery manifest including this audit must be generated after the nonrecursive preseal audit.']}

def template(root):
    root=Path(root)
    def ref(path):return {'path':path,'sha256':sha(root/path) if (root/path).is_file() else None}
    original={'source_case_id':'reference_inc40_2025',
        'maintenance':ref('stage3/original/MAINTENANCE_FULL_GRID_SUMMARY.json'),'maintenance_raw_audit':{'path':None,'sha256':None},
        'coast':ref('stage3/original/COAST_FULL_GRID_SUMMARY.json'),'coast_raw_audit':{'path':None,'sha256':None},
        'no_control_engineering':{'path':None,'sha256':None},'no_control_access':{'path':None,'sha256':None},
        'attitude':ref('stage3/adcs_original_server_v1/SUMMARY.json'),
        'fullforce_propagation':ref('stage4/original_and_SSO500/PROPAGATION_SUMMARY.json'),
        'fullforce_analysis':ref('stage4/native_analysis_original_andSSO500_v1/SUMMARY.json'),
        'independent':ref('stage4/independent_original_v2/SUMMARY.json'),
        'clouds':[ref('stage4/clouds_original_2025_v1/'+case+'/SUMMARY.json') for case in ['original_2025_K63','original_2025_N8']]}
    return {'index_schema_version':'1.0','purpose':'Explicit hashed locators only. Missing/unready evidence stays pending. Refresh mutable preview hashes into a new final index after production stops.',
        'definitions':ref('control/CONSTELLATION_DEFINITIONS.json'),'previous_definitions':ref('control/PREVIOUS_DEFINITIONS.json'),
        'stage0':{'summary':ref('stage0/SUMMARY.json')},'stage1':{'summary':ref('stage1/SUMMARY.json'),'manifest':ref('stage1/ARTIFACT_MANIFEST.json')},
        'portable':{'manifest':ref('inputs/predecessor_baselines/PORTABLE_PREDECESSOR_INPUTS.json'),'receipt':ref('control/PORTABLE_PREDECESSOR_INPUTS_PC_RECEIPT.json')},
        'search':{'state':ref('control/SEARCH_STATE.json'),'log':ref('control/SEARCH_LOG.md'),'current':ref('control/CURRENT_STATE.md')},
        'selection':{'frozen':ref('control/FINALISTS_FROZEN_2025.json')},
        'confirmation':{'execution':{'path':None,'sha256':None},'summary':{'path':None,'sha256':None},'sensitivity':{'path':None,'sha256':None},'manifest':{'path':None,'sha256':None}},
        'designs':{'original':original},'regression':{'initial_tests':ref('control/unit_tests_initial.json'),'initial_anchors':ref('regression/ANCHORS_PASSED.json'),'final':ref('control/POSTFLIGHT_FINAL.json')},
        'protected':{'final':ref('control/PROTECTED_LOCAL_FINAL_AUDIT.json')},
        'delivery':{'report':ref('REPORT_KO.md'),'claims':ref('CLAIMS.json'),'report_qc':{'path':None,'sha256':None},'figures':{role:{'path':None,'sha256':None,'regenerator':{'path':None,'sha256':None},'visual_review':{'status':'pending','korean_labels_checked':False,'axes_units_and_scope_checked':False}} for role in ['monthly_passes','daily_histogram','latency','winter_bound','guards']},
            'overlay_manifest':{'path':None,'sha256':None},'diff':ref('changes.diff'),'change_reasons':{'path':None,'sha256':None},'not_run_or_failed':{'path':None,'sha256':None},'preseal_manifest':{'path':None,'sha256':None}}}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--index');parser.add_argument('--output',required=True);parser.add_argument('--write-template',action='store_true')
    args=parser.parse_args();guard=Audit(args.root);out=guard.path(args.output);out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():raise FileExistsError('A new audit/index output path is required; prior evidence is immutable')
    if args.write_template:result=template(guard.root)
    else:
        if not args.index:parser.error('--index required except with --write-template')
        index=guard.json(args.index);result=Audit(args.root,index).run()
    with out.open('x',encoding='utf-8') as stream:json.dump(result,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({'output':str(out),'status':result.get('status','template_written'),'completion_eligible':result.get('completion_eligible',False)},ensure_ascii=False))
    if not args.write_template:raise SystemExit(0 if result['status']=='passed' else 2 if result['status']=='pending' else 1)

if __name__=='__main__':main()
