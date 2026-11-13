"""Traceable PALM scalar -> column ppm*m -> contract 1.1.0 input conversion.

PALM 25.04 documents s in kg m-3 OR ppm. Units and every axis must therefore
be mapped explicitly. A passive dilute scalar is a methane transport proxy,
not a reactive chemistry or radiative-transfer calculation. No model is run
here, and no analytic field is accepted as an external PALM result.
"""
from __future__ import annotations

from copy import deepcopy
import importlib.util
import math
import os
from pathlib import Path
import random
from typing import Any

from _interface.errors import InterfaceError
from _interface.grid_geometry import validate_grid_geometry
from _interface.runtime import write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json

ROOT = Path(__file__).resolve().parents[2]
R_UNIVERSAL = 8.31446261815324  # J mol-1 K-1, fixed SI value


class SourceUnavailable(RuntimeError):
    """An external source or its optional reader could not be accessed."""


def _finite(value, name, positive=False):
    if not isinstance(value, (int,float)) or isinstance(value,bool) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if positive and value <= 0:
        raise ValueError(f"{name} must be positive")
    return float(value)


def _profile(value, n, name, positive=False):
    values=value if isinstance(value,list) else [value]*n
    if len(values)!=n:
        raise ValueError(f"{name} profile must match selected vertical cells")
    return [_finite(v,name,positive) for v in values]


def scalar_to_ppm(values, units, conversion):
    """Convert layer scalar enhancement to ppm, retaining nulls.

    kg m-3 -> ppm = delta_rho_ch4/rho_air * M_air/M_ch4 * 1e6.
    rho_air may be explicit (kg m-3), or calculated from explicit P,T,M_air:
    rho_air = P*M_air/(R*T). Values are layer cell means, not point samples.
    """
    n=len(values)
    if units == "ppm":
        return [None if v is None else _finite(v,"scalar ppm") for v in values]
    if units not in ("kg m-3","kg/m3","kg m^-3"):
        raise ValueError("Units must explicitly be ppm or kg m-3; arbitrary scalar units cannot become CH4")
    mair=_finite(conversion.get("molar_mass_air_kg_mol"),"molar_mass_air_kg_mol",True)
    mch4=_finite(conversion.get("molar_mass_ch4_kg_mol"),"molar_mass_ch4_kg_mol",True)
    if "air_density_kg_m3" in conversion:
        density=_profile(conversion["air_density_kg_m3"],n,"air_density_kg_m3",True)
    else:
        pressure=_profile(conversion.get("pressure_pa"),n,"pressure_pa",True)
        temperature=_profile(conversion.get("temperature_k"),n,"temperature_k",True)
        density=[p*mair/(R_UNIVERSAL*t) for p,t in zip(pressure,temperature)]
    return [None if v is None else _finite(v,"mass scalar")/rho*mair/mch4*1e6
            for v,rho in zip(values,density)]


def integrate_column(values, z_edges_m, units="ppm", conversion=None, background=0.0):
    """Cell-mean integral sum(delta_chi_ppm * dz_m), strict missing coverage.

    A missing layer makes the entire column null: no incomplete-column estimate
    or zero substitution. Height bounds must be explicit, increasing and cover
    exactly these layers; no bounds are inferred from centre coordinates.
    """
    if len(z_edges_m)!=len(values)+1 or not values:
        raise ValueError("Explicit vertical cell edges must have n_layers+1 entries")
    edges=[_finite(z,"z_edges_m") for z in z_edges_m]
    if any(b<=a for a,b in zip(edges,edges[1:])):
        raise ValueError("Vertical bounds must strictly increase in metres")
    baseline=_profile(background,len(values),"background scalar")
    delta=[None if v is None else _finite(v,"scalar")-b for v,b in zip(values,baseline)]
    ppm=scalar_to_ppm(delta,units,conversion or {})
    if any(v is None for v in ppm):
        return None
    value=math.fsum(v*(b-a) for v,a,b in zip(ppm,edges,edges[1:]))
    return _finite(value,"column enhancement ppm*m")


