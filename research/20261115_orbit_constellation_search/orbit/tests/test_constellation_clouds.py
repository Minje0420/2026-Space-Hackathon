from pathlib import Path
import csv,json,sys,unittest,shutil,uuid
from contextlib import contextmanager
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"tools"))
import constellation_clouds as cloud

@contextmanager
def plain_workspace_tempdir():
    # Python3.13's Windows mkdtemp(mode=0700) creates inaccessible ACLs in the
    # managed workspace. An ordinary directory retains inherited permissions.
    base=ROOT/("cloud_unit_temp_"+uuid.uuid4().hex)
    base.mkdir()
    try:yield base
    finally:
        if not base.resolve().is_relative_to(ROOT.resolve()):raise RuntimeError("Temporary cleanup escaped workspace")
        shutil.rmtree(base)

def sample():
    facilities=[{"facility_id":f"f{i}"} for i in range(4)]
    windows=[]
    for index,(t,size) in enumerate([(0,1),(1000,4),(2000,2),(90000,3)]):
        for j in range(size):windows.append({"window_id":f"w{index}-{j}","satellite_id":"sat-A","facility_id":f"f{j}","start_s":float(t),"end_s":float(t+5)})
    case={"case_id":"case","source_run_id":"source","candidate_class":"A","comparison_role":"candidate","site_set":"synthetic",
          "year":2025,"calendar_year":None,"epoch_utc":"2025-01-01T00:00:00Z","primary_start_s":0.,"primary_end_s":10*86400.,"available_end_s":30*86400.}
    periods=[{"id":"year","start_s":0.,"end_s":10*86400.,"calendar_year":None,"normalization_days":10.}]
    return windows,facilities,case,periods

