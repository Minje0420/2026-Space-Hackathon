"""Candidate additive full-configured certificate and fixed oldVAL spread.

Wraps the unchanged f0a proof helpers. It does not replace that module's
selected-Q+recursive scope, choose a method, train, fit or call model.forward.
Source/API candidate only; Root must review before fixtures or installation.
"""
from __future__ import annotations
import argparse,copy,hashlib,json,os,sys
from pathlib import Path,PurePosixPath

CHAIN_SHA='2e8350cd5ad588e42c00d54f88ce4fe3a55b54570d2b992f57d0d55b1437889a'
REQUEST='plume_wind_les_user_configured_replication_request_v1'
SCHEMA='plume_wind_les_user_configured_replication_certificate_v1'
SPREAD='plume_wind_les_user_oldVAL600_fixed_method_spread_v1'
SPREAD_REQUEST='plume_wind_les_user_oldVAL600_fixed_method_spread_request_v1'
SEEDS=(7,17,27);RECIPES=('finetune','scratch','mixed')
def need(ok,msg):
    if not ok:raise ValueError(msg)
def read(p):return json.loads(Path(p).read_text())
def record(p):
    p=Path(p);need(p.is_file()and not p.is_symlink(),'Ordinary completed artifact required')
    with p.open('rb')as f:return {'sha256':hashlib.file_digest(f,'sha256').hexdigest(),'bytes':p.stat().st_size}
def modules(project):
    sys.path[:0]=[str(project/'scripts'),str(project/'src')]
    import les_replica_chain_user_v1 as chain
    need(record(project/'scripts/les_replica_chain_user_v1.py')['sha256']==CHAIN_SHA,'Additive reviewed full-chain source changed')
    return chain

def locked_configured_primary(profiles,project,held):
    """Exact primary weight identities; used before plans AND certificates."""
    chain=modules(project);requirements={};primary_models={}
    for profile in profiles:
        branch=profile['input_pipeline']['mode'];need(branch=='gated','Frozen fixed_step only permits gated primary')
        tasks={'denoise'}if profile['specification']['flow']['method']=='none'else{'denoise','vel','regress'}
        requirements.setdefault(branch,set()).update((t,r)for t in tasks for r in RECIPES)
        current=primary_models.setdefault(branch,{})
        visiting=set()
        def visit(info):
            rel=info['path'];need(rel not in visiting,'Configured primary dependency cycle')
            visiting.add(rel);path=chain.inside(project,rel);p=read(path.parent/'train.provenance.json');c=read(path.parent/'completion.json')
            expected={'path':rel,**c['artifacts']['best.pt']};chain.check(expected,project,held)
            need(info['sha256']==expected['sha256']and p['effective_protocol']['seed']==7 and p['branch']==branch
                 and c.get('schema')=='plume_wind_les_pipeline_aux_completion_v1'and c.get('status')=='complete',
                 'Actual locked primary configured model identity differs')
            slot=(p['task'],p['recipe']);need(slot not in current or current[slot]==expected,'One selected branch uses different primary weights for the same slot')
            current[slot]=expected
            for value in p.get('dependencies',{}).values():visit({'path':value['path'],'sha256':value['record']['sha256']})
            visiting.remove(rel)
        for value in profile['models'].values():
            if value and value.get('training_domain')=='les_pipeline_training':visit(value)
    for branch,slots in requirements.items():need(set(primary_models[branch])==slots,'Locked primary configured union is not exact full9/stripeDN3')
    return requirements,primary_models