def coarsen_mean(grid, row_factor, column_factor):
    """Conservative complete-block area means; missing cells retain null blocks."""
    for name,n in (("row_factor",row_factor),("column_factor",column_factor)):
        if not isinstance(n,int) or isinstance(n,bool) or n<1:
            raise ValueError(f"{name} must be a positive integer")
    rows=len(grid)
    columns=len(grid[0]) if rows else 0
    if not rows or not columns or any(len(row)!=columns for row in grid):
        raise ValueError("Grid must be a nonempty rectangle")
    if rows%row_factor or columns%column_factor:
        raise ValueError("Coarsening factors must divide complete native ROI; no rows/columns are dropped")
    result=[]
    for r in range(0,rows,row_factor):
        line=[]
        for c in range(0,columns,column_factor):
            block=[grid[rr][cc] for rr in range(r,r+row_factor) for cc in range(c,c+column_factor)]
            line.append(None if any(v is None for v in block) else math.fsum(block)/len(block))
        result.append(line)
    return result


def _path(directory, relative):
    if not relative:
        raise SourceUnavailable("No verified external PALM source was provided")
    return (Path(directory)/relative).resolve()


def _verified_file(directory, reference):
    path=_path(directory,reference.get("path"))
    if not path.is_file():
        raise SourceUnavailable(f"External source file is unavailable: {path}")
    expected=reference.get("sha256")
    if not expected or file_hash(path)!=expected:
        raise ValueError(f"Missing or mismatched source sha256: {path.name}")
    return path


def _verify_provenance(case, request_dir):
    reference=case.get("source",{})
    path=_verified_file(request_dir,reference)
    manifest_path=_path(request_dir,reference.get("provenance_manifest"))
    if not manifest_path.is_file():
        raise SourceUnavailable("External PALM provenance manifest is missing")
    manifest=load_json(manifest_path)
    if manifest.get("model")!="PALM" or manifest.get("data_origin")!="external_simulation":
        raise ValueError("Only externally executed PALM data are accepted; conversion_oracle is not PALM evidence")
    for key in ("version","source_url","simulation"):
        if not manifest.get(key):
            raise ValueError(f"PALM provenance requires {key}")
    if not manifest["source_url"].startswith("https://"):
        raise ValueError("Record original external source with an HTTPS URL")
    simulation=manifest["simulation"]
    for key in ("case_id","emission","wind","turbulence","boundary_conditions","time_s","native_grid"):
        if key not in simulation or simulation[key] is None or simulation[key] == "":
            raise ValueError(f"Simulation provenance requires {key}; unknown conditions cannot be filled with assumptions")
    _native_grid_specification(simulation["native_grid"])
    config=_verified_file(manifest_path.parent,manifest.get("config_file",{}))
    original=_verified_file(manifest_path.parent,manifest.get("original_file",{}))
    with original.open("rb") as f:
        signature=f.read(8)
    if not (signature.startswith(b"CDF") or signature==b"\x89HDF\r\n\x1a\n"):
        raise ValueError("Original PALM output must be a NetCDF/HDF container, not a homemade JSON field")
    if reference.get("format")=="palm_netcdf" and path!=original:
        raise ValueError("Native source must match original_file in provenance manifest")
    return path,original,manifest,config


DEFAULT_READ_LIMITS = {"max_cells": 1_000_000, "max_bytes": 128 * 1024 * 1024}


def _read_limits(mapping):
    limits=mapping.get("read_limits",{})
    if not isinstance(limits,dict) or set(limits)-set(DEFAULT_READ_LIMITS):
        raise ValueError("read_limits accepts only max_cells and max_bytes")
    result={**DEFAULT_READ_LIMITS,**limits}
    if any(not isinstance(n,int) or isinstance(n,bool) or n<1 for n in result.values()):
        raise ValueError("Native read limits must be positive integers")
    return result


