"""Stage4 assumed clouds on full-horizon passes and site P opportunities.

New-root interval/statistics modules only.  The original site simulate_clouds is
not edited.  Production requires ROOT's case manifest; legacy G regression is a
separate mode and never relabelled as a new orbit run.
"""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from collections import Counter,defaultdict
from statistics import mean,median
import argparse,csv,hashlib,json,math,sys
ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/"tools"))
import proposal_metrics as legacy
from proposal_cloud_continuous import continuous_coverage,full_calendar_trials
from constellation_metrics import build_passes,latency_statistics,TIERS,CLASSES

DAY=86400.
def load(p):return json.loads(Path(p).read_text(encoding="utf-8"))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def canonical(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
def save(p,x):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(x,indent=2,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8")
def write_csv(path,rows):
    with Path(path).open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else []);w.writeheader();w.writerows(rows)
def read_windows(path):
    with Path(path).open(encoding="utf-8",newline="") as f:
        return [dict(row,start_s=float(row["start_s"]),end_s=float(row["end_s"])) for row in csv.DictReader(f)]
def fraction(n,d):return {"count":n,"denominator":d,"percent":100*n/d if d else None}

def scenarios():
    return [(model,p,length) for p in [.3,.5] for model,length in
            [("independent_opportunity",None),("daily_markov",3.),("daily_markov",5.)]]

def ordered(events):
    return sorted(events,key=lambda e:(float(e["start_s"]),str(e.get("satellite_id","")),str(e["event_id"])))

def realization(events,epoch_utc,start_s,available_end_s,*,seed,unit_id,model,p,length,rep):
    """Full source horizon; callers subsequently view years/months/tiers."""
    events=ordered(events);epoch=legacy._epoch(epoch_utc)
    scenario=f"{model}:clear={p:.12g}:cloud_run={length}"
    rng=legacy._rng(seed,unit_id,scenario,rep)
    if model=="independent_opportunity":flags=[rng.random()<p for e in events]
    else:
        if length<1 or not 0<=(1-p)/(p*length)<=1:raise ValueError("Invalid stationary cloud transition")
        calendar=legacy._daily_calendar(epoch,start_s,available_end_s,None,start_s,available_end_s)
        state=rng.random()<p;states={}
        for i,row in enumerate(calendar):
            if i:state=(rng.random()>((1-p)/(p*length))) if state else (rng.random()<1/length)
            states[row["date_kst"]]=state
        flags=[states[legacy._date_at(epoch,float(e["start_s"])).isoformat()] for e in events]
    return flags

def clear_gaps(events,clear,selected,a,b):
    """Satellite pass gaps use visible unions, including crossing boundaries.

    Site-P gaps retain the unchanged legacy P-group semantics. Event start gaps
    remain gaps between pass STARTS, not between pieces of a visible union.
    """
    if not any("visible_intervals" in e for e in events):
        return dict(legacy._gaps(selected,a,b),gap_unit="legacy_site_P_group")
    intervals=sorted((max(a,float(left)),min(b,float(right))) for e in clear
                     for left,right in e["visible_intervals"] if float(left)<b and float(right)>a)
    union=[]
    for left,right in intervals:
        if not union or left>union[-1][1]:union.append([left,right])
        else:union[-1][1]=max(union[-1][1],right)
    gap=legacy._gaps([{"start_s":left,"end_s":right} for left,right in union],a,b)
    starts=sorted(float(e["start_s"]) for e in selected)
    gap["max_start_to_start_h"]=max((v-u for u,v in zip(starts,starts[1:])),default=None)
    if gap["max_start_to_start_h"] is not None:gap["max_start_to_start_h"]/=3600.
    gap["opportunities_overlapping_period"]=sum(any(float(left)<b and float(right)>a for left,right in e["visible_intervals"]) for e in clear)
    gap.update(gap_unit="clear_pass_visible_union",visible_union_intervals=len(union),visible_pieces_before_union=len(intervals))
    return gap

def event_statistics(events,clear,epoch_utc,period,available_end_s):
    epoch=legacy._epoch(epoch_utc);a=float(period["start_s"]);b=float(period["end_s"])
    calendar=legacy._daily_calendar(epoch,a,b,period.get("calendar_year"),0.,available_end_s)
    dates=[x["date_kst"] for x in calendar];date_set=set(dates)
    def inside(e):return a<=float(e["start_s"])<b and legacy._date_at(epoch,float(e["start_s"])).isoformat() in date_set
    source=[e for e in events if inside(e)];selected=[e for e in clear if inside(e)]
    daily=Counter(legacy._date_at(epoch,float(e["start_s"])).isoformat() for e in selected)
    trials=max(0,len(dates)-6);success=sum(any(daily[d] for d in dates[i:i+7]) for i in range(trials))
    fullsuccess,fulltrials=full_calendar_trials(dates,[x["full_24h_coverage"] for x in calendar],daily)
    exact=continuous_coverage([float(e["start_s"]) for e in selected],a,b) if b-a>7*DAY else {
        "covered_window_start_seconds":0.,"window_start_seconds":0.,"percent":None}
    gaps=clear_gaps(events,clear,selected,a,b)
    arrival_start=float(period.get("latency_arrival_start_s",a));arrival_end=float(period.get("latency_arrival_end_s",b))
    latency=latency_statistics([float(e["start_s"]) for e in clear],arrival_start,arrival_end,available_end_s=available_end_s)
    normal=float(period.get("normalization_days",(b-a)/DAY))
    return {"period_id":period["id"],"opportunities":len(source),"clear_opportunities":len(selected),
            "normalization_days":normal,"clear_per_day":len(selected)/normal,
            "clear_fraction":fraction(len(selected),len(source)),"seven_KST_dates":fraction(success,trials),
            "full_seven_KST_dates":fraction(fullsuccess,fulltrials),"continuous168h":exact,
            "gaps":gaps,"latency":latency,
            "calendar":{"date_count":len(dates),"partial_dates":[{"date_kst":x["date_kst"],"covered_hours":x["covered_hours"]} for x in calendar if not x["full_24h_coverage"]]},
            "latency_arrival_start_s":arrival_start,"latency_arrival_end_s":arrival_end,
            "latency_lookahead_end_s":available_end_s}

def pass_clouds(windows,facilities,case,periods,*,seed=20261115,repetitions=20):
    """One ANY draw stream, then deterministic strict-tier subsets."""
    passes=build_passes(windows,facilities,run_id=case["source_run_id"],site_set=case["site_set"],
                        candidate_class=case["candidate_class"])
    start=float(case["primary_start_s"]);horizon=float(case["available_end_s"])
    events=[dict(p,event_id=p["pass_id"]) for p in passes if start<=p["start_s"]<=horizon]
    events=ordered(events);rows=[];realizations=[]
    for model,p,length in scenarios():
        for rep in range(repetitions):
            flags=realization(events,case["epoch_utc"],start,horizon,seed=seed,
                unit_id=f"region:{case['site_set']}:{case['year']}",model=model,p=p,length=length,rep=rep)
            realization_hash=canonical({"ordered_event_ids":[e["event_id"] for e in events],"flags":flags})
            realizations.append({"case_id":case["case_id"],"candidate_class":case["candidate_class"],
                                 "site_set":case["site_set"],"year":case["year"],
                                 "model":model,"p":p,"cloud_run":length,"rep":rep,"seed":seed,
                                 "ordered_any_event_ids_sha256":canonical([e["event_id"] for e in events]),
                                 "clear_flags":flags,"realization_sha256":realization_hash})
            for tier in TIERS:
                eligible=[e for e in events if e["tier_"+tier]]
                clear=[e for e,flag in zip(events,flags) if flag and e["tier_"+tier]]
                for period in periods:
                    stats=event_statistics(eligible,clear,case["epoch_utc"],period,horizon)
                    rows.append(dict(case_id=case["case_id"],source_run_id=case["source_run_id"],
                                     candidate_class=case["candidate_class"],comparison_role=case["comparison_role"],
                                     site_set=case["site_set"],year=case["year"],unit_kind="regional_satellite_pass",
                                     tier=tier,model=model,clear_probability=p,mean_cloudy_run_days=length,
                                     repetition=rep,seed=seed,realization_sha256=realization_hash,statistics=stats))
    return passes,rows,realizations

def site_clouds(windows,facilities,case,periods,*,seed=20261115,repetitions=20):
    """Official unchanged legacy annual statistic plus matched extended draws."""
    start=float(case["primary_start_s"]);end=float(case["primary_end_s"]);horizon=float(case["available_end_s"])
    reference=legacy.simulate_clouds(windows,facilities,case["epoch_utc"],start,end,
        local_calendar_year=case.get("calendar_year",case["year"]),probabilities=(.3,.5),repetitions=repetitions,
        seed=seed,cloudy_run_lengths=(3,5),denominator_days=case.get("normalization_days",(end-start)/DAY),
        available_start_s=0.,available_end_s=horizon)
    epoch=legacy._epoch(case["epoch_utc"]);refmap={(x["facility_id"],x["model"],x["clear_probability_assumption"],x["mean_cloudy_run_days"],x["repetition"]):x for x in reference["repetition_rows"]}
    by_site=defaultdict(list)
    for w in windows:by_site[str(w["facility_id"])].append(w)
    rows=[]
    primary={"id":"year","start_s":start,"end_s":end,"calendar_year":case.get("calendar_year",case["year"]),
             "normalization_days":case.get("normalization_days",(end-start)/DAY)}
    for facility in facilities:
        fid=facility["facility_id"];groups=legacy.merge_accesses(by_site[fid],"P")
        events=ordered([dict(g,event_id="P:"+fid+":"+canonical([g["start_s"],g["end_s"]])[:20])
                        for g in groups if start<=float(g["start_s"])<=horizon])
        for model,p,length in scenarios():
            for rep in range(repetitions):
                flags=realization(events,case["epoch_utc"],start,horizon,seed=seed,unit_id=fid,
                                  model=model,p=p,length=length,rep=rep)
                clear=[e for e,flag in zip(events,flags) if flag]
                annual=event_statistics(events,clear,case["epoch_utc"],primary,horizon)
                old=refmap[fid,model,p,length,rep]
                if (annual["opportunities"]!=old["opportunities"] or annual["clear_opportunities"]!=old["clear_opportunities"]
                    or annual["seven_KST_dates"]["count"]!=old["rolling_7day_successes"]):
                    raise ValueError("Extended site stream failed unchanged legacy-year prefix check")
                digest=canonical({"events":[e["event_id"] for e in events],"clear_flags":flags})
                for period in periods:
                    stats=annual if period==primary else event_statistics(events,clear,case["epoch_utc"],period,horizon)
                    rows.append(dict(case_id=case["case_id"],source_run_id=case["source_run_id"],candidate_class=case["candidate_class"],
                                     comparison_role=case["comparison_role"],site_set=case["site_set"],year=case["year"],
                                     unit_kind="site_P",facility_id=fid,tier="point",model=model,clear_probability=p,
                                     mean_cloudy_run_days=length,repetition=rep,seed=seed,realization_sha256=digest,statistics=stats))
    return reference,rows

def summarize(rows):
    groups=defaultdict(list)
    for row in rows:
        key=(row["unit_kind"],row.get("facility_id","region"),row["tier"],row["model"],row["clear_probability"],row["mean_cloudy_run_days"],row["statistics"]["period_id"])
        groups[key].append(row)
    output=[]
    for key,values in groups.items():
        stats=[x["statistics"] for x in values];success=sum(x["seven_KST_dates"]["count"] for x in stats);trials=sum(x["seven_KST_dates"]["denominator"] for x in stats)
        covered=sum(x["continuous168h"]["covered_window_start_seconds"] for x in stats);startdomain=sum(x["continuous168h"]["window_start_seconds"] for x in stats)
        internal=[x["gaps"]["max_internal_gap_h"] for x in stats if x["gaps"]["max_internal_gap_h"] is not None]
        output.append({"unit_kind":key[0],"unit_id":key[1],"tier":key[2],"model":key[3],"p":key[4],"cloud_run":key[5],"period":key[6],
            "site_or_region_repetitions":len(values),"clear_count":sum(x["clear_opportunities"] for x in stats),
            "opportunity_trials":sum(x["opportunities"] for x in stats),"normalization_repetition_days":sum(x["normalization_days"] for x in stats),
            "mean_clear_per_day":mean(x["clear_per_day"] for x in stats),"seven_KST_dates":fraction(success,trials),
            "continuous168h":{"covered_start_seconds":covered,"start_domain_seconds":startdomain,"percent":100*covered/startdomain if startdomain else None},
            "median_longest_internal_gap_h":median(internal) if internal else None,"defined_internal_gap_repetitions":len(internal),
            "median_longest_censored_gap_h":median(x["gaps"]["max_gap_with_censored_edges_h"] for x in stats),
            "latency_quantiles":"Per-repetition exact/identified or right-censored envelopes are in raw rows; do not average null or censored upper bounds as exact."})
    return output

def flat_rows(rows):
    answer=[]
    for row in rows:
        s=row["statistics"];lat=s["latency"]
        value={k:v for k,v in row.items() if k!="statistics"}
        value.update(period_id=s["period_id"],opportunities=s["opportunities"],clear_opportunities=s["clear_opportunities"],
                     normalization_days=s["normalization_days"],clear_per_day=s["clear_per_day"],
                     clear_fraction_percent=s["clear_fraction"]["percent"],
                     seven_KST_successes=s["seven_KST_dates"]["count"],seven_KST_trials=s["seven_KST_dates"]["denominator"],
                     seven_KST_percent=s["seven_KST_dates"]["percent"],
                     full_7KST_successes=s["full_seven_KST_dates"]["count"],full_7KST_trials=s["full_seven_KST_dates"]["denominator"],
                     full_7KST_percent=s["full_seven_KST_dates"]["percent"],
                     continuous168h_covered_start_seconds=s["continuous168h"]["covered_window_start_seconds"],
                     continuous168h_start_domain_seconds=s["continuous168h"]["window_start_seconds"],
                     continuous168h_percent=s["continuous168h"]["percent"],
                     max_internal_gap_h=s["gaps"]["max_internal_gap_h"],max_censored_gap_h=s["gaps"]["max_gap_with_censored_edges_h"],
                     max_start_to_start_h=s["gaps"]["max_start_to_start_h"],latency_status=lat["status"],
                     latency_arrival_start_s=s["latency_arrival_start_s"],latency_arrival_end_s=s["latency_arrival_end_s"],
                     latency_arrival_seconds=lat["arrival_seconds"],latency_censored_arrival_seconds=lat["right_censored_arrival_seconds"],
                     latency_censored_percent=lat["right_censored_percent"],latency_median_s=lat["median_s"],latency_p90_s=lat["p90_s"],
                     latency_maximum_s=lat["maximum_s"],latency_bounds_json=json.dumps({k:v for k,v in lat.items() if k.endswith("_bounds")},separators=(",",":")),
                     partial_dates_json=json.dumps(s["calendar"]["partial_dates"],separators=(",",":")),available_end_s=s["latency_lookahead_end_s"])
        answer.append(value)
    return answer

def default_periods(case):
    year=int(case["year"]);epoch=legacy._epoch(case["epoch_utc"]);a=float(case["primary_start_s"]);b=float(case["primary_end_s"])
    first=datetime(year,1,1,tzinfo=legacy.KST);last=datetime(year+1,1,1,tzinfo=legacy.KST)
    arrival_start=(first.astimezone(timezone.utc)-epoch).total_seconds();arrival_end=(last.astimezone(timezone.utc)-epoch).total_seconds()
    result=[{"id":"year","start_s":a,"end_s":b,"calendar_year":case.get("calendar_year",year),
             "normalization_days":case.get("normalization_days",(b-a)/DAY),
             "latency_arrival_start_s":arrival_start,"latency_arrival_end_s":arrival_end}]
    for month in range(1,13):
        left=datetime(year,month,1,tzinfo=legacy.KST)
        right=datetime(year+1,1,1,tzinfo=legacy.KST) if month==12 else datetime(year,month+1,1,tzinfo=legacy.KST)
        lo=max(a,(left.astimezone(timezone.utc)-epoch).total_seconds());hi=min(b,(right.astimezone(timezone.utc)-epoch).total_seconds())
        if hi>lo:result.append({"id":f"m_{month:02}","start_s":lo,"end_s":hi,"calendar_year":None,"normalization_days":(right-left).days,
                              "latency_arrival_start_s":(left.astimezone(timezone.utc)-epoch).total_seconds(),
                              "latency_arrival_end_s":(right.astimezone(timezone.utc)-epoch).total_seconds()})
    return result

def validate_case_inputs(case,manifest_path):
    base=Path(manifest_path).resolve().parent
    def resolve(record):
        p=Path(record["path"]);p=p if p.is_absolute() else base/p
        if sha(p)!=record["sha256"]:raise ValueError("Source file hash mismatch: "+str(p))
        return p
    request_path=resolve(case["source_request"]);window_path=resolve(case["source_windows"]);result_path=resolve(case["source_result"])
    source=load(request_path);receipt=load(result_path)
    if source["run_id"]!=case["source_run_id"]:raise ValueError("source_run_id does not match real source request")
    if receipt["request_sha256"]!=sha(request_path) or receipt["windows_sha256"]!=sha(window_path):raise ValueError("Source request/window receipt mismatch")
    if "run_id" in receipt and receipt["run_id"]!=source["run_id"]:raise ValueError("Source receipt run_id mismatch")
    if "source_case_id" in case and receipt.get("case_id")!=case["source_case_id"]:raise ValueError("Source research case_id mismatch")
    if source["mission"]["epoch_utc"]!=case["epoch_utc"]:raise ValueError("Source epoch mismatch")
    horizon=float(source["mission"]["duration_s"])
    if not 0<=case["primary_start_s"]<case["primary_end_s"]<=case["available_end_s"]<=horizon:raise ValueError("Cloud arrival/lookahead outside proven source window horizon")
    if case["candidate_class"] not in CLASSES:raise ValueError("Missing/unrecognized explicit class")
    facility_path=resolve(case["site_file"]);facilities=load(facility_path)["sites"]
    periods=case.get("periods") or default_periods(case)
    arrival_start=min(float(p.get("latency_arrival_start_s",p["start_s"])) for p in periods)
    for period in periods:
        la=float(period.get("latency_arrival_start_s",period["start_s"]));lb=float(period.get("latency_arrival_end_s",period["end_s"]))
        if not la<lb<=case["available_end_s"]:raise ValueError("Latency arrivals outside proven source horizon")
    certificate_meta=None
    if arrival_start<0:
        certificate_path=resolve(case["initial_kst_solar_certificate"]);certificate=load(certificate_path)
        if certificate["status"]!="passed" or certificate["epoch_utc"]!=case["epoch_utc"] or certificate["year"]!=case["year"]:
            raise ValueError("Year-specific first KST9h solar certificate mismatch")
        epoch=legacy._epoch(case["epoch_utc"])
        ca=(legacy._epoch(certificate["observer_interval_utc"][0])-epoch).total_seconds()
        cb=(legacy._epoch(certificate["observer_interval_utc"][1])-epoch).total_seconds()
        certified={str(row["facility_id"]) for row in certificate["sites"] if row["no_sun_ge_30"] and row["continuous_upper_bound_deg"]<30.}
        if ca>arrival_start or cb<0 or any(str(f["facility_id"]) not in certified for f in facilities):
            raise ValueError("Unpropagated latency prefix lacks all-site solar proof")
        certificate_meta={"path":str(certificate_path),"sha256":sha(certificate_path),"verified_no_access_interval_s":[ca,cb]}
    return read_windows(window_path),facilities,{"request_path":str(request_path),"window_path":str(window_path),"source_duration_s":horizon,
            "initial_kst_solar_certificate":certificate_meta,
            "pass_source_policy":"Build passes over complete source windows. Annual Stage0 passes.csv is not used as a lookahead source."}

def run_manifest(input_path,output_path,root):
    input_path=Path(input_path).resolve();out=Path(output_path).resolve();root=Path(root).resolve()
    if not out.is_relative_to(root) or out.exists():raise ValueError("Fresh output in NEW root required")
    method=root/"control/CLOUD_METHOD.json";expected=(root/"control/CLOUD_METHOD.sha256").read_text().split()[0]
    if sha(method)!=expected:raise ValueError("Cloud method hash changed after freeze")
    request=load(input_path)
    if request["cloud_method_sha256"]!=expected:raise ValueError("Request uses another cloud method")
    out.mkdir(parents=True);save(out/"REQUEST.json",request);results=[]
    for case in request["cases"]:
        windows,facilities,provenance=validate_case_inputs(case,input_path)
        periods=case.get("periods") or default_periods(case);folder=out/case["case_id"];folder.mkdir()
        passes,passrows,draws=pass_clouds(windows,facilities,case,periods)
        site_reference,siterows=site_clouds(windows,facilities,case,periods)
        write_csv(folder/"full_horizon_any_passes.csv",[dict(p,facility_ids=json.dumps(p["facility_ids"]),member_window_ids=json.dumps(p["member_window_ids"]),visible_intervals=json.dumps(p["visible_intervals"])) for p in passes])
        with (folder/"pass_clear_realizations.jsonl").open("w",encoding="utf-8") as stream:
            for row in draws:stream.write(json.dumps(row,separators=(",",":"),allow_nan=False)+"\n")
        save(folder/"pass_repetition_rows.json",passrows);save(folder/"site_repetition_rows.json",siterows)
        write_csv(folder/"pass_repetition_rows.csv",flat_rows(passrows));write_csv(folder/"site_repetition_rows.csv",flat_rows(siterows))
        save(folder/"unchanged_site_annual_reference.json",site_reference)
        result={"status":"passed","case":case,"provenance":provenance,"pass_summaries":summarize(passrows),"site_summaries":summarize(siterows),
                "full_source_passes":len(passes),"raw_pass_repetition_view_rows":len(passrows),"raw_site_repetition_view_rows":len(siterows)}
        save(folder/"SUMMARY.json",result);results.append({"case_id":case["case_id"],"candidate_class":case["candidate_class"],"summary_sha256":sha(folder/"SUMMARY.json")})
    summary={"status":"passed","cloud_method_sha256":expected,"cases":results,"source_sha256":sha(Path(__file__)),
             "limitations":["All clear probabilities are synthetic assumptions, not weather/climate or imaging success.","Regional pass chains and per-site chains model different assumed spatial correlation.","Tier draws are common subsets of the any-pass realization; lookahead clear events never inflate primary counts.","Latency with missing future clear starts retains right-censored CDF bounds."]}
    save(out/"SUMMARY.json",summary)
    save(out/"ARTIFACT_MANIFEST.json",{"files":[{"path":p.relative_to(out).as_posix(),"sha256":sha(p)} for p in sorted(out.rglob("*")) if p.is_file() and p.name!="ARTIFACT_MANIFEST.json"]})
    return summary

def legacy_regression(root,prior,output):
    root=Path(root).resolve();prior=Path(prior).resolve();out=Path(output).resolve()
    if not out.is_relative_to(root) or out.exists():raise ValueError("Fresh NEW-root regression output required")
    method=root/"control/CLOUD_METHOD.json";expected=(root/"control/CLOUD_METHOD.sha256").read_text().split()[0]
    if sha(method)!=expected:raise ValueError("Cloud method freeze changed")
    out.mkdir(parents=True);windows=read_windows(prior/"runs/baseline__inc40/windows.csv");old=load(prior/"stageG/SUMMARY.json")
    scopes=old["architectures"]["baseline__inc40"];results=[]
    for scope,payload in scopes.items():
        site_name=scope.split("__",1)[0];facilities=load(root/"research_sites"/(site_name+".json"))["sites"];meta=payload["metadata"]
        actual=legacy.simulate_clouds(windows,facilities,"2025-01-01T00:00:00Z",meta["start_s"],meta["end_s"],
            local_calendar_year=2025 if scope.endswith("__year") else None,probabilities=(.3,.5),repetitions=20,
            seed=20261114,cloudy_run_lengths=(3,5),denominator_days=meta["normalization_days"],available_start_s=0.,available_end_s=444*DAY)
        path=prior/"stageG/raw"/("baseline__inc40__"+scope+".csv")
        with path.open(encoding="utf-8") as stream:reference=list(csv.DictReader(stream))
        rows=actual["repetition_rows"]
        if len(rows)!=len(reference):raise ValueError("Legacy row count mismatch: "+scope)
        def key(x):return (x["facility_id"],x["model"],float(x["clear_probability_assumption"]),float(x["mean_cloudy_run_days"]) if x["mean_cloudy_run_days"] not in [None,""] else None,int(x["repetition"]))
        ref={key(x):x for x in reference}
        for row in rows:
            before=ref[key(row)]
            for field,value in row.items():
                if value is None:ok=before[field]==""
                elif isinstance(value,(int,float)):ok=float(before[field])==value
                else:ok=before[field]==value
                if not ok:raise ValueError("Legacy field mismatch: "+scope+":"+field)
        write_csv(out/(scope+".csv"),rows)
        results.append({"scope":scope,"rows":len(rows),"original_raw_sha256":sha(path),"regenerated_sha256":sha(out/(scope+".csv"))})
    result={"status":"passed","kind":"Regression of unchanged copied proposal_metrics.simulate_clouds, original seed/per-period resets; not new orbit or cloud production.",
            "rows":sum(x["rows"] for x in results),"scopes":results,"cloud_method_sha256":expected,
            "simulate_clouds_source_sha256":sha(Path(legacy.__file__)),"source_sha256":sha(Path(__file__)),
            "old_result_read_only":True,"old_code_imported":False}
    save(out/"SUMMARY.json",result);return result

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--root",required=True);p.add_argument("--output",required=True)
    p.add_argument("--input");p.add_argument("--legacy-prior-root")
    args=p.parse_args()
    if args.legacy_prior_root:result=legacy_regression(args.root,args.legacy_prior_root,args.output)
    elif args.input:result=run_manifest(args.input,args.output,args.root)
    else:p.error("Provide ROOT case manifest --input, or --legacy-prior-root for regression only")
    print(json.dumps({"status":result["status"],"rows":result.get("rows"),"cases":len(result.get("cases",[]))}))

