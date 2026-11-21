"""Give preserved source versions a .py suffix for the text-only return packer."""
from pathlib import Path
import json
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
record=json.loads((R/'model/qualification/CAL2_GROUP_REPORTING_DEPLOYED.json').read_text())
for name,relative in record['source_backups'].items():
    source=R/relative
    stamp=source.name.rsplit('_',1)[1]
    target=source.parent/(Path(name).stem+'_before_cal2_groups_'+stamp+'.py')
    with target.open('xb') as stream:stream.write(source.read_bytes())
    print(str(target.relative_to(R)))
