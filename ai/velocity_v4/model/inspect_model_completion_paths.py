from pathlib import Path
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
for pattern in ['**/COMPLETE.json','**/best.pt']:
    print(pattern,[str(p.relative_to(R)) for p in (R/'model').glob(pattern)])
