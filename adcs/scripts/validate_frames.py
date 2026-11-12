"""Measure the corrected ADCS frame against the incident case and Astropy.

Creates local evidence only. Does not import another discipline or change shared
result.json/science statements. Choose a new output folder for every run.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
from astropy import units as u
from astropy.coordinates import ITRS, GCRS, EarthLocation, CartesianRepresentation
from astropy.time import Time, TimeDelta

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.frames import FrameContext
from src.geometry import ground_position
from _interface.validation import file_hash, canonical_hash, contract_hash


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--nominal-result',type=Path,default=ROOT/'outputs/model_frame_fix_20261112_v3/result.json')
    args=parser.parse_args()
    output=(ROOT/args.output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError('Choose a new frame validation folder inside adcs')
    output.mkdir(parents=True,exist_ok=False)
    epoch='2025-06-21T00:00:00Z'
    facility={'facility_id':'syn36','latitude_deg':36.,'longitude_deg':127.,'altitude_m':0.}
    incident_t=6721.433670824474
    incident_position=np.array([2690774.16797432,4838661.785561141,4072167.1215494587])
    frames=FrameContext(epoch)
    ground=ground_position(facility,epoch,incident_t)
    off=lambda g:float(np.rad2deg(np.arccos(np.dot(g-incident_position,-incident_position)/
                          (np.linalg.norm(g-incident_position)*np.linalg.norm(incident_position)))))
    # Historical reconstruction used only to exhibit the fixed defect.
    lat,lon=np.deg2rad([36.,127.]);a=6378137.;e2=6.6943799901413165e-3
    n=a/np.sqrt(1-e2*np.sin(lat)**2)
    jd=datetime.fromisoformat(epoch.replace('Z','+00:00')).timestamp()/86400+2440587.5
    angle=lon+np.deg2rad((280.46061837+360.98564736629*(jd-2451545.))%360)+7.2921150e-5*incident_t
    old=np.array([n*np.cos(lat)*np.cos(angle),n*np.cos(lat)*np.sin(angle),n*(1-e2)*np.sin(lat)])
    sample=np.r_[.1,30.,incident_t,86370.,np.random.default_rng(20261112).uniform(0,86400,100)]
    exact=frames.ground_gcrs(facility,sample)
    spline=frames.ground_spline(facility,0.,86400.)
    spline_error=float(np.max(np.linalg.norm(spline(sample)-exact,axis=1)))
    times=Time(epoch,scale='utc')+TimeDelta(sample,format='sec')
    loc=EarthLocation.from_geodetic(127*u.deg,36*u.deg,0*u.m,ellipsoid='WGS84')
    transformed=ITRS(CartesianRepresentation(*loc.geocentric),obstime=times).transform_to(GCRS(obstime=times))
    expected=np.moveaxis(transformed.cartesian.xyz.to_value(u.m),0,-1)
    difference=float(np.max(np.linalg.norm(exact-expected,axis=1)))
    short_errors={}
    for duration in [1.,30.,60.,120.]:
        probe=np.linspace(0.,duration,21)
        error=np.linalg.norm(frames.ground_spline(facility,0.,duration)(probe)-frames.ground_gcrs(facility,probe),axis=1)
        short_errors[str(duration)]=float(np.max(error))
    outside=FrameContext('2026-11-12T00:00:00Z');outside.rotation([0.,86400.])
    report={'schema_version':'1.1.0','contract_sha256':contract_hash(),
      'created_at_utc':datetime.now(timezone.utc).isoformat(),
      'incident':{'epoch_utc':epoch,'time_s':incident_t,'facility':facility,
        'position_gcrs_m':incident_position.tolist(),'historical_gmst_off_nadir_deg':off(old),
        'corrected_iau_off_nadir_deg':off(ground),
        'historical_ground_difference_m':float(np.linalg.norm(old-ground)),
        'incident_role':'Fixed accepted orbit state for regression; no orbit implementation import or claim of independent orbit truth'},
      'sample_count':len(sample),'seed':20261112,
      'max_direct_astropy_ground_difference_m':difference,
      'max_60s_ground_spline_difference_m':spline_error,
      'short_span_cubic_max_errors_m':short_errors,
      'frames':frames.metadata(),'outside_eop_example':outside.metadata(),
      'source_sha256':{p.relative_to(ROOT).as_posix():file_hash(p)
        for p in [*sorted((ROOT/'src').glob('*.py')),ROOT/'requirements.txt',Path(__file__)]},
      'nominal_result_sha256':file_hash(args.nominal_result),
      'scope':'Implementation frame agreement and interpolation checks; no pointing hardware, real weather, or mission performance certification'}
    if abs(off(ground)-30.)>1e-6 or difference>1e-6 or spline_error>0.001 or max(short_errors.values())>0.001:
        raise AssertionError('Frame correction validation failed')
    (output/'frame_validation.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    print(json.dumps({'output':str(output),'new_off_nadir_deg':off(ground),'old_off_nadir_deg':off(old),
                      'direct_difference_m':difference,'spline_difference_m':spline_error},indent=2))


if __name__=='__main__':
    main()
