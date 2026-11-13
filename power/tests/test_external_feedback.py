"""Regress adapter initialization and suite gating, without a Basilisk run.

The native namespace/scheduler below is an explicitly synthetic order probe.
Suite child summaries are fabricated control-flow fixtures, never physical
validation evidence or a claim that Basilisk was installed/executed.
"""
from contextlib import contextmanager
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.validation import file_hash,load_json
from validation.basilisk.mapping import prepare_context
from validation.basilisk.runtime import run_runtime
import validate_external

CASES=ROOT/'validation/basilisk/cases'


def write_json(path,value):
    path.write_text(json.dumps(value,allow_nan=False),encoding='utf8')


@contextmanager
def output_directory():
    base=(ROOT/'outputs/_tests').resolve()
    if not base.is_relative_to(ROOT.resolve()): raise RuntimeError('Unsafe test base')
    base.mkdir(parents=True,exist_ok=True)
    target=base/('external-feedback-'+uuid4().hex)
    target.mkdir()
    try:
        yield target
    finally:
        target=target.resolve()
        if target==base or not target.is_relative_to(base): raise RuntimeError('Unsafe test cleanup')
        shutil.rmtree(target)


class InitializationReached(Exception):
    """Stop the synthetic scheduler after Reset; no simulation is performed."""


def synthetic_native_reset_probe(events):
    class Message:
        def write(self,*args): return self
        def subscribeTo(self,*args): pass
        def recorder(self): return SimpleNamespace()

    class SysModel:
        def __init__(self): self.moduleID=1

    class Panel:
        def __init__(self):
            self.normal=[0.,0.,0.];self.area=-1.;self.efficiency=-1.
            self.stateInMsg=Message();self.sunInMsg=Message();self.sunEclipseInMsg=Message()
            self.nodePowerOutMsg=Message()
        def setPanelParameters(self,normal,area,efficiency):
            events.append('set_panel')
            self.normal=list(normal);self.area=area;self.efficiency=efficiency
        def Reset(self,_):
            events.append('panel_reset')
            if self.area<=0 or self.efficiency<=0 or not math.isclose(sum(v*v for v in self.normal),1.,abs_tol=1e-10):
                raise AssertionError('Panel Reset received invalid constructor defaults')

    class Eclipse:
        def __init__(self): self.eclipseOutMsgs=[Message()];self.sunInMsg=Message()
        def addSpacecraftToModel(self,*args): pass
        def addPlanetToModel(self,*args): pass

    class Sink:
        def __init__(self): self.nodePowerOutMsg=Message()

    class Battery:
        def __init__(self): self.batPowerOutMsg=Message()
        def addPowerNodeToModel(self,*args): pass

    class Simulation:
        def __init__(self): self.modules=[]
        def CreateNewProcess(self,*args): return SimpleNamespace(addTask=lambda *args:None)
        def CreateNewTask(self,name,period): return SimpleNamespace(TaskData=SimpleNamespace(TaskPeriod=period))
        def AddModelToTask(self,name,module,priority): self.modules.append(module)
        def InitializeSimulation(self):
            events.append('initialize')
            for module in self.modules:
                if isinstance(module,Panel): module.Reset(0)
            raise InitializationReached('Synthetic scheduler stopped after Reset')

    basilisk=ModuleType('Basilisk')
    architecture=ModuleType('Basilisk.architecture')
    architecture.messaging=SimpleNamespace(SCStatesMsg=Message,SpicePlanetStateMsg=Message,
        SCStatesMsgPayload=SimpleNamespace,SpicePlanetStateMsgPayload=SimpleNamespace)
    architecture.sysModel=SimpleNamespace(SysModel=SysModel)
    simulation=ModuleType('Basilisk.simulation')
    simulation.eclipse=SimpleNamespace(Eclipse=Eclipse)
    simulation.simpleSolarPanel=SimpleNamespace(SimpleSolarPanel=Panel)
    simulation.simplePowerSink=SimpleNamespace(SimplePowerSink=Sink)
    simulation.simpleBattery=SimpleNamespace(SimpleBattery=Battery)
    utilities=ModuleType('Basilisk.utilities')
    utilities.SimulationBaseClass=SimpleNamespace(SimBaseClass=Simulation)
    return {'Basilisk':basilisk,'Basilisk.architecture':architecture,
            'Basilisk.simulation':simulation,'Basilisk.utilities':utilities}


class ExternalPanelInitializationRegression(unittest.TestCase):
    def test_panel_is_valid_before_scheduler_reset_in_ideal_and_trace_modes(self):
        for case in ('normal_verify','attitude_independent'):
            with self.subTest(case=case),output_directory() as directory:
                path=CASES/(case+'.json')
                context,_=prepare_context(load_json(path),path)
                events=[]
                with patch.dict(sys.modules,synthetic_native_reset_probe(events)):
                    with self.assertRaises(InitializationReached):
                        run_runtime(context,directory)
                self.assertLess(events.index('set_panel'),events.index('initialize'))
                self.assertLess(events.index('set_panel'),events.index('panel_reset'))
                self.assertFalse((directory/'basilisk_raw_outputs.csv').exists())


