"""Analytical conversion oracles ONLY, never external PALM execution evidence."""
from copy import deepcopy
from contextlib import contextmanager
import math
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.validation import load_json
from _interface.errors import InterfaceError
from validation.palm.adapter import (R_UNIVERSAL,coarsen_mean,convert_field,integrate_column,
                                    prepare_case,scalar_to_ppm,_load_netcdf,_validate_native_provenance,_request,SourceUnavailable,_read_plan)
from validation.palm.acquire import execute_small,_probe
import importlib.util


def conversion_oracle():
    """Known tiny numbers, labelled as mathematical conversion data, not PALM."""
    payload=dict(scope="conversion_oracle",tracer=[[[1,2],[3,None]],[[2,3],[4,5]]],
                 units="ppm",x_m=[5,15],y_m=[5,15],time_s=60)
    case=dict(case_id="conversion-oracle-not-palm",mapping=dict(z_edges_m=[0,10,30],background_scalar=0,
        x_increases_toward="east",y_increases_toward="north"),
        georeference=dict(crs="EPSG:32652",origin_x_m=300000,origin_y_m=4000000,rotation_deg=0,
                         transform="declared_utm_translation",anchor_source="Known mathematical UTM test translation only"),
        noise=dict(stddev_ppm_m=0,seed=222),truth_threshold_ppm_m=60)
    return payload,case


