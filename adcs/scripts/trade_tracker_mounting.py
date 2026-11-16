# Run from adcs/: python scripts/<this file>.  Exploratory trade study (2026-11-15).
import json, math, sys
import numpy as np
sys.path.insert(0,'.')
from src.geometry import Ephemeris, Reference
from src.dynamics import quat_rotate
from src.sequence import NadirReference
from scripts.run_mekf_study import read_ephemeris, sun_directions, load_case
d='../outputs/design_500km_proposal'
request, adcs, rows, _ = load_case(d); mission=adcs['mission']; params=adcs['parameters']
eph=Ephemeris(rows,'sat-A',5.)
T=float(eph.t[-1]); st,sv=sun_directions(mission['epoch_utc'],0,T)
sun=lambda t: sv[int(np.clip(round(t-st[0]),0,len(st)-1))]
RE=6378137.
def rx(a): c,s=math.cos(a),math.sin(a); return np.array([[1,0,0],[0,c,-s],[0,s,c]])
def ry(a): c,s=math.cos(a),math.sin(a); return np.array([[c,0,s],[0,1,0],[-s,0,c]])
z=np.array([0,0,-1.])
C={'A now: -Z tilt +-30 toward Y':[rx(math.radians(30))@z, rx(math.radians(-30))@z],
   'B: -Z tilt +-45 toward X':[ry(math.radians(45))@z, ry(math.radians(-45))@z],
   'C: -Z tilt +-50 toward X':[ry(math.radians(50))@z, ry(math.radians(-50))@z],
   'D: -Z tilt +-45 toward Y':[rx(math.radians(45))@z, rx(math.radians(-45))@z],
   'E: -Z tilt +-50 toward Y':[rx(math.radians(50))@z, rx(math.radians(-50))@z]}
def mat(q): return np.column_stack([quat_rotate(q,e) for e in np.eye(3)])
def ecl(r,s): return r@s<0 and np.linalg.norm(r-(r@s)*s)<RE
def evaluate(samples):
    out={}
    for name,B in C.items():
        sa=[];ea=[];blind=[]
        for R,s,r in samples:
            bi=[R@b for b in B]; nad=-r/np.linalg.norm(r); half=math.asin(RE/np.linalg.norm(r))
            a=[math.degrees(math.acos(np.clip(b@s,-1,1))) for b in bi]
            e=[math.degrees(math.acos(np.clip(b@nad,-1,1))-half) for b in bi]
            ok=[(x>=34) and (y>=20) for x,y in zip(a,e)]
            sa.append(min(a)); ea.append(min(e)); blind.append(sum(ok))
        blind=np.array(blind)
        out[name]=dict(both_ok=float(np.mean(blind==2)), none_ok=float(np.mean(blind==0)), min_sun=float(min(sa)), min_earth=float(min(ea)))
    return out
# standby: nadir +Z, yaw steering (sun in body X-Z plane), sunlit only
ts=np.arange(30,T-60,30.); nr=NadirReference(eph,0,T-1,step=30.)
S1=[];S0=[];yaw=[];beta=[]
for t in ts:
    r=eph.position(t); s=sun(t)
    if ecl(r,s): continue
    q,_,_=nr(t); R=mat(q); S0.append((R,s,r))
    zb=R[:,2]; y=np.cross(zb,s); y/=np.linalg.norm(y); x=np.cross(y,zb)
    S1.append((np.column_stack([x,y,zb]),s,r))
    n=np.cross(r,(eph.position(t+1)-eph.position(t-1))); n/=np.linalg.norm(n); beta.append(math.degrees(math.asin(n@s)))
# stares
fac={f['facility_id']:f for f in mission['facilities']}; S2=[]
for sc in request['scenarios']:
    ref=Reference(eph,fac[sc['facility_id']],mission,params,time_range=(sc['start_s']-1,sc['end_s']+1))
    for t in np.arange(sc['start_s'],sc['end_s'],1.): S2.append((mat(ref(t)[0]),sun(t),eph.position(t)))
# safe mode: -Z at sun with up to 10 deg error, random azimuth/roll
rng=np.random.default_rng(1); S3=[]
for t in ts[::4]:
    r=eph.position(t); s=sun(t)
    if ecl(r,s): continue
    for _ in range(5):
        e=rng.normal(size=3); e-= (e@s)*s; e/=np.linalg.norm(e); ang=math.radians(10)
        zb=-(math.cos(ang)*s+math.sin(ang)*e)   # body -Z within 10 deg of sun
        a=rng.normal(size=3); a-=(a@zb)*zb; a/=np.linalg.norm(a); S3.append((np.column_stack([a,np.cross(zb,a),zb]),s,r))
print('beta range over', round(T/3600,1),'h:', round(min(beta),1), round(max(beta),1))
for lab,S in [('standby nadir, NO yaw steering',S0),('standby nadir + yaw steering',S1),('scheduled stares',S2),('safe mode, panel normal -Z on sun (<=10 deg)',S3)]:
    print('\n##',lab,len(S))
    for k,v in evaluate(S).items(): print(f"  {k:30s} both ok {v['both_ok']*100:5.1f}% | none {v['none_ok']*100:5.1f}% | min sun {v['min_sun']:5.1f} | min earth margin {v['min_earth']:5.1f}")

print('\n## safe mode lock angle (drive about Y, normal in X-Z plane), trackers D')
Bd=C['E: -Z tilt +-50 toward Y']
for lab,nb in [('normal -Z (drive 0)',np.array([0,0,-1.])),('normal +X (drive 90)',np.array([1.,0,0])),('normal -X (drive -90)',np.array([-1.,0,0]))]:
    rng=np.random.default_rng(2); cnt=[0,0,0]; ms=180; me=180
    for t in ts[::4]:
        r=eph.position(t); s=sun(t)
        if ecl(r,s): continue
        nad=-r/np.linalg.norm(r); half=math.asin(RE/np.linalg.norm(r))
        for _ in range(20):
            e=rng.normal(size=3); e-=(e@s)*s; e/=np.linalg.norm(e); a10=math.radians(rng.uniform(0,10))
            sd=math.cos(a10)*s+math.sin(a10)*e          # where the panel normal actually points
            # random rotation about the panel normal (safe mode leaves it free)
            a=rng.normal(size=3); a-=(a@sd)*sd; a/=np.linalg.norm(a); b=np.cross(sd,a)
            # body frame: map body nb -> sd, pick body u perpendicular to nb -> a
            u=np.cross(nb,[0.3,0.5,0.7]); u/=np.linalg.norm(u); v=np.cross(nb,u)
            R=np.column_stack([sd,a,b])@np.column_stack([nb,u,v]).T
            ok=0
            for bb in Bd:
                w=R@bb; sa=math.degrees(math.acos(np.clip(w@s,-1,1))); ea=math.degrees(math.acos(np.clip(w@nad,-1,1))-half)
                ms=min(ms,sa); me=min(me,ea); ok+= (sa>=34 and ea>=20)
            cnt[ok]+=1
    n=sum(cnt); print(f'  {lab:22s} both ok {cnt[2]/n*100:5.1f}% | one {cnt[1]/n*100:5.1f}% | none {cnt[0]/n*100:5.1f}% | min sun {ms:5.1f}')
w0=2*math.pi/5677*180/math.pi
for b in (16.5,10,5,2): print('yaw steering peak rate at beta',b,'deg:', round(w0/math.tan(math.radians(b)),3),'deg/s')