def context(request,project,*,live):
    chain=modules(project);held={}
    pub,seals=chain._detectors(request['detector_publication'],project,held)
    lock=chain._selection_lock(request['selection_lock'],project,held)
    need(request['full_recipe_authority']==lock['full_recipe_authority'],'Configured certificate must use the exact user authority in the winner lock')
    chain.full_recipe_authority(request['full_recipe_authority'],project,held)
    need(pub['protocol_uid']==lock['protocol_uid']==request['protocol_uid'],'Protocol mismatch')
    events=chain.ledger_events(request['ledger_prefix'],project,held,
        producer_project=pub['producer_project']if live else None,require_live=live)
    archive=chain.check(request['controller_archive'],project,held)
    need(record(archive)==record(__file__),'Returned certificate controller differs from actual issuing source')
    import les_final as final
    items,uid,_,_=final.load_selection_reports(lock['selection_reports'],project,held)
    selected={};profiles=[]
    for role,identity in lock['selections'].items():
        matches=[i for i in items if i['record']['key']==identity['key']and i['record']['method_binding_sha256']==identity['method_binding_sha256']]
        need(matches,'Locked actual primary item missing')
        profile=read(chain.check(matches[0]['method']['profile'],project,held))['profile']
        selected[role]={'identity':identity,'profile':profile}
        profiles.append(profile)
    requirements,primary_models=locked_configured_primary(profiles,project,held)
    return chain,held,pub,seals,lock,events,selected,requirements,primary_models
def build(request,project,*,live=True):
    project=Path(project).resolve();need(request.get('schema')==REQUEST,'Wrong configured-certificate request')
    chain,held,pub,seals,lock,events,selected,requirements,primary_models=context(request,project,live=live)
    groups=request['groups'];need(set(groups)==set(requirements),'Exact union of selected configured branches required')
    summaries={};all_paths={}
    for branch,slots in requirements.items():
        rows=groups[branch];need(len(rows)==3 and{r['seed']for r in rows}==set(SEEDS),'Exact own7/17/27 configured groups required')
        templates={};training_inputs=None;group_rows=[]
        for row in sorted(rows,key=lambda r:r['seed']):
            seed=row['seed'];need(row['detector_seal']==seals[seed],'Foreign/primary child seal reuse')
            own_profile=row['pipeline_profile'];need(own_profile['mode']==branch and own_profile['detector']['seal']==seals[seed]
                and own_profile.get('diagnostic_only')is False,'Actual own-G ordinary pipeline required')
            models={};slotmap={}
            for value in row['models']:
                path=chain.check(value,project,held);need(path.name=='best.pt','Only completed best checkpoint')
                ck,evidence=chain._strict_model(path,project);chain.hold_files(evidence['held_files'],project,held)
                p=read(path.parent/'train.provenance.json');slot=(p['task'],p['recipe'])
                need(slot in slots and slot not in slotmap,'Unexpected/missing/duplicate configured slot')
                if seed==7:need(value==primary_models[branch][slot],'Seed7 templates are not the exact locked configured+recursive checkpoints')
                need(p['effective_protocol']['seed']==seed and p['branch']==branch and p['protocol_uid']==pub['protocol_uid']
                     and p['pipeline_profile']==own_profile and ck['pipeline_profile_sha256']==chain.digest(own_profile),
                     'Completed configured model uses another seed/G/domain')
                raw=chain._underlying_train001(p,project,held)
                if training_inputs is None:training_inputs=raw
                else:need(raw==training_inputs,'Underlying full12 TRAIN001/RB001 differs')
                normal=chain.normalized_training(p)
                if seed==7:templates[slot]=normal
                else:need(normal==templates[slot],'Configured unused/direct/training-only recipe,architecture,cohort,init or budget changed')
                for cache_ref in[*p['training_caches'],p['calibration_cache']]:
                    manifest,profile=chain._cache(cache_ref,branch,project,held)
                    need(profile==own_profile and profile['detector']['seal']==seals[seed],'Cross-seed G cache')
                    need(not manifest.get('base_cache')and not manifest.get('dependencies'),
                         'Original training uses base caches; live augmented features must not be replaced by stale derived arrays')
                need(p['calibration_cache']['input']['name']=='les_cal_rb'and p['calibration_cache']['samples']==300
                     and p['calibration_cache']['input']['role']=='cal','Full own CAL_RB checkpoint choice only')
                job=chain._event_job(p,seed,seals[seed],request['selection_lock'],pub,events,project,context=request,held=held)
                rel=value['path'];need(rel not in all_paths or all_paths[rel]==seed,'One trained model reused across seeds');all_paths[rel]=seed
                models[rel]={'checkpoint':value,'task':p['task'],'recipe':p['recipe'],'job':job,'dependencies':p.get('dependencies',{}),
                    'provenance':chain.reference(path.parent/'train.provenance.json',project),
                    'TRAIN_caches':p['training_caches'],'CAL_cache':p['calibration_cache']}
                slotmap[slot]=rel
            need(set(slotmap)==slots,'All9 flow /DN3 stripe slots must actually complete')
            for rel,model in models.items():
                expected_graph={}if model['task']=='denoise'else{'denoiser':'denoise'}if model['task']=='vel'else{'denoiser':'denoise','velocity':'vel'}
                need(set(model['dependencies'])==set(expected_graph),'Exact original DN→VEL→RG dependency graph required')
                for name,dependency in model['dependencies'].items():
                    target=dependency['path'];need(target in models and models[target]['recipe']==model['recipe']
                        and models[target]['task']==dependency['task']==expected_graph[name]
                        and target==slotmap[(expected_graph[name],model['recipe'])]
                        and models[target]['checkpoint']['sha256']==dependency['record']['sha256'],
                        'Configured dependency is foreign, mixed recipe, incomplete or another seed')
            group_rows.append({'seed':seed,'detector_seal':seals[seed],'pipeline_profile':own_profile,'models':models})
        summaries[branch]={'required_slots':[list(x)for x in sorted(slots)],'seeds':group_rows}
    chain.verify_holds(held,project)
    return {'schema':SCHEMA,'status':'complete','scope':'all_configured_models_and_recursive_dependencies',
        'protocol_uid':pub['protocol_uid'],'primary_selections':lock['selections'],'selection_lock':request['selection_lock'],
        'request':copy.deepcopy(request),'groups':summaries,'holds':held,'selected_recursive_scope_not_replaced':True,
        'replica_validation_used_for_selection':False,'model_forward_calls':0,'GPU_jobs_admitted':0}
