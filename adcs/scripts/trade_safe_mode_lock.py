# Run from adcs/: python scripts/<this file>.  Exploratory trade study (2026-11-15).
import json, math, sys
import numpy as np
sys.path.insert(0,'.')
from src.dynamics import Config
from src.geometry import Ephemeris
from src.estimation import SensorConfig
from src.safemode import SafeModeConfig, simulate_safe_mode, acquisition_time
from scripts.run_mekf_study import read_ephemeris, sun_directions
d='../outputs/design_500km_proposal'
adcs=json.load(open(d+'/requests/adcs.json')); cfg=Config.from_parameters(adcs['parameters'])
eph=Ephemeris(read_ephemeris(adcs['inputs']['ephemeris']['path']),'sat-A',5.)
st,sv=sun_directions(adcs['mission']['epoch_utc'],0,float(eph.t[-1])); sun=lambda t: sv[int(np.clip(round(t-st[0]),0,len(st)-1))]
S=SensorConfig(); B=S.tracker_boresights_body; ex=math.degrees(S.tracker_sun_exclusion_rad); ee=math.degrees(S.tracker_earth_exclusion_rad)
half=math.degrees(math.asin(6378137/(6378137+500e3)))
print('boresights',np.round(B,3).tolist())
period=5677.; out={}
for phi in (0,30,45,60,90):
    n=(math.sin(math.radians(phi)),0,-math.cos(math.radians(phi)))
    sm=SafeModeConfig(panel_normal_body=n); rng0=np.random.default_rng(2026)
    tot=dict(both=[],none=[],sun_only=[],earth_only=[],minsun=[],acq=[])
    for i in range(12):
        rng=np.random.default_rng(300+i); q=rng0.normal(size=4); q/=np.linalg.norm(q)
        dd=rng0.normal(size=3); dd/=np.linalg.norm(dd); w0=dd*math.radians(rng0.uniform(.1,.5)); t0=float(rng0.uniform(0,period))
        tr=simulate_safe_mode(cfg,sm,sun,eph.position,t0,1.5*period,q,w0,np.zeros(4),rng)
        a=acquisition_time(tr,10.); tot['acq'].append(a is not None)
        m=(~tr['eclipse'])&(tr['t']>(a if a is not None else 1e9))
        sa=np.degrees(np.arccos(np.clip(tr['sun_body'][m]@B.T,-1,1)))
        ea=np.degrees(np.arccos(np.clip(tr['nadir_body'][m]@B.T,-1,1)))-half
        sb=sa<ex; eb=ea<ee; bl=sb|eb
        tot['none'].append(np.mean(bl.all(1))); tot['both'].append(np.mean(~bl.any(1)))
        tot['sun_only'].append(np.mean(sb.any(1))); tot['earth_only'].append(np.mean(eb.any(1))); tot['minsun'].append(sa.min())
    r={k:(float(np.mean(v)) if k!='minsun' else float(np.min(v))) for k,v in tot.items()}
    out[phi]=r
    print(f"lock {phi:2d} deg (normal {np.round(n,2)}): acq {sum(tot['acq'])}/12 | both trackers OK {r['both']*100:5.1f}% | NONE {r['none']*100:5.1f}% | any sun-blinded {r['sun_only']*100:5.1f}% | any earth-blinded {r['earth_only']*100:5.1f}% | min sun angle {r['minsun']:.1f}", flush=True)
json.dump(out,open('outputs/array_tracker_trade_20261115/safe_mode_lock_angle.json','w'),indent=1)
