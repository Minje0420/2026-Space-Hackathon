"""Confirmation of immutable2025-selected designs, bounded sequential chunks.

Prepare/plan is safe during search; execution requires completed search and an
already frozen finalist record. No search or protected implementation is edited.
"""
from pathlib import Path
from copy import deepcopy
from statistics import median
import argparse,csv,json,math,sys,time
from datetime import datetime,timedelta,timezone
from constellation_search import (SearchController,controller_lock,ORBIT,ROOT_NAME,load,sha,safe,atomic,exact,now,
                                  case_spec,phase_spec,median_target,paired_phase_diagnostics)
from constellation_finalists import (freeze_finalists,load_frozen,nominal_spec,sensitivity_specs,objectives,finite,ratio,new_root)
from constellation_score import measurements,median_measurements,preservation_guards,target_vector
from constellation_phase_pairing import evaluate_paired_guards,combine_guards
from constellation_proposals import canonical_design

def verify_prefix_lineage(root,required_site_ids=None):
    root=new_root(root);path=root/'control/PREFIX_PROOF_LINEAGE_V1.json';digest=sha(path)
    if digest!=path.with_suffix('.sha256').read_text().split()[0]:raise ValueError('Prefix lineage SHA mismatch')
    lineage=load(path)
    if lineage['status']!='passed' or lineage['source_sha256']!=sha(ORBIT/'tools/constellation_bounds.py'):raise ValueError('Prefix proof source/status mismatch')
    expected=set()
    for site_source in lineage['frozen_sites']:
        source=safe(root,root/site_source['path'])
        if sha(source)!=site_source['sha256']:raise ValueError('Prefix site source changed')
        expected.update(str(s['facility_id']) for s in load(source)['sites'])
    if required_site_ids is not None and expected!=set(map(str,required_site_ids)):raise ValueError('Prefix source coverage differs from actual frozen request sites')
    years={row['year']:row for row in lineage['years']}
    if set(years)!={2025,2024}:raise ValueError('Both independent prefix proof epochs required')
    evidence={}
    for year,record in years.items():
        for item in [record['proof'],record['legacy'],record['primary_stage1']]:
            if sha(safe(root,root/item['path']))!=item['sha256']:raise ValueError('Prefix proof/legacy/primary bytes changed')
        if record['legacy']['untouched'] is not True:raise ValueError('Legacy prefix evidence must remain untouched')
        proof=load(root/record['proof']['path']);epoch=f'{year}-01-01T00:00:00Z'
        start=(datetime(year,1,1,tzinfo=timezone.utc)-timedelta(hours=9)).isoformat().replace('+00:00','Z')
        if proof['year']!=year or proof['epoch_utc']!=epoch or proof['status']!='passed' or proof['observer_interval_utc']!=[start,epoch]:
            raise ValueError('Strict prefix year/epoch/interval mismatch')
        ids=[str(s['facility_id']) for s in proof['sites']]
        if len(ids)!=len(set(ids)) or set(ids)!=expected or record['site_count']!=len(expected):raise ValueError('All frozen site IDs must be covered by prefix proof')
        if not finite(proof['continuous_upper_bound_max_deg']) or proof['continuous_upper_bound_max_deg']>=30 or any(not s['no_sun_ge_30'] or not finite(s['continuous_upper_bound_deg']) or s['continuous_upper_bound_deg']>=30 for s in proof['sites']):
            raise ValueError('Prefix illumination does not prove no access')
        evidence[year]={'year':year,'epoch_utc':epoch,'verified_no_access_interval_s':[-32400.,0.],'site_count':len(ids),
            'proof':record['proof'],'legacy':record['legacy'],'primary_stage1':record['primary_stage1'],
            'lineage':{'path':str(path.relative_to(root)),'sha256':digest},'status':'passed',
            'interpretation':'New strict observer-only proof supplies year/epoch/allsite coverage. Legacy hash is preserved; its missing/ambiguous historical epoch is not inferred.'}
    return evidence

