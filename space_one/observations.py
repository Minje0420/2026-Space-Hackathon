"""Join real image inputs to scheduled observations without inventing images."""
from pathlib import Path
from .common import IntegrationError, require, read, finite, sha256

def validate_triplet_file(path):
    import numpy as np
    with np.load(path,allow_pickle=False) as data:
        require(set(data.files)=={'maps'},'MAP_FORMAT','관측 maps 배열만 받습니다. clean·정답·참영역은 받지 않습니다.')
        maps=data['maps']
        require(maps.shape==(3,128,128) and np.issubdtype(maps.dtype,np.floating) and bool(np.isfinite(maps).all()),
                'MAP_FORMAT','정밀 관측에는 유한한 실수 3x128x128 지도가 필요합니다. 한 장을 복제하지 않습니다.')
        return maps

def bind_observations(schedule,manifest_path,*,check_arrays=True):
    manifest_path=Path(manifest_path).resolve()
    manifest=read(manifest_path)
    require(manifest.get('schema')=='space_one_observations_v1','SCHEMA_MISMATCH','관측 manifest 규격이 다릅니다.')
    require(manifest.get('units')=='ppm*m','UNIT_MISMATCH','지도 단위는 signed ppm*m이어야 합니다.')
    by_id={row['observation_id']:row for row in schedule}
    require(len(by_id)==len(schedule),'DUPLICATE_ID','일정에 중복 observation_id가 있습니다.')
    used=set(); bound=[]
    for item in manifest.get('observations',[]):
        oid=item['observation_id']
        require(oid not in used,'DUPLICATE_ID',f'중복 관측: {oid}')
        used.add(oid)
        require(oid in by_id,'OBSERVATION_MISMATCH',f'일정에 없는 관측: {oid}')
        row=by_id[oid]
        for key in ('satellite_id','facility_id','window_id'):
            require(item.get(key)==row.get(key),'OBSERVATION_MISMATCH',f'{oid}: {key} 불일치')
        require(item.get('mode')==row['mode'],'MODE_MISMATCH',f'{oid}: 촬영 모드 불일치')
        times=[finite(t,'frame_times_s') for t in item.get('frame_times_s',[])]
        expected=3 if row['mode']=='quantification' else 1
        require(len(times)==expected,'FRAME_COUNT',f'{oid}: {expected}장이 필요합니다.')
        require(all(a<b for a,b in zip(times,times[1:])),'FRAME_TIMING','촬영 시각은 증가해야 합니다.')
        start,end=float(row['start_s']),float(row['end_s'])
        require(all(start<=t<end for t in times),'FRAME_TIMING',f'{oid}: 촬영 시각이 일정 밖에 있습니다.')
        gsd=finite(item['gsd_m'],'gsd_m'); require(gsd>0,'BAD_GEOMETRY','gsd_m은 양수여야 합니다.')
        source=item['source_rc']
        require(len(source)==2 and all(0<=finite(v,'source_rc')<128 for v in source),'BAD_GEOMETRY','source_rc은 128x128 관심영역 내부여야 합니다.')
        path=(manifest_path.parent/item['maps_path']).resolve()
        require(path.is_file(),'INPUT_MISSING',f'관측 입력이 없습니다: {path}')
        require(isinstance(item.get('sha256'),str) and sha256(path)==item['sha256'],'INPUT_HASH_MISMATCH',f'{oid}: 지도 해시 불일치')
        require(item.get('source_kind') in ('measured','synthetic'),'EVIDENCE_MISSING','measured 또는 synthetic 출처를 명시하세요.')
        if expected==3:
            require(item.get('registered') is True,'REGISTRATION_REQUIRED','세 농도 지도의 지상 정합 완료가 명시되어야 합니다.')
            if check_arrays:validate_triplet_file(path)
        bound.append(dict(item,maps_path=str(path),frame_times_s=times))
    require(bound,'INPUT_MISSING','관측 입력이 없습니다.')
    return bound
