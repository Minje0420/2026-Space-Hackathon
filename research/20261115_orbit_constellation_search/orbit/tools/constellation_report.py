"""Evidence-bound Korean report assembly. No producer, selection or physics writes.

Final reports require a science-only readiness gate. The full completion audit
and delivery seal are deliberately downstream of the report, avoiding cycles.
"""
from pathlib import Path,PureWindowsPath,PurePosixPath
from datetime import datetime,timezone
from collections import Counter
import argparse,hashlib,json,math,re,string

ROOT_NAME='20261115_orbit_constellation_search'
SECTION_ORDER=('original','sun','search','P1','P2','P3','P4','P5','finalists','preservation','upkeep','eol','attitude','fullforce','independent','clouds','proven','unproven','limitations','unrun')
TITLES={'original':'원안 군집 결과와 제안서 문장','sun':'태양이 허용하는 범위','search':'탐색의 실제 범위','P1':'P1 겨울','P2':'P2 같은 고도 SSO 대비','P3':'P3 단일 지점과 신고 후 대기','P4':'P4 엄격한 통과','P5':'P5 궤도 유지와 수명','finalists':'동결된 최종 후보와 변경 비용','preservation':'원안에서 달라지지 않은 것','upkeep':'유지제어 예산','eol':'추력 없는 수명','attitude':'자세 분야 요구사항','fullforce':'전체 힘 모델과 J2의 차이','independent':'독립 관측 기하','clouds':'가정한 구름','proven':'입증된 것','unproven':'입증되지 않은 것','limitations':'모델 한계','unrun':'실행하지 못한 것과 실패한 것'}
CLASSES={'A_original':'Class A·원안','A':'Class A','B':'Class B·규격 변경','C_future':'Class C·향후 구조 변경','SSO_reference':'SSO 비교군','common':'공통','historical_reference_outside_search':'검색 범위 밖 비교군'}
PROBLEM_OUTCOMES={'solved':'해결','improved':'개선','not_solved_tested_scope':'시험한 범위에서 해결하지 못함','pending':'판정 대기'}
SCIENCE_COMMON={'D00','S00','S10','I00','S20','S21','S22','S23','S24','R00','R00b'}
SCIENCE_DESIGN=('S30','S31','S32','S33','S40','S41','S42')
GUARDS=('point_year','point_spring90','point_summer90','pass_year','days_one','days_two','zero_run','mean_pass_time','share60','body_rate','altitude_min','altitude_max','lifetime25')
N8=('N8_incheon_sudokwon','N8_samcheok_lng','N8_pyeongtaek_lng','N8_daejeon','N8_daegu','N8_gwangju','N8_tongyeong_lng','N8_jeju_lng')
DISCLOSURES={'free_j2','free_fullforce','controlled_budget','gcrs_elements_cip_diagnostic','wet50_five_year_ideal','native30_coarse_failed','native15_actual_separate','phase_population_invariance','representative_eol_not_maintained_terminal','synthetic_clouds','loose_bound','shared_geometry','independent_geometry_backend_limit'}

class ReportError(ValueError):pass
class PendingSource(ReportError):pass
def require(test,message):
    if not test:raise ReportError(message)
def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()
def canonical(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def finite(value):return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value)
def number(value,digits=3):
    require(finite(value),'Nonfinite/unidentified values must retain censoring, not become a number')
    return f'{value:,.0f}' if float(value).is_integer() else f'{value:,.{digits}f}'
def pointer(document,path):
    if path=='':return document
    require(isinstance(path,str) and path.startswith('/'),'JSON Pointer must be empty or start with /')
    value=document
    for part in path[1:].split('/'):
        part=part.replace('~1','/').replace('~0','~')
        try:value=value[int(part)] if isinstance(value,list) else value[part]
        except (KeyError,IndexError,TypeError,ValueError) as exc:raise PendingSource('Unpublished JSON Pointer: '+path) from exc
    return value
