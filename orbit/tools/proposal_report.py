"""Korean proposal-check report, slide claims and figures from saved evidence.

No propagation or acceptance definitions are changed here. Missing stages stay
explicitly partial. Statistics and plot data retain their source run IDs.
"""
from pathlib import Path
from datetime import datetime,timedelta,timezone
from statistics import mean,median
from collections import defaultdict
import csv
import hashlib
import json
import math
import os
import urllib.request

BASE='K68_origin_lat0.0_lon0.0'
N8='N8_sites'
SSO=('sso_three_1030','sso_one_1030','sso_one_1200','sso_one_1330')
LABELS={'inc38':'38도','inc40':'40도','inc45':'45도','sso_three_1030':'SSO 3개 궤도면',
        'sso_one_1030':'SSO 동일면 LTAN10:30','sso_one_1200':'SSO 동일면 LTAN12:00',
        'sso_one_1330':'SSO 동일면 LTAN13:30','redesign650_comparison_only':'650 km 비교 설계'}
GROUPS={'phase':'초기 위상','node':'RAAN 공통 회전','altitude':'고도','inclination':'경사각','spacing':'궤도면 배치 오차','angles':'관측각·태양 고도'}
N8_PROPOSAL={'N8_incheon_sudokwon':2.84,'N8_samcheok_lng':2.70,'N8_pyeongtaek_lng':2.24,
             'N8_daejeon':1.89,'N8_daegu':1.77,'N8_gwangju':1.66,'N8_tongyeong_lng':1.67,'N8_jeju_lng':1.48}
PROPOSAL={'inc38':2.48,'inc40':2.09,'inc45':1.25,'sso_three_1030':.84}
TIER_DWELL=(40.,60.,70.,80.);TIER_RATE=(1.,1.5,2.,3.)
QUALITY_LABELS={'dwell_s':'연속 기하 접근 시간(초)','min_off_nadir_deg':'최소 off-nadir(도)',
                'angular_span_deg':'표적에서 본 시선 이동각(도)',
                'peak_los_rate_deg_s':'최대 시선 각속도 원시값(도/초)',
                'peak_fixed_north_body_rate_deg_s':'북쪽 고정 roll의 최대 body 각속도 원시값(도/초)',
                'peak_min_rotation_body_rate_deg_s':'최소 회전 roll의 최대 body 각속도 원시값(도/초)',
                'peak_fixed_north_body_rate_safety_deg_s':'북쪽 고정 roll의 최대 body 각속도 ×1.15(도/초)',
                'peak_min_rotation_body_rate_safety_deg_s':'최소 회전 roll의 최대 body 각속도 ×1.15(도/초)'}
ROLL_LABELS={'fixed_north__raw':'북쪽 고정·원시값','fixed_north__safety':'북쪽 고정·1.15배',
             'min_rotation__raw':'최소 회전·원시값','min_rotation__safety':'최소 회전·1.15배'}
N8_NAMES={'N8_incheon_sudokwon':'인천 수도권매립지','N8_samcheok_lng':'삼척 LNG',
          'N8_pyeongtaek_lng':'평택 LNG','N8_daejeon':'대전','N8_daegu':'대구','N8_gwangju':'광주',
          'N8_tongyeong_lng':'통영 LNG','N8_jeju_lng':'제주 LNG'}


def _read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def _sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def _write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
def _csv(path,rows,columns=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);rows=list(rows)
    fields=columns or list(dict.fromkeys(key for row in rows for key in row))
    with path.open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
def _number(x,d=3):return '미정' if x is None else f'{float(x):,.{d}f}'
def _fraction(x,unit=''):
    if not x or not x.get('denominator'):return '분모0, 정의되지 않음'
    return f"{x['denominator']:,}{unit} 중 {x['count']:,}{unit}, {x['percent']:.2f}%"
def _safe(value):
    try:
        result=float(value)
        return result if math.isfinite(result) else None
    except (TypeError,ValueError):return None
def _status(summary):
    if summary.get('status') in ['passed','completed','complete']:return True
    return summary.get('passed') is True or summary.get('complete') is True
def _walk(value,path=()):
    if isinstance(value,dict):
        yield path,value
        for key,child in value.items():yield from _walk(child,path+(str(key),))
    elif isinstance(value,list):
        for i,child in enumerate(value):yield from _walk(child,path+(str(i),))


def _context(tree,path,keys):
    nodes=[tree];node=tree
    for part in path:
        try:node=node[int(part)] if isinstance(node,list) else node[part]
        except (KeyError,IndexError,ValueError,TypeError):break
        nodes.append(node)
    found={}
    for node in reversed(nodes):
        if not isinstance(node,dict):continue
        for key in keys:
            if key not in found and key in node and isinstance(node[key],(str,int,float)):found[key]=node[key]
    return found


def _stat(stats,run,site_set,period):return stats.get(run,{}).get(site_set+'__'+period)
def _stat_value(analysis,site=None):
    if not analysis:return None
    if site is None:
        a=analysis['aggregate'];return {'count':a['p_count_total'],'per_day':a['p_mean_per_day'],
                                     'denominator':a['site_count']*analysis['period']['normalization_days'],
                                     'site_count':a['site_count'],'daily_one':a['p_days_at_least_one'],'daily_two':a['p_days_at_least_two']}
    row=next((x for x in analysis['per_site'] if x['facility_id']==site),None)
    if row is None:return None
    return {'count':row['p_count'],'per_day':row['p_per_day'],'denominator':analysis['period']['normalization_days'],
            'site_count':1,'daily_one':row['p_days_at_least_one'],'daily_two':row['p_days_at_least_two']}


def compare_periods(stats,periods,sites,grid_sets=(BASE,)):
    rows=[]
    for site_set,individual in [(x,None) for x in grid_sets]+[(N8,None)]+[(N8,s['facility_id']) for s in sites]:
        for period in periods:
            baseline=_stat_value(_stat(stats,'baseline__inc40',site_set,period),individual)
            if baseline is None:continue
            choices=[]
            for arch in SSO:
                value=_stat_value(_stat(stats,'baseline__'+arch,site_set,period),individual)
                if value is not None:choices.append((arch,value))
            complete=len(choices)==len(SSO) and all(value['denominator']==baseline['denominator'] and value['site_count']==baseline['site_count'] for _,value in choices)
            best=min(choices,key=lambda x:(-x[1]['per_day'],x[0])) if complete else None
            for arch,value in choices:
                ratio=baseline['count']/value['count'] if value['count'] else None
                rows.append({'site_set':site_set,'facility_id':individual or '__mean__','period':period,
                             'run_id':'baseline__inc40','sso_run_id':'baseline__'+arch,
                             'count_40':baseline['count'],'count_sso':value['count'],
                             'site_day_denominator':baseline['denominator'],'rate_40_per_day':baseline['per_day'],
                             'rate_sso_per_day':value['per_day'],'ratio_40_to_sso':ratio,
                             'ratio_percent':100*ratio if ratio is not None else None,
                             'all_four_sso_available':complete,'is_best_sso_for_scope':bool(best and best[0]==arch),
                             'ratio_definition':'P opportunity count ratio, same sites and duration; not a probability'})
    return rows


def comparison_matrix(stats,periods,sites,grid_sets):
    """One explicit row per grid/site/period, including missing evidence.

    The fixed architecture is the annual BASE-grid winner, including for N8.
    A scope-specific annual winner is retained separately to remove ambiguity.
    A per-period winner is a comparison envelope, not an operational switch.
    """
    rows=[]
    scopes=[(x,None) for x in grid_sets]+[(N8,None)]+[(N8,s['facility_id']) for s in sites]
    annual_grid=[(arch,_stat_value(_stat(stats,'baseline__'+arch,BASE,'year'))) for arch in SSO]
    fixed=min(annual_grid,key=lambda x:(-x[1]['per_day'],x[0]))[0] if all(v is not None for _,v in annual_grid) else None
    for site_set,individual in scopes:
        annual=[(arch,_stat_value(_stat(stats,'baseline__'+arch,site_set,'year'),individual)) for arch in SSO]
        annual_complete=all(v is not None for _,v in annual)
        scoped_annual=min(annual,key=lambda x:(-x[1]['per_day'],x[0]))[0] if annual_complete else None
        for period in periods:
            analysis=_stat(stats,'baseline__inc40',site_set,period)
            baseline=_stat_value(analysis,individual)
            choices=[(arch,_stat_value(_stat(stats,'baseline__'+arch,site_set,period),individual)) for arch in SSO]
            complete=baseline is not None and all(v is not None and v['denominator']==baseline['denominator'] and v['site_count']==baseline['site_count'] for _,v in choices)
            best=min(choices,key=lambda x:(-x[1]['per_day'],x[0])) if complete else None
            fixed_value=next((v for arch,v in choices if arch==fixed),None)
            count=baseline['count'] if baseline else None
            rate=baseline['per_day'] if baseline else None
            best_ratio=count/best[1]['count'] if best and best[1]['count'] else None
            fixed_ratio=count/fixed_value['count'] if baseline and fixed_value and fixed_value['count'] else None
            proposal_rate=N8_PROPOSAL.get(individual,2.09 if individual is None and site_set!=N8 else None)
            row={'site_set':site_set,'facility_id':individual or '__mean__','period':period,
                 'period_metadata':analysis.get('period') if analysis else None,
                 'run_id':'baseline__inc40','count_40':count,'rate_40_per_day':rate,
                 'site_day_denominator':baseline['denominator'] if baseline else None,
                 'site_count':baseline['site_count'] if baseline else None,
                 'all_four_sso_available':complete,'best_sso_id':best[0] if best else None,
                 'best_sso_count':best[1]['count'] if best else None,
                 'best_sso_rate_per_day':best[1]['per_day'] if best else None,
                 'ratio_40_over_best_sso':best_ratio,'ratio_40_over_best_sso_percent':100*best_ratio if best_ratio is not None else None,
                 'annual_winning_fixed_sso_id':fixed,'fixed_reference_selection_scope':BASE+'__year',
                 'specific_scope_annual_best_sso_id':scoped_annual,'fixed_sso_count':fixed_value['count'] if fixed_value else None,
                 'fixed_sso_rate_per_day':fixed_value['per_day'] if fixed_value else None,
                 'ratio_40_over_annual_fixed_sso':fixed_ratio,'ratio_40_over_annual_fixed_sso_percent':100*fixed_ratio if fixed_ratio is not None else None,
                 'proposal_rate_per_day':proposal_rate,
                 'rate_difference_from_proposal_per_day':rate-proposal_rate if rate is not None and proposal_rate is not None else None,
                 'rate_relative_difference_from_proposal_percent':100*(rate-proposal_rate)/proposal_rate if rate is not None and proposal_rate else None,
                 'proposal_ratio':2.5,'ratio_absolute_difference_from_proposal':best_ratio-2.5 if best_ratio is not None else None,
                 'ratio_relative_difference_from_proposal_percent':100*(best_ratio-2.5)/2.5 if best_ratio is not None else None,
                 'proposal_reproduction_classification':'not comparable',
                 'classification_reason':'Proposal exact68 coordinates, epoch and initial-state definitions are unknown; N8 positions are public approximations. Annual/monthly durations also differ from the proposal90-day study.',
                 'status':'completed' if complete else 'not_run',
                 'ratio_definition':'P counts with equal site-day denominator; undefined at zero SSO count, not a probability'}
            for arch,value in choices:
                row[arch+'_run_id']='baseline__'+arch
                row[arch+'_count']=value['count'] if value else None
                row[arch+'_rate_per_day']=value['per_day'] if value else None
                if individual is not None:
                    row[arch+'_difference_from_proposal_sso_lower_bound']=value['per_day']-.80 if value else None
                    row[arch+'_difference_from_proposal_sso_upper_bound']=value['per_day']-.88 if value else None
            three=next((value for arch,value in choices if arch=='sso_three_1030'),None)
            row['proposal_sso_three_mean_per_day']=.84 if individual is None and site_set!=N8 else None
            row['sso_three_rate_difference_from_proposal_per_day']=three['per_day']-.84 if three and row['proposal_sso_three_mean_per_day'] is not None else None
            row['sso_three_relative_difference_from_proposal_percent']=100*(three['per_day']-.84)/.84 if three and row['proposal_sso_three_mean_per_day'] is not None else None
            rows.append(row)
    return rows


