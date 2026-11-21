from pathlib import Path
import subprocess
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
P=R.parent/'20261114_plume_wind_les/.venv/bin/python'
raise SystemExit(subprocess.call([str(P),'-B',str(R/'model/backfill_pilot_batch_draws.py'),'--root',str(R)],cwd=R))
