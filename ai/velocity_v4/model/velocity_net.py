"""Three-map per-pixel methane transport velocity, in east/north metres/second."""
from __future__ import annotations

import math
import torch
from torch import nn
from torch.nn import functional as F


class Block(nn.Module):
    def __init__(self, inc, out):
        super().__init__()
        groups = min(8, out)
        self.layers = nn.Sequential(nn.Conv2d(inc, out, 3, padding=1), nn.GroupNorm(groups, out), nn.SiLU(),
                                    nn.Conv2d(out, out, 3, padding=1), nn.GroupNorm(groups, out), nn.SiLU())
    def forward(self, x):
        return self.layers(x)


class Refinement(nn.Module):
    def __init__(self, width=32):
        super().__init__()
        self.down = nn.ModuleList([Block(10, width), Block(width, 2*width), Block(2*width, 4*width), Block(4*width, 8*width)])
        self.up = nn.ModuleList([Block(12*width, 4*width), Block(6*width, 2*width), Block(3*width, width)])
        self.output = nn.Conv2d(width, 2, 1)
        nn.init.zeros_(self.output.weight)
        nn.init.zeros_(self.output.bias)
    def forward(self, x):
        features = []
        for i, layer in enumerate(self.down):
            x = layer(x)
            features.append(x)
            if i < len(self.down)-1:
                x = F.avg_pool2d(x, 2)
        for layer, skip in zip(self.up, reversed(features[:-1])):
            x = F.interpolate(x, size=skip.shape[-2:], mode='bilinear', align_corners=False)
            x = layer(torch.cat([x, skip], dim=1))
        return self.output(x)


class VelocityFieldNet(nn.Module):
    """RAFT features on both pairs plus geometry-aware velocity refinement.

    The default middle_anchor design evaluates middle->first and middle->last;
    negating the first motion puts both features on the truth's middle grid.
    The forward_pairs design uses first->middle and middle->last as requested
    in the initial design suggestion, with the refinement learning deformation.
    No source coordinate, true mask, true mass or true velocity enters forward.
    """
    def __init__(self, *, width=32, flow_updates=12, input_upsample=2, design='middle_anchor'):
        super().__init__()
        from torchvision.models.optical_flow import raft_large
        if design not in ('middle_anchor', 'forward_pairs'):
            raise ValueError('Unknown model design')
        self.raft = raft_large(weights=None)
        self.refinement = Refinement(width)
        self.width, self.flow_updates, self.upsample, self.design = width, flow_updates, input_upsample, design

    def config(self):
        return {'width': self.width, 'flow_updates': self.flow_updates,
                'input_upsample': self.upsample, 'design': self.design}

    def load_raft_initialiser(self, path):
        ck = torch.load(path, map_location='cpu', weights_only=True)
        if ck.get('optimizer_steps', ck.get('step', 0)) <= 0:
            raise ValueError('A genuinely trained E06 or StageD initialiser is required')
        state = ck.get('model')
        if not isinstance(state, dict):
            raise ValueError('Missing trained RAFT model state')
        self.raft.load_state_dict(state, strict=True)
        return {'path': str(path), 'optimizer_steps': ck.get('optimizer_steps', ck.get('step')),
                'initialiser_role': 'pretrained motion features only; target is new exact middle velocity'}

    def forward(self, maps, dt_s, gsd_m):
        if maps.ndim != 4 or maps.shape[1:] != (3, 128, 128) or dt_s.shape != (len(maps), 2):
            raise ValueError('Three native 128x128 maps and two positive spacings are required')
        b, _, h, w = maps.shape
        dt = dt_s.float().clamp_min(1e-3)
        gsd = gsd_m.float().reshape(b)
        # Quantiles and physical unit conversion stay FP32 under AMP.
        amplitude = torch.quantile(maps.float().abs().flatten(1), .999, dim=1).clamp_min(1e-6)
        normal = (maps.float()/amplitude[:, None, None, None]).clamp(-1, 1)
        if self.design == 'middle_anchor':
            a = torch.cat([normal[:, 1:2], normal[:, 1:2]], dim=0)
            z = torch.cat([normal[:, 0:1], normal[:, 2:3]], dim=0)
        else:
            a = torch.cat([normal[:, 0:1], normal[:, 1:2]], dim=0)
            z = torch.cat([normal[:, 1:2], normal[:, 2:3]], dim=0)
        if self.upsample != 1:
            a = F.interpolate(a, scale_factor=self.upsample, mode='bilinear', align_corners=False)
            z = F.interpolate(z, scale_factor=self.upsample, mode='bilinear', align_corners=False)
        flow = self.raft(a.repeat(1, 3, 1, 1), z.repeat(1, 3, 1, 1), num_flow_updates=self.flow_updates)[-1]
        if self.upsample != 1:
            flow = F.avg_pool2d(flow.float(), self.upsample) / self.upsample
        first, second = flow[:b].float(), flow[b:].float()
        if self.design == 'middle_anchor':
            first = -first
        first = first * (gsd/dt[:, 0])[:, None, None, None]
        second = second * (gsd/dt[:, 1])[:, None, None, None]
        # RAFT image coordinates are +right,+down; physical north is -down.
        signs = torch.tensor([1., -1.], device=maps.device)[None, :, None, None]
        first, second = first*signs, second*signs
        geometry = torch.cat([dt/40., gsd[:, None]/32.5], dim=1)[:, :, None, None].expand(-1, -1, h, w)
        features = torch.cat([normal, first/10., second/10., geometry], dim=1)
        residual = self.refinement(features)
        return ((first+second)*.5 + 5.*residual).float()


