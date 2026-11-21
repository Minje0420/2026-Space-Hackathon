"""Batched GPU implementation of the existing source gates and IME/blend paths.

Float64 reductions preserve the original scientific definitions. The Gaussian
per-axis dtype rounding matches scipy.ndimage; connectivity is 8-neighbour.
No truth, calibration fitting, model selection or CPU array scoring is used.
"""
import math
import torch
import torch.nn.functional as F

PPM_M_TO_KG_M2=6.784e-7

def _pad_axis(x,r,axis,mode):
    if not r:return x
    if mode=='constant':return F.pad(x,(r,r,0,0) if axis==-1 else (0,0,r,r),mode='constant',value=0)
    n=x.shape[axis]
    ids=torch.arange(-r,n+r,device=x.device)
    if mode=='nearest':ids=ids.clamp(0,n-1)
    elif mode=='reflect':
        ids=ids.remainder(2*n);ids=torch.where(ids<n,ids,2*n-1-ids)
    elif mode=='mirror':
        if n==1:ids=ids*0
        else:
            ids=ids.remainder(2*n-2);ids=torch.where(ids<n,ids,2*n-2-ids)
    else:raise ValueError('unsupported scipy boundary mode '+mode)
    return x.index_select(axis,ids.long())

def gaussian(x,sigma,mode='nearest'):
    if float(sigma)<=1e-15:return x.clone()
    shape=x.shape;dtype=x.dtype
    a=x.reshape(-1,1,*shape[-2:])
    radius=int(4*float(sigma)+.5)
    t=torch.arange(-radius,radius+1,dtype=torch.float64,device=x.device)
    kernel=torch.exp(-.5*t.square()/float(sigma)**2);kernel/=kernel.sum()
    # scipy traverses axis0 (height) before axis1 and rounds each output axis.
    for axis in (-2,-1):
        w=kernel.reshape(1,1,-1,1) if axis==-2 else kernel.reshape(1,1,1,-1)
        a=F.conv2d(_pad_axis(a.to(torch.float64),radius,axis,mode),w).to(dtype)
    return a.reshape(shape)

def _near(shape,source,radius,device):
    yy=torch.arange(shape[-2],device=device,dtype=torch.float64)[None,:,None]
    xx=torch.arange(shape[-1],device=device,dtype=torch.float64)[None,None,:]
    src=torch.as_tensor(source,device=device,dtype=torch.float64)
    return (yy-src[:,0,None,None]).square()+(xx-src[:,1,None,None]).square()<=float(radius)**2

def attach_to_source(above,source,near_px):
    """Return complete 8-connected components touching a source neighbourhood."""
    if above.ndim!=3:raise ValueError('expected [batch,H,W] boolean mask')
    above=above.bool();near=_near(above.shape,source,near_px,above.device)
    selected=above&near
    # Eight iterations per synchronization amortize launch/sync overhead, while
    # termination is exact (unlike a fixed morphology iteration cap).
    for start in range(0,above.shape[-2]*above.shape[-1],8):
        before=selected
        for _ in range(8):selected=(F.max_pool2d(selected[:,None].float(),3,1,1)[:,0]>0)&above
        if torch.equal(before,selected):return selected
    raise RuntimeError('8-connected source propagation did not converge')

def build_gate(prob,source,params):
    b,_,h,w=prob.shape
    connected=attach_to_source((prob>float(params['threshold'])).any(1),source,params['source_radius_px'])
    detected=connected.sum((-2,-1))>=int(params['min_source_connected_pixels'])
    radius=int(params['widen_px'])
    if radius:
        yy,xx=torch.meshgrid(torch.arange(-radius,radius+1,device=prob.device),torch.arange(-radius,radius+1,device=prob.device),indexing='ij')
        kernel=((xx.square()+yy.square())<=radius**2).float()[None,None]
        widened=F.conv2d(connected[:,None].float(),kernel,padding=radius)[:,0]>0
    else:widened=connected
    gate=(widened&detected[:,None,None]).float()
    if params['feather_sigma_px']:gate=gaussian(gate[:,None],float(params['feather_sigma_px']),'constant')[:,0]
    return gate.clamp(0,1),detected

def smoothed_signal(frames,sigma=1.5):
    a=gaussian(frames.to(torch.float64),sigma,'nearest')
    flat=a.flatten(-2)
    med=torch.quantile(flat,.5,dim=-1,keepdim=True)
    mad=(1.4826*torch.quantile((flat-med).abs(),.5,dim=-1,keepdim=True)).clamp_min(1e-12)
    return ((flat-med)/mad).reshape_as(a)

