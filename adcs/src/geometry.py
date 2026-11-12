"""LOS guidance in GCRS with offline IAU 2006/2000A Earth orientation.

Ephemeris positions/velocities use cubic Hermite interpolation without extrapolation.
The camera +Z points at the WGS84 target. The default +X is projected GCRS
north. Optional parallel transport removes imposed spin about LOS when the
payload permits free image roll; it does not provide north-up imagery.
"""
import numpy as np
from .frames import FrameContext, frame_context
from .dynamics import (quat_from_matrix, quat_multiply, quat_conjugate,
                       quat_log, quat_rotate)


def ground_position(facility, epoch, time_s):
    """Exact ERFA ITRS->GCRS ground vector (scalar or vector time)."""
    return frame_context(epoch).ground_gcrs(facility,time_s)


def rotation_minimizing_quaternions(directions, initial_x=None):
    """Discrete Bishop frame from shortest rotations between unit LOS vectors.

    A smooth LOS z requires omega x z = z_dot. Its minimum-norm solution is
    omega = z x z_dot, with zero spin about z. Successive shortest SO(3)
    rotations approximate this parallel-transport equation on the chosen grid.
    An antipodal sample jump has no unique shortest transport and is rejected.
    This is a numerical directed RMF, not a payload roll-constraint model.
    """
    directions=np.asarray(directions,dtype=float)
    if directions.ndim!=2 or directions.shape[1]!=3 or len(directions)<2:
        raise ValueError('Parallel transport needs at least two 3D LOS vectors')
    lengths=np.linalg.norm(directions,axis=1)
    if not np.all(np.isfinite(directions)) or np.any(lengths<=1e-14):
        raise ValueError('Parallel transport LOS vectors must be finite and nonzero')
    directions=directions/lengths[:,None]
    z=directions[0]
    if initial_x is None:
        seed=np.array([0.,0.,1.])
        if np.linalg.norm(seed-z*np.dot(seed,z))<1e-4:
            # Only the initial gauge is selected here. There is no subsequent
            # north-pole switching or attitude discontinuity along the path.
            seed=np.eye(3)[np.argmin(np.abs(z))]
    else:
        seed=np.asarray(initial_x,dtype=float)
        if seed.shape!=(3,) or not np.all(np.isfinite(seed)):
            raise ValueError('roll_initial_x_gcrs must be a finite 3-vector')
    x=seed-z*np.dot(seed,z)
    if np.linalg.norm(x)<1e-12:
        raise ValueError('Initial roll axis must not be parallel to initial LOS')
    x/=np.linalg.norm(x)
    quaternions=[]
    previous_z=z
    for index,z in enumerate(directions):
        if index:
            axis=np.cross(previous_z,z)
            cosine=float(np.clip(np.dot(previous_z,z),-1.,1.))
            if cosine<=-1.+1e-10:
                raise ValueError('Antipodal LOS jump: refine the reference grid')
            # Rodrigues' shortest-rotation formula, stable also near identity.
            x=x+np.cross(axis,x)+np.cross(axis,np.cross(axis,x))/(1.+cosine)
            x-=z*np.dot(x,z)
            x/=np.linalg.norm(x)
        y=np.cross(z,x)
        y/=np.linalg.norm(y)
        x=np.cross(y,z)
        qi=quat_from_matrix(np.column_stack([x,y,z]))
        if quaternions and np.dot(quaternions[-1],qi)<0:
            qi=-qi
        quaternions.append(qi)
        previous_z=z
    return np.asarray(quaternions)


class Ephemeris:
    def __init__(self, rows, satellite_id, max_step_s=5.):
        rows = sorted((r for r in rows if r['satellite_id']==satellite_id), key=lambda r:r['time_s'])
        self.t = np.array([r['time_s'] for r in rows], dtype=float)
        self.r = np.array([[r[k] for k in ('x_m','y_m','z_m')] for r in rows], dtype=float)
        self.v = np.array([[r[k] for k in ('vx_m_s','vy_m_s','vz_m_s')] for r in rows], dtype=float)
        if len(rows)<3 or np.any(np.diff(self.t)<=0) or np.max(np.diff(self.t))>max_step_s:
            raise ValueError('Physical evaluation needs >=3 ephemeris states with spacing <= max_ephemeris_step_s; fixture is not an orbit')

    def position(self,t):
        t=np.asarray(t,dtype=float)
        if np.any(t<self.t[0]-1e-8) or np.any(t>self.t[-1]+1e-8):
            raise ValueError('Ephemeris extrapolation forbidden')
        i = np.clip(np.searchsorted(self.t,t)-1,0,len(self.t)-2)
        d=(self.t[i+1]-self.t[i])[...,None]; s=((t-self.t[i])/(self.t[i+1]-self.t[i]))[...,None]
        return ((2*s**3-3*s*s+1)*self.r[i]+(s**3-2*s*s+s)*d*self.v[i]
                +(-2*s**3+3*s*s)*self.r[i+1]+(s**3-s*s)*d*self.v[i+1])


