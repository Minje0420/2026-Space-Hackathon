"""Regenerate presentation figures from immutable actual Stage3 summaries."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
import numpy as np


def run(root,output):
    root=g.verify_gates(root);g.configure_environment(root)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap,BoundaryNorm
    output=Path(output).resolve()
    if not output.is_relative_to(root) or (output.exists() and any(output.iterdir())):raise ValueError('Choose a fresh figure folder under the new root')
    base=root/'stage3/original';life_path=base/'COAST_FULL_GRID_SUMMARY.json';maintenance_path=base/'MAINTENANCE_FULL_GRID_SUMMARY.json'
    life=json.loads(life_path.read_text());maintenance=json.loads(maintenance_path.read_text())
    if life['actual_complete_satellite_cases']!=27 or maintenance['actual_completed_force_scenarios']!=9:
        raise ValueError('All actual grid cases are required; do not graph unrun cases as passing')
    output.mkdir(parents=True,exist_ok=True);plt.rcParams.update({'font.size':14,'axes.titlesize':19,'axes.labelsize':15,'savefig.facecolor':'white'})
    artifacts=[]
    def save(fig,name):
        fig.tight_layout()
        for extension in ['png','svg']:
            path=output/(name+'.'+extension);fig.savefig(path,dpi=200,bbox_inches='tight');artifacts.append({'path':path.relative_to(root).as_posix(),'sha256':g.sha256(path)})
        plt.close(fig)
    areas=[.15,.25,.5];fluxes=[100,150,200];grid=np.zeros((3,3));labels={}
    for i,area in enumerate(areas):
        for j,flux in enumerate(fluxes):
            rows=[r for r in life['cases'] if r['area_m2']==area and r['flux_sfu']==flux]
            if len(rows)!=3:raise ValueError('Missing lifetime satellite')
            passed25=all(r['lifetime_guard_25y'] for r in rows);passed5=all(r['secondary_5y_comparison'] for r in rows)
            grid[i,j]=0 if passed5 else 1 if passed25 else 2
            labels[i,j]=f"{max(r['elapsed_years_365_2425'] for r in rows):.3f} y" if passed25 else '>25 y\ncensored'
    fig,ax=plt.subplots(figsize=(11,5.7));cmap=ListedColormap(['#197c58','#edc458','#c24147']);image=ax.imshow(grid,cmap=cmap,norm=BoundaryNorm([-.5,.5,1.5,2.5],3),aspect='auto')
    ax.set(xticks=range(3),xticklabels=fluxes,yticks=range(3),yticklabels=areas,xlabel='Fixed F107 = F107A [sfu]',ylabel='Drag area [m2]',title='Actual GMAT no-thrust decay: maximum of three satellites')
    for (i,j),label in labels.items():ax.text(j,i,label,ha='center',va='center',fontsize=19,color='black' if grid[i,j]==1 else 'white')
    bar=fig.colorbar(image,ax=ax,ticks=[0,1,2],pad=.04);bar.ax.set_yticklabels(['Within 5-year benchmark','5-25 calendar years','Beyond 25 years / censored']);save(fig,'actual_lifetime_grid')
    ids=['sat-A','sat-B','sat-C'];colors=['#2879b8','#e29b2f','#52896a'];nominal=next(r for r in maintenance['cases'] if r['area_m2']==.25 and r['flux_sfu']==150)
    values=np.array([nominal['delta_v_per_satellite_m_s'][sid] for sid in ids]);low=np.array([min(r['delta_v_per_satellite_m_s'][sid] for r in maintenance['cases']) for sid in ids]);high=np.array([max(r['delta_v_per_satellite_m_s'][sid] for r in maintenance['cases']) for sid in ids])
    fig,ax=plt.subplots(figsize=(10,5.7));ax.bar(ids,values,color=colors,width=.55);ax.errorbar(ids,values,yerr=np.stack([values-low,high-values]),fmt='none',ecolor='#252b35',capsize=9,lw=2,label='Range of nine fixed scenarios')
    for index,value in enumerate(values):ax.text(index,high[index]+max(high)*.04,f'{value:.3f}',ha='center')
    ax.set(ylabel='Demonstrated delta-v [m/s per 365 days]',title='Nonoptimal impulsive altitude / RAAN maintenance budget',ylim=(0,max(high)*1.22));ax.legend(loc='upper left');ax.grid(axis='y',alpha=.2);save(fig,'annual_maintenance_delta_v')
    fig,axes=plt.subplots(1,3,figsize=(15.5,5.7))
    for ax,isp in zip(axes,[60,220,1000]):
        value=np.array([nominal['ideal5year_propellant_kg'][sid][str(isp)] for sid in ids]);lower=np.array([min(r['ideal5year_propellant_kg'][sid][str(isp)] for r in maintenance['cases']) for sid in ids]);upper=np.array([max(r['ideal5year_propellant_kg'][sid][str(isp)] for r in maintenance['cases']) for sid in ids])
        ax.bar(ids,value,color=colors,width=.55);ax.errorbar(ids,value,yerr=np.stack([value-lower,upper-value]),fmt='none',ecolor='#252b35',capsize=6)
        for index,v in enumerate(value):ax.text(index,upper[index]+max(upper)*.035,f'{v:.2f}',ha='center',fontsize=11)
        ax.set(title=f'Isp = {isp} s',ylabel='Ideal propellant [kg per satellite]',ylim=(0,max(upper)*1.25));ax.grid(axis='y',alpha=.2)
    fig.suptitle('Ideal 5-year extrapolation: each satellite starts at 50 kg WET mass',fontsize=18,y=1.03);save(fig,'ideal_five_year_propellant')
    fig,ax=plt.subplots(figsize=(13,5.7));labels=[];low=[];high=[]
    for row in sorted(maintenance['cases'],key=lambda r:(r['area_m2'],r['flux_sfu'])):
        labels.append(f"A{row['area_m2']:g}\nF{row['flux_sfu']}");low.append(min(v['min_m'] for v in row['WGS84_refined_height'].values())/1000);high.append(max(v['max_m'] for v in row['WGS84_refined_height'].values())/1000)
    middle=(np.array(low)+high)/2;ax.errorbar(range(9),middle,yerr=np.stack([middle-low,np.array(high)-middle]),fmt='o',capsize=7,lw=3,color='#2879b8')
    ax.axhline(450,color='#b42330',ls='--',label='Fixed 450 / 550 km geometry guard');ax.axhline(550,color='#b42330',ls='--');ax.set(xticks=range(9),xticklabels=labels,ylabel='Refined WGS84 ellipsoid height [km]',title='Actual controlled trajectories: extrema across all three satellites');ax.legend(loc='upper right');ax.grid(axis='y',alpha=.2);save(fig,'controlled_actual_height_envelope')
    captions=(
        '# Stage3 PPT 그림 설명\n\n'
        '1. `actual_lifetime_grid`: 공식 GMAT를 실제 실행한 무추력 9조합의 위성3기 중 최대 수명이다. 시작은 대표 배치 상태이며120km 사건 또는 원래25 calendar years에서 종료한다.5년과25년은 비교 벤치마크이고 법규 인증이 아니다. 고정 미래 MSISE90 자료 가정이며 실제 기상 예측이 아니다.\n\n'
        '2. `annual_maintenance_delta_v`: 실제365일, 질량50kg 고정, 비최적 직접 impulsive 제어로 평균a와RAAN 간격을 보유한 Δv다. 막대는 nominal A0.25/F150, 오차 막대는 고정9조합 범위다. 최소 필요량·추력기 실현성·위상 유지 비용으로 해석하지 않는다.\n\n'
        '3. `ideal_five_year_propellant`: 위성별 initial WET mass50kg를 기준으로 연간 Δv를5배 한 이상 로켓식이다.50kg dry bus에 추가되는 연료량이나 실제5년 질량감소 실행 결과가 아니다. 원안nominal과9조합 범위를 함께 표시했다.\n\n'
        '4. `controlled_actual_height_envelope`: native 최대30초 coast 구간의 WGS84 높이 국소 극값을 정밀화한 상·하한이다. 평균a±5km 지표와 구분한다.450~550km 밴드 통과가 관측 위상 이득이나촬영 성공을 보장하지 않는다.\n\n'
        'free-J2 관측 성능, free full-force90일 관측 성능, controlled 유지 예산은 서로 다른 실행 자료다.\n')
    caption=output/'한국어_그림설명.md';caption.write_text(captions,encoding='utf-8');artifacts.append({'path':caption.relative_to(root).as_posix(),'sha256':g.sha256(caption)})
    record={'status':'passed','source_sha256':g.sha256(__file__),'inputs':[{'path':p.relative_to(root).as_posix(),'sha256':g.sha256(p)} for p in [life_path,maintenance_path]],'artifacts':artifacts}
    g.save_json(output/'FIGURES.json',record);return record


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--output',required=True);a=p.parse_args();run(a.root,a.output)