def ordered_phases(values,cases,year):
    if len(values)!=30 or len(cases)!=30:raise ValueError('Exactly30 phase values/case identities required')
    byid={v['case_id']:v for v in values};ordered=sorted(cases,key=lambda c:c['phase_index'])
    if len(byid)!=30 or len({c['case_id'] for c in cases})!=30:raise ValueError('Phase source identities must be distinct')
    if [c['phase_index'] for c in ordered]!=list(range(1,31)) or any(c['year']!=year for c in ordered):raise ValueError('Wrong phase index/year')
    result=[]
    for case in ordered:
        value=dict(byid[case['case_id']])
        altitude=case.get('perturbation',{}).get('altitude_m',case['architecture'].get('altitude_m',500000.))
        if value.get('nominal_altitude_m',altitude)!=altitude:raise ValueError('Phase metric altitude differs from preserved case specification')
        value.update(nominal_altitude_m=altitude,propagation_force_model='j2')
        result.append(value)
    if any(v['year']!=year for v in result):raise ValueError('Phase metric year mismatch')
    return {'values':result,'cases':ordered}

def robust_SSO_metrics(candidate,nominal_SSO,phase_SSO):
    """Four true paired denominators perphase; no nominal substitute."""
    if len(candidate)!=30 or len(nominal_SSO)!=4 or set(phase_SSO)!=set(r['variant_id'] for r in nominal_SSO):raise ValueError('Four completeSSO variants required')
    if len(phase_SSO)!=4 or len({r['variant_id'] for r in nominal_SSO})!=4:raise ValueError('Four distinctSSO variants required')
    if any(row['measurement']['year']!=candidate[0]['year'] or row['measurement'].get('satellite_count',3)!=3 or
           row['measurement'].get('nominal_altitude_m')!=candidate[0].get('nominal_altitude_m') or row['measurement'].get('propagation_force_model')!='j2' for row in nominal_SSO):
        raise ValueError('Nominal fixed-winnerSSO time/count/altitude/force mismatch')
    for variant,values in phase_SSO.items():
        if len(values)!=30:raise ValueError('SSO phase bank incomplete')
    nominal_winners={metric:sorted(nominal_SSO,key=lambda row:(-row['measurement'][metric],row['variant_id']))[0]['variant_id'] for metric in ['point_year','pass_year']}
    rows=[]
    for index,value in enumerate(candidate):
        if value.get('satellite_count',3)!=3:raise ValueError('Primary confirmation retains3satellites')
        references={variant:values[index] for variant,values in phase_SSO.items()}
        if any(r['year']!=value['year'] or r.get('satellite_count',3)!=3 for r in references.values()):raise ValueError('PairedSSO time/count mismatch')
        if not finite(value.get('nominal_altitude_m')) or any(r.get('nominal_altitude_m')!=value['nominal_altitude_m'] for r in references.values()):raise ValueError('PairedSSO altitude mismatch orunknown')
        if value.get('propagation_force_model')!='j2' or any(r.get('propagation_force_model')!='j2' for r in references.values()):raise ValueError('PairedSSO force model mismatch')
        item={'phase_index_one_based':index+1,'candidate_case_id':value['case_id'],'year':value['year'],'metrics':{},
              'all_SSO':{variant:{'case_id':r['case_id'],'point_year':r['point_year'],'point_year_count':r['point_year_count'],
                                   'pass_year':r['pass_year'],'pass_year_count':r['pass_year_count']} for variant,r in references.items()}}
        for metric,countkey in [('point_year','point_year_count'),('pass_year','pass_year_count')]:
            winner=sorted(references,key=lambda variant:(-references[variant][metric],variant))[0]
            reference=references[winner];fixed=references[nominal_winners[metric]]
            item['metrics'][metric]={'numerator_count':value[countkey],'denominator_count':reference[countkey],
                'numerator_per_day':value[metric],'denominator_per_day':reference[metric],'denominator_variant':winner,
                'ratio':ratio(value[countkey],reference[countkey]),'ratio_percent':100*ratio(value[countkey],reference[countkey]) if ratio(value[countkey],reference[countkey]) is not None else None,
                'fixed_nominal_winner_variant':nominal_winners[metric],'fixed_nominal_winner_ratio':ratio(value[countkey],fixed[countkey])}
        rows.append(item)
    summaries={}
    for metric in ['point_year','pass_year']:
        values=[r['metrics'][metric] for r in rows];ratios=[r['ratio'] for r in values]
        defined=all(finite(r) for r in ratios);numerators=[r['numerator_count'] for r in values];denominators=[r['denominator_count'] for r in values]
        summaries[metric]={'defined_pairs':sum(finite(r) for r in ratios),'required_pairs':30,
            'paired_ratio_median':median(ratios) if defined else None,'paired_ratio_minimum':min(ratios) if defined else None,'paired_ratio_maximum':max(ratios) if defined else None,
            'ratio_of_count_medians':ratio(median(numerators),median(denominators)),
            'ratio_of_count_medians_numerator':median(numerators),'ratio_of_count_medians_denominator':median(denominators),
            'target2_5_status':'met_in_this_scope' if defined and median(ratios)>=2.5 else 'not_met' if defined else 'pending'}
    return {'status':'completed' if all(v['defined_pairs']==30 for v in summaries.values()) else 'pending',
            'summaries':summaries,'paired_rows':rows,'scope':'J2base-grid annual geometry; phase-specific metric-best among all4fixed-LTAN same-altitude3satSSO variants; not a general2.5 claim'}

