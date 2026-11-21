"""Observed-mass velocity aggregation and direct transect flux for the new field.

No truth appears in these inference paths. Original calibrated IME/blend is
provided by interval/scripts/gpu_mass.py; this adds the requested direct flux.
"""
import torch

PPM_M_TO_KG_M2=6.784e-7

def observed_bulk_velocity(field, observed_middle, area):
    """Positive observed mass chooses plume-wide transport; no true mass input."""
    weight=observed_middle.to(torch.float64).clamp_min(0)*area.bool()
    mass=weight.sum((-2,-1))
    bulk=(field.to(torch.float64)*weight[:,None]).sum((-2,-1))/mass.clamp_min(1e-20)[:,None]
    return torch.where((mass>0)[:,None],bulk,torch.full_like(bulk,torch.nan))

def direct_flux(field,observed_middle,area,source,gsd_m,*,band_start_px=3.,downwind_fraction=.8):
    """Median kg/h across one-pixel downwind transects of observed middle mass.

    Axis is the predicted observed-mass-weighted bulk direction. Signed observed
    enhancement (ppm*m) is integrated within the source-connected detector area. Pixel
    area divided by one-pixel slab width gives the transect line integral.
    """
    field=field.to(torch.float64);column=observed_middle.to(torch.float64)
    area=area.bool();device=column.device;b,h,w=column.shape
    src=torch.as_tensor(source,device=device,dtype=torch.float64)
    gsd=torch.as_tensor(gsd_m,device=device,dtype=torch.float64).reshape(b)
    bulk=observed_bulk_velocity(field,column,area)
    speed=bulk.norm(dim=1);unit=bulk/speed[:,None]
    yy=torch.arange(h,device=device,dtype=torch.float64)[None,:,None]-src[:,0,None,None]
    xx=torch.arange(w,device=device,dtype=torch.float64)[None,None,:]-src[:,1,None,None]
    along=xx*unit[:,0,None,None]-yy*unit[:,1,None,None]
    extent=torch.where(area,along,torch.full_like(along,-torch.inf)).amax((-2,-1))+.5
    stop=downwind_fraction*extent
    nslab=torch.floor(stop-band_start_px).long()
    slab=torch.floor(along-band_start_px).long()
    valid=area&(along>=band_start_px)&(slab>=0)&(slab<nslab[:,None,None])
    normal_velocity=(field*unit[:,:,None,None]).sum(1)
    flux_pixel=column*PPM_M_TO_KG_M2*normal_velocity*gsd[:,None,None]
    # A diagonal image spans <182 pixels at128x128. Fixed capacity avoids a CPU
    # synchronization for bin allocation while preserving the exact slab sum.
    capacity=2*(h+w)
    flux=torch.zeros((b,capacity),device=device,dtype=torch.float64)
    flux.scatter_add_(1,slab.clamp(0,capacity-1).flatten(1),torch.where(valid,flux_pixel,torch.zeros_like(flux_pixel)).flatten(1))
    ids=torch.arange(capacity,device=device)[None]
    flux=torch.where(ids<nslab[:,None],flux,torch.full_like(flux,torch.nan))
    result=torch.nanquantile(flux,.5,dim=1)*3600.0
    have=(area.sum((-2,-1))>=4)&(nslab>=3)&(nslab<=capacity)&torch.isfinite(speed)&(speed>0)
    return torch.where(have&torch.isfinite(result),result,torch.full_like(result,torch.nan))
