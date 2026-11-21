from pathlib import Path
import json,time
R=Path(__file__).resolve().parent
text=(R/'FINAL_STATE_KO.md').read_text(encoding='utf-8')+'\n'
(R/'CURRENT_STATE.md').write_text(text,encoding='utf-8')
p=R.parent/'CURRENT_STATE.md';p.write_text(text+p.read_text(encoding='utf-8-sig'),encoding='utf-8')
proof=json.loads((R/'RETURN_VERIFIED.json').read_text())
ready=json.loads((R/'HOOK_READINESS.json').read_text())
(R/'COMPLETE.json').write_text(json.dumps({'time_unix':time.time(),'existing_velocity_sources_complete':True,'cal_sources':3,'cal_sets':12,'reporting_sets':82,'return_verified':proof['hashes_passed'],'new_model_hook_readiness':ready,'new_model_calibration_executed':False,'main_and_mass_v1_modified':False,'storage_guard_running':True,'whole_v4_goal_complete':False},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
