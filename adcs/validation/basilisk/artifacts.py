"""Files for external validation, separate from contract 1.1.0 products."""
import csv,hashlib,json,re
from pathlib import Path
import numpy as np


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def native(value):
    if isinstance(value,np.ndarray): return value.tolist()
    if isinstance(value,np.generic): return value.item()
    if isinstance(value,dict): return {str(k):native(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [native(v) for v in value]
    return value


def write_json(path,value):
    Path(path).write_text(json.dumps(native(value),ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')


def write_trace(path,trace):
    columns=[]
    for key,value in trace.items():
        a=np.asarray(value)
        if a.ndim==1: columns.append((key,a))
        else: columns.extend((f'{key}_{i}',a[:,i]) for i in range(a.shape[1]))
    with Path(path).open('w',encoding='utf8',newline='') as f:
        w=csv.writer(f); w.writerow([key for key,_ in columns]); w.writerows(zip(*(v for _,v in columns)))


def read_trace(path,config=None):
    """Read our raw CSV or the frozen v4 state/torque export for replay checks."""
    with Path(path).open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream)
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
            raise ValueError('Trace needs unique column names')
        rows=list(reader)
    if not rows: raise ValueError('Trace must contain samples')
    def number(value):
        if value.lower() in ('true','false'): return float(value.lower()=='true')
        return float(value)
    columns={k:np.asarray([number(row[k]) for row in rows]) for k in reader.fieldnames}
    if not all(np.all(np.isfinite(a)) for a in columns.values()):
        raise ValueError('Nonfinite trace sample')
    result={k:a for k,a in columns.items() if not any(k.startswith(p) for p in ('q_','w_','h_','u_','omega_','wheel_'))}
    def group(name,alternatives):
        for keys in alternatives:
            if all(k in columns for k in keys):
                result[name]=np.column_stack([columns[k] for k in keys]); return
        raise ValueError('Missing state columns for '+name)
    group('q',[[f'q_{i}' for i in range(4)],['q_w','q_x','q_y','q_z']])
    group('w',[[f'w_{i}' for i in range(3)],[f'omega_{a}_rad_s' for a in 'xyz']])
    count=len(config.Js) if config is not None else sum(k.startswith('h_') for k in columns)
    if not count: count=sum(k.startswith('wheel_') and k.endswith('_momentum_nms') for k in columns)
    if not count: raise ValueError('Missing wheel state')
    group('h',[[f'h_{i}' for i in range(count)],[f'wheel_{i+1}_momentum_nms' for i in range(count)]])
    group('u',[[f'u_{i}' for i in range(count)],[f'wheel_{i+1}_torque_nm' for i in range(count)]])
    grouped={}
    for key,values in columns.items():
        match=re.fullmatch(r'(.+)_(\d+)',key)
        if match: grouped.setdefault(match[1],{})[int(match[2])]=values
    for key,values in grouped.items():
        if key not in result:
            if sorted(values)!=list(range(len(values))):
                raise ValueError('Noncontiguous trace vector '+key)
            result[key]=np.column_stack([values[i] for i in range(len(values))])
    if 'time_s' not in result or np.any(np.diff(result['time_s'])<=0):
        raise ValueError('Trace times must increase strictly')
    if config is not None:
        result['wheel_speed_rad_s']=result['h']/config.Js-result['w']@config.A
    return result


ANGULAR_RATE_METADATA={
    'angular_rate_frame':'body',
    'angular_rate_reference_frame':'GCRS',
    'angular_rate_definition':'omega_BN_B: angular velocity of body relative to GCRS, expressed in body coordinates'}

ATTITUDE_LIMITATIONS=(
    'Each scenario starts independently from its recorded initial state; continuous wheel history, inter-observation acquisition and momentum dumping are not validated',
    'Perfect state knowledge; sensor accuracy, estimator/noise and exposure jitter are not assessed',
    'Rigid body and balanced wheels; friction, imbalance and flexible-body effects are not assessed',
    'Shared reference guidance does not independently validate orbit, LOS or Earth orientation inputs',
    'This kinematic exchange file does not validate hardware-calibrated electrical power, energy or bus supply')


def scenario_attitude_metadata(scenario,state):
    """Describe the actual entry selected by scenario_setup, without retuning it."""
    kind=scenario['type']
    if kind=='tracking':
        entry='Independently pre-acquired reference attitude/rate with configured initial wheel momentum'
    elif kind=='transition':
        entry=(f"Independently pre-acquired source window {scenario['source_window_id']} reference attitude/rate "
               f"with configured initial wheel momentum; closed-loop acquisition of destination window {scenario['window_id']}")
    elif kind=='static':
        entry='Recorded initial attitude, body rate and wheel momentum; closed-loop maneuver to the static reference'
    elif kind=='coast':
        entry='Recorded initial attitude, body rate and wheel momentum; free evolution with zero motor torque'
    elif kind=='constant_torque':
        entry='Recorded initial attitude, body rate and wheel momentum; prescribed wheel motor torque'
    else:
        raise ValueError('Unsupported attitude metadata scenario: '+str(kind))
    return {'scenario_type':kind,'entry_assumption':entry,
        'initial_state':native({'quaternion_wxyz':state.q,'body_rate_rad_s':state.w,
                                'absolute_wheel_momentum_nms':state.h}),
        'limitations':list(ATTITUDE_LIMITATIONS)}


def export_attitude(folder,trace,mission,satellite_id,input_hashes,observation_id=None,*,
                    entry_assumption=None,limitations=None,scenario_type=None,initial_state=None):
    path=folder/'attitude_trace.csv'
    with path.open('w',encoding='utf8',newline='') as f:
        w=csv.writer(f)
        w.writerow(['time_s','q_w','q_x','q_y','q_z','omega_x_rad_s','omega_y_rad_s','omega_z_rad_s'])
        for t,q,omega in zip(trace['time_s'],trace['q'],trace['w']): w.writerow([t,*q,*omega])
    meta={'schema_version':'1.0','epoch_utc':mission['epoch_utc'],'satellite_id':satellite_id,
        'quaternion_convention':'Hamilton_wxyz_body_to_GCRS','time_unit':'s','angular_rate_unit':'rad/s',
        'input_hashes':input_hashes,'file_hashes':{'attitude_trace.csv':sha(path)},
        'backend':'Basilisk spacecraft + reactionWheelStateEffector',
        'observation_id':observation_id,'start_s':float(trace['time_s'][0]),'end_s':float(trace['time_s'][-1]),
        'entry_assumption':entry_assumption or 'Initial attitude/rate recorded from the first exported sample; acquisition assumptions require the scenario definition',
        'continuous_operation_validated':False,'contract':'Separate exchange artifact, not contract1.1.0 output'}
    meta.update(ANGULAR_RATE_METADATA)
    meta['limitations']=list(ATTITUDE_LIMITATIONS if limitations is None else limitations)
    if initial_state is None:
        initial_state={'quaternion_wxyz':trace['q'][0],'body_rate_rad_s':trace['w'][0]}
        if 'h' in trace: initial_state['absolute_wheel_momentum_nms']=trace['h'][0]
    meta['initial_state']=native(initial_state)
    if scenario_type is not None: meta['scenario_type']=scenario_type
    write_json(folder/'attitude_trace_metadata.json',meta)


def plot_comparison(path,external,local,title,labels=('Basilisk','local matched causal')):
    import os
    cache=Path(path).resolve().parent/'.matplotlib-cache'
    cache.mkdir(exist_ok=True)
    os.environ.setdefault('MPLCONFIGDIR',str(cache))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(4,1,figsize=(10,10),sharex=True)
    for trace,label,style in ((local,labels[1],'--'),(external,labels[0],'-')):
        t=trace['time_s']-trace['time_s'][0]
        axes[0].plot(t,trace['attitude_error_rad'],style,label=label)
        axes[1].plot(t,np.linalg.norm(trace['w'],axis=1),style,label=label)
        axes[2].plot(t,trace.get('applied_u',trace['u']),style,alpha=.7)
        axes[3].plot(t,trace['h'],style,alpha=.7)
    axes[1].axhline(np.deg2rad(.8),color='red',linestyle=':',label='tracking target (not slew cap)')
    for ax,label in zip(axes,['Attitude error [rad]','Body rate [rad/s]','Wheel torque [Nm]','Wheel h [Nms]']):
        ax.set_ylabel(label); ax.grid(alpha=.25)
    axes[0].legend();axes[1].legend();axes[-1].set_xlabel('Elapsed [s]')
    fig.suptitle(title);fig.tight_layout();fig.savefig(path,dpi=140);plt.close(fig)


def plot_local_sampling(folder,title):
    """Plot preparation traces with labels explicitly excluding external runs."""
    causal=read_trace(folder/'local_matched_causal_trace.csv')
    midpoint=read_trace(folder/'local_native_midpoint_trace.csv')
    plot_comparison(folder/'local_sampling_only.png',causal,midpoint,
                    title+' — local preparation only; Basilisk NOT executed',
                    labels=('local causal hold','local original midpoint'))
