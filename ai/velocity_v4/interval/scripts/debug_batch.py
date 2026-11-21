import sys,json,time
from pathlib import Path
import numpy as np
root=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');base=root/'interval'
sys.path.insert(0,str(base/'scripts'))
from gpu_interval import initialize,BatchEngine,job_event
import score_interval as original
import torch
initialize('cuda');job_event(root,'start','batch_debug_'+str(__import__('os').getpid()))
try:
 cap=base/'capsules/selected_cc501528b6bb9755';api=original.load_module(cap/'portable_capsule.py')
 v=api.verify_capsule(cap,'4c79525de2c0110a60dae7317c8f1d670bc305c3087499a08d0729baa33c774b');models=api.load_models(v,'cuda')
 engine=BatchEngine(root,methods=['sealed_target','sealed_general'])
 rows=[json.loads(x)for x in(base/'sets/les_dtA_val_rb_base_i02/metadata.jsonl').read_text().splitlines()][:8]
 arrays=np.load(base/'sets/les_dtA_val_rb_base_i02/noisy.npy',mmap_mode='r')
 frames=torch.tensor(np.array(arrays[:8],copy=True),device='cuda');index=2;row=rows[index]
 source=torch.tensor([[r['source_row'],r['source_col']]for r in rows],device='cuda',dtype=torch.float64)
 gsd=torch.tensor([r['gsd_m']for r in rows],device='cuda',dtype=torch.float64);times=torch.tensor([r['frame_times_s']for r in rows],device='cuda',dtype=torch.float64)
 with torch.inference_mode():
  value,detected,trace,vels=api.predict_case(v,models,np.asarray(arrays[index]),original.known(row),'cuda')
  prob=engine.detector(frames);gate,det=engine.mass.build_gate(prob,source,engine.gate_params)
  gated=frames*gate[:,None];flowframes=engine.denoise(gated,'flow_denoiser',gate>0);fields=engine.raft(flowframes,'flow')
  gate_original=torch.tensor(trace['gate'][None],device='cuda');flow_original=torch.tensor(trace['flow_input'][None],device='cuda')
  field_original=torch.stack([torch.tensor(trace[k],device='cuda')for k in('forward_0','backward_0','forward_1','backward_1')])[None]
  vel_from_original=engine.flow_velocity(frames[index:index+1],flow_original,gate_original,field_original,gsd[index:index+1],times[index:index+1],'denoised','median','strict')
  enginevel=engine.flow_velocity(frames,flowframes,gate,fields,gsd,times,'denoised','median','strict')
  z,valid=engine.confidence(frames[index:index+1],flow_original,gate_original,'denoised')
  exact_gate_frames=frames[index:index+1]*gate_original[:,None]
  exactgate_dn=engine.denoise(exact_gate_frames,'flow_denoiser',gate_original>0)
  exact_dn_fields=engine.raft(flow_original,'flow')
  from plume_wind import nets
  original_gated=np.asarray(arrays[index])*trace['gate'][None]
  snp=nets.frame_scale(original_gated);sx=engine.scale(exact_gate_frames)
  sx32=torch.quantile(exact_gate_frames.abs().flatten(1),.999,dim=1)
  xnp=original_gated/snp;xt=exact_gate_frames/sx[:,None,None,None]
  x64=(exact_gate_frames.double()/sx[:,None,None,None].double()).float()
  exactinput=torch.tensor(xnp[None],device='cuda')
  noisepred=engine.models['flow_denoiser'](exactinput)
  exactinput_dn=((exactinput-noisepred)[0].cpu().numpy()*snp)
  exactinput_gpumul=(exactinput-noisepred)*sx[:,None,None,None]
  report={'index':index,'original_estimate':value,'original_velocity':vels['median|strict'],'GPU_velocity_on_original_arrays':vel_from_original.cpu().tolist(),
   'GPU_velocity':enginevel[index].cpu().tolist(),'prob_maxdiff':float((prob[index]-torch.tensor(trace['probabilities'],device='cuda')).abs().max()),
   'gate_maxdiff':float((gate[index]-gate_original[0]).abs().max()),'gate_unequal_pixels':int((gate[index]!=gate_original[0]).sum()),
   'flowframes_maxdiff':float((flowframes[index]-flow_original[0]).abs().max()),
   'DN_same_gate_maxdiff':float((exactgate_dn-flow_original).abs().max()),
   'flow_same_DN_maxdiff':float((exact_dn_fields-field_original).abs().max()),
   'flow_total_maxdiff':float((fields[index]-field_original[0]).abs().max()),
   'confidence_z_on_original_maxdiff':float((z-torch.tensor(trace['confidence_z'][None],device='cuda')).abs().nan_to_num().max()),
   'numpy_scale':snp,'GPU_scale':float(sx[0]),'GPU_scale_float32_quantile':float(sx32[0]),'numpy_normal_dtype':str(xnp.dtype),
   'normalization_maxdiff':float((xt-exactinput).abs().max()),'normalization_double_maxdiff':float((x64-exactinput).abs().max()),
   'DN_exact_input_CPUmul_maxdiff':float(np.max(np.abs(exactinput_dn-trace['flow_input']))),
   'DN_exact_input_GPUmul_maxdiff':float((exactinput_gpumul-flow_original).abs().max())}
  print(json.dumps(report,indent=2))
  (base/'qualification300/BATCH_NUMERICAL_DIAGNOSIS_v3.json').write_text(json.dumps(report,indent=2))
finally:job_event(root,'end','batch_debug_'+str(__import__('os').getpid()))