def phase_only_change(candidate_spec,original_spec):
    candidate,original=canonical_design(candidate_spec),canonical_design(original_spec)
    def planes(value):
        return sorted([{k:v for k,v in sat.items() if k!='argument_of_latitude_deg'} for sat in value['satellites']],key=lambda row:json.dumps(row,sort_keys=True))
    return candidate!=original and planes(candidate)==planes(original)

def phase_target_report(candidates,originals):
    if len(candidates)!=30 or len(originals)!=30:raise ValueError('Exactly30 paired phase targets required')
    fields=[f'm_{m:02d}_{kind}_count' for m in [1,11,12] for kind in ['pass','point']]+['point_year_count','pass_year_count','site_days_two','half_pass_count','latency_median_s','latency_p90_s']
    rows=[];summary={}
    for index,(candidate,original) in enumerate(zip(candidates,originals)):
        metrics={}
        for field in fields:
            c,b=candidate.get(field),original.get(field);lower=field.startswith('latency_')
            gain=(b-c if lower else c-b) if finite(c) and finite(b) else None
            metrics[field]={'candidate':c,'original':b,'directional_gain':gain,'improvement_ratio':ratio(b,c) if lower else ratio(c,b)}
        rows.append({'phase_index_one_based':index+1,'candidate_case_id':candidate['case_id'],'original_case_id':original['case_id'],'metrics':metrics})
    for field in fields:
        values=[row['metrics'][field]['directional_gain'] for row in rows];defined=[v for v in values if finite(v)];epsilon=.01 if field.startswith('latency_') else 1e-12
        gain=sum(v>epsilon for v in defined);loss=sum(v < -epsilon for v in defined);ties=len(defined)-gain-loss
        summary[field]={'direction':'lower_is_better' if field.startswith('latency_') else 'higher_is_better','gain_count':gain,'loss_count':loss,'tie_count':ties,
            'undefined_count':30-len(defined),'all_phase_denominator':30,'gain_percent':100*gain/30.,'loss_percent':100*loss/30.,
            'minimum_directional_gain':min(defined) if defined else None,'median_directional_gain':median(defined) if len(defined)==30 else None,'maximum_directional_gain':max(defined) if defined else None}
    return {'summary':summary,'paired_rows':rows,
            'interpretation':'Empirical fixed30matched-sample behavior. For iiduniform initial phase triples, adding a fixed phase vector modulo360 preserves the population law; finite-bank gains are not ensemble guarantees.',
            'upkeep_limit':'RAAN spacing holding within2degrees does not estimate argument-of-latitude/along-track phase holding.'}

class ConfirmationBackend:
    def __init__(self,root,previous,workers):
        from constellation_case_engine import frozen,make_case,execute_batch
        from constellation_guard_compute import complete_guards
        self.root,self.previous,self.workers=root,previous,workers
        self.frozen,self.make_case,self.execute,self.complete=frozen,make_case,execute_batch,complete_guards
    def get_case(self,spec,year):return self.make_case(self.root,spec,year)
    def read(self,case,quality):
        folder=Path(case['folder']);geometry=load(folder/'GEOMETRY_COMPLETED.json');request=load(case['request_path'])
        if request!=self.get_case(case_spec(case),case['year'])['request']:raise ValueError('Confirmation request identity changed')
        for path,key in [(Path(case['request_path']),'request_sha256'),(folder/'windows.csv','windows_sha256'),(folder/'summary.json','summary_sha256')]:
            if sha(path)!=geometry[key]:raise ValueError('Completed confirmation raw input/output changed')
        for name,digest in geometry['source_hashes'].items():
            if sha(ORBIT/'tools'/name)!=digest:raise ValueError('Protected geometry implementation changed')
        q=a={}
        if quality:
            guard=load(folder/'KINEMATIC_GUARDS_COMPLETED.json')
            for path,key in [(folder/'quality_guards.json','quality_sha256'),(folder/'altitude_guards.json','altitude_sha256')]:
                if sha(path)!=guard[key]:raise ValueError('Confirmation kinematic artifacts changed')
            for name,digest in guard['source_hashes'].items():
                if sha(ORBIT/'tools'/name)!=digest:raise ValueError('Protected guard implementation changed')
            q,a=load(folder/'quality_guards.json'),load(folder/'altitude_guards.json')
        value=measurements(load(folder/'summary.json'),q,a);value['satellite_count']=len(request['mission']['satellites'])
        altitudes={s['altitude_m'] for s in request['mission']['satellites']}
        if len(altitudes)!=1:raise ValueError('Primary confirmation requires one common operating altitude')
        value.update(nominal_altitude_m=next(iter(altitudes)),propagation_force_model=request['parameters']['force_model'])
        return {'case':case,'measurement':value,'quality_evaluated':quality}
    def execute_chunk(self,specs,year,quality):
        results=self.execute(self.root,specs,workers=self.workers,previous_root=self.previous,year=year)
        if quality:self.complete(self.root,results,workers=self.workers)
        return [self.read(item['case'],quality) for item in results]

