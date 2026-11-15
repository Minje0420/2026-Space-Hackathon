from pathlib import Path
from copy import deepcopy
import json,shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_completion_adapters as ad

class AdapterTests(unittest.TestCase):
    def setUp(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents]if p.name=='20261115_orbit_constellation_search');self.sandbox=actual/'control/completion_adapter_unit_sandboxes'/uuid.uuid4().hex;self.root=self.sandbox/actual.name;self.root.mkdir(parents=True)
    def tearDown(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents]if p.name=='20261115_orbit_constellation_search');target=self.sandbox.resolve();self.assertTrue(target.is_relative_to(actual.resolve()));shutil.rmtree(target)
    def put(self,name,value):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value),encoding='utf8');return {'path':name,'sha256':ad.sha(p)}
    def fixture(self,failed_guard=False):
        cases=[];records=[]
        for index,(area,flux)in enumerate((a,f)for a in [.15,.25,.5]for f in [100,150,200]):
            summary=self.put(f'stage3/test/m{index}/MAINTENANCE_COMPLETED.json',{'status':'failed'if failed_guard else'passed','execution_status':'passed'})
            cases.append({'area_m2':area,'flux_sfu':flux,'summary_path':summary['path'],'summary_sha256':summary['sha256']})
            detail=self.put(f'control/audit{index}.json',{'status':'passed','summary_path':summary['path'],'summary_sha256':summary['sha256'],'actual_GMAT_executions':1,'raw_output_byte_checks':1,'executions':[{'path':f'stage3/test/m{index}/CASE_COMPLETED.json','sha256':'a'*64,'run_id':'synthetic'}]})
            records.append(dict(detail,kind='maintenance',status='passed',actual_executions=1,raw_checks=1))
        coast=[]
        for index,(area,flux,sid)in enumerate((a,f,s)for a in [.15,.25,.5]for f in [100,150,200]for s in ['sat-A','sat-B','sat-C']):
            path=f'stage3/test/coast{index}';coast.append({'area_m2':area,'flux_sfu':flux,'satellite_id':sid,'case_id':path})
            records.append({'kind':'coast','status':'passed','case_path':path+'/CASE_COMPLETED.json','case_sha256':'b'*64,'run_id':'synthetic','actual_executions':1,'raw_checks':1})
        config={};config['maintenance_summary']=self.put('stage3/test/MAINTENANCE_FULL_GRID_SUMMARY.json',{'status':'failed'if failed_guard else'passed','execution_status':'passed','days':365,'actual_completed_force_scenarios':9,'cases':cases})
        config['coast_summary']=self.put('stage3/test/COAST_FULL_GRID_SUMMARY.json',{'status':'passed','actual_complete_satellite_cases':27,'cases':coast,'all9_25year_guard_passed':not failed_guard,'all9_5year_benchmark_passed':False})
        config['server_raw_audit']=self.put('control/actual_audit.json',{'status':'passed','read_only_audit':True,'actual_propagation_reruns':0,'initial242_source_files_unchanged':True,'maintenance_scenarios':9,'logical_EOL_satellite_cases':27,'actual_EOL_GMAT_executions':27,'actual_GMAT_executions_checked':36,'raw_byte_checks':36,'records':records})
        original=self.put('control/transport_metadata.json',{'unit_only':True})
        config['return_manifest']=self.put('control/raw_manifest.json',{'status':'passed','files':[dict(original,bytes=10)]})
        config['return_receipt']=self.put('control/return_receipt.json',{'status':'passed','different_existing_files_overwritten':0,'manifest_sha256':config['return_manifest']['sha256'],'individually_verified_files':1,'source_actual_exec_audit':36,'source_raw_byte_audit':36})
        return config
    def test_unmet_guard_is_not_incomplete_actual_execution(self):
        cfg=self.fixture(True);result=ad.stage3_receipts(self.root,cfg,self.root/'adapters');maintenance=json.loads((self.root/result['receipts']['maintenance']['path']).read_text());self.assertEqual(maintenance['status'],'passed');self.assertEqual(maintenance['scientific_guard_status'],'failed');self.assertEqual(maintenance['actual_days_per_scenario'],365)
    def test_adapter_preserves_raw_requirements_without_faking_presence(self):
        cfg=self.fixture();result=ad.stage3_receipts(self.root,cfg,self.root/'adapters');d=json.loads((self.root/result['receipts']['coast']['path']).read_text());self.assertTrue(any(r['original_path'].endswith('/CASE_COMPLETED.json')for r in d['artifacts']));self.assertIn('no archived path is asserted extracted',d['current_raw_storage_validation'])
    def test_missing_actual_scenario_is_rejected(self):
        cfg=self.fixture();p=self.root/cfg['server_raw_audit']['path'];d=json.loads(p.read_text());d['records'].pop(0);cfg['server_raw_audit']=self.put(cfg['server_raw_audit']['path'],d)
        with self.assertRaises(ValueError):ad.stage3_receipts(self.root,cfg,self.root/'adapters')
    def test_returned_manifest_lineage_mismatch_is_rejected(self):
        cfg=self.fixture();d=json.loads((self.root/cfg['return_manifest']['path']).read_text());d['extra']='changed';cfg['return_manifest']=self.put(cfg['return_manifest']['path'],d)
        with self.assertRaises(ValueError):ad.stage3_receipts(self.root,cfg,self.root/'adapters')
if __name__=='__main__':unittest.main()