def sensitivity_summary(plan,stats):
    grouped=defaultdict(list)
    for case in plan.get('cases',[]):
        if case.get('stage')!='D' or case.get('architecture')!='inc40':continue
        prefix=case['id'].rsplit('__',1)[0];a=_stat(stats,case['id'],BASE,'year')
        if not a:continue
        value=_stat_value(a);counterparts=[]
        for arch in SSO:
            s=_stat_value(_stat(stats,prefix+'__'+arch,BASE,'year'))
            if s is not None:counterparts.append((arch,s))
        best=min(counterparts,key=lambda x:(-x[1]['per_day'],x[0])) if len(counterparts)==4 else None
        ratio=value['count']/best[1]['count'] if best and best[1]['count'] else None
        grouped[case.get('group','unknown')].append({'case_id':case['id'],'prefix':prefix,
                    'p_mean_per_day':value['per_day'],'p_count':value['count'],'site_day_denominator':value['denominator'],
                    'best_sso_run_id':prefix+'__'+best[0] if best else None,'best_sso_count':best[1]['count'] if best else None,
                    'ratio_40_over_best_sso':ratio,'ratio_percent':100*ratio if ratio is not None else None,
                    'days_at_least_one':value['daily_one'],'days_at_least_two':value['daily_two'],
                    'counterpart_count':len(counterparts)})
    summaries={}
    for group,rows in grouped.items():
        answer={'cases':rows,'inclined_case_count':len(rows),'paired_all_four_sso_count':sum(r['counterpart_count']==4 for r in rows)}
        for key in ['p_mean_per_day','ratio_40_over_best_sso']:
            values=[r[key] for r in rows if r[key] is not None]
            answer[key]={'minimum':min(values),'median':median(values),'maximum':max(values),'sample_count':len(values)} if values else None
        for key in ['days_at_least_one','days_at_least_two']:
            valid=[r[key] for r in rows if r[key].get('fraction') is not None]
            answer[key]={'minimum_percent':min(x['percent'] for x in valid),'median_percent':median(x['percent'] for x in valid),
                         'maximum_percent':max(x['percent'] for x in valid),'minimum_count':min(x['count'] for x in valid),
                         'maximum_count':max(x['count'] for x in valid),'denominators':sorted(set(x['denominator'] for x in valid)),
                         'sample_count':len(valid)} if valid else None
        summaries[group]=answer
    return summaries


def quality_summary(path,site_sets):
    with Path(path).open(encoding='utf-8-sig',newline='') as stream:
        rows=[{k:(_safe(v) if k not in ['window_id','satellite_id','facility_id'] else v) for k,v in row.items()} for row in csv.DictReader(stream)]
    def quantiles(values):
        values=sorted(x for x in values if x is not None)
        if not values:return None
        def q(f):
            index=(len(values)-1)*f;lo=math.floor(index);hi=math.ceil(index)
            return values[lo]*(hi-index)+values[hi]*(index-lo) if hi!=lo else values[lo]
        return {'count':len(values),'minimum':values[0],'p10':q(.1),'median':q(.5),'p90':q(.9),'maximum':values[-1],'mean':mean(values)}
    answer={};joint_rows=[]
    for name,ids in site_sets.items():
        selected=[r for r in rows if r['facility_id'] in ids];n=len(selected)
        item={'satellite_access_count':n,'dwell_tiers':{},'rate_tiers':{},'distributions':{}}
        for field in ['dwell_s','min_off_nadir_deg','angular_span_deg','peak_los_rate_deg_s','peak_fixed_north_body_rate_deg_s','peak_min_rotation_body_rate_deg_s','peak_fixed_north_body_rate_safety_deg_s','peak_min_rotation_body_rate_safety_deg_s']:
            item['distributions'][field]=quantiles([r.get(field) for r in selected])
        for dwell in TIER_DWELL:
            count=sum(r.get('dwell_s') is not None and r['dwell_s']>=dwell for r in selected)
            item['dwell_tiers'][str(int(dwell))]={'count':count,'denominator':n,'percent':100*count/n if n else None}
        for roll in ['fixed_north','min_rotation']:
            for multiplier in ['raw','safety']:
                field=f'peak_{roll}_body_rate'+('_safety' if multiplier=='safety' else '')+'_deg_s'
                label=roll+'__'+multiplier;item['rate_tiers'][label]={}
                for rate in TIER_RATE:
                    count=sum(r.get(field) is not None and r[field]<=rate for r in selected)
                    item['rate_tiers'][label][str(rate)]={'count':count,'denominator':n,'percent':100*count/n if n else None}
                    for dwell in TIER_DWELL:
                        both=sum(r.get(field) is not None and r.get('dwell_s') is not None and r[field]<=rate and r['dwell_s']>=dwell for r in selected)
                        joint_rows.append({'site_set':name,'roll':roll,'rate_reporting':multiplier,'minimum_dwell_s':dwell,
                                           'maximum_body_rate_deg_s':rate,'count':both,'denominator':n,'percent':100*both/n if n else None})
        answer[name]=item
    return {'site_sets':answer,'joint_rows':joint_rows,'rows':rows}


def _font(root):
    cache=root/'cache'/'report_matplotlib';cache.mkdir(parents=True,exist_ok=True);os.environ['MPLCONFIGDIR']=str(cache)
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import font_manager
    for f in font_manager.findSystemFonts():
        if any(s in Path(f).name.lower() for s in ['malgun','nanumgothic','notosanskr','notosanscjk']):
            font_manager.fontManager.addfont(f);name=font_manager.FontProperties(fname=f).get_name()
            matplotlib.rcParams['font.family']=name;matplotlib.rcParams['axes.unicode_minus']=False
            return {'source':'installed font read-only','path':str(f),'name':name,'sha256':_sha(f)}
    folder=root/'work'/'fonts';folder.mkdir(parents=True,exist_ok=True)
    url='https://raw.githubusercontent.com/google/fonts/main/ofl/notosanskr/NotoSansKR%5Bwght%5D.ttf'
    path=folder/'NotoSansKR.ttf';license_path=folder/'OFL.txt'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if not path.exists():
        with opener.open(url,timeout=90) as response:path.write_bytes(response.read())
    if not license_path.exists():
        with opener.open('https://raw.githubusercontent.com/google/fonts/main/ofl/notosanskr/OFL.txt',timeout=60) as response:license_path.write_bytes(response.read())
    font_manager.fontManager.addfont(path);name=font_manager.FontProperties(fname=path).get_name()
    matplotlib.rcParams['font.family']=name;matplotlib.rcParams['axes.unicode_minus']=False
    record={'source':url,'path':str(path.relative_to(root)),'name':name,'sha256':_sha(path),'license_path':str(license_path.relative_to(root)),'license_sha256':_sha(license_path)}
    _write(folder/'FONT_SOURCE.json',record);return record


def _figures(root,out,stats,comparison,sensitivity,quality,force_comparisons):
    records=[];missing=[]
    try:
        font=_font(root)
        import numpy as np
        import matplotlib.pyplot as plt
    except Exception as exc:return [],[{'item':'figures','reason':'Korean plotting setup failed: '+str(exc)}],None
    folder=out/'figures';folder.mkdir(exist_ok=True)
    def save(fig,name,caption):
        foot='2025년 · 재구성63개 합성 표적 · 맑음 가정 · 기하학적 기회'
        if name=='sensitivity_ranges':foot='2025년 · 재구성63개 합성 표적 · 같은 입력 섭동을 적용한 다섯 배치 · 맑음 가정'
        if name=='j2_vs_full_force_statistics':foot='여름·겨울 각90일 · 합성20점/근사8지역 · 50 kg · 고정 태양활동 · 맑음 가정'
        fig.text(.5,.012,foot,ha='center',fontsize=8,color='#444444')
        fig.tight_layout(rect=(0,.045,1,1));path=folder/(name+'.png');fig.savefig(path,dpi=180);plt.close(fig)
        records.append({'path':str(path.relative_to(out)),'sha256':_sha(path),'caption_ko':caption})
    monthly={arch:[_stat(stats,'baseline__'+arch,BASE,f'm_{m:02d}') for m in range(1,13)] for arch in ['inc40',*SSO]}
    if all(all(seq) for seq in monthly.values()):
        fig,ax=plt.subplots(figsize=(11,5));months=np.arange(1,13)
        for arch,seq in monthly.items():ax.plot(months,[x['aggregate']['p_mean_per_day'] for x in seq],label=LABELS[arch],marker='o',lw=2 if arch=='inc40' else 1)
        best=[max(monthly[arch][i]['aggregate']['p_mean_per_day'] for arch in SSO) for i in range(12)]
        ax.plot(months,best,'k--',label='각 월의 최상 SSO',lw=2)
        ax.set(xlabel='2025년 한국 표준시 월',ylabel='지점 평균 P 기회/일',xticks=months,title='500 km 40도와 네 SSO의 월별 기회')
        ax.grid(alpha=.25);ax.legend(fontsize=8)
        save(fig,'monthly_opportunities','동일 조건의 재구성 63개 합성 격자. 각 월의 최상 SSO는 네 후보 중 해당 월 평균 최댓값이며 단일 위성군을 월마다 바꿔 운용했다는 뜻이 아니다.')
    else:missing.append({'item':'monthly_opportunities.png','reason':'All twelve monthly inc40/SSO statistics not available'})
    annual=_stat(stats,'baseline__inc40',BASE,'year')
    best_choices=[(arch,_stat(stats,'baseline__'+arch,BASE,'year')) for arch in SSO]
    if annual and all(x[1] for x in best_choices):
        best_arch,best=min(best_choices,key=lambda x:(-x[1]['aggregate']['p_mean_per_day'],x[0]))
        fig,ax=plt.subplots(figsize=(9,5));x=np.arange(4);width=.36
        for shift,analysis,label in [(-width/2,annual,'40도'),(width/2,best,LABELS[best_arch])]:
            hist=analysis['aggregate']['p_daily_hist_site_dates'];ax.bar(x+shift,[hist[str(i)]['count'] for i in range(4)],width,label=label)
        ax.set(xticks=x,xticklabels=['0회','1회','2회','3회 이상'],ylabel='지점-날짜 수',title='P 일별 기회 분포 · 각 63지점 × 365날짜')
        ax.legend();save(fig,'daily_count_histogram','첫 KST 날짜의 전파 범위는 15시간이다. 365개 날짜의 실제 기회 시작 횟수를 세며 부분 날짜를 숨기지 않는다.')
    else:missing.append({'item':'daily_count_histogram.png','reason':'Annual inc40 and four SSO results not all available'})
    if quality and quality['rows']:
        rows=[r for r in quality['rows'] if r['facility_id'].startswith(BASE)]
        fig,axs=plt.subplots(1,2,figsize=(12,5))
        axs[0].hist([r['dwell_s'] for r in rows],bins=40);axs[0].set(xlabel='연속 기하 접근 시간 (초)',ylabel='위성별 접근 수',title='500 km 응시 시간 분포')
        for dwell in TIER_DWELL:axs[0].axvline(dwell,lw=.8,ls='--',color='gray')
        rate_values=[r[field] for r in rows for field in ['peak_fixed_north_body_rate_deg_s','peak_min_rotation_body_rate_deg_s']]
        bins=np.linspace(min(rate_values),max(rate_values),46)
        for field,label in [('peak_fixed_north_body_rate_deg_s','고정 북쪽 roll 원시값'),('peak_min_rotation_body_rate_deg_s','최소 회전 원시값')]:
            axs[1].hist([r[field] for r in rows],bins=bins,histtype='step',label=label)
        axs[1].set(xlabel='접근 내 최대 body 각속도 (도/초)',ylabel='위성별 접근 수',title='roll 기준별 최대 각속도 분포');axs[1].legend(fontsize=8)
        save(fig,'stare_dwell_and_rates','40/60/70/80초와 속도 구간은 설명용 분포다. 별추적기 허용량·지터·추정 오차·촬영 성공의 합격선이 아니다.')
    else:missing.append({'item':'stare_dwell_and_rates.png','reason':'Stage C complete quality CSV not available'})
    available=[(key,value) for key,value in sensitivity.items() if value.get('p_mean_per_day')]
    if available:
        fig,ax=plt.subplots(figsize=(10,5));labels=[]
        for i,(key,data) in enumerate(available):
            d=data['p_mean_per_day'];ax.errorbar(i,d['median'],yerr=[[d['median']-d['minimum']],[d['maximum']-d['median']]],fmt='o',capsize=5);labels.append(GROUPS.get(key,key))
        ax.set(xticks=range(len(labels)),xticklabels=labels,ylabel='K63 평균 P 기회/일',title='입력 민감도 · 중앙값과 최솟값~최댓값');ax.grid(axis='y',alpha=.25)
        save(fig,'sensitivity_ranges','같은 변경을 40도와 네 SSO 후보에 적용한 사전 고정 입력 집합의 범위다. 초기 위상과 조건을 원하는 배수에 맞춰 고르지 않았다.')
    else:missing.append({'item':'sensitivity_ranges.png','reason':'Stage D sensitivity results not available'})
    force_rows=[x for x in force_comparisons if x.get('j2_p_per_day') is not None and x.get('full_p_per_day') is not None]
    if force_rows:
        fig,ax=plt.subplots(figsize=(11,5));x=np.arange(len(force_rows));width=.36
        ax.bar(x-width/2,[r['j2_p_per_day'] for r in force_rows],width,label='J2 설계 모델')
        ax.bar(x+width/2,[r['full_p_per_day'] for r in force_rows],width,label='GMAT 추가 힘 모델')
        ax.set(xticks=x,xticklabels=[r.get('label',str(i)) for i,r in enumerate(force_rows)],ylabel='평균 P 기회/일',title='같은 초기 상태 · J2와 추가 힘의 통계 차이');ax.legend()
        ax.tick_params(axis='x',rotation=20);save(fig,'j2_vs_full_force_statistics','고차 중력·태양/달·항력·SRP를 추가했을 때 같은 접근 판정의 통계 변화를 비교한다. 서로 다른 힘 모델의 상태 차이를 수치 적분 오류로 부르지 않는다.')
    else:missing.append({'item':'j2_vs_full_force_statistics.png','reason':'Stage E normalized comparison statistics not available'})
    _write(folder/'FIGURE_MANIFEST.json',{'font':font,'figures':records,'not_run':missing})
    return records,missing,font


