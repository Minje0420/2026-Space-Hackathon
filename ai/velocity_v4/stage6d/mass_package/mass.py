"""Frozen, batched torch emission API. Maps are signed ppm*m, velocity east/north."""
from pathlib import Path
import json,torch
try:from .mass_candidates import candidates
except ImportError:
 import sys
 sys.path.insert(0,str(Path(__file__).resolve().parent))
 from mass_candidates import candidates

_CONFIG=json.loads((Path(__file__).parent/'config.json').read_text()) if (Path(__file__).parent/'config.json').exists() else None
_MODELS={}

def _network(kind,device):
 key=(kind,str(device))
 if key in _MODELS:return _MODELS[key]
 from torch import nn
 from torch.nn import functional as F
 def block(i,o):return nn.Sequential(nn.Conv2d(i,o,3,padding=1),nn.GroupNorm(8,o),nn.SiLU(),nn.Conv2d(o,o,3,padding=1),nn.GroupNorm(8,o),nn.SiLU())
 class UNet(nn.Module):
  def __init__(self):
   super().__init__();w=32;self.d1,self.d2,self.d3,self.mid=block(3,w),block(w,2*w),block(2*w,4*w),block(4*w,8*w)
   self.u3,self.u2,self.u1=block(12*w,4*w),block(6*w,2*w),block(3*w,w);self.head=nn.Conv2d(w,3,1)
  def forward(self,x):
   a=self.d1(x);b=self.d2(F.avg_pool2d(a,2));c=self.d3(F.avg_pool2d(b,2));m=self.mid(F.avg_pool2d(c,2));up=lambda t,r:F.interpolate(t,size=r.shape[-2:],mode='bilinear',align_corners=False)
   c=self.u3(torch.cat([up(m,c),c],1));b=self.u2(torch.cat([up(c,b),b],1));a=self.u1(torch.cat([up(b,a),a],1));return self.head(a)
 ck=torch.load(Path(__file__).parent/(kind+'.pt'),map_location=device,weights_only=True);net=UNet().to(device).eval();net.load_state_dict(ck['model']);_MODELS[key]=net;return net

@torch.no_grad()
def estimate_emission(maps,frame_times,gsd_m,source_rc,velocity,*,return_diagnostics=False):
 """maps[B,3,128,128]; times[B,3] seconds; gsd[B]m; source[B,2]row,col.

 velocity[B,2] or[B,2,128,128] is east,north m/s. Returns[B]kg/h;
 NaN means no output. Optional dict includes operational noise and reported.
 No clean maps, true areas, noise metadata, or emissions are inputs.
 """
 if not maps.is_cuda:raise ValueError('CUDA tensor maps required')
 if maps.ndim!=4 or maps.shape[1:]!=(3,128,128):raise ValueError('maps must be[B,3,128,128]')
 config=_CONFIG;assert config is not None,'Frozen config missing'
 b=len(maps);device=maps.device;g=torch.as_tensor(gsd_m,device=device).reshape(b)
 sizes=torch.tensor([float(k) for k in config['rules']],device=device);assigned=sizes[(g[:,None].clamp_min(1e-12).log()-sizes.log()).abs().argmin(1)]
 names={r['method'] for r in config['rules'].values()};prob=None;dn=None
 if any(n.startswith(('probability_','denoised_','absolute_dn_')) for n in names):
  scale=torch.quantile(maps.abs().flatten(1),.999,dim=1).clamp_min(1e-6)[:,None,None,None];norm=maps/scale
  if any(n.startswith('probability_') for n in names):prob=torch.sigmoid(_network('detector',device)(norm))
  if any(n.startswith(('denoised_','absolute_dn_')) for n in names):
   kind='dn_absolute' if any(n.startswith('absolute_dn_') for n in names) else 'dn_existing';dn=(norm-_network(kind,device)(norm))*scale
 alias={n:n.replace('absolute_dn_','denoised_') for n in names}
 pp,diag=candidates(maps,frame_times,g,source_rc,velocity,probability=prob,denoised=dn,only_names=set(alias.values()))
 pred=torch.full((b,),torch.nan,device=device,dtype=torch.float64);nodes=torch.tensor(config['noise_nodes'],device=device,dtype=pred.dtype).log()
 for gg,rule in config['rules'].items():
  selected=assigned==float(gg);values=torch.tensor(rule['factors'],device=device,dtype=pred.dtype)
  n=diag['noise_hat_ppm_m'][selected].clamp(min=25,max=400).log();i=torch.searchsorted(nodes,n).clamp(1,len(nodes)-1);w=(n-nodes[i-1])/(nodes[i]-nodes[i-1]);factor=(values[i-1].log()*(1-w)+values[i].log()*w).exp()
  pred[selected]=pp[alias[rule['method']]][selected].double()*factor
 if return_diagnostics:return {'emission_kgph':pred,'noise_hat_ppm_m':diag['noise_hat_ppm_m'],'reported':torch.isfinite(pred)}
 return pred