@contextmanager
def workdir():
    base=ROOT/"outputs/_tests"
    base.mkdir(parents=True,exist_ok=True)
    folder=base/("palm-regression-"+uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        if not folder.resolve().is_relative_to(base.resolve()) or folder.resolve()==base.resolve():
            raise RuntimeError("Refusing cleanup outside test outputs")
        shutil.rmtree(folder)


def native_provenance_oracle():
    payload,case=conversion_oracle()
    payload.update(z_centers_m=[5,20],native_version="25.04")
    manifest=dict(version="v25.04",simulation=dict(time_s=60,native_grid=dict(shape_zyx=[2,2,2],
        dx_m=10,dy_m=10,z_edges_m=[0,10,30])))
    processing=convert_field(payload,case)[3]
    return payload,case,manifest,processing


def reader_mapping():
    return dict(tracer_variable="s",dimensions=dict(time="time",z="zu",y="y",x="x"),time_index=0,
                units="ppm",x_coordinate="x",y_coordinate="y",z_edges_m=[0,10,20,30,40],
                x_increases_toward="east",y_increases_toward="north")


class LazyReaderOracle:
    """Tiny array spy: every access is recorded; unsliced .values is forbidden."""
    def __init__(self):
        self.calls=[]
        self.attrs={"title":"PALM lazy-reader conversion oracle only","palm_version":"25.04"}

    def __enter__(self): return self
    def __exit__(self,*args): return False

    def __getitem__(self,name):
        parent=self
        if name=="s":
            class Tracer:
                dims=("time","zu","y","x")
                sizes=dict(time=1,zu=4,y=4,x=4)
                dtype=SimpleNamespace(kind="f",itemsize=8)
                attrs={"units":"ppm"}
                def isel(self,selectors):
                    parent.calls.append(("tracer_isel",selectors))
                    if set(selectors)!={"time","zu","y","x"}:
                        raise AssertionError("The cube must be sliced on every spatial axis before reading")
                    class Field:
                        def transpose(self,*args): return self
                        @property
                        def values(self):
                            parent.calls.append(("tracer_values",selectors))
                            return [[[100*z+10*y+x for x in range(*selectors["x"].indices(4))]
                                     for y in range(*selectors["y"].indices(4))]
                                    for z in range(*selectors["zu"].indices(4))]
                    return Field()
                @property
                def values(self): raise AssertionError("Full tracer materialization is forbidden")
            return Tracer()
        coordinates={"time":([60],"seconds"),"zu":([5,15,25,35],"m"),"x":([5,15,25,35],"m"),"y":([5,15,25,35],"m")}
        data,unit=coordinates[name]
        class Coordinate:
            dims=(name,)
            attrs={"units":unit}
            def isel(self,selectors):
                parent.calls.append((name+"_isel",selectors))
                chosen=data[selectors[name]]
                class Values(list):
                    def tolist(self): return list(self)
                class Selected:
                    @property
                    def values(self):
                        parent.calls.append((name+"_values",selectors))
                        return chosen if name=="time" else Values(chosen)
                return Selected()
            @property
            def values(self): raise AssertionError("Full coordinate materialization is forbidden")
        return Coordinate()


class PalmConversionOracleTests(unittest.TestCase):
    def test_resource_guard_rejects_metadata_before_any_values_or_isel(self):
        class Tracer:
            dims=("time","zu","y","x")
            sizes=dict(time=1,zu=100000,y=100000,x=100000)
            dtype=SimpleNamespace(kind="f",itemsize=8)
            attrs={"units":"ppm"}
            @property
            def values(self): raise AssertionError("No values may be read before the resource guard")
            def isel(self,*args,**kwargs): raise AssertionError("Oversized selection should be rejected from metadata")
        class Dataset:
            attrs={"title":"PALM resource guard oracle"}
            def __enter__(self): return self
            def __exit__(self,*args): return False
            def __getitem__(self,name):
                if name!="s": raise AssertionError("No coordinate data may be requested before the resource guard")
                return Tracer()
        with patch("validation.palm.adapter.importlib.util.find_spec",return_value=object()), \
             patch.dict(sys.modules,{"xarray":SimpleNamespace(open_dataset=lambda *a,**k:Dataset())}):
            with self.assertRaisesRegex(ValueError,"max_cells"):
                _load_netcdf(Path("not-read.nc"),reader_mapping())

    def test_resource_bytes_and_provenance_shape_guards_are_pre_read(self):
        tracer=SimpleNamespace(sizes=dict(time=1,zu=4,y=4,x=4),dtype=SimpleNamespace(kind="f",itemsize=16))
        mapping=reader_mapping()
        mapping["read_limits"]={"max_bytes":1}
        with self.assertRaisesRegex(ValueError,"max_bytes"):
            _read_plan(tracer,mapping)
        mapping["read_limits"]={"max_cells":1000000,"max_bytes":134217728}
        wrong=dict(shape_zyx=[3,4,4],dx_m=10,dy_m=10,z_edges_m=[0,10,20,30])
        with self.assertRaisesRegex(ValueError,"before loading"):
            _read_plan(tracer,mapping,wrong)

    def test_native_roi_grid_mismatch_never_reads_cube(self):
        for override in (dict(dx_m=25),dict(z_edges_m=[0,10,21,30,40]),dict(shape_zyx=[3,4,4],z_edges_m=[0,10,20,30])):
            dataset=LazyReaderOracle()
            expected=dict(shape_zyx=[4,4,4],dx_m=10,dy_m=10,z_edges_m=[0,10,20,30,40])
            expected.update(override)
            with self.subTest(override=override), \
                 patch("validation.palm.adapter.importlib.util.find_spec",return_value=object()), \
                 patch.dict(sys.modules,{"xarray":SimpleNamespace(open_dataset=lambda *a,**k:dataset)}):
                with self.assertRaisesRegex(ValueError,"before loading"):
                    _load_netcdf(Path("not-read.nc"),reader_mapping(),expected)
            self.assertFalse(any(call[0]=="tracer_values" for call in dataset.calls))

    def test_lazy_native_roi_slices_before_values_and_shifts_full_grid_origin(self):
        dataset=LazyReaderOracle()
        mapping=reader_mapping()
        mapping["roi"]={"z":[1,3],"y":[1,3],"x":[1,3]}
        opened=[]
        def open_dataset(*args,**kwargs):
            opened.append(kwargs)
            return dataset
        native_grid=dict(shape_zyx=[4,4,4],dx_m=10,dy_m=10,z_edges_m=[0,10,20,30,40])
        with patch("validation.palm.adapter.importlib.util.find_spec",return_value=object()), \
             patch.dict(sys.modules,{"xarray":SimpleNamespace(open_dataset=open_dataset)}):
            payload=_load_netcdf(Path("oracle-only.nc"),mapping,native_grid)
        self.assertFalse(opened[0]["create_default_indexes"])
        self.assertEqual([4,4,4],payload["native_read"]["source_shape_zyx"])
        self.assertEqual([2,2,2],payload["native_read"]["selected_shape_zyx"])
        self.assertEqual([[[111.,112.],[121.,122.]],[[211.,212.],[221.,222.]]],payload["tracer"])
        self.assertEqual([15,25],payload["x_m"])
        self.assertEqual([15,25],payload["z_centers_m"])
        self.assertLess(next(i for i,c in enumerate(dataset.calls) if c[0]=="tracer_isel"),
                        next(i for i,c in enumerate(dataset.calls) if c[0]=="tracer_values"))
        _,case=conversion_oracle()
        case["mapping"]=mapping
        case["mapping"]["background_scalar"]=[0,1,2,3]
        metadata,enhancement,_,processing=convert_field(payload,case)
        self.assertEqual(300010,metadata["origin_x_m"])
        self.assertEqual(3999990,metadata["origin_y_m"])
        self.assertEqual([3390,3410,3190,3210],[p["enhancement_ppm_m"] for p in enhancement])
        self.assertTrue(processing["partial_vertical_column"])
        self.assertEqual([10,20,30],processing["selected_vertical_bounds_m"])
        _validate_native_provenance(dict(version="25.04",simulation=dict(time_s=60,native_grid=native_grid)),
                                    payload,processing,mapping)

    def test_native_roi_bounds_and_limits_cannot_disable_guards(self):
        tracer=SimpleNamespace(sizes=dict(time=1,zu=4,y=4,x=4),dtype=SimpleNamespace(kind="f",itemsize=8))
        for roi in ({"z":[0,5]},{"x":[2,2]},{"y":[True,3]},{"x":[0,4,2]},{"latitude":[0,1]}):
            with self.subTest(roi=roi),self.assertRaises(ValueError):
                _read_plan(tracer,{**reader_mapping(),"roi":roi})
        for limits in ({"max_cells":0},{"max_bytes":True},{"max_cells":None},{"unbounded":True}):
            with self.subTest(limits=limits),self.assertRaises(ValueError):
                _read_plan(tracer,{**reader_mapping(),"read_limits":limits})

    def test_native_vertical_roi_subsets_air_state_profiles_consistently(self):
        _,case=conversion_oracle()
        case["mapping"]["z_edges_m"]=[0,10,20,30,40]
        case["conversion"]=dict(air_density_kg_m3=[1,2,3,4],molar_mass_air_kg_mol=1,molar_mass_ch4_kg_mol=1)
        payload=dict(tracer=[[[2e-6,2e-6],[2e-6,2e-6]],[[3e-6,3e-6],[3e-6,3e-6]]],
            units="kg m-3",x_m=[15,25],y_m=[15,25],time_s=60,native_dx_m=10,native_dy_m=10,
            native_read=dict(selection_zyx=[[1,3],[1,3],[1,3]],source_shape_zyx=[4,4,4]))
        self.assertEqual([20,20,20,20],[p["enhancement_ppm_m"] for p in convert_field(payload,case)[1]])
        self.assertEqual([1,2,3,4],case["conversion"]["air_density_kg_m3"])

    def test_single_pixel_native_roi_preserves_size_and_southward_origin(self):
        dataset=LazyReaderOracle()
        mapping=reader_mapping()
        mapping["roi"]={"z":[0,1],"y":[1,2],"x":[2,3]}
        with patch("validation.palm.adapter.importlib.util.find_spec",return_value=object()), \
             patch.dict(sys.modules,{"xarray":SimpleNamespace(open_dataset=lambda *a,**k:dataset)}):
            payload=_load_netcdf(Path("oracle-single-pixel.nc"),mapping)
        _,case=conversion_oracle()
        case["mapping"]=mapping
        metadata,enhancement,_,_=convert_field(payload,case)
        self.assertEqual((1,1,10),(metadata["rows"],metadata["columns"],metadata["pixel_size_m"]))
        self.assertEqual((300020,3999980),(metadata["origin_x_m"],metadata["origin_y_m"]))
        self.assertEqual(120,enhancement[0]["enhancement_ppm_m"])
    def test_vertical_integral_nonuniform_bounds(self):
        self.assertEqual(50,integrate_column([1,2],[0,10,30]))
        self.assertEqual(30,integrate_column([1,2],[0,10,30],background=[0,1]))
        self.assertIsNone(integrate_column([1,None],[0,10,30]))

    def test_kg_m3_density_and_molecular_masses(self):
        conversion=dict(air_density_kg_m3=1.2,molar_mass_air_kg_mol=.02896546,molar_mass_ch4_kg_mol=.01604246)
        # Construct exactly 3 ppm mass concentration from explicit air density.
        rho_ch4=3e-6*1.2*.01604246/.02896546
        self.assertAlmostEqual(3,scalar_to_ppm([rho_ch4],"kg m-3",conversion)[0])
        self.assertAlmostEqual(300,integrate_column([rho_ch4],[0,100],"kg m-3",conversion))

    def test_pressure_temperature_density_equivalent(self):
        conversion=dict(pressure_pa=[100000,90000],temperature_k=[290,280],
                        molar_mass_air_kg_mol=.02896546,molar_mass_ch4_kg_mol=.01604246)
        density=[p*.02896546/(R_UNIVERSAL*t) for p,t in zip(conversion["pressure_pa"],conversion["temperature_k"])]
        values=[rho*.01604246/.02896546*4e-6 for rho in density]
        self.assertAlmostEqual(4,scalar_to_ppm(values,"kg m-3",conversion)[0])
        self.assertAlmostEqual(4,scalar_to_ppm(values,"kg m-3",conversion)[1])
        self.assertAlmostEqual(120,integrate_column(values,[0,10,30],"kg m-3",conversion))

    def test_native_units_cannot_be_guessed(self):
        for units in ("arbitrary","kg kg-1","ppm*m",None):
            with self.subTest(units=units),self.assertRaises(ValueError):
                integrate_column([2],[0,10],units)
        with self.assertRaises(ValueError):
            integrate_column([2],[0,10],"kg m-3",{})

    def test_vertical_bounds_must_be_explicit(self):
        for bounds in ([0,10],[0,10,10],[30,10,0],[0,10,float("inf")]):
            with self.subTest(bounds=bounds),self.assertRaises(ValueError):
                integrate_column([1,2],bounds)

    def test_coarsening_conserves_area_integral_and_missing_positions(self):
        grid=[[1,2,3,4],[5,6,7,8],[9,10,11,12],[13,14,15,16]]
        coarse=coarsen_mean(grid,2,2)
        self.assertEqual([[3.5,5.5],[11.5,13.5]],coarse)
        self.assertEqual(sum(map(sum,grid)),4*sum(map(sum,coarse)))
        grid[0][1]=None
        coarse=coarsen_mean(grid,2,2)
        self.assertEqual([[None,5.5],[11.5,13.5]],coarse)
        with self.assertRaises(ValueError):
            coarsen_mean(grid,3,2)

    def test_row_reversal_truth_before_seeded_noise_and_full_null_grid(self):
        payload,case=conversion_oracle()
        metadata,enhancement,truth,processing=convert_field(payload,case)
        self.assertEqual([110,None,50,80],[r["enhancement_ppm_m"] for r in enhancement])
        self.assertEqual([True,False,False,True],[r["is_plume"] for r in truth])
        self.assertEqual(4,len(enhancement))
        self.assertEqual(10,metadata["pixel_size_m"])
        self.assertEqual(300000,metadata["origin_x_m"])
        noisy=deepcopy(case)
        noisy["noise"]["stddev_ppm_m"]=25
        a=convert_field(payload,noisy)
        b=convert_field(payload,noisy)
        self.assertEqual(truth,a[2])
        self.assertEqual(a[1],b[1])
        self.assertIsNone(a[1][1]["enhancement_ppm_m"])
        self.assertEqual(processing["noiseless_enhancement"],a[3]["noiseless_enhancement"])

    def test_truth_threshold_changes_labels_without_changing_enhancement(self):
        payload,case=conversion_oracle()
        first=convert_field(payload,case)
        case["truth_threshold_ppm_m"]=1000
        second=convert_field(payload,case)
        self.assertEqual(first[1],second[1])
        self.assertNotEqual(first[2],second[2])
        del case["truth_threshold_ppm_m"]
        self.assertIsNone(convert_field(payload,case)[2])

    def test_square_coarsening_and_georeference_reject_false_projection(self):
        payload,case=conversion_oracle()
        case["coarsening"]=dict(row_factor=1,column_factor=2)
        with self.assertRaises(ValueError):
            convert_field(payload,case)
        case["coarsening"]=dict(row_factor=2,column_factor=2)
        self.assertIsNone(convert_field(payload,case)[1][0]["enhancement_ppm_m"])
        case["georeference"]["crs"]="EPSG:4326"
        with self.assertRaises(InterfaceError):
            convert_field(payload,case)

    def test_missing_external_source_is_blocked_never_fake_success(self):
        base=ROOT/"outputs/_tests"
        base.mkdir(parents=True,exist_ok=True)
        temp=base/("palm-"+uuid4().hex)
        temp.mkdir()
        try:
            output=temp/"prepared"
            result=prepare_case(dict(case_id="missing-external",acquire=False),ROOT,output)
            self.assertEqual("blocked",result["status"])
            self.assertIsNone(result["request_path"])
            self.assertFalse((output/"request.json").exists())
            report=load_json(output/"acquisition/acquisition_attempts.json")
            self.assertFalse(report["external_data_acquired"])
            self.assertFalse(report["actual_palm_execution_validated"])
        finally:
            if not temp.resolve().is_relative_to(base.resolve()) or temp.resolve()==base.resolve():
                raise RuntimeError("Refusing cleanup outside test outputs")
            shutil.rmtree(temp)

    def test_direct_execution_without_palm_is_explicitly_blocked(self):
        base=ROOT/"outputs/_tests"
        base.mkdir(parents=True,exist_ok=True)
        temp=base/("palm-execution-"+uuid4().hex)
        try:
            with patch("validation.palm.acquire.shutil.which",return_value=None):
                report=execute_small(dict(execution=dict(command=["palmrun","-r","tiny"])),ROOT,temp)
            self.assertEqual("blocked",report["status"])
            self.assertFalse(report["actual_run_attempted"])
            self.assertFalse(report["actual_run_completed"])
        finally:
            if not temp.resolve().is_relative_to(base.resolve()):
                raise RuntimeError("Unsafe test cleanup")
            shutil.rmtree(temp)

    def test_requested_direct_failure_cannot_use_existing_public_source(self):
        with workdir() as folder:
            case=dict(case_id="direct-regression",execution_mode="direct_execution",execution={"command":["palmrun"]},
                      source=dict(path="existing_public_result.nc"),acquire=False)
            failed=dict(status="failed",actual_run_completed=False,reason="palmrun exited 1")
            with patch("validation.palm.acquire.execute_small",return_value=failed), \
                 patch("validation.palm.acquire.probe") as probe, \
                 patch("validation.palm.adapter._verify_provenance") as verify:
                result=prepare_case(case,folder,folder/"prepared")
            self.assertEqual("failed",result["status"])
            self.assertEqual("palmrun exited 1",result["reason"])
            verify.assert_not_called()
            probe.assert_not_called()
            self.assertIsNone(result["request_path"])
            self.assertIsNone(result["provenance"]["execution_origin"]["effective_mode"])

    def test_requested_direct_blockage_stays_blocked_without_fallback(self):
        with workdir() as folder:
            blocked=dict(status="blocked",actual_run_completed=False,reason="Linux runtime absent")
            with patch("validation.palm.acquire.execute_small",return_value=blocked), \
                 patch("validation.palm.adapter._verify_provenance") as verify:
                result=prepare_case(dict(case_id="blocked-direct",execution_mode="direct_execution",acquire=False),folder,folder/"prepared")
            self.assertEqual("blocked",result["status"])
            self.assertEqual("Linux runtime absent",result["reason"])
            verify.assert_not_called()
            self.assertFalse(result["provenance"]["execution_origin"]["actual_run_completed"])

    def test_authorized_public_fallback_is_recorded_and_retains_direct_failure(self):
        with workdir() as folder:
            failed=dict(status="failed",actual_run_completed=False,reason="Direct run failed")
            case=dict(case_id="authorized-fallback",execution_mode="direct_execution",allow_public_fallback=True,
                      source=dict(path="provided_result.nc"))
            with patch("validation.palm.acquire.execute_small",return_value=failed), \
                 patch("validation.palm.adapter._verify_provenance",side_effect=SourceUnavailable("Public file missing")) as verify:
                result=prepare_case(case,folder,folder/"prepared")
            verify.assert_called_once()
            self.assertEqual("failed",result["status"])
            self.assertTrue(result["public_fallback_used"])
            origin=result["provenance"]["execution_origin"]
            self.assertEqual("direct_execution",origin["requested_mode"])
            self.assertTrue(origin["public_fallback_used"])
            self.assertEqual("failed",origin["direct_execution_status"])
            self.assertFalse(origin["actual_run_completed"])
            self.assertIsNone(origin["effective_mode"])

    def test_mode_inference_public_source_never_runs_palm(self):
        with workdir() as folder:
            with patch("validation.palm.acquire.execute_small") as execute, \
                 patch("validation.palm.adapter._verify_provenance",side_effect=SourceUnavailable("Source missing")):
                result=prepare_case(dict(case_id="public-mode",source=dict(path="provided_result.nc")),folder,folder/"prepared")
            execute.assert_not_called()
            self.assertEqual("public_result",result["requested_execution_mode"])
            self.assertTrue(result["provenance"]["execution_origin"]["mode_inferred"])
            self.assertIsNone(result["provenance"]["execution_origin"]["effective_mode"])

    def test_mode_and_fallback_authorization_must_be_explicit(self):
        for overrides in (dict(execution_mode="auto"),dict(execution_mode=""),dict(allow_public_fallback="false")):
            with self.subTest(overrides=overrides),workdir() as folder:
                with patch("validation.palm.acquire.execute_small") as execute,patch("validation.palm.acquire.probe") as probe:
                    result=prepare_case(dict(case_id="invalid-mode",**overrides),folder,folder/"prepared")
                self.assertEqual("failed",result["status"])
                execute.assert_not_called()
                probe.assert_not_called()

    def test_native_grid_geometry_must_match_provenance(self):
        payload,case,manifest,processing=native_provenance_oracle()
        _validate_native_provenance(manifest,payload,processing,case["mapping"])
        for key,value in (("shape_zyx",[3,2,2]),("dx_m",25),("dy_m",60),("z_edges_m",[0,12,30])):
            changed=deepcopy(manifest)
            changed["simulation"]["native_grid"][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                _validate_native_provenance(changed,payload,processing,case["mapping"])
        changed=deepcopy(manifest)
        changed["simulation"]["native_grid"]="10 metre grid"
        with self.assertRaises(ValueError):
            _validate_native_provenance(changed,payload,processing,case["mapping"])

    def test_native_version_and_absolute_time_tolerance(self):
        payload,case,manifest,processing=native_provenance_oracle()
        payload["native_version"]="24.04"
        with self.assertRaises(ValueError):
            _validate_native_provenance(manifest,payload,processing,case["mapping"])
        payload["native_version"]=None
        manifest["simulation"]["time_s"]=1_000_000_000.0
        payload["time_s"]=1_000_000_000.1
        with self.assertRaises(ValueError):
            _validate_native_provenance(manifest,payload,processing,case["mapping"])
        payload["time_s"]=1_000_000_000.0
        _validate_native_provenance(manifest,payload,processing,case["mapping"])

    def test_explicit_empty_and_custom_parameters_are_preserved(self):
        payload,case=conversion_oracle()
        case["georeference"].update(latitude_deg=36,longitude_deg=129)
        metadata,enhancement,truth,_=convert_field(payload,case)
        for parameters in ({},{"threshold_sigma":4,"min_area_m2":10000}):
            with self.subTest(parameters=parameters),workdir() as folder:
                case["parameters"]=deepcopy(parameters)
                request=_request(case,folder,metadata,enhancement,truth)
                self.assertEqual(parameters,load_json(request)["parameters"])
                self.assertEqual(parameters,case["parameters"])

    def test_http_partial_response_hash_is_never_full_original_hash(self):
        class Response:
            status=206
            url="https://example.invalid/public-source"
            headers={"Content-Type":"application/octet-stream","Content-Length":"4","Content-Range":"bytes 0-3/10"}
            def read(self,n): return b"abcd"[:n]
            def __enter__(self): return self
            def __exit__(self,*args): return False
        with workdir() as folder,patch("validation.palm.acquire.urlopen",return_value=Response()):
            result=_probe(Response.url,folder,0,max_bytes=4)
        self.assertTrue(result["truncated"])
        self.assertTrue(result["partial_http_response"])
        self.assertFalse(result["downloaded_body_complete"])
        self.assertEqual(10,result["range_total_bytes"])
        self.assertEqual("downloaded_partial_bytes",result["hash_scope"])
        self.assertIn(".partial.",result["saved_path"])

    def test_http_complete_range_records_complete_response_body_only(self):
        class Response:
            status=206
            url="https://example.invalid/complete-range"
            headers={"Content-Type":"application/octet-stream","Content-Length":"4","Content-Range":"bytes 0-3/4"}
            def read(self,n): return b"abcd"[:n]
            def __enter__(self): return self
            def __exit__(self,*args): return False
        with workdir() as folder,patch("validation.palm.acquire.urlopen",return_value=Response()):
            result=_probe(Response.url,folder,0,max_bytes=4)
        self.assertFalse(result["truncated"])
        self.assertTrue(result["downloaded_body_complete"])
        self.assertEqual("complete_response_body",result["hash_scope"])
        self.assertEqual("metadata_or_source_reachable",result["status"])

    @unittest.skipUnless(importlib.util.find_spec("xarray") and importlib.util.find_spec("scipy"),
                         "Optional xarray/scipy NetCDF reader oracle unavailable; this is not an external PALM run")
    def test_native_reader_axis_time_units_oracle(self):
        import xarray as xr
        import numpy as np
        base=ROOT/"outputs/_tests"
        base.mkdir(parents=True,exist_ok=True)
        temp=base/("palm-reader-oracle-"+uuid4().hex)
        temp.mkdir()
        try:
            # Generated mathematical bytes exercise extraction ONLY. Never fed
            # to prepare_case and never counted as external PALM evidence.
            ds=xr.Dataset({"s":(("time","zu","y","x"),np.array([[[[1.,2.],[3.,np.nan]],[[2.,3.],[4.,5.]]]]),{"units":"ppm"})},
                coords={"time":("time",[60.],{"units":"seconds"}),"zu":("zu",[5.,20.],{"units":"m"}),
                        "x":("x",[5.,15.],{"units":"m"}),"y":("y",[5.,15.],{"units":"m"})},
                attrs={"title":"PALM reader conversion_oracle; NOT an actual PALM simulation","palm_version":"25.04"})
            path=temp/"reader_oracle.nc"
            ds.to_netcdf(path,engine="scipy")
            mapping=dict(tracer_variable="s",dimensions=dict(time="time",z="zu",y="y",x="x"),time_index=0,
                         units="ppm",x_coordinate="x",y_coordinate="y",z_edges_m=[0,10,30])
            value=_load_netcdf(path,mapping)
            self.assertEqual(60,value["time_s"])
            self.assertEqual([[[1.,2.],[3.,None]],[[2.,3.],[4.,5.]]],value["tracer"])
            self.assertEqual("25.04",value["native_version"])
            self.assertEqual([5.,20.],value["z_centers_m"])
            mapping["roi"]={"z":[1,2],"y":[0,1],"x":[1,2]}
            subset=_load_netcdf(path,mapping)
            self.assertEqual([[[3.]]],subset["tracer"])
            self.assertEqual([2,2,2],subset["native_read"]["source_shape_zyx"])
            self.assertEqual([1,1,1],subset["native_read"]["selected_shape_zyx"])
            _,case=conversion_oracle()
            case["mapping"]={**mapping,"x_increases_toward":"east","y_increases_toward":"north"}
            metadata,enhancement,_,_=convert_field(subset,case)
            self.assertEqual((300010,3999990),(metadata["origin_x_m"],metadata["origin_y_m"]))
            self.assertEqual(60,enhancement[0]["enhancement_ppm_m"])
            mapping["units"]="kg m-3"
            with self.assertRaises(ValueError):
                _load_netcdf(path,mapping)
        finally:
            if not temp.resolve().is_relative_to(base.resolve()):
                raise RuntimeError("Unsafe test cleanup")
            shutil.rmtree(temp)


if __name__=="__main__":
    unittest.main()
