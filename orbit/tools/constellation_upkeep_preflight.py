"""Actual finite-burn mass-depletion check, distinct from constant50kg maintenance."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constellation_gmat as g
import numpy as np


def finite_mass_smoke(root, output):
    root = g.verify_gates(root)
    g.configure_environment(root)
    output = Path(output).resolve()
    if not output.is_relative_to(root) or output.exists():
        raise ValueError('Use a new output inside the authorized root')
    request, states = g.original_request(root, 20/g.DAY)
    sat = request['mission']['satellites'][0]
    request['mission']['satellites'] = [sat]
    sid = sat['satellite_id']
    states = {sid: states[sid]}
    runtime = root / 'gmat_runtime/GMAT/R2026a'
    meta = g.generate_case(request['mission'], states, output, runtime)
    script = Path(meta['script_path'])
    text = script.read_text().replace('GMAT Probe1.DryMass = 50;', 'GMAT Probe1.DryMass = 49;')
    resources = [
        'Create ChemicalTank DemoTank;', 'GMAT DemoTank.FuelMass = 1;',
        'GMAT DemoTank.AllowNegativeFuelMass = false;', 'GMAT DemoTank.PressureModel = PressureRegulated;',
        'Create ChemicalThruster DemoThruster;', 'GMAT DemoThruster.CoordinateSystem = Local;',
        'GMAT DemoThruster.Origin = Earth;', 'GMAT DemoThruster.Axes = VNB;',
        'GMAT DemoThruster.ThrustDirection1 = 1;', 'GMAT DemoThruster.ThrustDirection2 = 0;',
        'GMAT DemoThruster.ThrustDirection3 = 0;', 'GMAT DemoThruster.C1 = 1;',
        'GMAT DemoThruster.K1 = 220;', 'GMAT DemoThruster.GravitationalAccel = 9.80665;',
        'GMAT DemoThruster.DecrementMass = true;', 'GMAT DemoThruster.Tank = {DemoTank};',
        'GMAT Probe1.Tanks = {DemoTank};', 'GMAT Probe1.Thrusters = {DemoThruster};',
        'Create FiniteBurn DemoBurn;', 'GMAT DemoBurn.Thrusters = {DemoThruster};']
    text = text.replace('BeginMissionSequence;', '\n'.join(resources) + '\nBeginMissionSequence;\nBeginFiniteBurn DemoBurn(Probe1);')
    text = text.replace('Report Terminal1', 'EndFiniteBurn DemoBurn(Probe1);\nReport Terminal1')
    script.write_text(text, encoding='ascii')
    meta.update(validation_only=True, dynamic_mass={'dry_mass_kg':49,'initial_propellant_kg':1,
                'initial_wet_mass_kg':50,'thrust_N':1,'Isp_s':220,'duration_s':20,'g0_m_s2':g.G0},
                scope='Separate variable-mass finite-burn validation. It is not the production constant50kg maintenance model or a hardware capability claim.')
    g.save_json(output/'configuration.json', meta)
    execution = g.run_generated(meta, runtime/'bin/GmatConsole')
    data = np.loadtxt(meta['native_reports'][sid], skiprows=1)
    g._check_earth_units(data[:,1:7]*1000)
    measured = float(data[0,7]-data[-1,7])
    expected = 20/(g.G0*220)
    error = abs(measured-expected)
    initial_mass_matches = abs(float(data[0,7])-50.)<1e-10
    time_covered = abs(float(data[0,0]))<1e-6 and abs(float(data[-1,0])-20.)<1e-6
    method = json.loads((root/'control/UPKEEP_METHOD.json').read_text())
    tolerance = method['preflight_criteria']['finite_burn_mass_error_kg']
    result = {'validation_schema_version':'1.0','module':'orbit','case_id':output.relative_to(root).as_posix(),
              'run_id':'constellation-finite-'+g.sha256(script)[:24],
              'status':'passed' if error<=tolerance and initial_mass_matches and time_covered else 'failed','execution':execution,
              'tool_versions':{'GMAT':'R2026a','executable_sha256':execution['executable_sha256'],'python':sys.version},
              'input_hashes':{'configuration_sha256':g.sha256(output/'configuration.json'),
                              'mission_canonical_sha256':g.canonical(request['mission']),
                              'states_canonical_sha256':g.canonical(states),
                              'upkeep_method_sha256':g.sha256(root/'control/UPKEEP_METHOD.json')},
              'criteria':{'mass_error_kg_max':tolerance},
              'metrics':{'mass_loss_kg':measured,'constant_thrust_expected_mass_loss_kg':expected,
                         'mass_error_kg':error,'actual_initial_mass_kg':float(data[0,7]),
                         'actual_terminal_mass_kg':float(data[-1,7]),
                         'initial50kg_verified':initial_mass_matches,'duration20s_verified':time_covered},
              'artifacts':[{'path':p.name,'sha256':g.sha256(p)} for p in output.iterdir() if p.is_file()],
              'limitations':[meta['scope']]}
    g.save_json(output/'validation_summary.json',result)
    if result['status']!='passed':
        raise RuntimeError('Finite burn mass preflight failed its frozen criterion')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    print(json.dumps(finite_mass_smoke(args.root,args.output)))