def _read_plan(tracer,mapping,native_grid=None):
    """Reject oversized reads using metadata only, before any .values access.

    roi contains native-index half-open [start,stop] z/y/x ranges. Defaults
    select complete axes. max_bytes is a conservative working estimate for the
    decoded cube, Python floats/lists and 2D conversion footprint, not an RSS
    guarantee or a limit on the compressed file size. Explicit larger limits
    are allowed; there is no automatic retry that bypasses the guard.
    """
    dims=mapping["dimensions"]
    shape=[int(tracer.sizes[dims[axis]]) for axis in ("z","y","x")]
    if any(n<1 for n in shape):
        raise ValueError("Native spatial/vertical dimensions must be positive")
    if native_grid is not None:
        expected=_native_grid_specification(native_grid)
        if expected["shape_zyx"]!=shape:
            raise ValueError("Native tracer dimensions differ from provenance before loading")
        supplied=mapping.get("z_edges_m")
        if (not isinstance(supplied,list) or len(supplied)!=len(expected["z_edges_m"]) or
                any(not math.isclose(_finite(a,"mapped z edge"),b,rel_tol=0,abs_tol=1e-6)
                    for a,b in zip(supplied,expected["z_edges_m"]))):
            raise ValueError("Mapped vertical bounds differ from provenance before loading")
    roi=mapping.get("roi",{})
    if not isinstance(roi,dict) or set(roi)-{"z","y","x"}:
        raise ValueError("roi accepts only native-index z, y and x ranges")
    ranges=[]
    for axis,size in zip(("z","y","x"),shape):
        interval=roi.get(axis,[0,size])
        if (not isinstance(interval,list) or len(interval)!=2 or
                any(not isinstance(v,int) or isinstance(v,bool) for v in interval) or
                not 0<=interval[0]<interval[1]<=size):
            raise ValueError(f"roi.{axis} must be a nonempty in-range [start,stop] integer interval")
        ranges.append(list(interval))
    selected=[stop-start for start,stop in ranges]
    dtype=tracer.dtype
    if dtype.kind not in ("i","u","f") or not isinstance(dtype.itemsize,int) or dtype.itemsize<1:
        raise ValueError("Native tracer dtype must be fixed-size real numeric data")
    cells=math.prod(selected)
    # Account for the decoded numeric array, Python scalar/list expansion and
    # downstream 2D column/row dictionaries; avoid a full intermediary tolist.
    estimated_bytes=(cells*(max(dtype.itemsize,8)+64) + selected[1]*selected[2]*256
                     + sum(selected)*64)
    limits=_read_limits(mapping)
    if cells>limits["max_cells"]:
        raise ValueError(f"Native selection has {cells} cells, exceeding max_cells={limits['max_cells']}; select an explicit ROI")
    if estimated_bytes>limits["max_bytes"]:
        raise ValueError(f"Native selection estimated working bytes {estimated_bytes} exceed max_bytes={limits['max_bytes']}; select an explicit ROI")
    return dict(source_shape_zyx=shape,selected_shape_zyx=selected,selection_zyx=ranges,
        selected_cells=cells,native_dtype=str(dtype),native_dtype_itemsize=dtype.itemsize,
        estimated_working_bytes=estimated_bytes,limits=limits)


