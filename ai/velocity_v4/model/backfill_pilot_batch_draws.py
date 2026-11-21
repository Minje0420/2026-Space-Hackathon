"""One explicit CPU metadata reconstruction of the two completed pilot draws.

No images, LES arrays, neural execution, actual statistical sigma or GPU RNG are
recomputed. Publish only after exact final NumPy/order/step and source-log checks.
"""
from pathlib import Path
import argparse,gc,json,math,os,sys,time
for key in ['OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS']:os.environ[key]='1'
import numpy as np
import torch

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,required=True);a=parser.parse_args()
    root=a.root.resolve()
    if root.name!='20261116_plume_wind_velocity_v4':raise ValueError('Dedicated own root required')
    sys.path.insert(0,str(root/'model'));sys.path.insert(0,str(root/'data'))
    from gpu_synthesis import sample_descriptors
    from train_velocity import batch_draw_record
    torch.set_num_threads(1);torch.set_num_interop_threads(1)
    receipt=root/'model/qualification/PILOT_BATCH_DRAWS_RECONSTRUCTION.json'
    if receipt.exists():raise FileExistsError('Preserve the existing reconstruction evidence')
    designs=['middle_anchor','forward_pairs']
    outputs={design:root/'model/pilots'/design/'BATCH_DRAWS.jsonl' for design in designs}
    if any(path.exists() for path in outputs.values()):raise FileExistsError('Preserve earlier draw logs; do not reconstruct again')
    pool=json.loads((root/'model/PILOT_SOURCE_POOL.json').read_text())
    snapshots={}
    for design in designs:
        folder=root/'model/pilots'/design
        config=json.loads((folder/'CONFIG.json').read_text())['arguments']
        complete=json.loads((folder/'COMPLETE.json').read_text())
        if (config['seed']!=7 or config['batch_size']!=16 or config['steps']!=2000 or config['schedule']!='pilot'
                or config['source_list']!='model/PILOT_SOURCE_POOL.json' or complete['optimizer_steps']!=2000):
            raise ValueError('Original pilot configuration differs')
        # This is the only explicitly requested checkpoint load for this pilot.
        ck=torch.load(folder/'last.pt',map_location='cpu',weights_only=True)
        if ck['optimizer_steps']!=2000 or ck['seed']!=7 or ck['schedule']!='pilot':raise ValueError('Original last checkpoint differs')
        random_state=ck['random_state']
        snapshots[design]={'rows':ck['training_contract']['source_rows'],
                           'sampler_numpy':random_state['sampler_numpy'],
                           'source_order':random_state['source_order'],'sampler_step':random_state['sampler_step'],
                           'checkpoint':'model/pilots/'+design+'/last.pt'}
        if random_state['sampler_step']!=2000:raise ValueError('Last optimizer and sampler exposure differ')
        del ck,random_state;gc.collect()
    first=snapshots[designs[0]]
    for design,value in snapshots.items():
        if ([row['run_id'] for row in value['rows']]!=pool['source_run_ids']
                or any(row['files']!=pool['source_bindings'][row['run_id']] for row in value['rows'])):
            raise ValueError('Checkpoint source identity/order/bindings do not match the frozen pool')
        if value['rows']!=first['rows'] or value['source_order']!=first['source_order'] or value['sampler_numpy']!=first['sampler_numpy']:
            raise ValueError('Original pilots do not have the same exact metadata stream state')
    rows=first['rows'];rng=np.random.default_rng(7)
    order=rng.permutation(len(rows)).tolist()
    if order!=first['source_order']:raise ValueError('Initial source order cannot be reproduced exactly')
    pending=root/'model/qualification/PILOT_BATCH_DRAWS_RECONSTRUCTION.pending.jsonl'
    sources_by_step={};dt_hist={str(2*k):0 for k in range(1,21)};gsd_hist={};target_count=low_count=sample_count=0
    with pending.open('x',encoding='utf-8') as stream:
        for step in range(1,2001):
            source=rows[order[((step-1)//32)%len(order)]]
            metadata=sample_descriptors(source,16,rng,training=True)
            # batch() makes precisely this one additional NumPy advance before
            # all image/background/statistical choices continue only in torch.
            rng.integers(0,2**31-1)
            value=batch_draw_record(step,metadata,recording='reconstructed_seed7_frozen_pool_metadata')
            if value['target_draw_count']!=math.ceil(16/3) or value['low_emission_count_100_200']<math.ceil(16/3):
                raise ValueError('Declared target sampling fraction cannot be reconstructed')
            for i in range(16):
                frames=value['frame_indices'][i]
                if value['dt1_s'][i]!=2*(frames[1]-frames[0]) or value['dt2_s'][i]!=2*(frames[2]-frames[1]):raise ValueError('Temporal metadata differs')
                for dt in [value['dt1_s'][i],value['dt2_s'][i]]:
                    if not 2<=dt<=40:raise ValueError('Training spacing outside declared range')
                    dt_hist[str(int(dt))]+=1
                key=str(value['gsd_m'][i]);gsd_hist[key]=gsd_hist.get(key,0)+1
            sources_by_step[step]=source['run_id'];sample_count+=value['sample_count']
            target_count+=value['target_draw_count'];low_count+=value['low_emission_count_100_200']
            stream.write(json.dumps(value,separators=(',',':'),allow_nan=False)+'\n')
    final_state=rng.bit_generator.state
    validations={}
    for design,value in snapshots.items():
        if final_state!=value['sampler_numpy'] or order!=value['source_order'] or value['sampler_step']!=2000:
            raise ValueError('Exact final sampler NumPy/order/step verification failed: '+design)
        logged=[]
        for line in (root/'model/pilots'/design/'train.log.jsonl').read_text().splitlines():
            record=json.loads(line)
            if 'source' in record:
                if record['source']!=sources_by_step[record['step']]:raise ValueError('Observed source prefix differs at '+design+' step '+str(record['step']))
                logged.append(record['step'])
        if logged!=[1,*range(25,2001,25)]:raise ValueError('Original observed source-prefix log coverage differs')
        validations[design]={'checkpoint':value['checkpoint'],'checkpoint_loaded_once_weights_only_CPU':True,
                            'exact_end_sampler_numpy_state':True,'exact_source_order':True,'exact_sampler_step':2000,
                            'observed_source_log_records_matched':len(logged),'output':str(outputs[design].relative_to(root))}
    # No public draw file is created until both original pilot checkpoints and
    # their observed source logs have agreed with the reconstruction exactly.
    pending.replace(outputs[designs[0]])
    with outputs[designs[1]].open('xb') as stream:stream.write(outputs[designs[0]].read_bytes())
    result={'schema':'plume_wind_pilot_batch_draw_reconstruction_v1','created_unix':time.time(),'passed':True,
            'recording':'reconstructed_seed7_frozen_pool_metadata','observed_at_training_time':False,
            'scope':'Temporal/geometry/emission metadata only; no images, LES payloads, neural predictions, actual statistical sigma or torch noise choices reconstructed',
            'seed':7,'frozen_source_pool':'model/PILOT_SOURCE_POOL.json','ordered_tracers':pool['source_run_ids'],
            'steps_per_pilot':2000,'batch_size':16,'samples_per_pilot':sample_count,
            'target_draw_samples_per_pilot':target_count,'target_draw_fraction':target_count/sample_count,
            'actual_Q100_200_samples_per_pilot':low_count,'actual_Q100_200_fraction':low_count/sample_count,
            'spacing_seconds_histogram_both_pairs_per_pilot':dt_hist,'gsd_m_histogram_per_pilot':gsd_hist,
            'numpy_noise_seed_advances_per_batch':1,'exact_validation':validations,
            'original_COMPLETE_checkpoints_weights_and_choice_unchanged':True,'processes_signalled':[],
            'new_neural_calls_GPU_or_image_computations':0}
    with receipt.open('x',encoding='utf-8') as stream:json.dump(result,stream,indent=2);stream.write('\n')
    print(json.dumps(result))

if __name__=='__main__':main()