class Reference:
    """Cached smooth q, inertial omega and alpha interpolated on a uniform grid.

    q derivatives use shortest Hamilton increments. omega/alpha are rotated into
    the reference body at query time; these are not Euler angle derivatives.
    """
    def __init__(self, eph, facility, mission, parameters, time_range=None):
        if parameters.get('earth_rotation_model','iau2006_2000a') != 'iau2006_2000a':
            raise ValueError('GCRS ephemeris requires earth_rotation_model=iau2006_2000a; legacy gmst_z_only is unsupported')
        self.eph=eph; self.facility=facility; self.mission=mission
        self.roll_reference=parameters.get('roll_reference','projected_gcrs_north')
        if self.roll_reference not in {'projected_gcrs_north','parallel_transport'}:
            raise ValueError('roll_reference must be projected_gcrs_north or parallel_transport')
        self.step=float(parameters.get('reference_step_s',.1))
        if not np.isfinite(self.step) or self.step<=0: raise ValueError('reference_step_s must be positive')
        begin,end = (eph.t[0],eph.t[-1]) if time_range is None else time_range
        if begin<eph.t[0] or end>eph.t[-1] or begin>=end:
            raise ValueError('Reference time range outside ephemeris')
        count=max(2,int(np.ceil((end-begin)/self.step)))
        self.t=np.linspace(begin,end,count+1)
        self.frames=FrameContext(mission['epoch_utc'])
        self.frame_interpolation_step_s=float(parameters.get('frame_interpolation_step_s',60.))
        self.ground_at=self.frames.ground_spline(facility,float(begin),float(end),self.frame_interpolation_step_s)
        positions=eph.position(self.t); grounds=self.ground_at(self.t)
        self.los=grounds-positions
        los_lengths=np.linalg.norm(self.los,axis=1)
        if np.any(los_lengths<=1e-12):
            raise ValueError('Satellite and target positions coincide')
        self.los/=los_lengths[:,None]
        transported=(rotation_minimizing_quaternions(self.los,parameters.get('roll_initial_x_gcrs'))
                     if self.roll_reference=='parallel_transport' else None)
        q=[]; off=[]; elevation=[]
        for index,(r,g) in enumerate(zip(positions,grounds)):
            z=g-r; z/=np.linalg.norm(z)
            if transported is None:
                x=np.array([0.,0.,1.])-z*z[2]
                if np.linalg.norm(x)<1e-4: raise ValueError('North-pole roll reference singularity')
                x/=np.linalg.norm(x); y=np.cross(z,x)
                qi=quat_from_matrix(np.column_stack([x,y,z]))
            else:
                qi=transported[index]
            if q and np.dot(q[-1],qi)<0: qi=-qi
            q.append(qi)
            off.append(np.arccos(np.clip(np.dot(z,-r/np.linalg.norm(r)),-1,1)))
            # Above spherical horizon suffices for this synthetic geometry guard.
            elevation.append(np.dot(r-g,g/np.linalg.norm(g)))
        self.q=np.array(q); self.off=np.array(off); self.horizon=np.array(elevation)
        intervals=np.array([quat_log(quat_multiply(self.q[i+1],quat_conjugate(self.q[i]))) /
                            (self.t[i+1]-self.t[i]) for i in range(len(q)-1)])
        self.omega=np.vstack([intervals[0],(intervals[:-1]+intervals[1:])/2,intervals[-1]])
        self.alpha=np.gradient(self.omega,self.t,axis=0,edge_order=2)

    def __call__(self,t):
        if t<self.t[0]-1e-7 or t>self.t[-1]+1e-7: raise ValueError('Reference extrapolation forbidden')
        i=int(np.clip(np.searchsorted(self.t,t)-1,0,len(self.t)-2))
        f=float(np.clip((t-self.t[i])/(self.t[i+1]-self.t[i]),0,1))
        q=(1-f)*self.q[i]+f*self.q[i+1]; q/=np.linalg.norm(q)
        wi=(1-f)*self.omega[i]+f*self.omega[i+1]
        ai=(1-f)*self.alpha[i]+f*self.alpha[i+1]
        return q,quat_rotate(quat_conjugate(q),wi),quat_rotate(quat_conjugate(q),ai)

    def visible(self,start,end,max_off_nadir_deg):
        times=np.linspace(start,end,max(2,int(np.ceil((end-start)/self.step))+1))
        # Re-evaluate geometry at the actual window edges/probes. Linear
        # interpolation of stored off-nadir samples can falsely reject a
        # boundary at exactly 30 degrees even with matching physical frames.
        rotation=self.frames.rotation(times)
        r=self.eph.position(times)
        ground=self.frames.ground_itrs(self.facility)
        g=np.einsum('nji,j->ni',rotation,ground)
        los=g-r
        off=np.arccos(np.clip(np.sum(los*(-r),axis=1)/
                  (np.linalg.norm(los,axis=1)*np.linalg.norm(r,axis=1)),-1,1))
        scale=np.array([6378137.,6378137.,6356752.314245179])
        ground_scaled=ground/scale
        d=(np.einsum('nij,nj->ni',rotation,r)-ground)/scale
        limb=np.sum(d*ground_scaled,axis=1)/np.linalg.norm(d,axis=1)
        limb+=np.sqrt(max(0.,float(ground_scaled@ground_scaled)-1.))
        return bool(np.all(limb>0) and np.max(off)<=np.deg2rad(max_off_nadir_deg)+1e-8)