def verify(ref,project,*,held=None):
    chain=modules(project);current={}if held is None else held
    doc=read(chain.check(ref,project,current));need(doc.get('schema')==SCHEMA and doc.get('status')=='complete','Full configured certificate missing')
    expected=build(doc['request'],project,live=False);need(doc==expected,'Configured certificate no longer matches original artifacts')
    chain.hold_files(doc['holds'],project,current)
    return {'status':'complete','reference':ref,'scope':doc['scope'],'protocol_uid':doc['protocol_uid'],'checked_seeds':list(SEEDS)}
def old_spread(request,project,*,live=True):
    """Report the fixed method's original fullN records; no new score/chooser."""
    need(request.get('schema')==SPREAD_REQUEST,'Wrong fixed oldVAL spread request')
    chain,held,pub,seals,lock,events,selected,_,_=context(request,project,live=live)
    import les_report as report
    fixed=[{'record':lock['selections'][role]}for role in('general','target')]
    verified=chain.verify_scope(request['selected_recursive_scope'],project,selections=fixed,held=held)
    need(verified.get('status')=='complete','Original selected+recursive f0a scope must verify first')
    scope=read(chain.check(request['selected_recursive_scope'],project,held))
    need(scope['request']['selection_lock']==request['selection_lock']
         and scope['request']['detector_publication']==request['detector_publication'],
         'OldVAL spread must use the same actual locked/published own-seed scope')
    need(set(request['protocols'])==set(lock['selections']),'Both fixed purposes need explicit spread, aliases may reference same wave')
    protocols={};facts={}
    for role,rows in request['protocols'].items():
        matching=[p for p in scope['protocols']if role in p['roles']]
        need(len(matching)==1,'One exact original scoped primary purpose required')
        scoped_seeds={row['seed']:row for row in matching[0]['seeds']}
        need(len(rows)==3 and{r['seed']for r in rows}==set(SEEDS),'Full fixed7/17/27 spread required')
        output=[];primary_options=None
        for row in sorted(rows,key=lambda r:r['seed']):
            path=chain.inside(project,row['wave']);manifest=read(path/'run_manifest.json')
            need(manifest.get('split')=='val600'and manifest.get('samples')==600 and manifest.get('only')==row['key'],
                 'Standalone exact fixed-method oldVAL600 required, no crossgrid ranking')
            values,mref=report.load_wave(path,facts,project);chain.check(mref,project,held)
            matches=[v for v in values if v['record']['key']==row['key']]
            need(len(matches)==1 and matches[0]['record']['subsets']['all']['n']==600,'Full old600 denominator required')
            item=matches[0];profile=read(chain.check(item['method']['profile'],project,held))['profile']
            scoped=scoped_seeds[row['seed']];scoped_method=scoped['result_references'][0]
            need(chain.digest(profile)==scoped['pipeline_profile_sha256']
                 and row['key']==scoped_method['key']
                 and item['record']['method_binding_sha256']==scoped_method['method_binding_sha256'],
                 'OldVAL full profile/weights/RAFT/alpha/source differs from actual same-seed f0a scope')
            need(profile['input_pipeline']['detector']['seal']==seals[row['seed']],'OldVAL used another seed detector')
            options=chain.logical_options(profile,row['key'])
            if row['seed']==7:
                need(options==chain.logical_options(selected[role]['profile'],lock['selections'][role]['key']),'OldVAL primary differs from frozen options');primary_options=options
            else:need(options==primary_options,'Replica oldVAL changed chosen options')
            job_events=[e for e in events if e.get('job_id')==row['job_id']]
            ad=[e for e in job_events if e.get('event')=='ADMIT'];end=[e for e in job_events if e.get('event')=='END']
            starts=[e for e in job_events if e.get('event')=='PROCESS_START'];finished=[e for e in job_events if e.get('event')=='PROCESS_END'];owners=[e for e in job_events if e.get('event')=='START']
            need(len(ad)==len(end)==len(starts)==len(finished)==len(owners)==1 and ad[0].get('kind')=='evaluation'
                 and end[0].get('reason')=='ml_command_complete'and end[0].get('command_returncode')==0
                 and finished[0].get('returncode')==0,'Actual unique successful original evaluation process/owner ENDs required')
            times=[chain.stamp(x)for x in(lock['created_utc'],ad[0]['utc'],owners[0]['utc'],starts[0]['utc'],finished[0]['utc'],end[0]['utc'])]
            need(times==sorted(times),'Fixed options must predate causal ADMIT/START/process/END')
            argv=starts[0]['expected_exec_argv']
            if row.get('wrapped_execution') is not None:
                policy=chain.job_policy(project,held)
                argv,_=policy.inner_training_argv({'ADMIT':ad[0],'PROCESS_START':starts[0]},pub['producer_project'],
                    'scripts/les_pipeline.py',profile['source_files']['scripts/les_pipeline.py'],
                    wrapped_evidence=row['wrapped_execution'],project=project,held=held)
            need(argv[3].endswith('/scripts/les_pipeline.py')and'--fit'not in argv
                and'--final'not in argv and argv[argv.index('--split')+1]=='val600'and argv[argv.index('--only')+1]==row['key'],
                'OldVAL spread must not fit, train, rank or invoke protected final')
            producer=PurePosixPath(pub['producer_project'])
            need(argv[argv.index('--spec')+1]==str(producer/profile['spec']['path'])
                 and argv[argv.index('--output-dir')+1]==str(producer/row['wave'])
                 and ad[0].get('input_files',{}).get(str(producer/request['selection_lock']['path']))==request['selection_lock']['sha256'],
                 'Borrowed evaluation job/spec/output or missing fixed options authority')
            for name,value in profile['source_files'].items():
                need(ad[0].get('source_files',{}).get(str(producer/name))==value['sha256'],'Evaluation numerical source differs from actual profile')
            need(not(ad[0].get('source_files',{}).keys()&ad[0].get('input_files',{}).keys()),'Evaluation source/input conflict')
            admitted={**ad[0].get('source_files',{}),**ad[0].get('input_files',{})}
            for name,value in profile['dependency_files'].items():
                need(admitted.get(str(producer/name))==value['sha256'],'Evaluation did not bind actual configured model/input dependencies')
            if row['key'].endswith('_cal'):
                bank=project/'outputs/les/pipeline/calibration'/(chain.digest(profile)+'.json');bankref=chain.reference(bank,project);chain.check(bankref,project,held)
                need(ad[0].get('input_files',{}).get(str(producer/bankref['path']))==bankref['sha256'],'Evaluation did not freeze its own preexisting CAL bank')
            output.append({'seed':row['seed'],'key':row['key'],'method_binding_sha256':item['record']['method_binding_sha256'],
                'record':item['record'],'manifest':mref,'normal_END':end[0]['event_sha256']})
        protocols[role]=output
    chain.verify_holds(held,project)
    return {'schema':SPREAD,'status':'complete','protocol_uid':pub['protocol_uid'],'selection_lock':request['selection_lock'],
        'selected_recursive_scope':request['selected_recursive_scope'],
        'purpose':'fixed method spread only; never primary/replica option selection','protocols':protocols,'holds':held,
        'request':copy.deepcopy(request),
        'original_numerical_score_records_unchanged':True,'all600_cases_in_denominator':True,'no_fit_or_selection':True}