def predicted_flux(prediction, column, axis, index, gsd, n_transects):
    perpendicular = (prediction*axis[:, :, None, None]).sum(dim=1)
    valid = (index >= 0) & (index < n_transects)
    result = torch.zeros(len(column), n_transects, device=prediction.device, dtype=torch.float32)
    result.scatter_add_(1, index.long().clamp(0, n_transects-1).flatten(1),
                        (column*perpendicular*valid*gsd[:, None, None]).flatten(1))
    return result


def velocity_loss(prediction, truth, *, pixel_weight=1., global_weight=1., flux_weight=.5):
    """All three requested terms; true mass supervises training only."""
    p = prediction.float()
    column, valid = truth['column'].float(), truth['valid'].bool()
    weight = column*valid
    mass = weight.sum(dim=(-1, -2)).clamp_min(1e-20)
    vector_epe = ((p-truth['velocity'].float()).square().sum(dim=1)+1e-8).sqrt()
    pixel = ((vector_epe*weight).sum(dim=(-1, -2))/mass).mean()
    global_prediction = (p*weight[:, None]).sum(dim=(-1, -2))/mass[:, None]
    global_target = (truth['velocity'].float()*weight[:, None]).sum(dim=(-1, -2))/mass[:, None]
    global_error = ((global_prediction-global_target).square().sum(dim=1)+1e-8).sqrt().mean()
    flux = predicted_flux(p, weight, truth['transect_axis'], truth['transect_index'], truth['gsd_m'], truth['transect_flux'].shape[1])
    true_flux = predicted_flux(truth['velocity'].float(), weight, truth['transect_axis'], truth['transect_index'], truth['gsd_m'], truth['transect_flux'].shape[1])
    plume_transects = true_flux.abs() > (.01*truth['emission_kgph']/3600)[:, None]
    relative = (flux-true_flux).abs()/(truth['emission_kgph']/3600).clamp_min(.005)[:, None]
    flux_error = ((relative*plume_transects).sum(dim=1)/plume_transects.sum(dim=1).clamp_min(1)).mean()
    total = pixel_weight*pixel + global_weight*global_error + flux_weight*flux_error
    return total, {'loss': total.detach(), 'pixel_mass_epe_mps': pixel.detach(),
                   'global_epe_mps': global_error.detach(), 'transect_relative_error': flux_error.detach()}


@torch.no_grad()
def velocity_case_metrics(prediction, truth):
    column, valid = truth['column'].float(), truth['valid'].bool()
    weight = column*valid
    mass = weight.sum(dim=(-1, -2)).clamp_min(1e-20)
    true_field = truth['velocity'].float()
    vector_epe = ((prediction-true_field).square().sum(dim=1)).sqrt()
    speed_error = (prediction.square().sum(dim=1).sqrt()-true_field.square().sum(dim=1).sqrt()).abs()
    pg = (prediction*column[:, None]).sum(dim=(-1, -2))/column.sum(dim=(-1, -2)).clamp_min(1e-20)[:, None]
    tg = truth['global_velocity'].float()
    ps, ts = pg.norm(dim=1), tg.norm(dim=1)
    relative = (ps-ts).abs()/ts.clamp_min(1e-8)
    cosine = (pg*tg).sum(dim=1)/(ps*ts).clamp_min(1e-8)
    angle = torch.rad2deg(cosine.clamp(-1, 1).acos())
    return {'mass_weighted_vector_epe_mps': (vector_epe*weight).sum(dim=(-1, -2))/mass,
            'mass_weighted_speed_error_mps': (speed_error*weight).sum(dim=(-1, -2))/mass,
            'global_speed_true_mps': ts, 'global_speed_estimate_mps': ps,
            'global_speed_relative_error': relative, 'direction_error_deg': angle,
            'within_10_pct': relative <= .1, 'within_20_pct': relative <= .2, 'within_30_pct': relative <= .3,
            'global_east_estimate_mps': pg[:, 0], 'global_north_estimate_mps': pg[:, 1]}
