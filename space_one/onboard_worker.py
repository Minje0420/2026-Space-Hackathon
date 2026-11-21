"""Compose the current on-board planner with explicit inputs in a fresh process."""
from pathlib import Path
from types import SimpleNamespace
import argparse,csv,json,sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from space_one.common import read,write,sha256,require,fresh,finite,IntegrationError


def validate_uplink_timing(uplink):
    for target in uplink:
        mode = target.get('mode')
        require(mode in ('inspection', 'quantification'), 'MODE_MISMATCH', '업링크의 관측 모드를 명시하세요.')
        frames = target.get('frames')
        expected = 3 if mode == 'quantification' else 1
        require(type(frames) is int and frames == expected, 'FRAME_COUNT', f'{mode} 모드에는 {expected}장이 필요합니다.')
        require('stare_s' in target, 'FRAME_TIMING', '업링크에 stare_s를 명시하세요.')
        duration = finite(target['stare_s'], 'stare_s')
        require(duration > 0, 'FRAME_TIMING', '응시 시간은 양수여야 합니다.')
        interval = target.get('frame_interval_s')
        if mode == 'quantification':
            require(interval is not None, 'FRAME_TIMING', '정밀 관측에 frame_interval_s를 명시하세요.')
            cadence = finite(interval, 'frame_interval_s')
            require(0 < cadence and (frames - 1) * cadence < duration,
                    'FRAME_TIMING', '정밀 관측의 세 프레임은 응시 종료 전에 촬영해야 합니다.')
        else:
            require(interval is None, 'FRAME_TIMING', '신속 관측 한 장에는 촬영 간격을 지정하지 않습니다.')


def validate_decision_time(uplink, windows, decision_s, lead_s):
    targets = {target['facility_id'] for target in uplink}
    window_starts = [window['start_s'] for window in windows if window['facility_id'] in targets]
    require(window_starts, 'NO_UPLINK_WINDOWS', '업링크 표적에 해당하는 관측창이 없습니다.')
    require(decision_s <= min(window_starts) - lead_s, 'DECISION_TIME',
            '의사결정 시각은 탑재 자세 시뮬레이션 시작(첫 관측창 − lead_s) 이전이어야 합니다.')