def _load_netcdf(path,mapping,native_grid=None):
    if importlib.util.find_spec("xarray") is None:
        raise SourceUnavailable("Optional xarray and a NetCDF backend are required for native PALM output")
    import xarray as xr
    variable=mapping.get("tracer_variable")
    dims=mapping.get("dimensions",{})
    if set(dims)!={"time","z","y","x"}:
        raise ValueError("Declare native time/z/y/x dimension names explicitly")
    try:
        # Prevent xarray from eagerly reading complete coordinate indexes while
        # opening a large file. The pinned external xarray supports this flag.
        dataset=xr.open_dataset(path,decode_times=False,mask_and_scale=True,
                                create_default_indexes=False,cache=False)
    except (ImportError,ModuleNotFoundError,ValueError) as exc:
        raise SourceUnavailable(f"PALM NetCDF reader unavailable: {exc}") from exc
    with dataset as ds:
        model_description=" ".join(str(ds.attrs.get(key,"")) for key in ("title","source","model","history"))
        if "PALM" not in model_description.upper():
            raise ValueError("Native container does not identify a PALM output in its global metadata")
        tracer=ds[variable]
        if set(tracer.dims)!=set(dims.values()):
            raise ValueError("Tracer must have exactly the declared time/z/y/x axes; staggered/squeezed axes require explicit export")
        index=mapping.get("time_index")
        if not isinstance(index,int) or isinstance(index,bool) or not 0<=index<tracer.sizes[dims["time"]]:
            raise ValueError("Select a valid explicit native time index")
        plan=_read_plan(tracer,mapping,native_grid)
        ranges=plan["selection_zyx"]
        selectors={dims["time"]:index,**{dims[axis]:slice(start,stop)
                    for axis,(start,stop) in zip(("z","y","x"),ranges)}}
        field=tracer.isel(selectors).transpose(dims["z"],dims["y"],dims["x"])
        units=str(tracer.attrs.get("units",""))
        if units!=mapping.get("units"):
            raise ValueError("Declared units differ from native variable units")
        for coord,axis in ((mapping["x_coordinate"],"x"),(mapping["y_coordinate"],"y")):
            if ds[coord].attrs.get("units")!="m" or tuple(ds[coord].dims)!=(dims[axis],):
                raise ValueError("Horizontal coordinates must explicitly use metres")
        time=ds[dims["time"]]
        if time.attrs.get("units") not in ("s","seconds","second") or tuple(time.dims)!=(dims["time"],):
            raise ValueError("Native time coordinate must explicitly use simulation seconds, not an unknown clock")
        z=ds[dims["z"]]
        bounds=mapping["z_edges_m"]
        if (z.attrs.get("units")!="m" or tuple(z.dims)!=(dims["z"],)
                or len(bounds)!=plan["source_shape_zyx"][0]+1):
            raise ValueError("Mapped vertical centres/bounds must use metres and describe the same layers")
        zstart,zstop=ranges[0]
        selected_bounds=bounds[zstart:zstop+1]
        selected_z=z.isel({dims["z"]:slice(zstart,zstop)}).values.tolist()
        if any(not a<=float(v)<=b for a,v,b in zip(selected_bounds,selected_z,selected_bounds[1:])):
            raise ValueError("Native vertical centres fall outside declared layer bounds")
        coordinates=[]
        for axis,coordinate,interval,size in (("x",mapping["x_coordinate"],ranges[2],plan["source_shape_zyx"][2]),
                                                ("y",mapping["y_coordinate"],ranges[1],plan["source_shape_zyx"][1])):
            start,stop=interval
            values=ds[coordinate].isel({dims[axis]:slice(start,stop)}).values.tolist()
            if len(values)>=2:
                spacing=_spacing(values,axis+"_m")
            else:
                # A one-cell ROI still needs the native spacing. Read at most
                # two adjacent coordinate values, never the complete axis.
                if size<2:
                    raise ValueError("Native horizontal axes need two centres to establish metre spacing")
                neighbor=max(0,min(start,size-2))
                sample=ds[coordinate].isel({dims[axis]:slice(neighbor,neighbor+2)}).values.tolist()
                spacing=_spacing(sample,axis+"_m")
            coordinates.append((values,spacing))
        if native_grid is not None:
            for key,actual in (("dx_m",abs(coordinates[0][1])),("dy_m",abs(coordinates[1][1]))):
                if not math.isclose(native_grid[key],actual,rel_tol=0,abs_tol=1e-6):
                    raise ValueError(f"Native {key} differs from provenance before loading the tracer cube")
        # Every dimension/limit/unit/coordinate check above precedes loading
        # the selected scalar cube. No full-source .values access occurs.
        raw=field.values
        data=[[[None if not math.isfinite(float(v)) else float(v) for v in row] for row in level] for level in raw]
        native_version=None
        for attribute in ("palm_version","model_version","version"):
            if ds.attrs.get(attribute) is not None:
                native_version=str(ds.attrs[attribute]).strip()
                break
        return dict(tracer=data,units=units,x_m=coordinates[0][0],y_m=coordinates[1][0],
                    z_centers_m=selected_z,native_version=native_version,
                    native_dx_m=coordinates[0][1],native_dy_m=coordinates[1][1],native_read=plan,
                    time_s=float(time.isel({dims["time"]:index}).values))


def _load(case,path,original,native_grid=None):
    mapping=case.get("mapping",{})
    if case["source"].get("format")=="palm_netcdf":
        return _load_netcdf(path,mapping,native_grid)
    if case["source"].get("format")!="normalized_palm_json":
        raise ValueError("Declare palm_netcdf or normalized_palm_json explicitly")
    if path.stat().st_size>_read_limits(mapping)["max_bytes"]:
        raise ValueError("Normalized PALM cache bytes exceed max_bytes before parsing")
    payload=load_json(path)
    if (payload.get("schema")!="palm-normalized-1" or payload.get("original_sha256")!=file_hash(original)
            or payload.get("mapping_sha256")!=canonical_hash(mapping)):
        raise ValueError("Normalized JSON must link the original native bytes and exact mapping by hash")
    # Recompute extraction rather than accepting an unverifiable hand-authored
    # JSON array bearing an actual source hash. JSON is a cache, never an oracle.
    native=_load_netcdf(original,mapping,native_grid)
    for key in ("tracer","units","x_m","y_m","time_s","z_centers_m","native_version"):
        if payload.get(key)!=native[key]:
            raise ValueError(f"Normalized cache differs from independently read native {key}")
    return native


def _spacing(coords,name):
    if not isinstance(coords,list) or len(coords)<2:
        raise ValueError(f"{name} needs at least two native cell centres")
    coords=[_finite(v,name) for v in coords]
    delta=coords[1]-coords[0]
    if delta==0 or any(not math.isclose(b-a,delta,rel_tol=1e-8,abs_tol=1e-7) for a,b in zip(coords,coords[1:])):
        raise ValueError(f"{name} must have uniform, monotonic native metre spacing")
    return delta