class ExternalSuiteGateRegression(unittest.TestCase):
    """The fixtures deliberately imitate evidence shape; they are NOT BSK data."""
    def child(self,directory,case_name,status='passed',evidence=True):
        spec=load_json(CASES/(case_name+'.json'))
        folder=directory/case_name;folder.mkdir()
        summary=validate_external.base_summary(spec)
        summary.update(status=status,fixture_scope='SYNTHETIC SUITE CONTROL-FLOW FIXTURE; NO BASILISK EXECUTION')
        summary['input_hashes']={'model_request':file_hash(CASES/spec['model_request_path']),
            'criteria':spec['criteria_sha256']}
        summary['comparison_settings']={k:spec[k] for k in ('step_s','attitude_mode','battery_mapping')}
        summary['tool_versions'].update(basilisk='2.12.2',bsk_distribution='2.12.2')
        summary['battery_mapping']={'nominal_capacity_wh':120.}
        summary['metrics']={'basilisk':dict(generated_wh=72.,load_wh=43.,final_energy_wh=109.,
            minimum_soc_fraction=.6,unserved_wh=0.,curtailed_wh=0.),
            'bounds':dict(maximum_input_clear_power_w=200.,transition_cells=8)}
        if status=='passed' and evidence:
            native={'engine':'Basilisk SimulationBaseClass','full_runtime_executed':True,
                'module_classes':['Basilisk.simulation.eclipse.Eclipse',
                    'Basilisk.simulation.simpleSolarPanel.SimpleSolarPanel',
                    'Basilisk.simulation.simplePowerSink.SimplePowerSink',
                    'Basilisk.simulation.simpleBattery.SimpleBattery'],
                'module_update_counts':{'prescribedGeometryAndLoadOnly':2,'externalEclipse':2,
                    'externalSolarPanel':2,'externalBusLoad':2,'externalBattery':2},
                'scheduler_ticks':2,'simulation_start_ns':0,'simulation_end_ns':1000000000,
                'raw_artifacts':['basilisk_raw_outputs.csv','basilisk_geometry_load_inputs.csv'],
                'fixture_scope':'SYNTHETIC GATE INPUT; NOT A REAL RUNTIME'}
            summary['runtime_evidence']=native
            for name in native['raw_artifacts']:
                (folder/name).write_text('fixture_scope\nSYNTHETIC_CONTROL_FLOW_ONLY\n',encoding='utf8')
            write_json(folder/'basilisk_runtime_evidence.json',native)
            write_json(folder/'runtime_result.json',{'runtime_evidence':native,'rows':[],
                'tool_versions':summary['tool_versions'],'fixture_scope':'SYNTHETIC GATE INPUT'})
            summary['execution']={'returncode':0}
        summary['artifacts']=validate_external.artifact_index(folder)
        write_json(folder/'validation_summary.json',summary)
        return {'case_id':summary['case_id'],'status':status,
                'summary':(folder/'validation_summary.json').relative_to(directory).as_posix()}

    def finalize(self,directory,results):
        return validate_external.finalize_suite(load_json(CASES/'suite.json'),CASES/'suite.json',directory,results)

    def test_unrun_required_cases_cannot_be_hidden_by_one_passed_child(self):
        with output_directory() as directory:
            results=[self.child(directory,'normal_verify','not_run'),
                     self.child(directory,'capacity_shortage','not_run'),
                     self.child(directory,'eclipse_load')]
            self.assertNotEqual('passed',self.finalize(directory,results)['status'])

    def test_absent_mandatory_cases_cannot_pass(self):
        with output_directory() as directory:
            self.assertNotEqual('passed',self.finalize(directory,[self.child(directory,'eclipse_load')])['status'])

    def test_required_successes_without_convergence_groups_cannot_pass(self):
        with output_directory() as directory:
            results=[]
            for name in load_json(CASES/'suite.json')['cases']:
                stem=Path(name).stem
                child=self.child(directory,stem,load_json(CASES/name).get('expected_status','passed'))
                if stem in ('normal_step4','normal_step1'):
                    path=directory/child['summary']
                    summary=load_json(path)
                    # Keep every requested/native-success fixture intact, but
                    # place these resolutions in distinct input domains so
                    # they cannot demonstrate normal_verify convergence.
                    summary['input_hashes']['model_request']=('a' if stem=='normal_step4' else 'b')*64
                    write_json(path,summary)
                results.append(child)
            result=self.finalize(directory,results)
            self.assertTrue(result['checks']['requested_cases_complete'])
            self.assertTrue(result['checks']['required_cases']['normal_verify'])
            self.assertTrue(result['checks']['required_cases']['capacity_shortage'])
            self.assertFalse(result['checks']['required_convergence']['normal_verify'])
            self.assertTrue(result['checks']['required_convergence']['capacity_shortage'])
            self.assertNotEqual('passed',result['status'])

    def test_passed_labels_without_native_execution_evidence_cannot_pass(self):
        with output_directory() as directory:
            results=[]
            for name in load_json(CASES/'suite.json')['cases']:
                stem=Path(name).stem
                status=load_json(CASES/name).get('expected_status','passed')
                results.append(self.child(directory,stem,status,evidence=False))
            self.assertNotEqual('passed',self.finalize(directory,results)['status'])

    def test_complete_synthetic_gate_fixture_and_declared_unsupported_exceptions(self):
        with output_directory() as directory:
            results=[]
            for name in load_json(CASES/'suite.json')['cases']:
                stem=Path(name).stem
                results.append(self.child(directory,stem,load_json(CASES/name).get('expected_status','passed')))
            result=self.finalize(directory,results)
            self.assertEqual('passed',result['status'])
            self.assertGreaterEqual(len(load_json(directory/'convergence_comparison.json')),2)

    def test_not_run_is_exempt_only_for_declared_unsupported_policies(self):
        with output_directory() as directory:
            results=[]
            for name in load_json(CASES/'suite.json')['cases']:
                stem=Path(name).stem
                status='not_run' if stem=='eclipse_load' else load_json(CASES/name).get('expected_status','passed')
                results.append(self.child(directory,stem,status))
            self.assertNotEqual('passed',self.finalize(directory,results)['status'])


if __name__=='__main__':
    unittest.main()