class ConstellationCloudTests(unittest.TestCase):
    def test_tiers_share_realization_and_are_nested(self):
        w,f,c,p=sample();passes,rows,draws=cloud.pass_clouds(w,f,c,p,repetitions=2)
        grouped={}
        for x in rows:grouped.setdefault((x["model"],x["clear_probability"],x["mean_cloudy_run_days"],x["repetition"]),[]).append(x)
        for values in grouped.values():
            self.assertEqual(len({x["realization_sha256"] for x in values}),1)
            counts={x["tier"]:x["statistics"]["clear_opportunities"] for x in values}
            self.assertGreaterEqual(counts["any"],counts["25_percent"])
            self.assertGreaterEqual(counts["25_percent"],counts["50_percent"])
            self.assertGreaterEqual(counts["50_percent"],counts["75_percent"])
    def test_candidate_id_does_not_choose_another_stream(self):
        w,f,c,p=sample();_,_,a=cloud.pass_clouds(w,f,c,p,repetitions=1)
        other=dict(c,case_id="another",source_run_id="other-source",candidate_class="B")
        _,_,b=cloud.pass_clouds(w,f,other,p,repetitions=1)
        self.assertEqual([x["clear_flags"] for x in a],[x["clear_flags"] for x in b])
    def test_regional_daily_chain_shares_state_across_satellite_passes(self):
        w,f,c,p=sample();_,_,draws=cloud.pass_clouds(w,f,c,p,repetitions=3)
        for row in draws:
            if row["model"]=="daily_markov":self.assertEqual(len(set(row["clear_flags"][:3])),1)
    def test_windows_input_order_does_not_change_stream(self):
        w,f,c,p=sample();_,_,a=cloud.pass_clouds(w,f,c,p,repetitions=1)
        _,_,b=cloud.pass_clouds(list(reversed(w)),f,c,p,repetitions=1)
        self.assertEqual(a,b)
    def test_7KST_and_exact168h_are_distinct(self):
        p={"id":"summer","start_s":0.,"end_s":90*86400.,"calendar_year":None}
        s=cloud.event_statistics([],[],"2025-06-21T00:00:00Z",p,90*86400.)
        self.assertEqual(s["seven_KST_dates"]["denominator"],85)
        self.assertEqual(s["full_seven_KST_dates"]["denominator"],83)
        self.assertEqual(s["continuous168h"]["window_start_seconds"],83*86400.)
    def test_lookahead_identifies_latency(self):
        result=cloud.latency_statistics([30],0,20,available_end_s=30)
        self.assertEqual(result["median_s"],20);self.assertEqual(result["p90_s"],28);self.assertEqual(result["maximum_s"],30)
    def test_full_KST_latency_is_separate_from_count_horizon(self):
        _,_,case,_=sample();case["primary_end_s"]=365*86400.;case["available_end_s"]=444*86400.;case["calendar_year"]=2025
        periods=cloud.default_periods(case)
        year=periods[0];january=periods[1]
        self.assertEqual(year["start_s"],0.)
        self.assertEqual(year["latency_arrival_start_s"],-9*3600.)
        self.assertEqual(year["latency_arrival_end_s"],365*86400.-9*3600.)
        self.assertEqual(january["latency_arrival_start_s"],-9*3600.)
        event={"start_s":10.,"end_s":11.}
        stat=cloud.event_statistics([event],[event],case["epoch_utc"],dict(year,latency_arrival_start_s=-10.,latency_arrival_end_s=0.),444*86400.)
        self.assertEqual(stat["latency"]["median_s"],15.)
        self.assertEqual(stat["clear_opportunities"],1)
    def test_missing_next_event_keeps_censor_bounds(self):
        result=cloud.latency_statistics([],0,20,available_end_s=100)
        self.assertIsNone(result["median_s"]);self.assertIsNone(result["maximum_s"])
        self.assertEqual(result["median_s_bounds"]["lower"],90)
        self.assertIsNone(result["median_s_bounds"]["upper"])
        self.assertEqual(result["right_censored_percent"],100)
    def test_site_extended_draws_match_unchanged_legacy_prefix(self):
        w,f,c,p=sample();reference,rows=cloud.site_clouds(w,f,c,p,repetitions=2)
        self.assertEqual(len(rows),len(reference["repetition_rows"]))
        old={(x["facility_id"],x["model"],x["clear_probability_assumption"],x["mean_cloudy_run_days"],x["repetition"]):x for x in reference["repetition_rows"]}
        for row in rows:
            prior=old[row["facility_id"],row["model"],row["clear_probability"],row["mean_cloudy_run_days"],row["repetition"]]
            self.assertEqual(row["statistics"]["clear_opportunities"],prior["clear_opportunities"])
    def test_pass_gaps_use_visible_union_not_outer_span(self):
        first={"start_s":0.,"end_s":10.,"visible_intervals":[[0.,2.],[8.,10.]]}
        other={"start_s":1.,"end_s":3.,"visible_intervals":[[1.,3.]]}
        events=[first,other]
        gap=cloud.clear_gaps(events,events,events,0.,10.)
        self.assertEqual(gap["max_internal_gap_h"],5/3600.)
        self.assertEqual(gap["max_start_to_start_h"],1/3600.)
        self.assertEqual(gap["visible_union_intervals"],2)
        enclosing={"start_s":0.,"end_s":100.,"visible_intervals":[[0.,100.]]}
        nested={"start_s":1.,"end_s":2.,"visible_intervals":[[1.,2.]]}
        tail={"start_s":50.,"end_s":51.,"visible_intervals":[[50.,51.]]}
        gap=cloud.clear_gaps([enclosing,nested,tail],[enclosing,nested,tail],[enclosing,nested,tail],0.,100.)
        self.assertEqual(gap["max_gap_with_censored_edges_h"],0.)
    def test_bad_source_run_id_is_rejected(self):
        case={"source_run_id":"wrong","epoch_utc":"2025-01-01T00:00:00Z","candidate_class":"A","year":2025,
              "primary_start_s":0,"primary_end_s":50,"available_end_s":100,
              "periods":[{"id":"test","start_s":0.,"end_s":50.}],
              "source_request":{"path":"request.json","sha256":"rq"},"source_windows":{"path":"windows.csv","sha256":"win"},
              "source_result":{"path":"result.json","sha256":"res"},"site_file":{"path":"sites.json","sha256":"sites"}}
        values={"request.json":{"run_id":"actual","mission":{"epoch_utc":case["epoch_utc"],"duration_s":100}},
                "result.json":{"request_sha256":"rq","windows_sha256":"win"},"sites.json":{"sites":[{"facility_id":"f"}]}}
        hashes={"request.json":"rq","windows.csv":"win","result.json":"res","sites.json":"sites"}
        with patch.object(cloud,"sha",side_effect=lambda p:hashes[Path(p).name]),patch.object(cloud,"load",side_effect=lambda p:values[Path(p).name]),patch.object(cloud,"read_windows",return_value=[]):
            with self.assertRaisesRegex(ValueError,"source_run_id"):cloud.validate_case_inputs(case,Path("manifest.json"))
            case["source_run_id"]="actual"
            _,_,meta=cloud.validate_case_inputs(case,Path("manifest.json"))
            self.assertEqual(meta["source_duration_s"],100)  # not max observed pass start
    def test_invalid_source_lookahead_is_rejected(self):
        w,f,c,p=sample()
        # The public latency function also enforces that the arrival interval
        # cannot extend beyond the actually known forward horizon.
        with self.assertRaises(ValueError):cloud.latency_statistics([],0,100,available_end_s=50)
    def test_first9h_requires_year_specific_all_site_certificate(self):
        case={"source_run_id":"actual","epoch_utc":"2025-01-01T00:00:00Z","candidate_class":"A","year":2025,
              "primary_start_s":0,"primary_end_s":365*86400.,"available_end_s":444*86400.,
              "source_request":{"path":"request.json","sha256":"rq"},"source_windows":{"path":"windows.csv","sha256":"win"},
              "source_result":{"path":"result.json","sha256":"res"},"site_file":{"path":"sites.json","sha256":"sites"},
              "initial_kst_solar_certificate":{"path":"certificate.json","sha256":"cert"}}
        certificate={"status":"passed","epoch_utc":case["epoch_utc"],"year":2024,
                     "observer_interval_utc":["2024-12-31T15:00:00Z","2025-01-01T00:00:00Z"],
                     "sites":[{"facility_id":"f","no_sun_ge_30":True,"continuous_upper_bound_deg":15.}]}
        values={"request.json":{"run_id":"actual","mission":{"epoch_utc":case["epoch_utc"],"duration_s":444*86400.}},
                "result.json":{"request_sha256":"rq","windows_sha256":"win","run_id":"actual"},
                "sites.json":{"sites":[{"facility_id":"f"}]},"certificate.json":certificate}
        hashes={"request.json":"rq","windows.csv":"win","result.json":"res","sites.json":"sites","certificate.json":"cert"}
        with patch.object(cloud,"sha",side_effect=lambda p:hashes[Path(p).name]),patch.object(cloud,"load",side_effect=lambda p:values[Path(p).name]),patch.object(cloud,"read_windows",return_value=[]):
            with self.assertRaisesRegex(ValueError,"Year-specific"):cloud.validate_case_inputs(case,Path("manifest.json"))
            certificate["year"]=2025
            _,_,meta=cloud.validate_case_inputs(case,Path("manifest.json"))
            self.assertEqual(meta["initial_kst_solar_certificate"]["verified_no_access_interval_s"],[-32400.,0.])
            certificate["sites"][0]["no_sun_ge_30"]=False
            with self.assertRaisesRegex(ValueError,"all-site"):cloud.validate_case_inputs(case,Path("manifest.json"))
    def test_source_receipt_run_id_is_checked_when_present(self):
        case={"source_run_id":"actual","epoch_utc":"2025-01-01T00:00:00Z","candidate_class":"A","year":2025,
              "primary_start_s":0,"primary_end_s":50,"available_end_s":100,"periods":[{"id":"test","start_s":0.,"end_s":50.}],
              "source_request":{"path":"request.json","sha256":"rq"},"source_windows":{"path":"windows.csv","sha256":"win"},
              "source_result":{"path":"result.json","sha256":"res"},"site_file":{"path":"sites.json","sha256":"sites"}}
        values={"request.json":{"run_id":"actual","mission":{"epoch_utc":case["epoch_utc"],"duration_s":100}},
                "result.json":{"request_sha256":"rq","windows_sha256":"win","run_id":"wrong"},"sites.json":{"sites":[]}}
        hashes={"request.json":"rq","windows.csv":"win","result.json":"res","sites.json":"sites"}
        with patch.object(cloud,"sha",side_effect=lambda p:hashes[Path(p).name]),patch.object(cloud,"load",side_effect=lambda p:values[Path(p).name]),patch.object(cloud,"read_windows",return_value=[]):
            with self.assertRaisesRegex(ValueError,"receipt run_id"):cloud.validate_case_inputs(case,Path("manifest.json"))
    def test_manifest_writes_auditable_synthetic_outputs(self):
        # Synthetic output/lineage exercise, never a real candidate cloud run.
        with plain_workspace_tempdir() as temp:
            base=Path(temp);(base/"control").mkdir()
            cloud.save(base/"control/CLOUD_METHOD.json",{"synthetic_unit_test":True})
            method_hash=cloud.sha(base/"control/CLOUD_METHOD.json")
            (base/"control/CLOUD_METHOD.sha256").write_text(method_hash)
            cloud.save(base/"request.json",{"run_id":"synthetic-source","mission":{"epoch_utc":"2025-01-01T00:00:00Z","duration_s":1000.}})
            cloud.write_csv(base/"windows.csv",[{"window_id":"synthetic-w","facility_id":"f","satellite_id":"s","start_s":100.,"end_s":101.}])
            cloud.save(base/"result.json",{"run_id":"synthetic-source","request_sha256":cloud.sha(base/"request.json"),"windows_sha256":cloud.sha(base/"windows.csv")})
            cloud.save(base/"sites.json",{"sites":[{"facility_id":"f"}]})
            case={"case_id":"synthetic-test","source_run_id":"synthetic-source","candidate_class":"A","comparison_role":"synthetic_unit_test",
                  "site_set":"synthetic","year":2025,"calendar_year":None,"epoch_utc":"2025-01-01T00:00:00Z",
                  "primary_start_s":0.,"primary_end_s":500.,"available_end_s":1000.,
                  "periods":[{"id":"test","start_s":0.,"end_s":500.,"calendar_year":None}]}
            for key,name in [("source_request","request.json"),("source_windows","windows.csv"),("source_result","result.json"),("site_file","sites.json")]:
                case[key]={"path":name,"sha256":cloud.sha(base/name)}
            cloud.save(base/"manifest.json",{"cloud_method_sha256":method_hash,"cases":[case]})
            result=cloud.run_manifest(base/"manifest.json",base/"output",base)
            self.assertEqual(result["status"],"passed")
            receipt=cloud.load(base/"output/ARTIFACT_MANIFEST.json")
            for file in receipt["files"]:self.assertEqual(cloud.sha(base/"output"/file["path"]),file["sha256"])
            with (base/"output/synthetic-test/pass_repetition_rows.csv").open(newline="",encoding="utf-8") as stream:
                rows=list(csv.DictReader(stream))
            self.assertEqual(len(rows),6*20*4)
            self.assertTrue(all(row["comparison_role"]=="synthetic_unit_test" for row in rows))
            self.assertTrue(all(row["source_run_id"]=="synthetic-source" for row in rows))

if __name__=="__main__":unittest.main()