def _native_grid_specification(specification):
    """Validate independent expected native geometry recorded with the run."""
    if not isinstance(specification,dict):
        raise ValueError("simulation.native_grid must be an explicit geometry dictionary")
    shape=specification.get("shape_zyx")
    if (not isinstance(shape,list) or len(shape)!=3 or
            any(not isinstance(n,int) or isinstance(n,bool) or n<1 for n in shape)):
        raise ValueError("native_grid.shape_zyx must contain three positive integer sizes")
    _finite(specification.get("dx_m"),"native_grid.dx_m",True)
    _finite(specification.get("dy_m"),"native_grid.dy_m",True)
    edges=specification.get("z_edges_m")
    if not isinstance(edges,list) or len(edges)!=shape[0]+1:
        raise ValueError("native_grid.z_edges_m must describe each native vertical layer")
    edges=[_finite(v,"native_grid.z_edges_m") for v in edges]
    if any(b<=a for a,b in zip(edges,edges[1:])):
        raise ValueError("native_grid.z_edges_m must strictly increase")
    return specification


def _validate_native_provenance(manifest,payload,processing,mapping):
    """Cross-check declared source geometry/time/version against native bytes.

    Vertical interfaces are independently supplied run/configuration metadata;
    they are checked against mapped interfaces and native centre coordinates.
    Hashes and these comparisons provide traceability, not source authentication.
    """
    specification=_native_grid_specification(manifest["simulation"]["native_grid"])
    if specification["shape_zyx"]!=processing.get("source_shape_zyx",processing["native_shape_zyx"]):
        raise ValueError("Native tracer shape differs from simulation provenance")
    for key,actual_key in (("dx_m","native_dx_m"),("dy_m","native_dy_m")):
        if not math.isclose(specification[key],processing[actual_key],rel_tol=0,abs_tol=1e-6):
            raise ValueError(f"Native {key} differs from simulation provenance")
    expected=specification["z_edges_m"]
    supplied=mapping["z_edges_m"]
    if len(expected)!=len(supplied) or any(not math.isclose(a,b,rel_tol=0,abs_tol=1e-6) for a,b in zip(expected,supplied)):
        raise ValueError("Mapped vertical layer bounds differ from simulation provenance")
    selection=payload.get("native_read",{}).get("selection_zyx",[[0,specification["shape_zyx"][0]]])[0]
    lower,upper=selection
    selected_expected=expected[lower:upper+1]
    centres=payload.get("z_centers_m")
    if not isinstance(centres,list) or len(centres)!=len(selected_expected)-1:
        raise ValueError("Native vertical centre coordinates are required for provenance checks")
    if any(not a<=_finite(z,"native z centre")<=b for a,z,b in zip(selected_expected,centres,selected_expected[1:])):
        raise ValueError("Native vertical centres differ from recorded layer bounds")
    declared_time=_finite(manifest["simulation"]["time_s"],"simulation time_s")
    if not math.isclose(payload["time_s"],declared_time,rel_tol=0,abs_tol=1e-6):
        raise ValueError("Selected native time does not match simulation provenance")
    version=payload.get("native_version")
    if version is not None:
        normalize=lambda value:str(value).strip().casefold().removeprefix("v")
        if normalize(version)!=normalize(manifest["version"]):
            raise ValueError("Native PALM version differs from simulation provenance")


def _selected_case(payload,case):
    """Apply a declared native hyperslab to profiles and its UTM footprint.

    Input georeference always anchors the full native grid's north-up outer
    corner. Output origin is translated by the cropped native pixel offsets.
    Vertical edges/background/air-state profiles describe the full native z
    axis in the input and are sliced together; a vertical ROI is a partial
    column and is explicitly recorded as such in processing diagnostics.
    """
    read=payload.get("native_read")
    if read is None:
        return case
    selected=deepcopy(case)
    (zs,ze),(ys,ye),(xs,xe)=read["selection_zyx"]
    nz,ny,nx=read["source_shape_zyx"]
    mapping=selected["mapping"]
    if len(mapping["z_edges_m"])!=nz+1:
        raise ValueError("Full-source vertical bounds must accompany a native ROI")
    mapping["z_edges_m"]=mapping["z_edges_m"][zs:ze+1]
    profiles=[(mapping,"background_scalar")]
    profiles.extend((selected.get("conversion",{}),key) for key in ("air_density_kg_m3","pressure_pa","temperature_k"))
    for container,key in profiles:
        if isinstance(container.get(key),list):
            if len(container[key])!=nz:
                raise ValueError(f"{key} profile must describe the full native vertical axis before ROI selection")
            container[key]=container[key][zs:ze]
    dx,dy=payload["native_dx_m"],payload["native_dy_m"]
    north_offset=ny-ye if dy>0 else ys
    selected["georeference"]["origin_x_m"]+=xs*dx
    selected["georeference"]["origin_y_m"]-=north_offset*abs(dy)
    return selected