def ratio_record(numerator,denominator):
    require(finite(numerator) and finite(denominator) and numerator>=0 and denominator>=0,'Ratio counts must be finite nonnegative values')
    value=numerator/denominator if denominator else None
    return {'numerator':numerator,'denominator':denominator,'ratio':value,'percent':None if value is None else value*100}
def render_ratio(value,unit='',multiplier=True):
    base=f"{number(value['numerator'])}{unit}/{number(value['denominator'])}{unit}"
    if not value['denominator']:return base+'; 분모가 없어 비율 미정'
    return base+f" = {number(value['percent'])}%"+(f"; {number(value['ratio'])}배" if multiplier else '')
def classify_line(candidate_class,text):
    require(candidate_class in CLASSES,'Explicit known candidate class required')
    pieces=re.split(r'(?<=[다함됨음])\.\s+',text.strip())
    return ' '.join(f'[{CLASSES[candidate_class]}] {piece}' for piece in pieces if piece)
def lint_sentence(text,candidate_class,tags=()):
    require('|' not in text and '\n' not in text,'Report statements cannot contain Markdown tables or multiline payloads')
    positive=[r'전국\s*(?:실제\s*)?시설.*(?:매일|하루).*?(?:두\s*번|2\s*회).*보장',r'일반적(?:으로|인).*2[.]?5\s*배.*(?:달성|보장)',r'모든\s*지점.*매일.*관측.*보장',r'실제\s*(?:촬영|메탄\s*검출).*성공.*(?:입증했다|달성했다|보장한다)',r'자세\s*하드웨어.*(?:인증했다|능력을\s*입증했다)',r'전역(?:적으로)?\s*불가능.*증명']
    require(not any(re.search(pattern,text) for pattern in positive),'Prohibited universal/physical-success claim')
    if candidate_class in {'B','C_future'}:require(not re.search(r'(?:제안서의?\s*)?원안(?:으로|이다|이다고)|제안서\s*설계(?:로\s*확정|이다)',text),'Class B/C cannot be called the proposal original')
    if 'shared_geometry'in tags:require(not re.search(r'독립\s*관측\s*기하(?:를)?\s*(?:검증했다|통과했다)',text),'Shared-geometry propagation is not independent geometry')
    if 'loose_bound'in tags:require(not re.search(r'(?:달성\s*가능한|최적|도달\s*가능한)\s*상한',text),'Loose proven bound cannot be called attainable optimum')
    if 'relaxed_sun'in tags:require('주 성능' not in text and '임무 달성' not in text,'Relaxed-Sun sensitivity is not headline mission performance')
    if 'diagnostic_failed'in tags:require(not re.search(r'(?:정확도|수렴|모델\s*일치).*통과했다',text),'Failed diagnostic cannot become broad validation passed')
    return True
def validate_template(text,fields):
    stripped=text
    used=[]
    for literal,key,fmt,conversion in string.Formatter().parse(text):
        require(not fmt and not conversion,'Formatting operations belong to typed values, not arbitrary templates')
        if key is not None:require(re.fullmatch('[A-Za-z_][A-Za-z0-9_]*',key) is not None,'Simple named value placeholders required');used.append(key);stripped=stripped.replace('{'+key+'}','')
    require(set(used)==set(fields),'Unused/missing typed values in statement')
    require(not re.search(r'\d',stripped),'Uncited numeric literal in report template; bind a source/JSON Pointer value instead')

