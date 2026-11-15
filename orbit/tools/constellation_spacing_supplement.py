"""True +/-5 degree circular-gap corners, separate from closing-gap +/-10 overstress.

Pure plan generation only. Production execution is owned by the root supervisor
after immutable finalist selection; this module never opens holdout outcomes.
"""
from copy import deepcopy
import math

CORNERS=((0,5,0),(0,-5,0),(0,0,5),(0,0,-5),(0,5,5),(0,-5,-5))

def spacing_corner_specs(source,request):
    mission=request['mission'];sats=mission['satellites'];constraints=mission['constraints']
    if len(sats)!=3 or any(s['mass_kg']!=50 for s in sats) or constraints['off_nadir_max_deg']!=30 or constraints['min_sun_elevation_deg']!=30:
        raise ValueError('Supplement preserves three50kg spacecraft and off30/Sun30')
    if mission['epoch_utc']!='2025-01-01T00:00:00Z':raise ValueError('2025-only nominal diagnostics')
    nodes=[s['raan_deg']%360 for s in sats];phases=[s['argument_of_latitude_deg'] for s in sats]
    inclinations=[s['inclination_deg'] for s in sats];altitudes=[s['altitude_m'] for s in sats]
    if len(set(inclinations))!=1 or len(set(altitudes))!=1:raise ValueError('Only same-inclination/altitude original or selected A/B design')
    inc,alt=inclinations[0],altitudes[0];gaps=[(nodes[(i+1)%3]-nodes[i])%360 for i in range(3)]
    if any(g<=5 or g>=355 for g in gaps):raise ValueError('Node order/collapsed gap makes +/-5 same-gap interpretation ambiguous')
    if source['candidate_class'] not in {'A_original','A','B'}:raise ValueError('Class C/reference cannot be promoted through supplement')
    specs=[]
    for index,delta in enumerate(CORNERS,1):
        actual=[(nodes[i]+delta[i])%360 for i in range(3)]
        tested=[(actual[(i+1)%3]-actual[i])%360 for i in range(3)]
        changes=[tested[i]-gaps[i] for i in range(3)]
        expected=[delta[1]-delta[0],delta[2]-delta[1],delta[0]-delta[2]]
        if any(abs(a-b)>1e-9 for a,b in zip(changes,expected)) or any(abs(x)>5+1e-9 for x in changes):raise ValueError('Actual circular-gap deviation exceeds5 degrees')
        kind='A' if inc==40 and alt==500000 else 'B'
        specs.append({'case_id':f"spacing_gap5_2025_{source['case_id']}_corner{index:02d}",
            'candidate_class':kind,'architecture':{'id':'true_gap5_corner_supplement','altitude_m':alt,'inclination_deg':inc,'raan_deg':actual,'u_deg':phases},
            'perturbation':{},'all_site_views':False,'role':'true_gap5_supplement_not_a_search_round','confirmation_year':2025,
            'confirmation_parent_case_id':source['case_id'],'parent_candidate_class':source['candidate_class'],'adoptable':False,
            'spacing_supplement':{'corner_index':index,'node_offsets_deg':list(delta),'nominal_nodes_deg':nodes,'tested_nodes_deg':actual,
                'nominal_circular_gaps_deg':gaps,'tested_circular_gaps_deg':tested,'circular_gap_deviations_deg':changes,
                'within_all_three_gap_deviation_5deg':True,'interior_continuum_robustness_proved':False,'search_rounds_added':0}})
    return specs