def convert_field(payload,case):
    """Pure conversion API; can be tested with explicitly labelled analytic oracles."""
    case=_selected_case(payload,case)
    field=payload["tracer"]
    if not field or not field[0] or not field[0][0]:
        raise ValueError("Native tracer field is empty")
    nz,ny,nx=len(field),len(field[0]),len(field[0][0])
    if any(len(level)!=ny or any(len(row)!=nx for row in level) for level in field):
        raise ValueError("Native tracer field must be rectangular z/y/x")
    dx=(_spacing(payload["x_m"],"x_m") if len(payload["x_m"])>=2
        else _finite(payload.get("native_dx_m"),"native_dx_m"))
    dy=(_spacing(payload["y_m"],"y_m") if len(payload["y_m"])>=2
        else _finite(payload.get("native_dy_m"),"native_dy_m"))
    if len(payload["x_m"])!=nx or len(payload["y_m"])!=ny or dx<=0:
        raise ValueError("Native x must increase east and coordinate lengths must match field")
    mapping=case["mapping"]
    expected_y="north" if dy>0 else "south"
    if mapping.get("y_increases_toward")!=expected_y or mapping.get("x_increases_toward")!="east":
        raise ValueError("Explicit native axis directions disagree with coordinates")
    georef=case["georeference"]
    if georef.get("rotation_deg")!=0 or georef.get("transform")!="declared_utm_translation":
        raise ValueError("Only an explicitly anchored unrotated UTM translation is supported; no CRS relabelling")
    if not georef.get("anchor_source"):
        raise ValueError("Record the independent native-local to UTM anchor source")
    factors=case.get("coarsening",{})
    rf,cf=factors.get("row_factor",1),factors.get("column_factor",1)
    if not math.isclose(abs(dy)*rf,dx*cf,rel_tol=1e-8):
        raise ValueError("Coarsened grid must have square metre pixels")
    column=[]
    for y in range(ny):
        column.append([integrate_column([field[z][y][x] for z in range(nz)],mapping["z_edges_m"],
            payload["units"],case.get("conversion",{}),mapping.get("background_scalar",0.0)) for x in range(nx)])
    if dy>0:
        column.reverse()  # PALM y north -> contract row south, preserving spatial positions.
    column=coarsen_mean(column,rf,cf)
    rows,cols=len(column),len(column[0])
    metadata=dict(scene_id=case.get("scene_id",case["case_id"]),facility_id=case.get("facility_id","palm-external-facility"),
        observation_id=case.get("observation_id","palm-"+case["case_id"]),rows=rows,columns=cols,pixel_size_m=dx*cf,
        crs=georef["crs"],origin_x_m=_finite(georef["origin_x_m"],"origin_x_m"),
        origin_y_m=_finite(georef["origin_y_m"],"origin_y_m"),source_kind="synthetic",
        description="External PALM LES passive dilute methane transport proxy; no radiative transfer, sensor resolution or release-detection claim.",
        grid_layout="north_up_square",origin_reference="upper_left_pixel_outer_corner",row_direction="south",column_direction="east",
        source_crs=georef["crs"],resampling_method="average" if rf*cf>1 else "not_applicable")
    validate_grid_geometry(metadata)
    truth_threshold=case.get("truth_threshold_ppm_m")
    reference=None
    if truth_threshold is not None:
        truth_threshold=_finite(truth_threshold,"truth_threshold_ppm_m",True)
        reference=[dict(row=r,column=c,is_plume=v is not None and v>=truth_threshold)
                   for r,line in enumerate(column) for c,v in enumerate(line)]
    noise=case.get("noise",{})
    sigma=_finite(noise.get("stddev_ppm_m",0.0),"noise stddev")
    if sigma<0:
        raise ValueError("Noise standard deviation must be nonnegative")
    seed=noise.get("seed",0)
    if not isinstance(seed,int) or isinstance(seed,bool):
        raise ValueError("Noise seed must be an explicit integer")
    rng=random.Random(seed)
    enhancement=[dict(row=r,column=c,enhancement_ppm_m=None if v is None else v+rng.gauss(0,sigma))
                 for r,line in enumerate(column) for c,v in enumerate(line)]
    clean=[dict(row=r,column=c,enhancement_ppm_m=v) for r,line in enumerate(column) for c,v in enumerate(line)]
    read=payload.get("native_read")
    partial_vertical=bool(read and read["selection_zyx"][0]!=[0,read["source_shape_zyx"][0]])
    if partial_vertical:
        metadata["description"]+=" Explicit vertical ROI: partial-column enhancement over the selected height interval."
    return metadata,enhancement,reference,dict(noiseless_enhancement=clean,native_shape_zyx=[nz,ny,nx],
        source_shape_zyx=read["source_shape_zyx"] if read else [nz,ny,nx],native_read=read,
        selected_vertical_bounds_m=deepcopy(mapping["z_edges_m"]),partial_vertical_column=partial_vertical,
        native_dx_m=dx,native_dy_m=abs(dy),native_time_s=payload["time_s"],truth_threshold_ppm_m=truth_threshold,
        truth_definition="Threshold of noise-free pixel-averaged external column BEFORE observation noise; not scene-independent physical plume boundary.",
        integral="sum((chi_scalar - background)_ppm * dz_m)",
        mass_conversion="delta_chi_ppm = delta_rho_ch4 / rho_air * M_air / M_ch4 * 1e6; rho_air=P*M_air/(R*T) if not explicit",
        conversion=deepcopy(case.get("conversion",{})),noise=deepcopy(noise),coarsening=dict(row_factor=rf,column_factor=cf),
        nodata="Any missing vertical layer -> null column; any missing native footprint cell -> null coarse pixel; keep all indices.")


