from pathlib import Path
import json
root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
value = json.loads((root/'model/batch_fit_benchmark/COMPLETE.json').read_text())
for r in value['records']:
    summary = {k:r[k] for k in ('status','batch_size','packing')}
    if r['status'] == 'PASS':
        summary.update(seq_per_s=r['aggregate_sequences_per_second'],
                       allocated_sum_gib=r['owned_allocated_peak_sum_gib'], reserved_sum_gib=r['owned_reserved_peak_sum_gib'],
                       bank8_reserved_plus_context_forecast_gib=r['owned_reserved_peak_sum_gib']+4.8*r['packing'],
                       forecast_three_seeds20k_cardh=r['three_seed_20k_card_hours_excluding_calibration'])
    else: summary.update(predicted_owned_gib=r.get('predicted_owned_gib'))
    print(json.dumps(summary))