def threshold_masks(frames,source,ecfg):
    b,c,h,w=frames.shape
    above=smoothed_signal(frames,ecfg['mask_smooth_px'])>float(ecfg['mask_sigma'])
    src=torch.as_tensor(source,device=frames.device,dtype=torch.float64)[:,None].expand(b,c,2).reshape(b*c,2)
    return attach_to_source(above.reshape(b*c,h,w),src,ecfg['near_source_px']).reshape(b,c,h,w)

def emissions(frames,masks,source,velocity,gsd,ecfg,estimator='ime'):
    """Existing no-fallback sequence path, finite median of three frame estimates."""
    if estimator not in ('ime','ime_p95','blend'):raise ValueError('requested mass path only')
    f=frames.to(torch.float64);b,c,h,w=f.shape;device=f.device
    masks=masks.bool()
    if masks.ndim==3:masks=masks[:,None].expand(-1,c,-1,-1)
    if masks.shape!=f.shape:raise ValueError('mask/triplet shapes differ')
    src=torch.as_tensor(source,device=device,dtype=torch.float64)
    vel=torch.as_tensor(velocity,device=device,dtype=torch.float64)
    g=torch.as_tensor(gsd,device=device,dtype=torch.float64).reshape(b)
    speed=torch.linalg.vector_norm(vel,dim=-1)
    valid_velocity=torch.isfinite(speed)&(speed>0)
    ux=vel[:,0]/speed;vy=-vel[:,1]/speed
    yy=torch.arange(h,device=device,dtype=torch.float64)[None,:,None]-src[:,0,None,None]
    xx=torch.arange(w,device=device,dtype=torch.float64)[None,None,:]-src[:,1,None,None]
    along=xx*ux[:,None,None]+yy*vy[:,None,None]
    cross=-xx*vy[:,None,None]+yy*ux[:,None,None]
    along=along[:,None].expand(-1,c,-1,-1);cross=cross[:,None].expand_as(along)
    extent=torch.where(masks,along,torch.full_like(along,-torch.inf)).amax((-2,-1))+.5
    half_width=torch.where(masks,cross.abs(),torch.full_like(cross,-torch.inf)).amax((-2,-1))+2.0
    start=float(ecfg['band_start_px'])
    have=(masks.sum((-2,-1))>=4)&(extent>start+2)&valid_velocity[:,None]
    pixel_kg=PPM_M_TO_KG_M2*g.square()
    mass=torch.where(masks,f,torch.zeros_like(f)).sum((-2,-1))*pixel_kg[:,None]
    ime=speed[:,None]*mass/(extent*g[:,None])*3600.0
    if estimator=='ime':answer=ime
    elif estimator=='blend':
        stop=.8*extent
        band=(along>=start)&(along<stop[...,None,None])&(cross.abs()<=half_width[...,None,None])
        band_mass=torch.where(band,f,torch.zeros_like(f)).sum((-2,-1))*pixel_kg[:,None]
        density=speed[:,None]*band_mass/((stop-start)*g[:,None])*3600.0
        have=have&((stop-start)>=1)&band.any((-2,-1))
        answer=.5*(ime+density)
    else:
        values=torch.where(masks,along,torch.full_like(along,torch.inf)).flatten(-2)
        order=values.argsort(dim=-1)
        weights=torch.where(masks,f.clamp_min(0),torch.zeros_like(f)).flatten(-2).gather(-1,order)
        cumulative=weights.cumsum(-1);total=cumulative[...,-1]
        ix=(cumulative>=.95*total[...,None]).to(torch.int64).argmax(-1)
        p95=values.gather(-1,order).gather(-1,ix[...,None])[...,0]+.5
        answer=speed[:,None]*mass/((p95/.95)*g[:,None])*3600.0
        have=have&(total>0)&(p95>1)
    answer=torch.where(have&torch.isfinite(answer),answer,torch.full_like(answer,torch.nan))
    return torch.nanquantile(answer,.5,dim=1)

def success_record(predictions,truth,gsd,snr):
    """Inclusive seven tolerances, with non-output failures in every denominator."""
    p=predictions.to(torch.float64);t=truth.to(torch.float64);r=(p-t).abs()/t
    masks={'all':torch.ones_like(r,dtype=torch.bool),'gsd_ge10':gsd>=10,'snr_ge4':snr>=4,'gsd_ge10_snr_ge4':(gsd>=10)&(snr>=4)}
    out={}
    for name,m in masks.items():
        rr=r[m];finite=torch.isfinite(rr);v=rr[finite]
        out[name]={'n':int(m.sum()),'reported':int(finite.sum()),'success':{str(tol):int((v<=tol/100).sum()) for tol in (10,15,20,25,30,40,50)}}
    return out