def _force_rows(summary):
    """Read the saved production schema; never change the running controller."""
    cases=summary.get('cases',[]);references=summary.get('paired_J2_references',[])
    if cases and references:
        answer=[]
        for case in cases:
            if case.get('kind')!='full' or case.get('area_m2')!=.25 or case.get('flux_sfu')!=150:continue
            reference=next((x for x in references if x.get('season')==case.get('season')),None)
            if not reference:continue
            for site_set in ['K20','N8']:
                a=reference.get('statistics',{}).get(site_set);b=case.get('statistics',{}).get(site_set)
                if not a or not b:continue
                aa=a['aggregate'];bb=b['aggregate']
                answer.append({'label':case['season']+' '+site_set,'run_id':case['case_id'],
                    'reference_run_id':reference.get('case_id','J2_reference_'+case['season']),
                    'site_set':site_set,'season':case['season'],'j2':a,'full':b,
                    'j2_p_per_day':aa['p_mean_per_day'],'full_p_per_day':bb['p_mean_per_day'],
                    'j2_count':aa['p_count_total'],'full_count':bb['p_count_total'],
                    'site_day_denominator':aa['site_count']*a['period']['normalization_days'],
                    'difference_per_day':bb['p_mean_per_day']-aa['p_mean_per_day'],
                    'relative_difference_percent':100*(bb['p_mean_per_day']-aa['p_mean_per_day'])/aa['p_mean_per_day'] if aa['p_mean_per_day'] else None,
                    'j2_stare':reference.get('stare',{}).get(site_set),'full_stare':case.get('stare',{}).get(site_set),
                    'diagnostics':case.get('diagnostics',{}),'rough_lifetime':case.get('rough_lifetime'),
                    'source_folder':case.get('folder'),'reference_folder':reference.get('folder'),
                    'model_difference':'GMAT measured EGM96 degree20/order20, evolving Earth axes, Sun/Moon, MSISE90 drag and SRP versus geometric J2/frozen Jan1 CIP; common access function'})
        return answer
    # Standalone fixtures may supply an explicit normalized payload.
    payload=summary.get('report_payload',summary)
    rows=payload.get('comparisons',[])
    if not isinstance(rows,list):return []
    answer=[]
    for row in rows:
        if not isinstance(row,dict):continue
        a=row.get('j2',{});b=row.get('full',{})
        def rate(value):
            if isinstance(value,dict):
                if 'aggregate' in value:value=value['aggregate']
                return _safe(value.get('p_mean_per_day',value.get('p_per_day')))
            return None
        answer.append(dict(row,j2_p_per_day=rate(a),full_p_per_day=rate(b)))
    return answer


def _force_sensitivity_rows(summary):
    rows=[]
    for case in summary.get('cases',[]):
        if case.get('kind')!='full':continue
        for site_set,analysis in case.get('statistics',{}).items():
            a=analysis['aggregate']
            rows.append({'run_id':case['case_id'],'season':case['season'],'site_set':site_set,
                         'drag_area_m2':case['area_m2'],'f107_f107a_sfu':case['flux_sfu'],
                         'p_count':a['p_count_total'],'p_per_day':a['p_mean_per_day'],
                         'site_day_denominator':a['site_count']*analysis['period']['normalization_days'],
                         'days_at_least_one':a['p_days_at_least_one'],'days_at_least_two':a['p_days_at_least_two'],
                         'diagnostics':case.get('diagnostics',{}),'rough_lifetime':case.get('rough_lifetime'),
                         'source_folder':case.get('folder')})
    return rows


def _independent_rows(summary):
    """Locate actual comparator records without trusting a top-level success label."""
    result=[]
    for path,value in _walk(summary):
        if not all(k in value for k in ['reference_count','independent_count','maximum_boundary_difference_s']):continue
        context=_context(summary,path,['season','epoch_utc','start_utc','run_id','case_id','facility_id','tolerance_s'])
        matched=value.get('matched_pairs')
        if matched is None and value.get('status')=='passed' and value['reference_count']==value['independent_count']:matched=value['reference_count']
        result.append({'scope':'/'.join(path),'context':context,'status':value.get('status'),
                       'reference_count':value['reference_count'],'independent_count':value['independent_count'],
                       'matched_pairs':matched,'maximum_boundary_difference_s':value['maximum_boundary_difference_s'],
                       'tolerance_s':value.get('tolerance_s',context.get('tolerance_s')),'mismatches':value.get('mismatches',[])})
    return result


def _cloud_rows(summary,epoch_utc='2025-01-01T00:00:00Z'):
    nodes=[(('architectures',run,site_period),result)
           for run,sets in summary.get('architectures',{}).items() for site_period,result in sets.items()] if summary.get('architectures') else _walk(summary)
    epoch=datetime.fromisoformat(epoch_utc.replace('Z','+00:00'));records=[]
    for path,value in nodes:
        if 'aggregate_summaries' not in value:continue
        context=_context(summary,path,['run_id','case_id','architecture','site_set','period'])
        if len(path)>=3 and path[0]=='architectures':
            site_set,period=path[2].rsplit('__',1)
            context['source_period_key']=period
            if len(period)==10 and period.startswith('20'):period='q_'+period
            context.setdefault('run_id',path[1]);context.setdefault('site_set',site_set);context.setdefault('period',period)
        metadata=value.get('metadata',{})
        if 'start_s' in metadata and 'end_s' in metadata:
            context['start_utc']=(epoch+timedelta(seconds=metadata['start_s'])).isoformat()
            context['end_utc_exclusive']=(epoch+timedelta(seconds=metadata['end_s'])).isoformat()
        context['normalization_days']=metadata.get('normalization_days')
        name=' / '.join(str(context[k]) for k in ['run_id','case_id','architecture','site_set','period'] if k in context) or '/'.join(path) or 'stageG'
        for row in value['aggregate_summaries']:
            if isinstance(row,dict):records.append(dict(row,source_scope=name,source_context=context,source_period_metadata=metadata))
    return records