def validate_observed_frames(report, uplink, decision_s):
    counts = {target['facility_id']: target['frames'] for target in uplink}
    for observation in report['observed']:
        facility = observation['facility_id']
        times = observation['frame_times_s']
        start, end = observation['stare_start_s'], observation['stare_end_s']
        require(len(times) == counts[facility], 'FRAME_COUNT', f'{facility}: 요청과 실제 촬영 장수가 다릅니다.')
        require(decision_s <= start and all(start <= time < end for time in times)
                and all(a < b for a, b in zip(times, times[1:])),
                'FRAME_TIMING', f'{facility}: 실제 촬영 시각이 응시 구간과 맞지 않습니다.')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--request',required=True);ap.add_argument('--output',required=True)
    args=ap.parse_args();path=Path(args.request).resolve();spec=read(path)
    try:
        require(spec.get('schema')=='space_one_onboard_v1','SCHEMA_MISMATCH','space_one_onboard_v1 요청이 필요합니다.')
        uplink = spec['uplink']
        validate_uplink_timing(uplink)
        decision_s = finite(spec['decision_s'], 'decision_s')
        lead_s = finite(spec['lead_s'], 'lead_s')
        pass_start = finite(spec['pass_start_s'], 'pass_start_s')
        require(min(decision_s, lead_s, pass_start) >= 0, 'DECISION_TIME', '판단·준비·통과 시간은 0 이상이어야 합니다.')
        sys.path.insert(0, str(ROOT / 'adcs'))
        import numpy as np
        from scripts.run_selection_checks import setup
        from src.dynamics import Config,quat_conjugate,quat_rotate
        from src.estimation import SensorConfig
        from src.nullspace import NullspaceManager,WheelFriction
        from src.onboard import PowerPolicy,FogPolicy,CloudPolicy,cloud_book_from_uplink,plan_pass,run_onboard_pass,pass_report
        from scripts.export_tracking_power import components
        def resolve(key):return (path.parent/spec[key]).resolve()
        orbit_dir=resolve('orbit_dir');orbit_request=resolve('orbit_request');adcs_request=resolve('adcs_request')
        mission=read(orbit_request)['mission'];orbit_result=read(orbit_dir/'result.json')
        from interface_sdk.validation import canonical_hash
        require(orbit_result.get('mode')=='model' and orbit_result.get('mission_sha256')==canonical_hash(mission),'MISSION_MISMATCH','궤도 결과와 임무 요청이 다릅니다.')
        for name in ('ephemeris','observation_windows'):
            ref=orbit_result['artifacts'][name]
            require(sha256(orbit_dir/ref['path'])==ref['sha256'],'INPUT_HASH_MISMATCH','궤도 산출물이 변경됐습니다.')
        a=SimpleNamespace(orbit_dir=str(orbit_dir),request=str(orbit_request),adcs_request=str(adcs_request),
            satellite=spec['satellite_id'],pass_start=pass_start,lead_s=lead_s,priority=[])
        mission,params,eph,targets,standby,t0,t1,sun=setup(a)
        wins=[{'facility_id':t['id'],'start_s':t['window'][0],'end_s':t['window'][1]} for t in targets]
        validate_decision_time(uplink, wins, decision_s, lead_s)
        refs={t['id']:t['reference'] for t in targets}
        power=PowerPolicy(**spec['power_policy']);fog=FogPolicy(**spec['fog_policy']);cloud=CloudPolicy(**spec['cloud_policy'])
        plan=plan_pass(uplink,wins,refs,now_s=decision_s,soc_now=spec['soc_now'],power=power,fog=fog,lead_s=lead_s)
        config=Config.from_parameters(params);sensors=SensorConfig();book=cloud_book_from_uplink(uplink)
        base=dict(wheel_margin=0.9,sun_fn=sun,pos_fn=eph.position,tracker_boresights_body=sensors.tracker_boresights_body,
            sun_exclusion_rad=sensors.tracker_sun_exclusion_rad,earth_exclusion_rad=sensors.tracker_earth_exclusion_rad,min_trackers=1)
        trace,events,final=run_onboard_pass(config,plan,standby,power=power,cloud=cloud,cloud_fn=book.cloud_fn,
            base_checks=base,wheel_manager=NullspaceManager(config),wheel_friction=WheelFriction(),record_top=spec.get('record_top',0))
        report=pass_report(plan,events,pass_id=spec.get('pass_id',f'{a.satellite}@{a.pass_start}'),time_decimals=None)
        validate_observed_frames(report, uplink, decision_s)
        out=fresh(args.output);out.mkdir(parents=True)
        write(out/'pass_report.json',report)
        if trace is not None:
            np.savez_compressed(out/'trace.npz',**{k:v for k,v in trace.items() if isinstance(v,np.ndarray) and v.dtype!=object})
            # Same per-second load integration used by the original exporter; no
            # reference truth or synthetic methane outcomes enter this bridge.
            wheel=np.array([float(np.sum(sum(components(config,trace['u'][i],trace['h'][i],0.0)))) for i in range(len(trace['t']))])
            stares=[(o['stare_start_s'],o['stare_end_s']) for o in report['observed']]
            rows=[];begin=int(np.floor(min(plan.decision_s,plan.t_start)))
            for t in range(begin,int(np.ceil(plan.t_end))):
                mask=(trace['t']>=t)&(trace['t']<t+1);idx=int(np.argmax(mask)) if mask.any() else None
                q=trace['q'][idx] if idx is not None else None
                sb=quat_rotate(quat_conjugate(q),sun(t)) if q is not None else None
                fog_on=plan.fog_on_s is not None and plan.fog_on_s<=t<plan.t_end
                cooling=plan.cooling_on_s<=t<plan.t_end
                payload=any(start<=t+.5<end for start,end in stares)
                values=[power.standby_w,power.fog_w if fog_on else 0,power.cooling_w if cooling else 0,
                        power.payload_w if payload else 0,float(wheel[mask].mean()) if mask.any() else 0]
                rows.append([t,'stare' if payload else str(trace['mode'][idx]) if idx is not None else 'standby',
                    str(trace['target'][idx]) if idx is not None else '',*values,sum(values),
                    *(list(map(float,q)) if q is not None else ['']*4),*(list(map(float,sb)) if sb is not None else ['']*3)])
            timeline=out/f'power_timeline_{a.satellite}_{int(a.pass_start)}.csv'
            with timeline.open('w',encoding='utf-8',newline='') as f:
                w=csv.writer(f);w.writerow(['t_s','mode','target','base_w','fog_w','cooling_w','payload_w','wheel_w','total_w','q_w','q_x','q_y','q_z','sun_body_x','sun_body_y','sun_body_z']);w.writerows(rows)
            write(out/'handoff.json',{'schema':'space_one_attitude_power_v1','satellite_id':a.satellite,'epoch_utc':mission['epoch_utc'],
                'mission_sha256':canonical_hash(mission),'timeline':timeline.name,'sha256':sha256(timeline),
                'power_policy':spec['power_policy'],'source_kind':'model','scientific_status':'not_assessed',
                'assumptions':'기존 강체·휠 모델과 기존 on-board 정책. 센서 영상과 메탄 결과를 생성하지 않음.'})
        print(json.dumps({'observed':len(report['observed']),'output':str(out)},ensure_ascii=False));return 0
    except (IntegrationError,ValueError,KeyError,OSError) as e:
        print(json.dumps({'status':'blocked','code':getattr(e,'code','ONBOARD_INPUT_ERROR'),'message':str(e)},ensure_ascii=False),file=sys.stderr);return 2

if __name__=='__main__':raise SystemExit(main())