def _request(case,output_dir,metadata,enhancement,reference):
    mission=deepcopy(case.get("mission") or load_json(ROOT/"examples/request.json")["mission"])
    mission["mission_id"]=case.get("mission_id","external-palm-validation-v1")
    if metadata["facility_id"] not in {f["facility_id"] for f in mission["facilities"]}:
        anchor=case["georeference"]
        mission["facilities"].append(dict(facility_id=metadata["facility_id"],name="External PALM domain anchor; simulation only",
            latitude_deg=anchor["latitude_deg"],longitude_deg=anchor["longitude_deg"],altitude_m=0))
    mission["assumptions"]["external_validation"]="External PALM passive dilute tracer column; no sensor response or emission-rate retrieval validation."
    run_id=case.get("run_id","external-palm-"+case["case_id"])
    parameters=deepcopy(case["parameters"] if "parameters" in case else load_json(ROOT/"config/detection_physical_area.json"))
    request=dict(schema_version="1.1.0",run_id=run_id,module="methane",operation="detect",mission=mission,parameters=parameters,inputs={})
    values={"grid_metadata":metadata,"enhancement_grid":enhancement}
    if reference is not None:
        values["reference_mask"]=reference
    for kind,value in values.items():
        path=output_dir/(kind+(".json" if kind=="grid_metadata" else ".csv"))
        write_artifact(path,kind,value)
        request["inputs"][kind]=dict(path=path.name,artifact_type=kind,source_kind="synthetic",sha256=file_hash(path),
            mission_sha256=canonical_hash(mission),contract_sha256=contract_hash(),source_run_id=run_id)
    write_json(output_dir/"request.json",request)
    return output_dir/"request.json"