def _concise_report(root,stats,definitions,matrix,sensitivity,quality,forces,independent,clouds,missing):
    """Presentation-readable companion; every detailed result stays attached."""
    lines=['# 원래500 km 설계의 제안서 주장 점검','',
           '## 무엇을 확인했는가','',
           '- 위성3기, 500 km, 40도, RAAN0/120/240도, 초기 위상0/0/0도다.',
           '- 기준은2025년365일이다. 같은 궤도를2026년3월21일까지 연장해 겨울90일도 계산했다.',
           '- 위성 off-nadir30도 이하, 지상 태양 고도30도 이상, 지구 가림 없음이다. 맑음은 가정이다.',
           '- 합성 격자는63점이다. 원점 이동 격자는61/64/64점이다. 제안서 원68점의 위치는 알 수 없다.',
           '- N8은 인천·삼척·평택·대전·대구·광주·통영·제주의 근사 지역이다. 시설 목록이 아니다.',
           '- P는 접근 사이 공백30분 미만을 합친 기회다. U는 겹침·맞닿음만 합친 기회다.',
           '- 하루는 KST다. 첫날은15시간만 전파했다. 빠진9시간은 별도 태양 계산에서 조명 조건을 만족하지 못했다.',
           '- 연간 연구는 검증한20초 Hermite 캐시와 연속창 배치 계산이다. 공식 run.py를273번 실행한 결과는 아니다.',
           '- 공식5초 model CLI는 별도1일·4창 시험을 통과했다. validation.science=not_assessed를 유지했다.',
           '- 상세 숫자·월별·각 지역·모든 결합표는 REPORT_DETAILS_KO.md와 report_data에 보존했다.','',
           '## 제안서 숫자와 비교한 주요 결과','']
    if missing:lines[2:2]=['- 보고 상태: 부분 결과다. 실행 누락은 NOT_RUN_OR_NOT_REPRODUCED.json에 있다.','']
    year=_stat(stats,'baseline__inc40',BASE,'year');agg=year['aggregate'] if year else {}
    for arch in ['inc38','inc40','inc45',*SSO]:
        a=_stat(stats,'baseline__'+arch,BASE,'year')
        if not a:continue
        v=_stat_value(a);suffix=''
        if arch in PROPOSAL:suffix=f" 제안서{PROPOSAL[arch]:.2f}와{v['per_day']-PROPOSAL[arch]:+.3f}회/일 차이다."
        lines.append(f"- 연간 {LABELS[arch]}: {v['count']:,}회 / {_number(v['denominator'],0)}지점일 = {v['per_day']:.3f}회/일이다.{suffix}")
    annual_best=next((r for r in matrix if r['site_set']==BASE and r['period']=='year' and r['status']=='completed'),None)
    if annual_best:
        r=annual_best
        lines.append(f"- 연간40도/최상SSO는{r['count_40']:,}/{r['best_sso_count']:,}={r['ratio_40_over_best_sso']:.3f}배({r['ratio_40_over_best_sso_percent']:.2f}%)다. 분모는{LABELS[r['best_sso_id']]}다.")
    for season in definitions['seasonal_start_utc']:
        p='q_'+season[:10];a=_stat(stats,'baseline__inc40',BASE,p)
        if a:
            v=_stat_value(a);lines.append(f"- {season[:10]}부터90일: {v['count']:,}회 / {_number(v['denominator'],0)}지점일 = {v['per_day']:.3f}회/일이다. 제안서2.09와{v['per_day']-2.09:+.3f} 차이다.")
    lines.append('- 원68점·epoch·초기조건이 불명확해 엄밀 재현은 비교불가다. 연간 값과 제안서90일 값을 같은 실험으로 부르지 않는다.')
    redesign=_stat(stats,'baseline__redesign650_comparison_only',BASE,'year')
    if redesign:
        v=_stat_value(redesign);a=redesign['aggregate'];hist=a['p_daily_hist_site_dates']
        lines.append(f"- 650 km 비교1건: {v['count']:,}/{_number(v['denominator'],0)}지점일={v['per_day']:.3f}회/일이다. 최장 무기회는{a['p_longest_zero_run_dates_max']}날짜다.")
        lines.append('- 같은650 km 일별 분포: '+'; '.join(f"{k if k!='3' else '3이상'}회 {_fraction(hist[k])}" for k in ['0','1','2','3'])+'.')
    lines.extend(['','## 하루 기회 수의 분포',''])
    if year:
        for key in ['0','1','2','3']:lines.append(f"- 기준63점 하루{'3회 이상' if key=='3' else key+'회'}: {_fraction(agg['p_daily_hist_site_dates'][key],'지점일')}이다.")
        lines.append(f"- 하루2회 이상은 {_fraction(agg['p_days_at_least_two'],'지점일')}이다. 하루2회 보장을 뜻하지 않는다.")
        lines.append(f"- 지점별 최장 무기회 연속의 최댓값은{agg['p_longest_zero_run_dates_max']}날짜다. 경계포함 최대 공백은{agg['p_max_censored_gap_h']:.2f}시간이다.")
        monthly=[(m,_stat(stats,'baseline__inc40',BASE,f'm_{m:02d}')) for m in range(1,13)]
        low=sorted([(m,a['aggregate']['p_mean_per_day']) for m,a in monthly if a],key=lambda x:x[1])[:3]
        lines.append('- 기회가 적은 월: '+', '.join(f'{m}월{v:.3f}회/일' for m,v in low)+'. 겨울 태양 고도30도 조건이 주요 원인이다.')
        lines.append(f"- 연간 P는{agg['p_count_total']:,}회, U는{agg['u_count_total']:,}회다. 월·계절의 두 집계는 report_data/P_U_PERIODS.csv에 있다.")
    lines.extend(['','## 응시 품질의 분포','',
                  '- 0.8도/초와80초는 제안서 직상 응시의 설명값이다. 합격선으로 사용하지 않았다.'])
    if quality and BASE in quality['site_sets']:
        q=quality['site_sets'][BASE];d=q['distributions']['dwell_s']
        lines.append(f"- 기준63점의{q['satellite_access_count']:,}접근: 평균{d['mean']:.3f}초, 최대{d['maximum']:.3f}초다. 제안서105초와{d['mean']-105:+.3f}초 차이다. 시간 정의의 동일성이 미확인이다.")
        for dwell,f in q['dwell_tiers'].items():lines.append(f'- {dwell}초 이상 접근: {_fraction(f,"개")}다.')
        if year:
            rate=agg['p_dwell_mean_opportunities_per_day']['80'];count=sum(x['p_dwell_opportunity_counts']['80'] for x in year['per_site'])
            lines.append(f'- 80초 이상을 가진 P는{count:,}/22,995지점일={rate:.3f}회/일이다. 모든 기회와 구분했다.')
        for field,label in [('peak_fixed_north_body_rate_deg_s','북쪽 고정'),('peak_min_rotation_body_rate_deg_s','최소 회전')]:
            d=q['distributions'][field];lines.append(f"- {label} roll의 위성체 원시 최대 각속도: 접근별 중앙값{d['median']:.3f}, 최댓값{d['maximum']:.3f}도/초다.")
        lines.append('- 원시값·1.15배, 40/60/70/80초와1/1.5/2/3도/초의 모든 결합은 상세 보고서와 quality_dwell_rate_joint.csv에 있다.')
        lines.append('- 위도36도의500 km 구면 직상 예시는 자전 포함 약87.307초·0.831629도/초다. 수치 유도를 별도로 대조했다.')
    lines.extend(['','## 입력을 흔들었을 때의 범위',''])
    for group,data in sensitivity.items():
        d=data['p_mean_per_day'];r=data.get('ratio_40_over_best_sso')
        lines.append(f"- {GROUPS.get(group,group)}: {data['inclined_case_count']}세트에서 평균 기회의 최소/중앙/최대는{d['minimum']:.3f}/{d['median']:.3f}/{d['maximum']:.3f}회/일이다.")
        if r:
            ordered=sorted([x for x in data['cases'] if x['ratio_40_over_best_sso'] is not None],key=lambda x:(x['ratio_40_over_best_sso'],x['case_id']))
            def pair(x):return f"{x['p_count']:,}/{x['best_sso_count']:,}={x['ratio_40_over_best_sso']:.3f}배({x['ratio_percent']:.2f}%)"
            middle=ordered[(len(ordered)-1)//2:len(ordered)//2+1]
            center=pair(middle[0]) if len(middle)==1 else '두 중앙 실행 '+pair(middle[0])+'와 '+pair(middle[1])+f"의 평균{r['median']:.3f}배({100*r['median']:.2f}%)"
            lines.append(f'- 같은 섭동의 네SSO 중 최상 대비: 최소{pair(ordered[0])}, 최대{pair(ordered[-1])}다.')
            lines.append('- 그 비율의 중앙값은'+center+'다. 각 실행과 분모 후보는 sensitivity_summary.json에 있다.')
        one=data.get('days_at_least_one');two=data.get('days_at_least_two')
        if one and two:
            lines.append(f"- 하루1회 이상은{one['minimum_count']:,}~{one['maximum_count']:,}/{one['denominators'][0]:,}지점일({one['minimum_percent']:.2f}~{one['maximum_percent']:.2f}%, 중앙{one['median_percent']:.2f}%)다. 하루2회 이상은{two['minimum_count']:,}~{two['maximum_count']:,}/{two['denominators'][0]:,}지점일({two['minimum_percent']:.2f}~{two['maximum_percent']:.2f}%, 중앙{two['median_percent']:.2f}%)다.")
    lines.append('- RAAN 공통 회전은 SSO의LTAN도 바꾼다. 위상도 짝지어 흔들었다. 경사각만의 이득이나 매번 최적화한SSO 대비 결과가 아니다.')
    lines.extend(['','## 생략한 힘을 추가했을 때',''])
    if forces:lines.append('- 아래 대표값은 질량50 kg·Cd2.2·항력면적0.25 m²·F107=F107A150·Kp3의 두 계절 기준이다. 수명 범위도 이 기준의 세 위성 값이다.')
    for row in forces:
        lines.append(f"- {row['label']}: J2 {row['j2_count']:,}회→추가 힘 {row['full_count']:,}회 / {_number(row['site_day_denominator'],0)}지점일, {row['j2_p_per_day']:.3f}→{row['full_p_per_day']:.3f}회/일이다.")
    seen=set();life_years=[]
    for row in forces:
        if row['run_id'] in seen:continue
        seen.add(row['run_id']);diag=row.get('diagnostics',{});loss=[x['altitude_loss_first7_to_last7_m'] for x in diag.get('altitude',[])];spacing=diag.get('plane_spacing',[])
        if loss and spacing:lines.append(f"- {row['season']}: 첫7일→마지막7일 평균 반경 고도 감소{min(loss):.0f}~{max(loss):.0f} m다. 면간격의120도 최대 이탈은{spacing[0]['max_absolute_error_from_120_deg']:.3f}→{spacing[-1]['max_absolute_error_from_120_deg']:.3f}도다.")
        life_years.extend(x['lifetime_years_by_scale_height_km']['50'] for x in row.get('rough_lifetime',[]) if x.get('status')=='rough_estimate_only')
    if life_years:lines.append(f'- H50 km 가정의 거친 수명은{min(life_years):.2f}~{max(life_years):.2f}년이다. 90일 항력 차이를120 km까지 외삽했다. 실제 재진입 전파나 폐기 인증이 아니다.')
    lines.extend([('- EGM96 20×20·태양/달·항력·SRP를 사용했다. 같은 접근 함수로 통계를 비교했다.' if forces else '- GMAT 추가 힘의 비교 완료 증거가 아직 없다.'),
                  ('- 22개GMAT 실행과 항력 면적×태양활동9조합의 상세는 stageE/SUMMARY.json에 있다. 상수 태양활동·50 kg·유지기동 없음의 가정이다.' if forces else '- 추가 힘의 정상 실행·통계는 별도 증거로 확인해야 한다.'),
                  '- 추가 힘은40도만 계산했다. SSO 배수 전체를 추가 힘으로 검증한 결과는 아니다.','',
                  '## 접근 판정의 독립 점검',''])
    if independent:
        n=sum(x['reference_count'] for x in independent);m=sum(x['independent_count'] for x in independent);edge=max(x['maximum_boundary_difference_s'] for x in independent)
        lines.append(f'- 여름·겨울 각30일의 N8: 자체{n}창/독립{m}창이다. 최대 시작·종료 차이는{edge:.6f}초로1초 기준 안이다.')
        lines.append('- 별도 좌표·태양 API와 atan2 지향·선분 가림식으로 대조했다. 모든 불일치는 조사했다.')
    lines.append('- 응용 코드는 별도지만 기반IAU/ERFA와IERS 자료는 공유될 수 있다. 독립 천문력 관측까지 검증한 것은 아니다.')
    lines.extend(['','## 구름을 가정했을 때',''])
    best_run='baseline__'+annual_best['best_sso_id'] if annual_best else None
    for period in ['year','q_2025-06-21']:
        for run in ['baseline__inc40',best_run]:
            row=next((x for x in clouds if x['source_context'].get('run_id')==run and x['source_context'].get('site_set')==BASE and x['source_context'].get('period')==period and x['model']=='independent_opportunity' and x['clear_probability_assumption']==.3),None)
            if not row:continue
            context=row['source_context'];den=row['site_repetition_count']*context['normalization_days'];seven=row['probability_at_least_one_clear_in_7day_window']
            label=('연간' if period=='year' else '여름90일')+('40도' if run=='baseline__inc40' else '최상SSO')
            lines.append(f"- {label}, 독립 맑음30%: {row['clear_opportunities_count']:,}회/{den:,.0f}지점반복일={row['clear_opportunities_per_day_mean']:.3f}회/일이다.")
            lines.append(f"- {label}의 최장 내부 공백 중앙값은{row['median_longest_internal_clear_gap_h']/24:.2f}일, 경계포함은{row['median_longest_censored_clear_gap_h']/24:.2f}일이다. 7개KST날짜 묶음 확보는 {_fraction(seven,'창')}다.")
    for length in [3.,5.]:
        row=next((x for x in clouds if x['source_context'].get('run_id')==best_run and x['source_context'].get('site_set')==BASE and x['source_context'].get('period')=='year' and x['model']=='daily_markov' and x['clear_probability_assumption']==.3 and x['mean_cloudy_run_days']==length),None)
        if row:lines.append(f"- 연간 최상SSO, 흐림 평균{length:.0f}일의 일별 연쇄: 7개KST날짜 묶음 확보는 {_fraction(row['probability_at_least_one_clear_in_7day_window'],'창')}다.")
    lines.extend(['- 맑음30%의 흐림 평균3일 연쇄는 약한 음의 일별 상관이다. 5일 연쇄는 양의 상관이다. 독립 기회가 언제나 낙관적이라고 말할 수 없다.',
                  '- 제안서의40도0.63회/일·약7일·약98%는 원90일·68점 조건이 불명확하다. 연간 보장으로 일반화하지 않는다.',
                  '- 정확168시간 시작시각 분율과 온전한7KST날짜 보충은 stageG/continuous_7day/SUMMARY.json에 있다. 기존7날짜 통계와 구분한다.',
                  '- 모든 구름은 가정 확률이다. 실제 기상·기후 자료가 아니다.','',
                  '## 입증된 것 / 입증되지 않은 것 / 모델 한계','',
                  '### 입증된 것','',
                  f"- {'A~G 실행과 원자료가 모두 있다.' if not missing else '일부 실행 증거가 아직 없다. NOT_RUN_OR_NOT_REPRODUCED.json을 확인해야 한다.'}",
                  '- 명시한 합성 표적·근사 지역·기간의 기회와 응시 분포를 계산했다. 독립 접근 경로도 대조했다.','',
                  '### 입증되지 않은 것','',
                  '- 실제 시설 하루2회 보장, 일반적인SSO2.5배, 실제 촬영·메탄 검출 성공은 입증하지 않았다.',
                  '- 각속도 구간 통과는 별추적기·지터·자세 추정·노출 안정성 인증이 아니다.','',
                  '### 모델 한계','',
                  '- 기준은J2geo·고정epoch CIP다. 생략한 힘은 별도90일 민감도로 비교했다.',
                  '- 점 표적과 맑음/구름 가정이다. 부지 전체와 미래 날씨를 대표하지 않는다.',
                  '- 재실행 조건·모든 숫자·미재현 이유는 상세 보고서와 JSON/CSV를 함께 보아야 한다.',''])
    return '\n'.join(lines)


def build_report(root,output_dir=None):
    root=Path(root).resolve();out=Path(output_dir).resolve() if output_dir else root
    if not out.is_relative_to(root):raise ValueError('Report output must stay within returned result folder')
    out.mkdir(parents=True,exist_ok=True);data_dir=out/'report_data';data_dir.mkdir(exist_ok=True)
    definitions=_read(root/'control/DEFINITIONS.json');plan=_read(root/'control/RUN_PLAN.json')
    frozen=_sha(root/'control/DEFINITIONS.json')
    if plan.get('definitions_sha256')!=frozen:raise ValueError('RUN_PLAN and frozen DEFINITIONS hashes differ')
    stats={};missing=[];sources=[]
    for case in plan['cases']:
        folder=root/'runs'/case['id'];path=folder/'statistics.json';receipt=folder/'RUN_COMPLETED.json'
        if not path.exists() or not receipt.exists():missing.append({'item':case['id'],'reason':'Run statistics or completion receipt missing'});continue
        completed=_read(receipt)
        if completed.get('definitions_sha256')!=frozen or completed.get('statistics_sha256')!=_sha(path):
            missing.append({'item':case['id'],'reason':'Completion receipt does not match definitions/statistics SHA256'});continue
        windows_path=folder/'windows.csv';request_path=root/'requests'/(case['id']+'.json')
        if not windows_path.exists():
            missing.append({'item':case['id']+'/windows.csv','reason':'Raw windows not returned yet; statistics hash checked but raw-source verification pending'})
        elif completed.get('windows_sha256')!=_sha(windows_path):
            missing.append({'item':case['id'],'reason':'Raw windows hash differs from completion receipt'});continue
        if not request_path.exists() or completed.get('request_sha256')!=_sha(request_path) or case.get('request_sha256')!=_sha(request_path):
            missing.append({'item':case['id'],'reason':'Request missing or plan/receipt/request SHA256 differs'});continue
        stats[case['id']]=_read(path);sources.append({'path':str(path.relative_to(root)),'sha256':_sha(path)})
    anchor=root/'regression/ANCHORS_PASSED.json'
    if not anchor.exists() or _read(anchor).get('passed') is not True:missing.append({'item':'regression anchors','reason':'Required passed anchor record missing'})
    marker=root/'control/STAGES_ABD_COMPLETED.json'
    if not marker.exists():
        split=[(root/'control/STAGES_BASELINE_COMPLETED.json',8),(root/'control/STAGES_SENSITIVITY_COMPLETED.json',265)]
        if not all(path.exists() and _read(path).get('definitions_sha256')==frozen and _read(path).get('cases')==count for path,count in split):
            missing.append({'item':'stages A/B/D completion','reason':'Combined or matching baseline/sensitivity completion gates missing'})
        else:sources.extend({'path':path.relative_to(root).as_posix(),'sha256':_sha(path)} for path,_ in split)
    stage_summaries={}
    for stage in ['C','E','F','G']:
        path=root/('stage'+stage)/'SUMMARY.json'
        if path.exists():
            stage_summaries[stage]=_read(path);sources.append({'path':str(path.relative_to(root)),'sha256':_sha(path)})
            if not _status(stage_summaries[stage]):missing.append({'item':'stage '+stage,'reason':'Summary is not explicitly passed/completed'})
        else:missing.append({'item':'stage '+stage,'reason':'SUMMARY.json not available'})
    n8=_read(root/'research_sites/N8_sites.json')['sites']
    grid_sets=sorted(k for k in plan['site_sets'] if k.startswith('K68_'))
    site_sets={BASE:set(plan['site_sets'][BASE]),N8:set(plan['site_sets'][N8])}
    periods=['year']+[f'm_{m:02d}' for m in range(1,13)]+['q_'+s[:10] for s in definitions['seasonal_start_utc']]
    comparisons=compare_periods(stats,periods,n8,grid_sets);matrix=comparison_matrix(stats,periods,n8,grid_sets)
    sensitivity=sensitivity_summary(plan,stats)
    incomplete=[{'item':f"comparison/{x['site_set']}/{x['facility_id']}/{x['period']}",'reason':'40-degree or one of four SSO scoped statistics missing'} for x in matrix if x['status']!='completed']
    missing.extend(incomplete)
    _write(out/'COMPARISONS.json',{'comparison_schema_version':'1.0','definitions_sha256':frozen,
           'expected_rows':len(periods)*(len(grid_sets)+1+len(n8)),'completed_rows':len(matrix)-len(incomplete),
           'scope_note':'Four grid origins, N8 mean and every N8 site; year +12 KST months +four90-day UTC blocks. Zero denominators yield null.',
           'rows':matrix})
    matrix_csv=[dict(x,period_metadata=json.dumps(x['period_metadata'],ensure_ascii=False)) for x in matrix]
    _csv(out/'COMPARISONS.csv',matrix_csv)
    quality_path=root/'stageC/quality.csv';quality=None
    if quality_path.exists():
        if stage_summaries.get('C',{}).get('quality_sha256')!=_sha(quality_path):
            missing.append({'item':'stage C quality.csv hash','reason':'Summary does not match annual quality CSV SHA256'})
        else:quality=quality_summary(quality_path,site_sets)
    all_quality_path=root/'stageC/quality_all_accesses.csv'
    if not all_quality_path.exists() or stage_summaries.get('C',{}).get('quality_all_accesses_sha256')!=_sha(all_quality_path):
        missing.append({'item':'stage C quality_all_accesses.csv','reason':'Full444-day quality source missing or SHA256 differs'})
    if not quality:missing.append({'item':'stage C quality.csv','reason':'All-access stare-quality raw output missing'})
    forces=_force_rows(stage_summaries.get('E',{}))
    force_sensitivity=_force_sensitivity_rows(stage_summaries.get('E',{}))
    if 'E' in stage_summaries and len(forces)!=4:missing.append({'item':'stage E report comparisons','reason':'Need two seasons x K20/N8 matched-J2/full base-case statistics'})
    _csv(data_dir/'orbit_comparison_periods.csv',comparisons)
    pu_rows=[]
    for case in plan['cases']:
        if case.get('stage')!='AB':continue
        for site_set in [*grid_sets,N8]:
            for period in periods:
                analysis=_stat(stats,case['id'],site_set,period)
                if not analysis:continue
                a=analysis['aggregate']
                pu_rows.append({'run_id':case['id'],'site_set':site_set,'period':period,
                                'site_day_denominator':a['site_count']*analysis['period']['normalization_days'],
                                'p_count':a['p_count_total'],'u_count':a['u_count_total'],
                                'p_per_day':a['p_mean_per_day'],'u_per_day':a['u_mean_per_day'],
                                'period_metadata':json.dumps(analysis['period'],ensure_ascii=False)})
    _csv(data_dir/'P_U_PERIODS.csv',pu_rows)
    _write(data_dir/'sensitivity_summary.json',sensitivity)
    if quality:
        _write(data_dir/'quality_summary.json',{k:v for k,v in quality.items() if k!='rows'})
        _csv(data_dir/'quality_dwell_rate_joint.csv',quality['joint_rows'])
    _write(data_dir/'force_comparisons.json',forces)
    _write(data_dir/'force_drag_sensitivities.json',force_sensitivity)
    lines=['# 원래 500 km 설계의 제안서 주장 점검','',
           '## 무엇을 확인했는가','',
           '- 기준 설계: 3기, 고도500 km, 경사각40도, RAAN0/120/240도다.',
           '- 기간: 2025년1월1일 UTC부터365일이다. 겨울90일 구간을 위해 같은 초기 궤도를2026년3월21일까지 연장했다.',
           '- 접근 조건: 위성 off-nadir30도 이하, 표적 태양 고도30도 이상, WGS84 지구 가림 없음이다.',
           '- 맑음은 가정이다. 실위성 성능과 촬영·메탄 검출 성공을 측정한 결과가 아니다.',
           '- 0.8도/초와80초는 대표 응시 기하의 설명값이다. 어느 값도 기회 수의 합격선으로 쓰지 않았다.',
           '- P는 같은 표적 접근 사이 공백이30분 미만일 때 합친다. U는 겹치거나 맞닿을 때만 합친다.',
           '- 하루는 한국 표준시다. 기회는 시작한 날짜에 속한다.',
           f"- 격자: 제안서의68점 위치를 알 수 없어 Natural Earth10m의0.4도 결정론적 격자를 재구성했다. 기준은{len(site_sets[BASE])}개 합성 점이다.",
           '- N8은 공개 좌표를 확인한 대략적인 실제 지역8곳이다. 시설 목록이나 부지 경계 자료가 아니다.',
           '- 처음 한국 날짜의0~9시는 전파 범위 밖이다. 첫날15시간과 다른 부분 날짜를 별도로 표시했다.',
           f"- 실행 완결성: 계획{len(plan['cases'])}개 중 검증 가능한 완료 통계{len(stats)}개다.",
           '- 이 보고서는 필수 단계가 하나라도 없으면 부분 결과로 표시한다.','',
           '## 제안서 숫자와 비교한 주요 결과','']
    first_sun=root/'control/initial_kst_day_solar_check.json'
    if first_sun.exists():
        solar=_read(first_sun);sources.append({'path':first_sun.relative_to(root).as_posix(),'sha256':_sha(first_sun)})
        upper=solar.get('continuous_upper_bound_deg')
        if solar.get('no_access_possible_by_illumination') is True and upper is not None:
            lines[-2:-2]=[f"- 전파 밖 첫9시간의 조명은 따로 검사했다. {len(solar.get('sites',[]))}지점의 태양 고도 연속 상한은{upper:.3f}도로30도보다 낮다. 이 조명 조건에서는 그 시간의 기회가 생기지 않는다. 부분 전파 표시는 유지했다.",'']
    claims=[];claim_no=0
    def claim(statement,numbers,run,scope,status='supported',artifacts=None):
        nonlocal claim_no
        claim_no+=1;claims.append({'id':f'CLAIM-{claim_no:03d}','statement':statement,'number':numbers,'run':run,
                                 'scope':dict({'sites':'재구성 합성 격자 또는 공개 근사 지역','reference_year':2025,
                                              'model':'J2geo, Jan1 epoch CIP 고정','assumptions':'맑음·점 표적·무항력 단순 설계 모델'},**scope),
                                 'status':status,'source_artifacts':artifacts or []})
    proposal_comparisons=[]
    headline=_stat_value(_stat(stats,'baseline__inc40',BASE,'year'))
    headline_best=next((r for r in matrix if r['site_set']==BASE and r['period']=='year' and r['status']=='completed'),None)
    if headline and headline_best:
        lines.extend([f"- 연간 핵심값: 원래40도 설계는{headline['count']:,}회 / {_number(headline['denominator'],0)}지점일, 평균{headline['per_day']:.3f}회/일이다.",
                      f"- 연간 가장 유리한 SSO는{LABELS[headline_best['best_sso_id']]}이며{headline_best['best_sso_count']:,}회다. 같은 표적·기간에서40도/SSO는{headline['count']:,}/{headline_best['best_sso_count']:,}={_number(headline_best['ratio_40_over_best_sso'])}배({_number(headline_best['ratio_40_over_best_sso_percent'],2)}%)다.",
                      '- 봄·여름90일과 겨울90일의 결과를 따로 보았다. 아래 연간 평균을 제안서의90일 값과 동일한 실험으로 부르지 않는다.',''])
    for arch,proposal in PROPOSAL.items():
        for period in ['year']+['q_'+s[:10] for s in definitions['seasonal_start_utc']]:
            a=_stat(stats,'baseline__'+arch,BASE,period)
            if not a:continue
            v=_stat_value(a);delta=v['per_day']-proposal
            row={'run_id':'baseline__'+arch,'period':period,'site_set':BASE,'computed_count':v['count'],'site_day_denominator':v['denominator'],
                 'computed_per_day':v['per_day'],'proposal_per_day':proposal,'absolute_difference_per_day':delta,
                 'relative_difference_percent':100*delta/proposal,'classification':'not comparable',
                 'reason':'Exact proposal68 coordinates and initial-state/time conventions unavailable; annual comparison also differs from original90-day duration.'}
            proposal_comparisons.append(row)
            lines.append(f"- {LABELS[arch]} {period}: {v['count']:,}회 / {_number(v['denominator'],0)}지점일 = {_number(v['per_day'])}회/일이다. 제안서{proposal:.2f}회/일보다 {delta:+.3f}회/일, {100*delta/proposal:+.2f}% 차이다. 엄밀 재현 판정은 비교불가다.")
            claim(f'{LABELS[arch]}의 {period} 재구성 격자 평균은 {_number(v["per_day"])}회/일이다.',
                  {'opportunities':v['count'],'site_days':v['denominator'],'per_day':v['per_day'],'proposal_per_day':proposal,'difference_per_day':delta},
                  'baseline__'+arch,{'site_set':BASE,'site_count':v['site_count'],'period':a['period']},artifacts=[f'runs/baseline__{arch}/statistics.json'])
    lines.extend(['','- 비교불가는 숫자가 같거나 다르다는 사실을 숨기는 뜻이 아니다. 위 차이는 제시하되 원래68점 실험을 정확히 재현했다고 말하지 않는다는 뜻이다.','',
                  '### 같은 조건에서 가장 유리한 SSO와의 비율',''])
    best_rows=[r for r in comparisons if r['is_best_sso_for_scope']]
    for r in best_rows:
        # The complete monthly/site/origin matrix is in the dedicated deliverable.
        # Keep the non-specialist prose to primary scopes and annual N8 sites.
        show=(r['site_set'] in [BASE,N8] and r['facility_id']=='__mean__' and not r['period'].startswith('m_')) or (r['site_set']==N8 and r['facility_id']!='__mean__' and r['period']=='year')
        if not show:continue
        name=(N8_NAMES.get(r['facility_id'],r['facility_id'])+' ('+r['facility_id']+')') if r['facility_id']!='__mean__' else r['site_set']+' 평균'
        ratio='분모0건으로 정의되지 않음' if r['ratio_40_to_sso'] is None else f"{r['count_40']:,}회 / {r['count_sso']:,}회 = {r['ratio_40_to_sso']:.3f}배, {r['ratio_percent']:.2f}%"
        variants=[x for x in comparisons if (x['site_set'],x['facility_id'],x['period'])==(r['site_set'],r['facility_id'],r['period'])]
        details=', '.join(f"{x['sso_run_id'].replace('baseline__','')} {_number(x['rate_sso_per_day'])}회/일({x['count_sso']:,}회)" for x in variants)
        lines.append(f"- {name}, {r['period']}: 40도/최상SSO는 {ratio}다. 분모는{r['sso_run_id']}다. 후보별 값: {details}.")
        claim(f"{name} {r['period']}의40도/최상SSO 비율이다.",{'numerator_count':r['count_40'],'denominator_count':r['count_sso'],'ratio':r['ratio_40_to_sso'],'percent':r['ratio_percent']},
              [r['run_id'],r['sso_run_id']],{'site_set':r['site_set'],'facility_id':r['facility_id'],'period':r['period'],'comparison':'각 기간·표적별 네 SSO 중 가장 높은 P값'},status='supported' if r['ratio_40_to_sso'] is not None else 'not supported',artifacts=['report_data/orbit_comparison_periods.csv'])
    lines.extend(['','### 격자 원점을 바꾼 경우',''])
    for period in ['year']+['q_'+s[:10] for s in definitions['seasonal_start_utc']]:
        origin_rows=[r for r in matrix if r['site_set'] in grid_sets and r['period']==period and r['status']=='completed']
        for r in origin_rows:
            lines.append(f"- {r['site_set']}의{r['site_count']}점, {period}: {r['count_40']:,}회 / {_number(r['site_day_denominator'],0)}지점일, {_number(r['rate_40_per_day'])}회/일이다. 최상 SSO는{r['best_sso_id']}의{r['best_sso_count']:,}회이며, 비율은{_number(r['ratio_40_over_best_sso'])}배({_number(r['ratio_40_over_best_sso_percent'],2)}%)다.")
        if origin_rows:
            rates=[r['rate_40_per_day'] for r in origin_rows]
            lines.append(f'- {period}의 격자 평균 범위는{min(rates):.3f}~{max(rates):.3f}회/일이다. 격자 수를68개에 맞추려고 원점이나 경계를 조정하지 않았다.')
    lines.append('- COMPARISONS.json과 CSV에는 연간·12개월·네90일 구간, 네 원점과 N8 각 지점의 모든 SSO 횟수·기간별 최상·연간 고정 분모를 함께 보존했다.')
    for period in ['q_'+s[:10] for s in definitions['seasonal_start_utc']]:
        a=_stat(stats,'baseline__inc40',N8,period)
        if not a:continue
        for row in a['per_site']:
            proposal=N8_PROPOSAL[row['facility_id']];delta=row['p_per_day']-proposal
            lines.append(f"- 그림6의{row['name']}, {period}: {row['p_count']:,}회 / 90일 = {_number(row['p_per_day'])}회/일이다. 제안서{proposal:.2f}보다 {delta:+.3f}회/일, {100*delta/proposal:+.2f}% 차이다. 좌표·초기조건이 근사여서 엄밀 재현은 비교불가다.")
    for period in ['year']+['q_'+s[:10] for s in definitions['seasonal_start_utc']]:
        a=_stat(stats,'baseline__inc40',N8,period)
        if a:
            rates=[r['p_per_day'] for r in a['per_site']]
            lines.append(f'- {period} N8의40도 지점별 평균은{min(rates):.3f}~{max(rates):.3f}회/일이다. 제안서의1.4~2.9회/일 범위와 비교할 수 있으나 원래 좌표·시기와 동일하지 않다.')
        for arch in SSO:
            a=_stat(stats,'baseline__'+arch,N8,period)
            if not a:continue
            rates=[r['p_per_day'] for r in a['per_site']]
            lines.append(f'- {period} {LABELS[arch]}의 N8 지점별 평균은{min(rates):.3f}~{max(rates):.3f}회/일이다. 제안서 SSO의0.80~0.88 범위 하단과{min(rates)-.80:+.3f}, 상단과{max(rates)-.88:+.3f}회/일 차이다. 엄밀 재현은 비교불가다.')
    redesign=_stat(stats,'baseline__redesign650_comparison_only',BASE,'year')
    if redesign:
        v=_stat_value(redesign);a=redesign['aggregate']
        lines.append(f"- 650 km 비교 행: {v['count']:,}회 / {_number(v['denominator'],0)}지점일 = {_number(v['per_day'])}회/일이다. 하루1회 이상은 {_fraction(a['p_days_at_least_one'],'지점일')}, 하루2회 이상은 {_fraction(a['p_days_at_least_two'],'지점일')}이다. 가장 긴 무기회 연속은{a['p_longest_zero_run_dates_max']}날짜다. 이 설계는 원래500 km와 별개다.")
        hist=a['p_daily_hist_site_dates']
        lines.append('- 같은650 km 행의 일별 분포: '+ '; '.join(f"{'3회 이상' if key=='3' else key+'회'} {_fraction(hist[key],'지점일')}" for key in ['0','1','2','3'])+'.')
    _csv(data_dir/'proposal_value_comparisons.csv',proposal_comparisons)
    lines.extend(['','## 하루 기회 수의 분포',''])
    for row in pu_rows:
        if row['run_id']=='baseline__inc40' and row['site_set'] in [BASE,N8] and not row['period'].startswith('m_'):
            lines.append(f"- {row['site_set']} {row['period']}: P{row['p_count']:,}회({_number(row['p_per_day'])}회/일), U{row['u_count']:,}회({_number(row['u_per_day'])}회/일)이다. 분모는{_number(row['site_day_denominator'],0)}지점일이다.")
    lines.append('- 모든 궤도·원점·월·계절의 P와 U 횟수·평균은 report_data/P_U_PERIODS.csv에 있다. 긴 공백과 무기회 날짜는 서로 다른 지표다.')
    for arch in ['inc40',*SSO]:
        for site_set in [BASE,N8]:
            analysis=_stat(stats,'baseline__'+arch,site_set,'year')
            if not analysis:continue
            agg=analysis['aggregate'];counts=agg['p_daily_hist_site_dates']
            for category in ['0','1','2','3']:
                lines.append(f"- {LABELS[arch]} {site_set}, 하루{'3회 이상' if category=='3' else category+'회'}: {_fraction(counts[category],'지점일')}이다.")
            lines.append(f"- {LABELS[arch]} {site_set}, 지점별 최장 무기회 연속의 최댓값은{agg['p_longest_zero_run_dates_max']}날짜다. 경계 검열을 포함한 가장 긴 공백은{_number(agg['p_max_censored_gap_h'])}시간이다.")
            if arch=='inc40':
                claim('하루2회 이상인 표적-날짜의 몫을 계산했다.',agg['p_days_at_least_two'],
                      'baseline__inc40',{'site_set':site_set,'dates':'2025년 KST365날짜','metric':'P 시작일 기준, 첫날15시간 전파'},
                      artifacts=['runs/baseline__inc40/statistics.json'])
    baseline_year=_stat(stats,'baseline__inc40',BASE,'year')
    for site_set in [BASE,N8]:
        site_analysis=_stat(stats,'baseline__inc40',site_set,'year')
        if site_analysis:
          for row in site_analysis['per_site']:
            lines.append(f"- {row['facility_id']}: P {row['p_count']}회, U {row['u_count']}회다. 하루1회 이상은 {_fraction(row['p_days_at_least_one'],'일')}, 하루2회 이상은 {_fraction(row['p_days_at_least_two'],'일')}다. 최장 무기회는{row['p_longest_zero_run_dates']}날짜, 내부 공백최대{_number(row['p_gaps']['max_internal_gap_h'])}시간, 경계포함{_number(row['p_gaps']['max_gap_with_censored_edges_h'])}시간이다.")
    if baseline_year:
        monthly=[(m,_stat(stats,'baseline__inc40',BASE,f'm_{m:02d}')) for m in range(1,13)]
        values=[(m,a['aggregate']['p_mean_per_day']) for m,a in monthly if a]
        zeros=[m for m,v in values if v==0]
        lines.append('- 평균이 정확히0인 월: '+(', '.join(map(str,zeros))+'월' if zeros else '현재 완료 월 중 없음')+'.')
        lines.append('- 기회가 적은 월의 실제 값: '+', '.join(f'{m}월 {_number(v)}회/일' for m,v in sorted(values,key=lambda x:x[1])[:3])+'.')
        for month,analysis in monthly:
            if not analysis:continue
            none=sum(r['p_count']==0 for r in analysis['per_site']);total=len(analysis['per_site'])
            if none:lines.append(f'- {month}월에 기회가0회인 지점은{total}곳 중{none}곳, {100*none/total:.2f}%다. 전국 평균이0이 아니어도 일부 지점은 무기회다.')
    lines.extend(['- 북위40도에서는 동지의 정오 태양 고도가 대략26.6도다. 태양 고도30도 조건을 겨울에 항상 충족할 수 없다. 무기회가 생기는 조명 제약을 숨기지 않는다.',
                  '- 90일 UTC 구간은 한국 날짜91개와 겹친다. 그중89개는 온전한 하루이며 첫날15시간·마지막날9시간이다. 원자료의 full-day 분포와 부분 날짜를 구분한다.','',
                  '## 응시 품질의 분포',''])
    lines.append('- roll은 카메라 광학축 둘레의 회전 기준이다. 북쪽 방향을 고정하는 방식과 불필요한 회전을 최소화하는 방식을 나란히 계산했다.')
    if quality:
        for site_set,data in quality['site_sets'].items():
            n=data['satellite_access_count'];lines.append(f'- {site_set}: 위성별 접근{n:,}개를 전부 분석했다. 짧거나 빠른 접근을 버리지 않았다.')
            for dwell,f in data['dwell_tiers'].items():lines.append(f'- {site_set}, {dwell}초 이상: {_fraction(f,"개")}다.')
            for label,tiers in data['rate_tiers'].items():
                for rate,f in tiers.items():lines.append(f'- {site_set}, {ROLL_LABELS[label]}, 위성체 최대{rate}도/초 이하: {_fraction(f,"개")}다.')
            for field in QUALITY_LABELS:
                d=data['distributions'].get(field)
                if d:lines.append(f"- {site_set}, {QUALITY_LABELS[field]}: {d['count']:,}개에서 최소{_number(d['minimum'])}, 중앙{_number(d['median'])}, 90백분위{_number(d['p90'])}, 최대{_number(d['maximum'])}다.")
            dwell_distribution=data['distributions'].get('dwell_s')
            if dwell_distribution:
                average=dwell_distribution['mean'];delta=average-105.
                lines.append(f'- {site_set} 평균 연속 기하 접근은{average:.3f}초다. 제안서의1분45초(105초)보다{delta:+.3f}초, {100*delta/105:+.2f}% 차이다. 원문과의 관측시간 정의가 같다고 확인되지 않아 엄밀 재현은 비교불가다.')
                claim('위성별 평균 연속 기하 접근 시간을 계산했다.',
                      {'access_count':n,'mean_dwell_s':average,'proposal_mean_s':105.,'difference_s':delta},
                      'baseline__inc40',{'site_set':site_set,'dates':'2025년365 UTC일의 접근, 시작시각 기준','metric':'same-satellite continuous geometric access'},
                      artifacts=['stageC/quality.csv','report_data/quality_summary.json'])
            dwell_year=_stat(stats,'baseline__inc40',site_set,'year')
            if dwell_year:
                for dwell,rate in dwell_year['aggregate']['p_dwell_mean_opportunities_per_day'].items():
                    count=sum(r['p_dwell_opportunity_counts'][dwell] for r in dwell_year['per_site'])
                    denom=len(dwell_year['per_site'])*365
                    lines.append(f'- {dwell}초 이상을 가진 P 기회는{count:,}회 / {denom:,}지점일, 평균{rate:.3f}회/일이다.')
        lines.append('- dwell×각속도 결합표는 report_data/quality_dwell_rate_joint.csv에 전체 조합의 건수·분모·백분율로 보존했다. 어떤 조합도 합격선이 아니다.')
        # The complete joint table remains plain bullet text, never Markdown tables.
        for r in quality['joint_rows']:
            label=ROLL_LABELS[r['roll']+'__'+r['rate_reporting']]
            lines.append(f"- 결합 {r['site_set']} {label}, {r['minimum_dwell_s']:.0f}초 이상·{r['maximum_body_rate_deg_s']:.1f}도/초 이하: {r['count']:,}개 / {r['denominator']:,}개, {_number(r['percent'],2)}%다.")
    else:lines.append('- 전체 접근의 응시 품질 원자료가 없어 아직 완료를 주장하지 않는다.')
    for season,sets in stage_summaries.get('C',{}).get('seasonal',{}).items():
        for site_set in [BASE,N8]:
            data=sets.get(site_set)
            if not data:missing.append({'item':f'Stage C {season}/{site_set}','reason':'Seasonal stare-quality summary missing'});continue
            n=data['access_count'];d=data['dwell_s'];span=data['angular_span_deg']
            lines.append(f"- {season}부터90일 {site_set}: 위성별{n:,}접근, 평균{d['mean']:.3f}초, 최대{d['maximum']:.3f}초다. 표적에서 본 시선 이동각 중앙값은{span['median']:.3f}도다.")
            for dwell,frequency in data.get('dwell_tiers',{}).items():lines.append(f'- {season} {site_set}, {dwell}초 이상: {_fraction(frequency,"개")}다.')
    if 'C' in stage_summaries and len(stage_summaries['C'].get('seasonal',{}))!=4:
        missing.append({'item':'Stage C four seasonal quality summaries','reason':'All four90-day windows, including2026 winter continuation, are required'})
    if anchor.exists():
        overhead=_read(anchor).get('overhead_geometry',{})
        if overhead:
            lines.append(f"- 직상 통과 설명: 고도500 km의 구면·원궤도 근사에서 정지지구 최대dwell은{_number(overhead.get('stationary_earth_maximum_dwell_s'))}초, 자전포함 수치값은{_number(overhead.get('rotating_earth_numerical_dwell_s'))}초다. 직상 최대속도 수치값은{_number(overhead.get('rotating_earth_numerical_peak_rate_deg_s'))}도/초다.")
            lines.append('- 유도식: 지상 중심각 ψ=asin((R+h)sinθ/R)−θ, 정지지구dwell=2ψ/n, 직상 속도는 상대 횡속도/h다. 이는0.8도/초·80초의 대표 기하를 설명하며 한계값이 아니다.')
            lines.append(f"- 위 수치의 지상 위도는{_number(overhead.get('latitude_deg'),1)}도, 궤도 경사각은{_number(overhead.get('inclination_deg'),1)}도다. 순수 기하 설명이므로 표적 조명에 따라 실제 창은 더 짧아질 수 있다.")
            lines.append(f"- 이 설명용 식과 수치 계산의 차이: 자전 포함 dwell은{abs(overhead['rotating_dwell_approximation_error_s']):.8f}초, 직상 속도는{abs(overhead['rate_formula_numerical_difference_deg_s']):.2e}도/초다. 구면·2체·순간 지향 가정의 대조다.")
            claim('500 km 직상 응시 기하가 약80초와0.8도/초 설명값을 만든다.',
                  {'stationary_dwell_s':overhead['stationary_earth_maximum_dwell_s'],
                   'rotating_dwell_numerical_s':overhead['rotating_earth_numerical_dwell_s'],
                   'rotating_peak_rate_deg_s':overhead['rotating_earth_numerical_peak_rate_deg_s']},
                  'regression/overhead_geometry',{'sites':'북위36도 직상 예시','dates':'계절 조명 제외 기하 설명',
                       'model':'구면·원궤도·2체와 일정 지구자전','assumptions':'off-nadir30도·표적 위도36도·경사각40도; 합격선이나 전 시설 최대값 아님'},
                  artifacts=['regression/ANCHORS_PASSED.json','proposal_source/page16_evidence.json'])
    lines.extend(['','## 입력을 흔들었을 때의 범위',''])
    for group,data in sensitivity.items():
        d=data.get('p_mean_per_day');r=data.get('ratio_40_over_best_sso')
        if d:lines.append(f"- {GROUPS.get(group,group)}: 사전 고정{data['inclined_case_count']}세트에서 K63 P 평균의 최소{d['minimum']:.3f}, 중앙{d['median']:.3f}, 최대{d['maximum']:.3f}회/일이다.")
        if r:lines.append(f"- {GROUPS.get(group,group)}의 최상SSO 비율: 완전한 네 분모를 가진{r['sample_count']}세트에서 최소{r['minimum']:.3f}배({100*r['minimum']:.2f}%), 중앙{r['median']:.3f}배({100*r['median']:.2f}%), 최대{r['maximum']:.3f}배({100*r['maximum']:.2f}%)다. 각 분자·분모 횟수는 report_data/sensitivity_summary.json에 있다.")
        for field,label in [('days_at_least_one','하루1회 이상'),('days_at_least_two','하루2회 이상')]:
            d=data.get(field)
            if d:lines.append(f"- {GROUPS.get(group,group)} {label}: 실행별 분모{d['denominators']}지점일, 해당 횟수{d['minimum_count']:,}~{d['maximum_count']:,}지점일이다. 비율은 최소{d['minimum_percent']:.2f}%, 중앙{d['median_percent']:.2f}%, 최대{d['maximum_percent']:.2f}%다.")
        claim(GROUPS.get(group,group)+'를 바꾼 사전 입력 집합의 결과 범위를 계산했다.',
              {'opportunities_per_day':data.get('p_mean_per_day'),'ratio_to_best_sso':data.get('ratio_40_over_best_sso'),
               'days_at_least_one':data.get('days_at_least_one'),'days_at_least_two':data.get('days_at_least_two'),
               'case_counts_and_denominators':data['cases']},[c['case_id'] for c in data['cases']],
              {'site_set':BASE,'dates':'2025년365일','sensitivity_group':group,'paired_SSO':'각 세트의 같은 변경을 네 SSO에도 적용'},
              artifacts=['report_data/sensitivity_summary.json'])
    if not sensitivity:lines.append('- 민감도 통계가 아직 없어 범위를 제시하지 않았다.')
    lines.extend(['','## 생략한 힘을 추가했을 때',''])
    for row in forces:
        denominator=row.get('site_day_denominator');a=row.get('j2',{}).get('aggregate',{});b=row.get('full',{}).get('aggregate',{})
        lines.append(f"- {row.get('label',row.get('run_id','GMAT 비교'))}: J2는{row.get('j2_count')}회, 추가 힘은{row.get('full_count')}회다. 각각 분모는{_number(denominator,0)}지점일이다. 평균은{_number(row.get('j2_p_per_day'))}→{_number(row.get('full_p_per_day'))}회/일로, {row.get('difference_per_day',0):+.3f}회/일 차이다.")
        for field,label in [('p_days_at_least_one','하루1회 이상'),('p_days_at_least_two','하루2회 이상')]:
            if field in a and field in b:lines.append(f"- {row['label']} {label}: J2 {_fraction(a[field],'지점일')}; 추가 힘 {_fraction(b[field],'지점일')}이다.")
        for category in ['0','1','2','3']:
            if 'p_daily_hist_site_dates' in a and 'p_daily_hist_site_dates' in b:
                label='3회 이상' if category=='3' else category+'회'
                lines.append(f"- {row['label']} 하루{label}: J2 {_fraction(a['p_daily_hist_site_dates'][category],'지점일')}; 추가 힘 {_fraction(b['p_daily_hist_site_dates'][category],'지점일')}이다.")
        for dwell in ['40','60','70','80']:
            av=a.get('p_dwell_mean_opportunities_per_day',{}).get(dwell);bv=b.get('p_dwell_mean_opportunities_per_day',{}).get(dwell)
            if av is not None and bv is not None:
                ac=sum(s['p_dwell_opportunity_counts'][dwell] for s in row['j2']['per_site']);bc=sum(s['p_dwell_opportunity_counts'][dwell] for s in row['full']['per_site'])
                lines.append(f"- {row['label']} {dwell}초 이상을 가진 P: J2 {ac}회→추가 힘 {bc}회 / {_number(denominator,0)}지점일, {_number(av)}→{_number(bv)}회/일이다.")
            af=(row.get('j2_stare') or {}).get('dwell_tiers',{}).get(dwell);bf=(row.get('full_stare') or {}).get('dwell_tiers',{}).get(dwell)
            if af and bf:lines.append(f"- {row['label']} 위성별{dwell}초 이상 접근: J2 {_fraction(af,'개')}; 추가 힘 {_fraction(bf,'개')}다.")
        claim(row['label']+'의 추가 힘 비교에서 평균 기회 수가 바뀌었다.',
              {'J2_count':row.get('j2_count'),'full_count':row.get('full_count'),'site_days':denominator,
               'J2_per_day':row.get('j2_p_per_day'),'full_per_day':row.get('full_p_per_day'),'difference_per_day':row.get('difference_per_day')},
              [row.get('reference_run_id'),row.get('run_id')],
              {'site_set':row.get('site_set'),'dates':row.get('season')+'부터90일',
               'model':'J2geo 고정축 대 GMAT EGM96 20x20·시간변화축·태양/달·항력·SRP',
               'assumptions':'같은 접근 기하·상수 태양활동·50 kg·Cd2.2·면적0.25 m²·유지기동 없음'},
              artifacts=['stageE/SUMMARY.json','report_data/force_comparisons.json'])
    if 'E' in stage_summaries:
        summary=stage_summaries['E'];cases=summary.get('cases',[])
        executed=[c for c in cases if c.get('status')=='passed' and c.get('execution',{}).get('exit_code')==0]
        lines.append(f"- GMAT 실제 정상 종료 증거: 계획22건 중{len(executed)}건이다. 상세 설정·명령·종료코드·원출력 해시는 stageE의 각 실행 폴더에 있다.")
        primary=[c for c in cases if c.get('kind')=='full' and c.get('area_m2')==.25 and c.get('flux_sfu')==150]
        for case in primary:
            altitude=case.get('diagnostics',{}).get('altitude',[]);spacing=case.get('diagnostics',{}).get('plane_spacing',[])
            losses=[x['altitude_loss_first7_to_last7_m'] for x in altitude if x.get('altitude_loss_first7_to_last7_m') is not None]
            if losses:lines.append(f"- {case['season']}의 세 위성 고도 변화: 첫7일 평균에서 마지막7일 평균을 뺀 지구중심 반경 기준 감소량은{min(losses):.1f}~{max(losses):.1f} m, 평균{mean(losses):.1f} m다. WGS84 지형 고도가 아니다.")
            else:missing.append({'item':case['case_id']+'/altitude','reason':'First/last7-day altitude diagnostics missing'})
            if spacing:
                first,last=spacing[0],spacing[-1];drift=[b-a for a,b in zip(first['node_gaps_deg'],last['node_gaps_deg'])]
                lines.append(f"- {case['season']} 궤도면 간격: 첫날→마지막날의 세 간격 변화는{', '.join(f'{x:+.5f}도' for x in drift)}다. 120도에서 벗어난 최대값은 첫날{first['max_absolute_error_from_120_deg']:.5f}도→마지막날{last['max_absolute_error_from_120_deg']:.5f}도다. 마지막값 전체를90일 동안 추가된 표류량으로 부르지 않는다.")
            else:missing.append({'item':case['case_id']+'/plane spacing','reason':'Node-gap diagnostic missing'})
            lifetimes=case.get('rough_lifetime',[])
            if not lifetimes:missing.append({'item':case['case_id']+'/rough lifetime','reason':'Drag-only decay and rough-lifetime records missing'})
            for life in lifetimes:
                years=life.get('lifetime_years_by_scale_height_km',{});sid=life.get('satellite_id')
                if life.get('status')=='rough_estimate_only' and years:
                    vals=list(years.values())
                    lines.append(f"- {case['season']} {sid}의 거친 수명: 항력만의 반장축 감소율은{-life['drag_relative_semimajor_axis_slope_m_day']:.2f} m/일이다. 대기 밀도 스케일 높이50 km를 고정하면{_number(years.get('50'),2)}년, 40~70 km 가정 범위는{min(vals):.2f}~{max(vals):.2f}년이다. 90일 변화율을 고도120 km까지 외삽한 값이다.")
                else:lines.append(f"- {case['season']} {sid}의 거친 수명: 양의 항력 감소율 근거가 없거나 자료가 부족해 정의하지 않았다. 0년으로 바꾸지 않았다.")
        if len(force_sensitivity)!=36:missing.append({'item':'Stage E drag sensitivities','reason':'Need18 full-force area/flux cases x K20/N8 statistics'})
        for season in sorted(set(r['season'] for r in force_sensitivity)):
            for site_set in ['K20','N8']:
                selected=[r for r in force_sensitivity if r['season']==season and r['site_set']==site_set]
                if not selected:continue
                values=[r['p_per_day'] for r in selected]
                lines.append(f'- {season} {site_set}의 항력 입력9조합: 평균 기회는 최소{min(values):.3f}, 중앙{median(values):.3f}, 최대{max(values):.3f}회/일이다.')
                for r in selected:lines.append(f"- {season} {site_set}, 면적{r['drag_area_m2']:.2f} m²·F10.7/F10.7A{r['f107_f107a_sfu']:.0f}: {r['p_count']:,}회 / {_number(r['site_day_denominator'],0)}지점일 = {r['p_per_day']:.3f}회/일이다.")
    else:lines.append('- GMAT 추가 힘의 실제 실행·통계가 아직 없다. J2끼리의 기존8 mm 일치로 이 항목을 대신하지 않았다.')
    lines.extend(['- 추가 힘 비교는 같은 접근 함수를 사용한다. 독립 접근 기하 검증은 다음 절의 별도 시험이다.',
                  '- 이 비교에는 실제 중력 계수·시간에 따른 지구축·생략했던 힘의 차이가 함께 있다. 상태 차이 전체를 적분 오류나 항력 하나의 영향으로 해석하지 않는다.',
                  '- 여기서는 원래40도 설계만 추가 힘으로 재계산했다. SSO도 같은 힘으로 재계산한 일반 성능 비율이나 실제 촬영 성공은 입증하지 않았다.'])
    convergence_path=root/'control/gmat_fullforces_step_convergence_2day_v1/convergence_result.json'
    if convergence_path.exists():
        convergence=_read(convergence_path);metrics=convergence.get('metrics',{})
        if metrics:
            position=max(v['position_max_m'] for v in metrics.values());velocity=max(v['velocity_max_m_s'] for v in metrics.values())
            lines.append(f'- 별도2일 수치 사전 점검: 최대 간격30초와5초 결과의 위치 최대차는{position:.6f} m, 속도 최대차는{velocity:.8f} m/s다. 사전 기준1 m·0.001 m/s에서 판정은{convergence.get("status")}다. 적분과 출력 보간 설정의 짧은 시험이며90일 실제 궤도 정확도 인증이 아니다.')
            sources.append({'path':convergence_path.relative_to(root).as_posix(),'sha256':_sha(convergence_path)})
    lines.append('- 수명은 거친 추정이다. 해당 항력·면적·태양활동 가정과 유지기동 없음의 범위이며 실제 폐기계획 인증이 아니다.')
    lines.extend(['','## 접근 판정의 독립 점검',''])
    independent=_independent_rows(stage_summaries.get('F',{}))
    if independent:
        for row in independent:
            mismatches=len(row['mismatches'])
            context=row.get('context',{});season=context.get('season',context.get('epoch_utc',context.get('start_utc',row['scope'])))
            facility=context.get('facility_id','')
            lines.append(f"- {season} {facility}: 자체{row['reference_count']:,}창, 독립 경로{row['independent_count']:,}창이다. 대조한{row['matched_pairs']}쌍의 시작·종료 최대 차이는{row['maximum_boundary_difference_s']:.6f}초다. 기준{row['tolerance_s']}초, 남은 불일치는{mismatches}건이다. 판정은{row['status']}다.")
            claim('별도 접근 계산과 창 개수 및 경계를 대조했다.',
                  {'reference_windows':row['reference_count'],'independent_windows':row['independent_count'],'maximum_boundary_difference_s':row['maximum_boundary_difference_s'],'mismatches':mismatches},
                  context.get('run_id',context.get('case_id','stageF/'+row['scope'])),{'site_set':'N8','dates':season,'duration_days':30,'model':'별도 좌표·태양·접근 경로, 같은 전파 궤적'},
                  status='supported' if row['status']=='passed' and not mismatches else 'not supported',artifacts=['stageF/SUMMARY.json'])
            if row['status']!='passed' or mismatches or row['reference_count']!=row['independent_count'] or row['tolerance_s'] is None or row['maximum_boundary_difference_s']>row['tolerance_s']:
                missing.append({'item':'Stage F '+row['scope'],'reason':'Independent-window count/boundary mismatch remains or tolerance missing'})
        lines.append('- 여름·겨울30일의 개별 비교와 불일치 조사 기록은 stageF/SUMMARY.json 및 각 계절 폴더에 있다.')
    else:lines.append('- 독립 좌표·태양·가림 경로의 여름/겨울30일 대조가 아직 없어 완료를 주장하지 않는다.')
    if 'F' in stage_summaries and len(independent)!=16:missing.append({'item':'Stage F season comparisons','reason':'Need summer and winter30-day x8-site count/boundary comparator records'})
    lines.append('- 독립 경로는 같은 궤적을 사용하지만 orbit/src의 접근 코드와 별도 라이브러리 경로로 좌표·태양·off-nadir를 계산해야 한다. 모든 개수 차이를 조사하고 경계 최대1초 기준을 확인한다.')
    lines.append('- 별도 응용 코드와 좌표·태양 API를 대조했다. 기반 IAU/ERFA 계산과 고정 IERS 자료는 공유될 수 있어, 완전히 별개의 천문력·지구자전 관측 자료까지 검증한 것은 아니다.')
    lines.extend(['','## 구름을 가정했을 때',''])
    lines.append('- 지점마다20번 반복했다. 난수 씨앗은20261114로 고정했다. 기회마다 맑음을 독립 추첨한 경우와 하루의 모든 기회가 같은 구름 상태를 갖는 경우를 분리했다.')
    cloud_records=_cloud_rows(stage_summaries.get('G',{}),definitions.get('reference_epoch_utc','2025-01-01T00:00:00Z'))
    for row in cloud_records:
            context=row['source_context'];name=row['source_scope']
            f=row.get('realized_clear_fraction',{});seven=row.get('probability_at_least_one_clear_in_7day_window',{})
            claim('가정 구름 확률로 맑은 기회와7개KST날짜 묶음 확보율을 계산했다.',
                  {'clear_opportunities':row.get('clear_opportunities_count'),'opportunity_trials':row.get('opportunity_trials'),
                   'clear_per_day':row.get('clear_opportunities_per_day_mean'),'seven_day_successes':seven.get('count'),
                   'seven_day_trials':seven.get('denominator'),'seven_day_percent':seven.get('percent'),
                   'median_longest_internal_clear_gap_h':row.get('median_longest_internal_clear_gap_h')},
                  context.get('run_id',context.get('case_id',name)),{'site_set':context.get('site_set',name),'dates':context,
                       'assumptions':f"맑음확률{row.get('clear_probability_assumption')}, {row.get('model')}, 흐림 연속평균{row.get('mean_cloudy_run_days')}일, 지점별20반복; 실제 기상 아님"},
                  artifacts=['stageG/SUMMARY.json','report_data/cloud_comparisons.json'])
            if context.get('period')!='year':continue
            model='기회별 독립' if row.get('model')=='independent_opportunity' else '일별 연쇄';length=row.get('mean_cloudy_run_days')
            run_label='흐림 연속 길이 미지정' if length is None else f'흐림 평균연속{length:.0f}일'
            lines.append(f"- {name}, {model}, 맑음 가정{100*row.get('clear_probability_assumption',0):.0f}%, {run_label}: 맑은 기회{row.get('clear_opportunities_count',0):,}회 / {row.get('opportunity_trials',0):,}시행, {_number(f.get('percent'),2)}%다. 맑은 기회 평균은{_number(row.get('clear_opportunities_per_day_mean'))}회/일이다.")
            lines.append(f"- {name}의 반복별 최장 공백 중앙값: 내부 {_number(row.get('median_longest_internal_clear_gap_h'))}시간, 경계포함 {_number(row.get('median_longest_censored_clear_gap_h'))}시간이다. 임의7일 확보율은 {_fraction(seven,'창')}다.")
            if row.get('clear_probability_assumption')==.3 and ('inc40' in name or 'sso_' in name):
                inclined='inc40' in name;proposal=.63 if inclined else .25;proposal_gap=7. if inclined else 12.;proposal_seven=98. if inclined else 88.
                rate=row.get('clear_opportunities_per_day_mean');gap=row.get('median_longest_internal_clear_gap_h');success=seven.get('percent')
                if rate is not None:lines.append(f'- {name} 맑음30%의 기회 평균은 제안서{proposal:.2f}회/일보다{rate-proposal:+.3f}회/일, {100*(rate-proposal)/proposal:+.2f}% 차이다.')
                if gap is not None:lines.append(f'- {name} 내부 최장 공백 중앙값은{gap/24:.3f}일이다. 제안서 약{proposal_gap:.0f}일보다{gap/24-proposal_gap:+.3f}일 차이다.')
                if success is not None:lines.append(f'- {name} 7일 확보율은 제안서 약{proposal_seven:.0f}%보다{success-proposal_seven:+.2f}%포인트 차이다. 실제 성공/전체7일 창은 위에 함께 적었다.')
    if not cloud_records:missing.append({'item':'Stage G cloud aggregates','reason':'No complete simulated-cloud aggregate data found'});lines.append('- 구름 반복 결과가 아직 없다. 실제 기상 자료처럼 표시하지 않았다.')
    _write(data_dir/'cloud_comparisons.json',cloud_records)
    cloud_differences=[]
    for row in cloud_records:
        if row.get('model')!='daily_markov':continue
        reference=next((r for r in cloud_records if r['source_scope']==row['source_scope'] and r['model']=='independent_opportunity' and r['clear_probability_assumption']==row['clear_probability_assumption']),None)
        if not reference:continue
        a=reference['probability_at_least_one_clear_in_7day_window'];b=row['probability_at_least_one_clear_in_7day_window']
        delta=b['percent']-a['percent'] if a.get('percent') is not None and b.get('percent') is not None else None
        record={'source_scope':row['source_scope'],'clear_probability_assumption':row['clear_probability_assumption'],
                'mean_cloudy_run_days':row['mean_cloudy_run_days'],
                'independent_seven_day':a,'daily_markov_seven_day':b,'difference_percentage_points':delta,
                'independent_median_longest_internal_gap_h':reference.get('median_longest_internal_clear_gap_h'),
                'daily_markov_median_longest_internal_gap_h':row.get('median_longest_internal_clear_gap_h'),
                'day_chain_second_eigenvalue':1-1/(row['clear_probability_assumption']*row['mean_cloudy_run_days'])}
        cloud_differences.append(record)
        if row['source_context'].get('period')=='year':
            lines.append(f"- {row['source_scope']}, 맑음{100*row['clear_probability_assumption']:.0f}%·흐림 평균{row['mean_cloudy_run_days']:.0f}일: 독립 기회의7일 확보는 {_fraction(a,'창')}, 일별 연쇄는 {_fraction(b,'창')}이다. 변화는{_number(delta,2)}%포인트다.")
    _write(data_dir/'cloud_model_differences.json',cloud_differences)
    lines.extend(['- 위 본문은 연간 구름 통계다. 네90일 구간의 반복·분모·부분 날짜·계절 차이는 report_data/cloud_comparisons.json과 stageG/SUMMARY.json에 따로 있다.',
                  '- 맑음30%에서 독립인 일별 날씨의 흐림 연속 평균은3.33일이다. 평균3일인 연쇄는 이보다 짧고, 하루 사이 상관의 두 번째 고유값은−0.111이다. 양의 지속성을 가진 경우로 설명하지 않는다.',
                  '- 흐림 평균5일인30% 연쇄의 같은 값은+0.333이다. 또한 독립 모형은 기회마다, 연쇄 모형은 하루마다 상태를 고르므로 단위가 다르다. 독립 가정이 언제나 더 낙관적이라고 일반화하지 않는다.'])
    lines.extend(['- 제안서 구름 수치: 40도0.63회/일·약7일·약98%, SSO0.25회/일·약12일·약88%다. 원래90일·68점의 정확한 조건을 알 수 없어 연간 재구성 통계와의 엄밀 재현은 비교불가다.',
                  '- 독립 기회 가정과 흐림3/5일 연속 가정을 따로 제시한다. 같은 평균 맑음 확률도 긴 공백과7일 확보율을 보장하지 않는다.',
                  '- 구름 수치는 전부 가정 확률이다. 기후 통계나 실제 날씨 자료가 아니다.'])
    figures,figure_missing,font=_figures(root,out,stats,comparisons,sensitivity,quality,forces);missing.extend(figure_missing)
    lines.extend(['','## 실행되지 않았거나 재현되지 않은 항목',''])
    if missing:
        lines.append('- 현재 보고 상태: 부분 결과다. 다음 항목의 증거가 부족하다.')
        lines.extend('- '+r['item']+': '+r['reason']+'.' for r in missing)
    else:lines.append('- 필수 실행 단계와 그림은 모두 존재한다. 제안서 원68점의 정확한 재현과 실제 성능 입증은 별개다.')
    lines.extend(['','## 입증된 것 / 입증되지 않은 것 / 모델 한계','',
                  '### 입증된 것','',
                  f'- 저장된 완료 통계{len(stats)}개에서 사전 고정 정의로 P/U와 한국 날짜 분포를 다시 집계했다.',
                  '- 보고된 숫자는 명시한 표적·기간·초기조건과 모델의 모의 결과다.',
                  '','### 입증되지 않은 것','',
                  '- 모든 실제 시설을 하루2회 관측한다는 보장은 입증하지 않았다.',
                  '- 일반적인 SSO 대비2.5배, 실제 촬영·메탄 검출 성공을 입증하지 않았다.',
                  '- 각속도 구간 통과로 별추적기 허용량·지터·자세 추정·노출 안정성을 입증하지 않았다.',
                  '','### 모델 한계','',
                  '- 기본은 J2geo와 고정 epoch CIP의 단순 역학 모델이다. 추가 힘 비교는 별도 구분했다.',
                  '- 격자는 합성이고 N8은 근사 지역이다. 부지 전체·배출원 전체를 대표하지 않는다.',
                  '- 첫 한국 날짜의 일부 시간과 계절 경계의 부분 날짜를 구분했다.',
                  '- 기회·응시 시간·각속도·구름 모델은 센서 신호 품질과 성공 확률을 대신하지 않는다.',''])
    for statement,number in [('실제 시설에서 하루2회를 보장한다.',2.0),('SSO보다 일반적으로2.5배 좋다.',2.5),('80초 또는0.8도/초를 넘는지만으로 촬영 가능을 판정한다.',80.0)]:
        claim(statement,number,None,{'sites':'제한 없는 일반 주장','dates':'제한 없음'},status='not supported')
    text='\n'.join(lines)
    text=text.replace('임의7일 확보율','7개KST날짜 묶음 확보율').replace('7일 확보율','7개KST날짜 묶음 확보율')
    text+='\n- 정확168시간 시작시각 분율과 온전한7KST날짜 보충은 stageG/continuous_7day/SUMMARY.json에 보존했다.\n'
    if any(line.lstrip().startswith('|') for line in text.splitlines()):raise RuntimeError('Markdown tables are forbidden in REPORT_KO.md')
    (out/'REPORT_DETAILS_KO.md').write_text(text,encoding='utf-8')
    concise=_concise_report(root,stats,definitions,matrix,sensitivity,quality,forces,independent,cloud_records,missing)
    (out/'REPORT_KO.md').write_text(concise,encoding='utf-8')
    _write(out/'CLAIMS.json',{'claims_schema_version':'1.0','created_at_utc':datetime.now(timezone.utc).isoformat(),
                            'status':'partial' if missing else 'completed','definitions_sha256':frozen,'claims':claims})
    not_reproduced=[{'item':'Exact proposal68 experiment','status':'not comparable','actual':{'site_count':63,'shifted_counts':[61,64,64]},'period':'2025 annual and four90-day blocks','reason':'Exact coordinates, epoch and initial-state conventions unavailable; no tuning to68.'},
                    {'item':'Actual imaging and methane detection','status':'not supported','actual':None,'reason':'Geometry and rates are not sensor or ADCS hardware certification.'}]
    if baseline_year:
        not_reproduced.append({'item':'Twice-a-day guarantee','status':'not supported','actual':baseline_year['aggregate']['p_days_at_least_two'],'period':baseline_year['period'],
                               'reason':'Observed synthetic site-date fraction is below100%; mean frequency does not guarantee every day/site.'})
    best=next((r for r in matrix if r['site_set']==BASE and r['period']=='year' and r['status']=='completed'),None)
    if best:not_reproduced.append({'item':'General2.5x over SSO','status':'not supported','actual':best,'reason':'This annual conditional ratio differs from2.5; four selected candidates are not a global SSO optimization or an all-scope guarantee.'})
    if quality:
        for site_set,q in quality['site_sets'].items():
            not_reproduced.append({'item':'Proposal mean105-second stare '+site_set,'status':'not comparable',
                                   'actual':q['distributions']['dwell_s'],'proposal_mean_s':105.,'period':'2025 annual, access-start scope',
                                   'reason':'Measured continuous same-satellite geometric access; exact original time definition and target inputs unknown.'})
    for arch,target in PROPOSAL.items():
        actual=[r for r in proposal_comparisons if r['run_id']=='baseline__'+arch]
        not_reproduced.append({'item':'Proposal '+arch+' mean '+str(target)+'/day','status':'not comparable','actual':actual,
                               'reason':'Annual and four seasonal reconstructed63-site results differ numerically; original68-site/time conditions unavailable.'})
    for run in ['baseline__inc40','baseline__'+best['best_sso_id'] if best else None]:
        actual=[r for r in cloud_records if r['source_context'].get('run_id')==run and r['source_context'].get('site_set')==BASE and r['source_context'].get('period') in ['year','q_2025-06-21'] and r['model']=='independent_opportunity' and r['clear_probability_assumption']==.3]
        if actual:not_reproduced.append({'item':'Proposal cloud .63/day,7days,98%' if run=='baseline__inc40' else 'Proposal SSO cloud .25/day,12days,88%',
                                        'status':'not comparable','actual':actual,'reason':'Original90-day68-site conditions and gap definition unknown; year and summer90-day conditional results retained;7KST-date and exact168h supplements are distinct.'})
    _write(out/'NOT_RUN_OR_NOT_REPRODUCED.json',{'status':'partial' if missing else 'completed',
           'definitions_sha256':frozen,'not_run_or_unverified':missing,
           'not_reproduced':not_reproduced})
    artifact_paths=[out/name for name in ['REPORT_KO.md','REPORT_DETAILS_KO.md','CLAIMS.json','COMPARISONS.json','COMPARISONS.csv','NOT_RUN_OR_NOT_REPRODUCED.json']]
    artifact_paths+=list(data_dir.rglob('*'))+list((out/'figures').rglob('*'))
    status={'status':'partial' if missing else 'completed','definitions_sha256':frozen,
            'expected_cases':len(plan['cases']),'completed_statistics':len(stats),'not_run_or_unverified':missing,
            'sources':sources,'figures':figures,'font':font,
            'generated_artifacts':[{'path':str(p.relative_to(out)),'sha256':_sha(p)} for p in sorted(artifact_paths) if p.is_file()]}
    _write(out/'REPORT_STATUS.json',status)
    return status


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--output-dir')
    args=parser.parse_args();result=build_report(args.root,args.output_dir)
    print(json.dumps({'status':result['status'],'completed_statistics':result['completed_statistics'],'not_run':len(result['not_run_or_unverified'])},ensure_ascii=False))
    raise SystemExit(0 if result['status']=='completed' else 2)
