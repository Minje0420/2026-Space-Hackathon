# Run from adcs/: python scripts/<this file>.  Exploratory trade study (2026-11-15).
import math, json, sys
import numpy as np
sys.path.insert(0,'.')
from src.estimation import SensorConfig
RE=6378137.; R=RE+500e3; mu=3.986004418e14; w0=math.sqrt(mu/R**3); P=2*math.pi/w0
S=SensorConfig(); B=S.tracker_boresights_body; ex=34; ee=20; half=math.degrees(math.asin(RE/R))
Jz=3.0
rows=[]
for beta in (0,2,5,10,15,20,25,30,45,60):
    b=math.radians(beta); s=np.array([math.cos(b),0,math.sin(b)])
    u=np.radians(np.arange(0,360,0.05)); t=u/w0
    psi=[]; yprev=None; lit=[]; res={'on':[], 'off':[]}
    for ui in u:
        r=R*np.array([math.cos(ui),math.sin(ui),0]); v=np.array([-math.sin(ui),math.cos(ui),0])
        z=-r/R; x0=v; y0=np.cross(z,x0)
        ecl= (r@s<0) and np.linalg.norm(r-(r@s)*s)<RE
        y=np.cross(z,s); ny=np.linalg.norm(y)
        y = y0 if ny<1e-9 else y/ny
        if yprev is not None and y@yprev<0: y=-y
        yprev=y; x=np.cross(y,z)
        psi.append(math.atan2(x@y0, x@x0)); lit.append(not ecl)
        if not ecl:
            for k,(X,Y) in {'on':(x,y),'off':(x0,y0)}.items():
                M=np.column_stack([X,Y,z]); bi=B@M.T
                sa=np.degrees(np.arccos(np.clip(bi@s,-1,1))); ea=np.degrees(np.arccos(np.clip(bi@z,-1,1)))-half
                ok=(sa>=ex)&(ea>=ee); res[k].append((ok.sum(), sa.min()))
    psi=np.unwrap(np.array(psi)); lit=np.array(lit)
    rate=np.gradient(psi,t); acc=np.gradient(rate,t)
    rl=np.abs(rate[lit]); al=np.abs(acc[lit])
    row={'beta':beta,'yaw_rate_peak_deg_s':float(np.degrees(rl.max())),'yaw_acc_peak_deg_s2':float(np.degrees(al.max())),
         'wheel_momentum_nms':float(Jz*rl.max()),'torque_nm':float(Jz*al.max()),
         'power_loss_no_steering':1-math.cos(b),'eclipse_min':float((~lit).mean()*P/60)}
    for k in ('on','off'):
        a=np.array([x[0] for x in res[k]]); m=np.array([x[1] for x in res[k]])
        row[f'{k}_both_ok']=float((a==2).mean()); row[f'{k}_none']=float((a==0).mean()); row[f'{k}_min_sun']=float(m.min())
    rows.append(row)
    print(f"beta {beta:2d} | steering ON: yaw rate {row['yaw_rate_peak_deg_s']:6.2f} deg/s, accel {row['yaw_acc_peak_deg_s2']:7.3f} deg/s2, h {row['wheel_momentum_nms']:.3f}, torque {row['torque_nm']*1000:6.1f} mNm, trackers both {row['on_both_ok']*100:5.1f}% none {row['on_none']*100:4.1f}% minsun {row['on_min_sun']:5.1f} | OFF: loss {row['power_loss_no_steering']*100:4.1f}%, both {row['off_both_ok']*100:5.1f}% none {row['off_none']*100:4.1f}% minsun {row['off_min_sun']:5.1f} | ecl {row['eclipse_min']:.0f} min")
json.dump(rows,open('outputs/array_tracker_trade_20261115/yaw_steering_beta_sweep.json','w'),indent=1)