def prepare_case(case:dict,request_dir:Path,output_dir:Path)->dict[str,Any]:
    """Prepare only verified external sources; missing data returns blocked.

    case source.path and provenance_manifest resolve against request_dir. Hashes
    verify integrity/traceability, not independent certification of a simulator.
    A normalized JSON cache must exactly reproduce extraction from native bytes.
    """
    output_dir=Path(output_dir).resolve()
    if not output_dir.is_relative_to(ROOT) or output_dir==ROOT:
        raise ValueError("PALM preparation output must remain inside methane folder")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("PALM preparation requires a new or empty output directory")
    output_dir.mkdir(parents=True,exist_ok=True)
    case=deepcopy(case)
    result=dict(status="blocked",case_id=case.get("case_id","palm-external"),request_path=None,
        metadata=None,enhancement=None,reference_mask=None,reference_kind="none",provenance={},evidence_refs=[],limitations=[
            "PALM LES is external simulated transport, not independent field truth or a sensor detection-limit test.",
            "Passive dilute methane proxy omits chemistry and radiative transfer; no emission-rate retrieval is performed."])
    result["provenance"]["execution_origin"]=dict(requested_mode=None,effective_mode=None,
        actual_run_completed=False,direct_execution_status="not_requested",public_fallback_used=False,mode_inferred=None)
    try:
        mode=case["execution_mode"] if "execution_mode" in case else ("direct_execution" if case.get("execution") else "public_result")
        if mode not in ("direct_execution","public_result"):
            raise ValueError("execution_mode must be direct_execution or public_result")
        fallback=case.get("allow_public_fallback",False)
        if not isinstance(fallback,bool):
            raise ValueError("allow_public_fallback must be an explicit boolean")
        result.update(requested_execution_mode=mode,effective_execution_mode=mode,execution_origin=None,public_fallback_used=False)
        result["provenance"]["mode_selection"]=dict(requested=mode,effective=mode,
            inferred="execution_mode" not in case,allow_public_fallback=fallback,public_fallback_used=False)
        result["provenance"]["execution_origin"].update(requested_mode=mode,mode_inferred="execution_mode" not in case)
        if mode=="direct_execution":
            from .acquire import execute_small,probe
            direct=execute_small(case,request_dir,output_dir/"direct_execution")
            result["provenance"]["direct_execution"]=direct
            result["provenance"]["execution_origin"].update(direct_execution_status=direct["status"],
                actual_run_completed=bool(direct.get("actual_run_completed",False)))
            if direct["status"]=="ready":
                result["provenance"]["execution_origin"]["effective_mode"]="direct_execution"
                # A completed local execution becomes traceable native input;
                # physical setup/version still must be supplied explicitly.
                raw=direct["output_files"][0]
                manifest=dict(model="PALM",data_origin="external_simulation",version=case["palm_version"],
                    source_url=case["source_url"],simulation=case["simulation"],original_file=raw,
                    config_file=direct["config_file"],execution_origin="direct_execution",
                    execution_log_sha256=file_hash(output_dir/"direct_execution/direct_execution.json"))
                manifest_path=output_dir/"direct_simulation_provenance.json"
                write_json(manifest_path,manifest)
                case["source"]=dict(format="palm_netcdf",path=raw["path"],sha256=raw["sha256"],
                                    provenance_manifest=str(manifest_path))
            else:
                result["status"]=direct["status"] if direct["status"] in ("failed","blocked") else "failed"
                if not fallback:
                    raise SourceUnavailable(direct.get("reason","Requested direct PALM execution did not complete"))
                result.update(effective_execution_mode="public_result",public_fallback_used=True)
                result["provenance"]["mode_selection"].update(effective="public_result",public_fallback_used=True)
                result["provenance"]["execution_origin"]["public_fallback_used"]=True
        if result["effective_execution_mode"]=="public_result" and not case.get("source",{}).get("path"):
            from .acquire import probe
            attempts=probe(output_dir/"acquisition",network=case.get("acquire",True))
            result["provenance"]["acquisition_attempts"]=attempts
        path,original,manifest,config=_verify_provenance(case,request_dir)
        payload=_load(case,path,original,manifest["simulation"]["native_grid"])
        metadata,enhancement,reference,processing=convert_field(payload,case)
        _validate_native_provenance(manifest,payload,processing,case["mapping"])
        result["provenance"]["execution_origin"]["effective_mode"]=result["effective_execution_mode"]
        provenance=dict(**result["provenance"],manifest=manifest,manifest_sha256=file_hash(_path(request_dir,case["source"]["provenance_manifest"])),
            original_sha256=file_hash(original),config_sha256=file_hash(config),adapter="validation.palm.adapter",processing=processing)
        write_json(output_dir/"preprocessing.json",provenance)
        result.update(status="ready",metadata=metadata,enhancement=enhancement,reference_mask=reference,
                      execution_origin=result["effective_execution_mode"],
                      reference_kind="external_simulation_noiseless_column_threshold" if reference is not None else "none",
                      provenance=provenance,request_path=str(_request(case,output_dir,metadata,enhancement,reference)),
                      evidence_refs=[dict(role="native_PALM_output",path=str(original),sha256=file_hash(original),source_url=manifest["source_url"]),
                                     dict(role="simulation_configuration",path=str(config),sha256=file_hash(config),source_url=manifest["source_url"])])
    except SourceUnavailable as exc:
        result["reason"]=str(exc)
    except (ValueError,KeyError,TypeError,OSError,InterfaceError) as exc:
        result.update(status="failed",reason=f"{type(exc).__name__}: {exc}")
    write_json(output_dir/"palm_preparation.json",result)
    return result
