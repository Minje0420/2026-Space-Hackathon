"""Explain initial-element/force-axis conventions; never modifies a design."""
from pathlib import Path
from datetime import datetime,timezone
import argparse,hashlib,json,sys
import numpy as np
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from src.dynamics import Propagator,circular_initial_state,MU,R_EARTH,J2

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);a=p.parse_args();root=Path(a.root).resolve()
 if root.name!='20261115_orbit_constellation_search':raise ValueError('Onlynewstudy')
 source=root/'control/SEARCH_REFERENCES_NOMINAL.json';refs=json.loads(source.read_text());case=next(c for c in refs['cases'] if c['candidate_class']=='A_original')
 request_path=Path(case['request_path'])
 if not request_path.is_file():request_path=root/'requests'/(case['case_id']+'.json')
 request=json.loads(request_path.read_text());mission=request['mission'];prop=Propagator(mission,request['parameters']);pole=prop.pole;rows=[]
 for sat in mission['satellites']:
  y=circular_initial_state(sat);h=np.cross(y[:3],y[3:]);h/=np.linalg.norm(h)
  inc=float(np.rad2deg(np.arccos(np.clip(h@pole,-1,1))));a0=R_EARTH+sat['altitude_m'];n=np.sqrt(MU/a0**3)
  rate=float(np.rad2deg(-1.5*J2*n*(R_EARTH/a0)**2*np.cos(np.deg2rad(inc)))*86400.)
  rows.append({'satellite_id':sat['satellite_id'],'initial_GCRS_equator_inclination_deg':sat['inclination_deg'],
   'initial_inclination_about_frozen_epoch_CIP_deg':inc,'first_order_mean_node_rate_about_CIP_deg_day':rate})
 out={'status':'completed_diagnostic_not_candidate','created_at_utc':datetime.now(timezone.utc).isoformat(),
  'epoch_utc':mission['epoch_utc'],'candidate_class':'A_original','frozen_epoch_CIP_GCRS':pole.tolist(),
  'CIP_GCRS_z_tilt_deg':float(np.rad2deg(np.arccos(pole[2]))),'satellites':rows,
  'CIP_inclination_span_deg':max(r['initial_inclination_about_frozen_epoch_CIP_deg'] for r in rows)-min(r['initial_inclination_about_frozen_epoch_CIP_deg'] for r in rows),
  'first_order_node_rate_span_deg_year':365.*(max(r['first_order_mean_node_rate_about_CIP_deg_day'] for r in rows)-min(r['first_order_mean_node_rate_about_CIP_deg_day'] for r in rows)),
  'source_request_sha256':hashlib.sha256(request_path.read_bytes()).hexdigest(),
  'source_dynamics_sha256':hashlib.sha256((ORBIT/'src/dynamics.py').read_bytes()).hexdigest(),
  'interpretation':'Frozen initialelements are explicitly aboutGCRS x/y, while J2 symmetryaxis isepochCIP. Equalnumeric GCRS inclinations donot imply exactlyequalinclinations aboutCIP. This first-order diagnostic helpsinterpret relativeplane drift; actualGMAT measuredmaneuvers remain themaintenance evidence.',
  'limits':['Not a new design, not a force-model correction; noinitialstate, accesscondition orguard changes.',
   'First-order mean-node rates aboutCIP are not exactGCRS RAAN rates or a decomposition of actualfullforce maneuvercost.',
   'Changing theelement/spacing reference convention would require a separately labeled future design and newvalidation; never retrofitoldresults.']}
 dest=root/'stage3/AXIS_CONVENTION_DIAGNOSTIC.json'
 if dest.exists():raise RuntimeError('Freshdiagnosticexpected')
 dest.parent.mkdir(exist_ok=True);dest.write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out))
if __name__=='__main__':main()