class ConfirmationRunner(SearchController):
    def __init__(self,root,previous=None,workers=48,chunk_size=6):
        root=new_root(root)
        if not 1<=workers<=64 or not 1<=chunk_size<=8:raise ValueError('Workers1..64; bounded case chunks1..8')
        self.root,self.control,self.previous,self.workers=root,root/'control',previous,workers
        self.backend=ConfirmationBackend(root,previous,workers);self.chunk_size=chunk_size;self.active_keys=set()
        self.frozen_record=None;self.reference_keys=set();self.current_reference_keys=set();self.round_cases={}
        self.registry_path=self.control/'confirmation/CACHE_REGISTRY.json'
        self.cache_records={}
        self.state={'archive':[]};self.completed=[]
    def gate(self):
        # This is the first permitted read of confirmation/holdout-related data.
        self.frozen_record=load_frozen(self.root)
        state=load(self.control/'SEARCH_STATE.json')
        if state['status']!='search_stopped_by_frozen_rule_confirmations_pending' or state.get('active'):
            raise RuntimeError('Search still active orfailed; no confirmation launch')
        if sha(self.control/'SEARCH_STATE.json')!=self.frozen_record['search_state_sha256']:raise RuntimeError('Search changed after2025 finalist freeze')
        self.backend.frozen(self.root)
        if sha(self.control/'PREVIOUS_DEFINITIONS.json')!=sha(self.control/'DEFINITIONS.json'):raise ValueError('Previous architecture/phase bank copy changed')
        from constellation_case_engine import source_sites
        self.prefix_evidence=verify_prefix_lineage(self.root,set(source_sites(self.root)[1]))
        self.sources={name:sha(ORBIT/'tools'/name) for name in ['constellation_confirm.py','constellation_finalists.py','constellation_cache_import.py','constellation_search.py','constellation_case_engine.py','constellation_guard_compute.py','constellation_score.py','constellation_metrics.py','constellation_quality.py','constellation_phase_pairing.py','constellation_cache_policy.py']}
        receipt={'frozen_finalists_sha256':sha(self.control/'FINALISTS_FROZEN_2025.json'),'sources':self.sources,
                 'definition_sha256':sha(self.control/'CONSTELLATION_DEFINITIONS.json'),'phase_pairing_method_sha256':sha(self.control/'PHASE_GUARD_PAIRING_METHOD.json'),
                 'prefix_lineage_sha256':sha(self.control/'PREFIX_PROOF_LINEAGE_V1.json')}
        exact(self.root,self.control/'confirmation/EXECUTION_IDENTITY.json',receipt)
        from constellation_cache_import import import_completed_registry
        registry_source=self.control/'SEARCH_CACHE_REGISTRY.json'
        expected=next(item['sha256'] for item in self.frozen_record['input_artifacts'] if item['path']=='control/SEARCH_CACHE_REGISTRY.json')
        self.cache_records,import_receipt=import_completed_registry(self.root,registry_source,expected,require2025=True)
        source_copy=self.control/'confirmation/imported/SEARCH_CACHE_REGISTRY_SOURCE.json';source_copy.parent.mkdir(parents=True,exist_ok=True)
        if source_copy.exists():
            if sha(source_copy)!=expected:raise ValueError('Immutable imported registry source copy changed')
        else:
            with source_copy.open('xb') as stream:stream.write(registry_source.read_bytes())
        if self.registry_path.exists():
            own,own_receipt=import_completed_registry(self.root,self.registry_path,sha(self.registry_path))
            self.cache_records.update(own);import_receipt['private_generation_overlay']=own_receipt
        import_receipt['source_copy_path']=str(source_copy.relative_to(self.root))
        atomic(self.root,self.control/'confirmation/import_checks'/f'{time.time_ns()}.json',import_receipt)
        atomic(self.root,self.registry_path,self.cache_records)
        self.offsets=load(self.control/'PREVIOUS_DEFINITIONS.json')['sensitivity']['phase_offsets_deg']
        if len(self.offsets)!=30:raise RuntimeError('Frozen phase bank incomplete')
        self.architectures=[a for a in load(self.control/'PREVIOUS_DEFINITIONS.json')['architectures'] if a['id'].startswith('sso_')]
        if len(self.architectures)!=4:raise RuntimeError('All4fixed-LTANSSO variants required')
        refs=load(self.control/'SEARCH_REFERENCES_NOMINAL.json')
        self.reference_keys={c['physical_key'] for c in refs['cases']}
        self.state['archive']=[{'case_id':r['case_id']} for r in self.frozen_record['selected']]
    def register(self,case):
        folder=Path(case['folder']);marker=load(folder/'GEOMETRY_COMPLETED.json');cache=Path(marker['physics_cache']).resolve()
        if not cache.is_relative_to(self.root/'cache/trajectories'):return
        if cache.parent!=self.root/'cache/trajectories' or cache.name!=case['physical_key']:raise ValueError('Unsafe owned cache path/key')
        envelope=self.control/'confirmation/cache_specs'/(case['case_id']+'.json')
        quality=(folder/'KINEMATIC_GUARDS_COMPLETED.json').exists()
        exact(self.root,envelope,{'year':case['year'],'spec':case_spec(case),'quality':quality})
        if not (cache/'metadata.json').exists():return
        meta=load(cache/'metadata.json');current_sha=sha(cache/'metadata.json')
        states={p['satellite_id']:p['state_sha256'] for p in meta['parts']}
        if states!=marker['state_array_sha256']:raise ValueError('Regenerated states differ from immutable geometry; no relabel')
        record=self.cache_records.setdefault(case['physical_key'],{'completed':True,'owner':'constellation_search','cache_metadata_sha256':current_sha,'request_paths':[]})
        if record['owner']!='constellation_search':raise ValueError('Foreign cache ownership')
        if record['cache_metadata_sha256']!=current_sha:
            record.setdefault('generation_history',[]).append({'metadata_sha256':record['cache_metadata_sha256'],'superseded_at_utc':now(),'reason':'same stateSHA regenerated, original artifacts retained'})
            record['cache_metadata_sha256']=current_sha
        request=str(Path(case['request_path']).relative_to(self.root))
        if request not in record['request_paths']:record['request_paths'].append(request)
        record.update(last_used_unix=time.time(),latest_geometry_marker_metadata_sha256=marker['cache_metadata_sha256'],
            regenerate_command=[sys.executable,'-B','tools/constellation_confirm.py','--root',str(self.root),'--previous-root',str(self.previous),'--workers',str(self.workers),'--regenerate-envelope',str(envelope)])
        atomic(self.root,self.registry_path,self.cache_records)
    def run_cases(self,specs,year,quality=True):
        all_items=[]
        for begin in range(0,len(specs),self.chunk_size):
            if self.stop_requested():raise RuntimeError('STOP_REQUESTED at confirmation chunk boundary; incomplete remains pending')
            chunk=specs[begin:begin+self.chunk_size];cases=[self.backend.get_case(spec,year) for spec in chunk]
            self.active_keys={c['physical_key'] for c in cases};items=[];todo=[];pending_cases=[]
            try:
                for spec,case in zip(chunk,cases):
                    marker=Path(case['folder'])/('KINEMATIC_GUARDS_COMPLETED.json' if quality else 'GEOMETRY_COMPLETED.json')
                    if marker.exists():items.append(self.backend.read(case,quality));self.register(case)
                    else:todo.append(spec);pending_cases.append(case)
                if todo:
                    self.resource_gate(pending_cases)
                    returned=self.backend.execute_chunk(todo,year,quality)
                    for item in returned:self.register(item['case'])
                    items.extend(returned)
                byid={item['case']['case_id']:item for item in items}
                if len(byid)!=len(chunk):raise RuntimeError('Confirmation chunk identity mismatch')
                ordered=[byid[spec['case_id']] for spec in chunk];all_items.extend(ordered)
                for item in ordered:self.completed.append({'case_id':item['case']['case_id'],'year':year,'quality_evaluated':quality})
                atomic(self.root,self.control/'confirmation/PROGRESS.json',{'status':'running_not_adopted','completed_case_views':self.completed,'time_utc':now(),'search_rounds_added':0})
            finally:self.active_keys=set()
        return all_items
    def nominal(self,source,year):
        spec=nominal_spec(source,year,'original_or_frozen_finalist_nominal_allviews',True)
        item=self.run_cases([spec],year,True)[0];self.reference_keys.add(item['case']['physical_key'])
        return item
    def phases(self,source,year):
        if year==2025:
            if source['candidate_class']=='A_original':
                reference=load(self.control/'SEARCH_REFERENCES_PHASE30.json')
                bundle=ordered_phases(reference['measurements'],reference['cases'],2025)
                bundle['origin']='immutable_completed_original2025_phase_reference_not_new_execution';return bundle
            eligible=next(row for row in self.frozen_record['eligible'] if row['case_id']==source['case_id'])
            artifact=eligible['phase30_measurements_artifact'];path=self.root/artifact['path']
            if sha(path)!=artifact['sha256']:raise ValueError('Frozen candidate phase artifact changed')
            values=load(path)['phase30'];cases=[load(self.root/'cases'/value['case_id']/'case.json') for value in values]
            bundle=ordered_phases(values,cases,2025);bundle['origin']='immutable_completed_search2025_phase_guard_not_new_execution';return bundle
        base=nominal_spec(source,year,'holdout_matched_phase30',False)
        specs=[phase_spec(base,offset,index) for index,offset in enumerate(self.offsets)]
        results=self.run_cases(specs,year,True);bundle=ordered_phases([r['measurement'] for r in results],[r['case'] for r in results],year)
        bundle['origin']='new_confirmation_execution';return bundle
    def ssos(self,altitude,year,phase_index=None):
        specs=[]
        for arch in self.architectures:
            candidate=deepcopy(arch);candidate['altitude_m']=float(altitude)
            suffix='nominal_allviews' if phase_index is None else f'phase{phase_index+1:02d}'
            spec={'case_id':f"confirmSSO{year}_{arch['id']}_h{altitude:g}_{suffix}",'candidate_class':'SSO_reference','architecture':candidate,
                  'perturbation':{} if phase_index is None else {'phase_offsets_deg':self.offsets[phase_index]},
                  'all_site_views':phase_index is None,'role':'same_altitude_count_fixedLTAN_confirmation_denominator_not_search_round',
                  'variant_id':arch['id'],'phase_index':None if phase_index is None else phase_index+1}
            specs.append(spec)
        results=self.run_cases(specs,year,False)
        if phase_index is None:
            self.current_reference_keys={r['case']['physical_key'] for r in results}
            self.reference_keys.update(self.current_reference_keys)
        return [dict(r,variant_id=spec['variant_id']) for spec,r in zip(specs,results)]
    def sso_banks(self,altitude,year):
        nominal=self.ssos(altitude,year);banks={a['id']:[] for a in self.architectures};cases=[]
        for index in range(30):
            rows=self.ssos(altitude,year,index)
            for row in rows:banks[row['variant_id']].append(row['measurement']);cases.append(row['case'])
        return nominal,banks,cases
    def execute(self,output):
        self.gate();out=safe(self.root,output)
        if out.exists() and any(out.iterdir()) and not (out/'REQUEST.json').is_file():raise ValueError('Fresh output orSHA-verified confirmation resume required')
        out.mkdir(parents=True,exist_ok=True)
        identity=self.control/'confirmation/EXECUTION_IDENTITY.json';exact(self.root,out/'REQUEST.json',{'identity_sha256':sha(identity),'frozen_finalists_sha256':sha(self.control/'FINALISTS_FROZEN_2025.json'),
            'workers':self.workers,'chunk_size':self.chunk_size,'search_rounds_added':0})
        sources=[self.frozen_record['original_spec']]+[r['spec'] for r in self.frozen_record['selected']]
        year_results={};summaries=[]
        for year in [2025,2024]:
            nominal_items={s['case_id']:self.nominal(s,year) for s in sources};phase_bundles={s['case_id']:self.phases(s,year) for s in sources}
            original=sources[0]['case_id'];baseline=nominal_items[original]['measurement'];baseline_phase=phase_bundles[original]['values'];baseline_median=median_measurements(baseline_phase)
            sso_cache={};records={}
            for source in sources:
                sid=source['case_id'];item=nominal_items[sid];values=item['measurement'];bundle=phase_bundles[sid]
                altitude=load(item['case']['request_path'])['mission']['satellites'][0]['altitude_m']
                if altitude not in sso_cache:sso_cache[altitude]=self.sso_banks(altitude,year)
                nominalSSO,banks,SSOcases=sso_cache[altitude];SSOvalues=[r['measurement'] for r in nominalSSO]
                median_values=median_measurements(bundle['values']);nominal_guards=preservation_guards(values,baseline,nominal_altitude_m=altitude)
                median_guards=preservation_guards(median_values,baseline_median,nominal_altitude_m=altitude,phase_median=True)
                paired=evaluate_paired_guards(bundle['values'],baseline_phase);phase_guards=combine_guards(median_guards,paired)
                robust=robust_SSO_metrics(bundle['values'],nominalSSO,banks)
                targets=target_vector(values,SSOvalues);median_targets=median_target(median_values,SSOvalues)
                record={'source_case_id':sid,'candidate_class':source['candidate_class'],'year':year,'nominal_case':item['case'],
                    'nominal':values,'median30':median_values,'guard':{'nominal':nominal_guards,'median30':phase_guards},
                    'targets':targets,'median_targets':median_targets,'phase30_origin':bundle['origin'],'phase30_cases':bundle['cases'],
                    'robust_SSO':robust,'SSO_nominal_cases':[r['case'] for r in nominalSSO],'SSO_phase_cases':SSOcases,
                    'phase_target_distribution':phase_target_report(bundle['values'],baseline_phase),
                    'prefix_evidence':self.prefix_evidence[year],
                    'only_initial_phases_differ_from_original':phase_only_change(source,sources[0]),
                    'all_site_views':list(load(Path(item['case']['folder'])/'summary.json')['sites']),
                    'geometric_preservation_status':'passed' if nominal_guards['status']==phase_guards['status']=='passed' else 'failed' if 'failed' in [nominal_guards['status'],phase_guards['status']] else 'pending',
                    'adoption_status':'not_adopted','physical_fullforce_independent_cloud_status':'pending_external_stages'}
                records[sid]=record;atomic(self.root,out/f'{sid}__{year}.json',record)
                phase_csv=[]
                for row in robust['paired_rows']:
                    for metric,metrics in row['metrics'].items():
                        phase_csv.append(dict(phase_index=row['phase_index_one_based'],candidate_case_id=row['candidate_case_id'],year=year,metric=metric,
                            **metrics,all_SSO_json=json.dumps(row['all_SSO'],sort_keys=True,separators=(',',':'))))
                with (out/f'{sid}__{year}__SSO30.csv').open('w',encoding='utf-8',newline='') as stream:
                    writer=csv.DictWriter(stream,fieldnames=list(phase_csv[0]));writer.writeheader();writer.writerows(phase_csv)
                summaries.append({'case_id':sid,'year':year,'candidate_class':source['candidate_class'],'geometric_preservation_status':record['geometric_preservation_status']})
            base_record=records[original]
            for source in sources[1:]:
                sid=source['case_id'];record=records[sid];scores=objectives(record,base_record)
                selected=next(s for s in self.frozen_record['selected'] if s['case_id']==sid)
                if selected['selection_basis']=='primary_objective':
                    score=scores[selected['role']];threshold=scores['SSO_original_minimum'] if selected['role']=='SSO_ratio' else 1.
                    advantage=finite(score) and finite(threshold) and score>threshold
                else:advantage=scores['fallback_component_count']>=1
                record.update(selected_role=selected['role'],holdout_objectives=scores,
                    selected_advantage_status='held_in_this_year' if advantage else 'not_held_downgrade_no_retune',
                    downgrade_recommended=not advantage or record['geometric_preservation_status']!='passed')
                atomic(self.root,out/f'{sid}__{year}.json',record)
            year_results[year]=records
        sensitivity=[];baseline=year_results[2025][sources[0]['case_id']]
        for source in sources:
            nominal=year_results[2025][source['case_id']];request=load(nominal['nominal_case']['request_path'])
            trials=sensitivity_specs(source,request)
            for trial in trials:
                item=self.run_cases([trial],2025,True)[0];alt=trial['architecture']['altitude_m'];SSO=self.ssos(alt,2025)
                values=item['measurement'];targets=target_vector(values,[r['measurement'] for r in SSO]);guard=preservation_guards(values,baseline['nominal'],nominal_altitude_m=alt)
                lost=[]
                for key,parent_value in nominal['targets']['components'].items():
                    original_value=baseline['targets']['components'].get(key);tested=targets['components'].get(key);epsilon=.01 if 'latency' in key else 1e-12
                    if finite(parent_value) and finite(original_value) and parent_value>original_value+epsilon and (not finite(tested) or tested<=original_value+epsilon):lost.append(key)
                sensitivity.append({'source_case_id':source['case_id'],'case':item['case'],'sensitivity':trial['sensitivity'],'candidate_class':trial['candidate_class'],
                    'parent_candidate_class':source['candidate_class'],'diagnostic_reference':trial['diagnostic_reference'],'nominal':values,'targets':targets,'guard':guard,
                    'lost_nominal_advantage_components':lost,'downgrade_recommended':bool(lost) or guard['status']!='passed',
                    'phase30_for_this_perturbation':'not_run_one_parameter_nominal_sensitivity_only','adoptable':False})
        atomic(self.root,out/'SENSITIVITY_2025.json',sensitivity)
        summary={'status':'completed_confirmation_analysis','finalist_selection_sha256':sha(self.control/'FINALISTS_FROZEN_2025.json'),
                 'year_scopes':[2025,2024],'original_and_finalists':summaries,'sensitivity_cases':len(sensitivity),
                 'adopted_candidates':[],'search_rounds_added':0,'source_hashes':self.sources,
                 'limitations':['All comparison geometry is the frozen simplifiedJ2 model; independent access/fullforce/clouds/lifetime are separately pending.',
                     '2025matched phase results are reused immutably, not disguised as a new propagation.',
                     'SSOdenominator quality is not evaluated; all4fixed-LTAN geometricdenominators are retained.',
                     'Six one-parameter nominal sensitivities do not test their factorial interactions or perturbed30phase banks.',
                     'All shifted grid views are geometric metrics; existing qualityguards cover baselineK63/N8, not all260 sites.',
                     'A fixed phase shift preserves the iiduniform phase population law. Thirty matched samples are empirical evidence, not population performance assurance.',
                     'RAANplane holding does not include along-track/argument-of-latitude phase holding cost.',
                     'No2024gain may retune or replace an immutable2025-selected candidate.']}
        atomic(self.root,out/'SUMMARY.json',summary)
        files=[{'path':str(p.relative_to(self.root)),'sha256':sha(p)} for p in sorted(out.iterdir()) if p.is_file() and p.name!='ARTIFACT_MANIFEST.json']
        atomic(self.root,out/'ARTIFACT_MANIFEST.json',{'base':'new_study_root','files':files});return summary

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--previous-root');p.add_argument('--workers',type=int,default=48)
    p.add_argument('--chunk-size',type=int,default=6);p.add_argument('--freeze-finalists',action='store_true');p.add_argument('--plan-only',action='store_true');p.add_argument('--output')
    p.add_argument('--regenerate-envelope');args=p.parse_args();root=new_root(args.root)
    if args.freeze_finalists:
        with controller_lock(root):record=freeze_finalists(root)
        print(json.dumps({'status':record['status'],'selected':[r['case_id'] for r in record['selected']],'confirmation_status':'not_run'}));return
    if args.plan_only:
        record=load_frozen(root);print(json.dumps({'status':'not_run','selected':[r['case_id'] for r in record['selected']],
            'years':[2025,2024],'max_case_chunk':args.chunk_size,'same_altitude_SSO_per_phase':4,'phase_offsets':30,'sensitivity_per_design':6}));return
    runner=ConfirmationRunner(root,args.previous_root,args.workers,args.chunk_size)
    with controller_lock(root):
        if args.regenerate_envelope:
            runner.gate();envelope=load(args.regenerate_envelope);runner.backend.execute_chunk([envelope['spec']],envelope['year'],envelope['quality'])
            print(json.dumps({'status':'cache_regeneration_only_not_search_round'}));return
        if not args.output:p.error('--output required for confirmation execution')
        try:result=runner.execute(args.output)
        except Exception as exc:
            atomic(root,root/'control/confirmation/FAILED_ATTEMPT.json',{'status':'not_completed','type':type(exc).__name__,'message':str(exc),'time_utc':now(),'search_rounds_added':0});raise
        print(json.dumps({'status':result['status'],'sensitivity_cases':result['sensitivity_cases'],'search_rounds_added':0}))

if __name__=='__main__':main()