def verify_old_spread(ref,project,*,held=None):
    chain=modules(project);current={}if held is None else held
    doc=read(chain.check(ref,project,current))
    need(doc.get('schema')==SPREAD and doc.get('status')=='complete','Completed fixed-method oldVAL600 spread required')
    expected=old_spread(doc['request'],project,live=False);need(doc==expected,'Actual fixed-method spread changed')
    chain.hold_files(doc['holds'],project,current)
    return {'status':'complete','reference':ref,'protocol_uid':doc['protocol_uid'],'selection_lock':doc['selection_lock'],
        'selected_recursive_scope':doc['selected_recursive_scope'],'checked_seeds':list(SEEDS),'no_fit_or_selection':True}
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--project',required=True)
    action=ap.add_mutually_exclusive_group(required=True);action.add_argument('--request');action.add_argument('--verify');action.add_argument('--old-spread');action.add_argument('--verify-old-spread')
    ap.add_argument('--output');a=ap.parse_args();project=Path(a.project).resolve()
    if a.verify_old_spread:
        chain=modules(project);path=Path(a.verify_old_spread).resolve();doc=read(path)
        need(doc.get('schema')==SPREAD and doc==old_spread(doc['request'],project,live=False),'OldVAL fixed spread changed')
        value={'status':'complete'}
    elif a.verify:
        chain=modules(project);value=verify(chain.reference(Path(a.verify).resolve(),project),project)
    else:
        need(a.output,'Fresh immutable certificate output required');value=old_spread(read(a.old_spread),project)if a.old_spread else build(read(a.request),project)
        out=Path(a.output).resolve();need(out.is_relative_to(project/'verification'),'Portable proof belongs below project/verification')
        out.parent.mkdir(parents=True,exist_ok=True)
        with out.open('x')as f:json.dump(value,f,sort_keys=True,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
    print(json.dumps({'status':value['status'],'no_model_forward_or_admission':True}))

if __name__=='__main__':main()
