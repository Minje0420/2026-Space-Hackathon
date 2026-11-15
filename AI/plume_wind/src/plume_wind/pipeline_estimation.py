"""Observed-input emission adapters; unchanged V3/global and sectional physics.

This module has no access to clean images, emission labels or true velocities.
Providers receive only already detected/gated observed arrays and known sensor
geometry. An empty detector decision returns before any downstream provider.
"""
from __future__ import annotations
import math
import numpy as np
from . import localflux,nets,v3 as physics
from .geometry import flow_to_velocity
from .input_pipeline import denoise_after_detection,emission_frames


def mass_masks(frames,observed,source,ecfg):
    if observed['area'] is not None:
        return np.asarray(observed['area'],dtype=bool)
    return np.asarray([physics.threshold_mask(frame,source,ecfg) for frame in frames])


def sectional_values(frames,masks,source,gsd,times,fields,ecfg,*,levels=None,confidence_context=None):
    """Existing localflux equations with detector areas in place of thresholds."""
    levels=tuple(physics.LEVELS) if fields is not None else ('shape',)
    output={}
    for level in levels:
        bulk=None;reliable=[None,None]
        if fields is not None:
            vectors=[];weights=[]
            for pair in range(2):
                image=fields['frames'][pair];fw=fields[f'forward_{pair}'];bw=fields[f'backward_{pair}']
                texture=fields.get(f'texture_forward_{pair}')
                if confidence_context is None:
                    reliable[pair]=localflux.reliable_mask(image,fw,bw,texture,level)
                    vector=physics.pair_flow_vector(image,fw,bw,texture,level,'median')
                else:
                    from . import gated_confidence
                    reliable[pair]=gated_confidence.reliable_mask(confidence_context,pair,fw,bw,texture,level)
                    vector=gated_confidence.pair_flow_vector(confidence_context,pair,fw,bw,texture,level,'median')
                if vector is not None:
                    vectors.append(flow_to_velocity(vector[0],vector[1],gsd,times[pair+1]-times[pair]));weights.append(vector[2])
            if vectors:
                weights=np.asarray(weights,dtype=np.float64)
                bulk=tuple(float(np.sum(weights*np.asarray(vectors)[:,axis])/weights.sum()) for axis in (0,1))
        columns={name:[] for name in localflux.LOCAL_ESTIMATORS}
        for pair in range(2):
            if bulk is not None and math.hypot(*bulk)>0:
                speed=math.hypot(*bulk);axis=(bulk[0]/speed,bulk[1]/speed)
            else:
                speed=None;axis=localflux.plume_axis(frames[pair],masks[pair],source)
            result=localflux.pair_emissions(frames[pair],frames[pair+1],masks[pair],source,axis,gsd,
                times[pair+1]-times[pair],ecfg,
                flow_px=None if fields is None else fields[f'forward_{pair}'],reliable=reliable[pair],fallback_speed=speed)
            for name in columns:columns[name].append(result[name])
        for name,values in columns.items():
            if fields is None and not name.startswith('stripe'):continue
            valid=[float(value) for value in values if np.isfinite(value) and value>0]
            output[(level,name)]=float(np.mean(valid)) if valid else math.nan
    return output


def estimate_case(observed,known,providers,ecfg,*,only=None,original_raw=None):
    """One post-detection computation, with injected strictly loaded providers.

    Known contains only source_rc, gsd_m and frame_times_s. Rejecting extra keys
    makes accidental forwarding of truth-bearing case metadata fail loudly.
    The six result-key suffix fields follow the original V3 convention.
    """
    if set(known)!={'source_rc','gsd_m','frame_times_s'}:
        raise ValueError('Only known source, pixel size and observation times may enter inference')
    if observed['later_models_must_skip']:
        return {'detected':False,'estimates':{},'velocities':{},'fields':None,'downstream_called':False}
    source=tuple(known['source_rc']);gsd=float(known['gsd_m']);times=list(known['frame_times_s'])
    if not np.isfinite(gsd) or gsd<=0 or len(times)!=3 or not all(times[i+1]>times[i] for i in range(2)):
        raise ValueError('Known physical geometry must be positive and chronological')
    frames=np.asarray(observed['frames'],dtype=np.float32)
    flow_frames=frames
    if providers.get('flow_denoiser') is not None:
        flow_frames=denoise_after_detection(providers['flow_denoiser'],observed,device=providers['device'])
    confidence_context=None
    if providers.get('velocity_context') is None:
        velocities,fields=providers['velocity'](flow_frames,times,gsd)
    else:
        if original_raw is None or np.shape(original_raw)!=np.shape(frames) or not np.isfinite(original_raw).all():
            raise ValueError('Opt-in confidence requires original pre-gate observations')
        velocities,fields,confidence_context=providers['velocity_context'](original_raw,flow_frames,observed['gate'],times,gsd)
    outputs={};mass={}
    area_name='detected' if observed['area'] is not None else 'thresh'
    regression_area='detected' if observed['area'] is not None else '-'
    selected_filter=None if only is None else only.split('|')[2]
    for name,model in providers['mass_denoisers'].items():
        if selected_filter is not None and name!=selected_filter:continue
        filtered=frames if model is None else denoise_after_detection(model,observed,device=providers['device'])
        mass[name]=emission_frames(filtered,observed)
    for name,filtered in mass.items():
        masks=mass_masks(filtered,observed,source,ecfg)
        for variant,vector in velocities.items():
            if vector is None:continue
            values=physics.sequence_emissions_both(filtered,masks,source,float(vector[0]),float(vector[1]),gsd,ecfg)
            for fallback in (0,1):
                for estimator,value in values[fallback].items():
                    suffix=f'{variant}|{name}|{area_name}|fb{fallback}|{estimator}'
                    if only is None or suffix==only:outputs[suffix]=float(value)
            for rg_name,model in providers['regressors'].items():
                suffix=f'{variant}|{name}|{regression_area}|fb0|learned:{rg_name}'
                if only is None or suffix==only:
                    outputs[suffix]=float(nets.apply_regress(model,filtered,source,float(vector[0]),float(vector[1]),gsd,providers['device']))
        if providers.get('sectional',True):
            for (level,estimator),value in sectional_values(filtered,masks,source,gsd,times,fields,ecfg,confidence_context=confidence_context).items():
                suffix=f'sec|{level}|{name}|{area_name}|-|{estimator}'
                if only is None or suffix==only:outputs[suffix]=value
    result={'detected':True,'estimates':outputs,'velocities':velocities,'fields':fields,'downstream_called':True}
    if confidence_context is not None:result['confidence_context']=confidence_context
    return result