class Builder:
    def __init__(self,root,config):
        lexical=Path(root).absolute();require(not lexical.is_symlink(),'Linked report root forbidden');self.root=lexical.resolve()
        require(self.root.name==ROOT_NAME,'Only the new isolated root may receive reports')
        self.config=config;self.cache={};self.source_artifacts={};self.pending=[];self.claims=[];self.sections={key:[] for key in SECTION_ORDER};self.frozen=None
    def path(self,value):
        p=Path(str(value))
        if p.is_absolute() and p.resolve().is_relative_to(self.root):target=p
        elif p.is_absolute() or PureWindowsPath(str(value)).is_absolute() or PurePosixPath(str(value)).is_absolute():
            parts=PureWindowsPath(str(value)).parts if PureWindowsPath(str(value)).drive else PurePosixPath(str(value)).parts
            require(ROOT_NAME in parts,'External source path requires an immutable copied input alias');target=self.root.joinpath(*parts[parts.index(ROOT_NAME)+1:])
        else:target=self.root/p
        require(target.resolve(strict=False).is_relative_to(self.root),'Report artifact escapes new root')
        for node in [target,*target.parents]:
            if node==self.root:break
            require(not node.is_symlink() and not getattr(node,'is_junction',lambda:False)(),'Linked report artifact forbidden')
        return target
    def source(self,identity):
        if identity in self.cache:return self.cache[identity]
        record=self.config['sources'].get(identity)
        if not record or not record.get('path') or not record.get('sha256'):raise PendingSource('Source not published: '+identity)
        if record.get('read_scope')=='2024_outcome' and self.frozen is None:raise PendingSource('Holdout outcome is not read before audited frozen 2025 selection')
        p=self.path(record['path'])
        if not p.is_file():raise PendingSource('Source not returned: '+identity)
        require(sha(p)==record['sha256'],'Source SHA changed: '+identity)
        try:value=json.loads(p.read_text(encoding='utf-8'))
        except (ValueError,UnicodeError) as exc:raise ReportError('Corrupt source JSON: '+identity) from exc
        self.source_artifacts[identity]={'path':p.relative_to(self.root).as_posix(),'sha256':record['sha256']};self.cache[identity]=value;return value
    def value(self,record):
        require(set(record)=={'source','pointer'},'Every numeric/value input must be exactly a source and JSON Pointer')
        return pointer(self.source(record['source']),record['pointer'])
    def freeze_gate(self):
        identity=self.config.get('frozen_finalists_source')
        if not identity:raise PendingSource('Frozen finalist source not configured')
        frozen=self.source(identity);record=self.config['sources'][identity];p=self.path(record['path']);companion=p.with_suffix('.sha256')
        if not companion.is_file():raise PendingSource('Immutable finalist companion hash missing')
        require(companion.read_text().split()[0]==record['sha256'],'Frozen finalist SHA companion mismatch')
        require(frozen['selection_year']==2025 and not frozen['holdout_used_for_selection'] and frozen['never_read2024_outcomes'],'Finalist selection scope is not 2025-only')
        require(len(frozen['selected'])<=3 and all(r['candidate_class'] in {'A','B'} for r in frozen['selected']),'Only up-to-three selected A/B finalists')
        self.frozen=frozen;return frozen
    def science_readiness(self):
        frozen=self.freeze_gate();source=self.config.get('science_readiness_source')
        if not source:raise PendingSource('Science-only readiness source not configured')
        gate=self.source(source);checks={r['id']:r for r in gate['checks']};mapping=self.config.get('audit_design_keys',{})
        expected_ids={frozen['original_spec']['case_id'],*[r['case_id'] for r in frozen['selected']]}
        require(set(mapping)==expected_ids,'Science readiness designs differ from frozen original/finalists')
        required=set(SCIENCE_COMMON)|{code+':'+mapping[sid] for sid in expected_ids for code in SCIENCE_DESIGN}
        missing=sorted(required-set(checks));pending=sorted(key for key in required&set(checks) if checks[key]['status']!='passed')
        if missing or pending:raise PendingSource('Mandatory actual science evidence incomplete: '+','.join(missing+pending))
        return {'status':'passed_science_only','scope':'not_goal_complete; excludes report/claims/overlay/final seal and final reporting regression',
            'source':self.source_artifacts[source],'required_check_ids':sorted(required),'unmet_scientific_targets_are_allowed':True,'full_completion_audit_and_seal':'downstream_not_run_by_report_builder'}
    def typed(self,record):
        kind=record['format'];digits=record.get('digits',3);unit=record.get('unit','');refs=[]
        def get(name):
            ref=record[name];refs.append(ref);return self.value(ref)
        if kind=='scalar':
            value=get('value');return (number(value,digits)+unit if value is not None else '미정·검열 범위는 원자료 참조'),value,refs
        if kind=='text':
            value=get('value');require(isinstance(value,(str,bool,list)),'Text value must retain a source value');return str(value),value,refs
        if kind=='ratio':
            value=ratio_record(get('numerator'),get('denominator'));return render_ratio(value,unit,record.get('multiplier',True)),value,refs
        if kind=='rate':
            n,d=get('numerator'),get('denominator');require(finite(n) and finite(d) and n>=0 and d>0,'Invalid rate normalization')
            value={'numerator':n,'denominator':d,'rate':n/d,'numerator_unit':record['numerator_unit'],'denominator_unit':record['denominator_unit']}
            return f"{number(n,digits)}{record['numerator_unit']}/{number(d,digits)}{record['denominator_unit']} = {number(n/d,digits)}{unit}",value,refs
        if kind=='difference':
            original,candidate=get('original'),get('candidate');require(finite(original) and finite(candidate),'Difference requires two identified values')
            value={'original':original,'candidate':candidate,'candidate_minus_original':candidate-original}
            return f"원안 {number(original,digits)}{unit}; 비교값 {number(candidate,digits)}{unit}; 차이(비교값−원안) {candidate-original:+,.{digits}f}{unit}",value,refs
        raise ReportError('Unsupported typed format: '+kind)
    def evidence(self,refs,extra=()):
        ids=sorted({r['source'] for r in refs}|set(extra))
        for identity in ids:self.source(identity)
        require(bool(ids),'A report number/claim must cite actual hashed evidence')
        return [dict(self.source_artifacts[identity],source_id=identity,pointers=sorted({r['pointer'] for r in refs if r['source']==identity})) for identity in ids]
    def append(self,row):
        section=row['section'];require(section in self.sections,'Unknown report section');kind=row['class'];values=row.get('values',{});validate_template(row['text_template'],values)
        formatted={};numbers={};refs=[]
        for key,record in values.items():formatted[key],numbers[key],origins=self.typed(record);refs.extend(origins)
        text=row['text_template'].format(**formatted);lint_sentence(text,kind,row.get('scope_tags',[]));evidence=self.evidence(refs,row.get('evidence_sources',[]))
        scope=row['scope'];require(bool(scope) and row.get('run'),'Every claim requires run and scope')
        citation=', '.join(f"{r['path']}"+(' '+','.join('#'+p for p in r['pointers']) if r['pointers'] else '') for r in evidence)
        require(isinstance(scope,str) and '\n' not in scope and '|' not in scope,'One-line scope required')
        line='- '+classify_line(kind,text)+' [범위: '+scope+'] [근거: '+citation+']';self.sections[section].append(line)
        self.claims.append({'claim_id':row['claim_id'],'sentence':classify_line(kind,text),'number':numbers,'run':row['run'],'scope':scope,'class':kind,'status':row['status'],'evidence':evidence,'section':section})
    def merge_base(self,identity):
        value=self.source(identity);rows=value if isinstance(value,list) else value['claims']
        for original in rows:
            row=json.loads(json.dumps(original));require(set(['sentence','number','run','scope','class','status','claim_id','evidence'])<=set(row),'Base claim schema incomplete')
            lint_sentence(row['sentence'],row['class'])
            for item in row['evidence']:
                p=self.path(item['path']);require(p.is_file() and sha(p)==item['sha256'],'Base-claim primary evidence changed')
            # Exact existing claim content is retained, while report prose can be shorter and more explicit through typed statements.
            self.claims.append(row)
    def problems(self,final):
        definitions=self.config.get('problem_conclusions',{})
        for key in ['P1','P2','P3','P4','P5']:
            row=definitions.get(key)
            if not row:
                if final:raise PendingSource('Problem conclusion absent: '+key)
                self.sections[key].append('- [공통] 판정: 판정 대기. 실제 탐색·확인 증거가 필요하다.');continue
            outcome=row['outcome'];require(outcome in PROBLEM_OUTCOMES,'Unknown problem verdict')
            if final:require(outcome!='pending','Final problem verdict remains pending')
            observed=self.value(row['verdict_source']);require(observed==outcome,'Problem verdict differs from source record')
            if outcome=='solved':
                required=row.get('requires_true',[]);require(bool(required) and all(self.value(ref) is True for ref in required),'Solved claim requires explicit actual true criteria')
            body=dict(row,claim_id='problem_'+key,section=key,status=outcome,text_template='판정: '+PROBLEM_OUTCOMES[outcome]+'. '+row['reason_template'])
            body.setdefault('values',{});body.setdefault('class','common');body.setdefault('scope','tested finite scope only; not global impossibility');body.setdefault('run','problem outcome evidence')
            body['evidence_sources']=list(set(body.get('evidence_sources',[])+[row['verdict_source']['source']]))
            self.append(body)
    def preservation(self,final):
        rows=self.config.get('guard_comparisons',[]);coverage=Counter()
        for index,row in enumerate(rows):
            fields={};parts=[]
            for scope in ['nominal','median30','physical']:
                if scope not in row:continue
                value=row[scope];fields[scope]={'format':'difference','original':value['original'],'candidate':value['candidate'],'unit':row.get('unit',''),'digits':row.get('digits',3)};parts.append({'nominal':'명목','median30':'위상 중앙값','physical':'물리'}[scope]+' {'+scope+'}')
            require(bool(fields),'Guard row lacks actual before/after values')
            self.append({'claim_id':'guard_'+str(index),'section':'preservation','class':row['class'],'scope':row['scope'],'run':row['run'],'status':row['status'],
                'text_template':row['label']+': '+'; '.join(parts),'values':fields,'evidence_sources':row.get('evidence_sources',[])})
            coverage[(row['source_case_id'],row['metric'])]+=1
        if final:
            expected=[r['case_id'] for r in self.frozen['selected']] or [self.frozen['original_spec']['case_id']]
            for sid in expected:
                missing=[metric for metric in (*GUARDS,*N8) if not coverage[(sid,metric)]]
                if missing:raise PendingSource('Actual side-by-side guard values missing for '+sid+': '+','.join(missing))
    def assemble(self,mode):
        require(mode in {'draft','final'},'mode must be draft/final');final=mode=='final';readiness={'status':'pending','scope':'not_goal_complete'}
        if final:readiness=self.science_readiness()
        elif self.config.get('frozen_finalists_source'):
            try:self.freeze_gate()
            except PendingSource as exc:self.pending.append(str(exc))
        for identity in self.config.get('base_claim_sources',[]):
            try:self.merge_base(identity)
            except PendingSource as exc:
                if final:raise
                self.pending.append(str(exc))
        for row in self.config.get('statements',[]):
            try:self.append(row)
            except PendingSource as exc:
                if final:raise
                self.pending.append(row.get('claim_id','statement')+': '+str(exc))
        for operation in [self.problems,self.preservation]:
            try:operation(final)
            except PendingSource as exc:
                if final:raise
                self.pending.append(str(exc))
        ids=[r['claim_id'] for r in self.claims];require(len(ids)==len(set(ids)),'Duplicate claim_id would hide or overwrite an earlier claim')
        if final:
            missing=[key for key in SECTION_ORDER if not self.sections[key]]
            if missing:raise PendingSource('Required report sections have no actual cited statement: '+','.join(missing))
            tags={tag for row in self.config.get('statements',[]) for tag in row.get('scope_tags',[])}
            require(DISCLOSURES<=tags,'Required scientific scope disclosures missing: '+','.join(sorted(DISCLOSURES-tags)))
        title='궤도 군집 검증 최종 보고' if final else '궤도 군집 검증 초안 — 전체 작업 완료 아님'
        lines=['# '+title,'','- [공통] 상태: '+('과학 실행 증거를 조립했다. 전체 완료 감사와 봉인은 후속 단계다.' if final else '초안이다. 대기 중인 실행을 완료로 표시하지 않는다.'),'']
        for key in SECTION_ORDER:
            lines.extend(['## '+TITLES[key],'']);lines.extend(self.sections[key] or ['- [공통] 상태: 실제 근거 대기.']);lines.append('')
        if self.pending:lines.extend(['## 초안의 대기 항목','',*('- [공통] '+text for text in self.pending),''])
        text='\n'.join(lines);require(not re.search(r'^\s*\|.*\|\s*$',text,re.M),'Markdown table detected')
        for identity,record in self.source_artifacts.items():require(sha(self.path(record['path']))==record['sha256'],'Source mutated during report assembly: '+identity)
        return {'report':text,'claims':{'claims_schema_version':'1.0','status':'assembled_science_only_not_goal_complete' if final else 'draft_not_goal_complete','claims':self.claims,
            'source_artifacts':self.source_artifacts,'input_canonical_sha256':canonical(self.config),'pending':self.pending},'readiness':readiness}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--input',required=True);parser.add_argument('--mode',choices=['draft','final'],default='draft');args=parser.parse_args()
    root=Path(args.root);input_path=Path(args.input);input_path=input_path if input_path.is_absolute() else root/input_path;config=json.loads(input_path.read_text(encoding='utf-8'))
    builder=Builder(root,config);require(builder.path(input_path)==input_path,'Report input must live in new isolated root');source_sha=sha(Path(__file__));input_sha=sha(input_path)
    result=builder.assemble(args.mode)
    names=('REPORT_KO.md','CLAIMS.json','control/REPORT_SCIENCE_READINESS.json','control/REPORT_BUILD.json') if args.mode=='final' else ('REPORT_DRAFT_KO.md','CLAIMS_DRAFT.json','control/REPORT_DRAFT_SCIENCE_READINESS.json','control/REPORT_DRAFT_BUILD.json')
    paths=[builder.path(name) for name in names];require(not any(p.exists() for p in paths),'Fresh report names required; never overwrite earlier reports or claims')
    require(source_sha==sha(Path(__file__)) and input_sha==sha(input_path),'Report source/input changed during assembly')
    for p in paths:p.parent.mkdir(parents=True,exist_ok=True)
    with paths[0].open('x',encoding='utf-8') as stream:stream.write(result['report'])
    for p,value in [(paths[1],result['claims']),(paths[2],result['readiness'])]:
        with p.open('x',encoding='utf-8') as stream:json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    receipt={'status':'report_assembled_science_only' if args.mode=='final' else 'draft_not_goal_complete','created_at_utc':datetime.now(timezone.utc).isoformat(),'mode':args.mode,'input':{'path':input_path.relative_to(builder.root).as_posix(),'sha256':input_sha},
        'report_source_sha256':source_sha,'artifacts':[{'path':p.relative_to(builder.root).as_posix(),'sha256':sha(p)} for p in paths[:3]],'science_readiness':result['readiness']['status'],
        'full_goal_completion':'pending_downstream_completion_audit_and_seal','no_physics_selection_or_production_mutation':True,'pending':result['claims']['pending']}
    with paths[3].open('x',encoding='utf-8') as stream:json.dump(receipt,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({'status':receipt['status'],'report':str(paths[0]),'claims':len(result['claims']['claims'])},ensure_ascii=False))
if __name__=='__main__':main()
