"""Regeneratable presentation figures using saved, actual external reports."""
import json
import os
from pathlib import Path
import numpy as np


def generate_plots(output,figures_output=None):
    output=Path(output)
    figures=Path(figures_output).resolve() if figures_output else output/'figures'
    if not figures.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError('Figure output must stay inside orbit')
    if figures.exists():raise FileExistsError('Choose a new figure directory; saved validation artifacts are immutable')
    figures.mkdir(parents=True)
    cache=figures/'.matplotlib';cache.mkdir(exist_ok=True)
    os.environ.setdefault('MPLCONFIGDIR',str(cache.resolve()))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from src.frames import FrameContext
    from .parser import parse_report
    request=json.loads((output/'model_request.json').read_text(encoding='utf-8'))
    meta=json.loads((output/'coarse'/'configuration.json').read_text(encoding='utf-8'))
    plt.rcParams['font.family']='Malgun Gothic' if __import__('os').name=='nt' else 'DejaVu Sans'
    plt.rcParams['axes.unicode_minus']=False
    data=np.genfromtxt(output/'state_comparison.csv',delimiter=',',names=True,dtype=None,encoding='utf-8')
    data=np.atleast_1d(data)
    fig,axs=plt.subplots(2,1,figsize=(10,6),sharex=True)
    for sid in np.unique(data['satellite_id']):
        d=data[data['satellite_id']==sid]
        axs[0].plot(d['time_s']/3600,d['position_error_m'],label=sid)
        axs[1].plot(d['time_s']/3600,d['velocity_error_m_s'],label=sid)
    axs[0].set_ylabel('위치 차이 (m)'); axs[1].set_ylabel('속도 차이 (m/s)')
    axs[1].set_xlabel('epoch 이후 시간 (h)'); axs[0].legend(); axs[0].set_title('GMAT 실제 출력 - 자체 전파')
    for ax in axs: ax.grid(alpha=.25)
    fig.tight_layout(); fig.savefig(figures/'state_errors.png',dpi=180); fig.savefig(figures/'state_errors.svg'); plt.close(fig)
    frame=FrameContext(request['mission']['epoch_utc'])
    fig,ax=plt.subplots(figsize=(10,5))
    palette=plt.rcParams['axes.prop_cycle'].by_key()['color']
    for satellite_index,(sid,report) in enumerate(meta['reports'].items()):
        t,y=parse_report(output/'coarse'/Path(report).name,columns=meta['report_columns'][sid],
                         duration_s=request['mission']['duration_s'],sample_step_s=meta['report_step_s'],
                         uniform_grid=meta.get('report_sampling')!='integrator_steps')
        idx=np.arange(0,len(t),12); t=t[idx]; y=y[idx]
        itrs=np.einsum('nij,nj->ni',frame.rotation(t),y[:,:3])
        lon=np.rad2deg(np.arctan2(itrs[:,1],itrs[:,0])); lat=np.rad2deg(np.arctan2(itrs[:,2],np.hypot(itrs[:,0],itrs[:,1])))
        breaks=np.flatnonzero(np.abs(np.diff(lon))>180)+1
        for j,segment in enumerate(np.split(np.arange(len(t)),breaks)):
            ax.plot(lon[segment],lat[segment],lw=.8,color=palette[satellite_index%len(palette)],label=sid if j==0 else None)
    for f in request['mission']['facilities']:
        point,_=frame.ground(f)
        point_lat=np.rad2deg(np.arctan2(point[2],np.hypot(point[0],point[1])))
        ax.scatter(f['longitude_deg'],point_lat,color='black',marker='x',zorder=3)
    ax.set(xlim=(-180,180),ylim=(-90,90),xlabel='ITRS 경도 (deg)',ylabel='지심 위도 (deg)',title='GMAT 궤적 · 자체 IAU 지구좌표 변환')
    ax.grid(alpha=.3); ax.legend();fig.tight_layout();fig.savefig(figures/'groundtrack.png',dpi=180);fig.savefig(figures/'groundtrack.svg');plt.close(fig)
    a=json.loads((output/'local_windows.json').read_text(encoding='utf-8')) if (output/'local_windows.json').exists() else []
    b=json.loads((output/'gmat_trajectory_shared_geometry_windows.json').read_text(encoding='utf-8')) if (output/'gmat_trajectory_shared_geometry_windows.json').exists() else []
    fig,ax=plt.subplots(figsize=(10,5))
    keys=sorted({(w['satellite_id'],w['facility_id']) for w in a+b})
    for group,delta,color,label in [(a,-.15,'tab:blue','자체 전파'),(b,.15,'tab:orange','GMAT 전파 + 같은 관측 기하')]:
        for i,key in enumerate(keys):
            for w in group:
                if (w['satellite_id'],w['facility_id'])==key:
                    ax.plot([w['start_s']/3600,w['end_s']/3600],[i+delta]*2,color=color,lw=5)
        ax.plot([],[],color=color,lw=5,label=label)
    ax.set_yticks(range(len(keys)),[' / '.join(x) for x in keys]);ax.set_xlabel('epoch 이후 시간 (h)');ax.set_title('기하학적 관측창 비교 · 독립 관측 기하 검증 아님')
    ax.grid(alpha=.25);ax.legend(loc='upper center',bbox_to_anchor=(.5,-.16),ncol=2)
    fig.tight_layout();fig.savefig(figures/'observation_windows.png',dpi=180);fig.savefig(figures/'observation_windows.svg');plt.close(fig)
    (figures/'captions_ko.md').write_text('''# 발표 그림 설명

- groundtrack.png: GMAT가 실제 전파한 위치에 자체 IAU2006/2000A GCRS→ITRS 변환을 적용한 지상 궤적이다. 위도는 지심 위도다. 검은 ×는 합성 점 표적이며 실제 시설이 아니다.
- state_errors.png: 같은 epoch 이후 실제 보고 시각에서 비교한 위치·속도 차이다. 궤도의 절대 예측 정확도나 실제 위성 위치 오차가 아니다. 수치와 통과 여부는 validation_summary.json을 함께 제시한다.
- observation_windows.png: 두 전파 결과에 같은 가림·off-nadir·태양 고도 함수를 적용했다. 전파 차이가 기하학적 창에 미치는 영향이며 독립 관측 기하 검증, ADCS 적합성, 촬영·메탄 검출 성공을 뜻하지 않는다.

J2 사례에서는 자체 고정 epoch CIP와 GMAT 시간별 지구 중력축의 차이를 configuration.json에서 확인한다. 500 km와 650 km v4는 별개 설계다. 맑음 가정이며 실제 기상 자료가 아니다.
''',encoding='utf-8')
    from .io import artifacts,write_json
    write_json(figures/'figure_manifest.json',{'source_validation_directory':str(output.resolve()),'artifacts':artifacts(figures)})


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--output',required=True);p.add_argument('--figures-output',required=True)
    args=p.parse_args();generate_plots(args.output,args.figures_output)
