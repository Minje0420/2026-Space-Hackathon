"""Stage1 solar feasibility and conservative constellation-pass upper bounds.

Only NEW-root copied physics is imported.  This is an illumination/interval
relaxation, not a search result and not a one-pass-per-orbit assumption.
"""
import os
for _thread_var in ("OMP_NUM_THREADS","OPENBLAS_NUM_THREADS","MKL_NUM_THREADS","NUMEXPR_NUM_THREADS"):
    os.environ[_thread_var]="1"
from pathlib import Path
from datetime import datetime,timezone,timedelta
from concurrent.futures import ProcessPoolExecutor,as_completed
from bisect import bisect_left
from collections import defaultdict
import argparse,csv,hashlib,json,math,sys,time

import numpy as np
from scipy.interpolate import CubicSpline

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT))
DAY=86400.
KST=timezone(timedelta(hours=9))
TIERS={"any":0.,"25pct":.25,"50pct":.5,"75pct":.75}


def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block:=stream.read(8*1024*1024):h.update(block)
    return h.hexdigest()


def load(path):return json.loads(Path(path).read_text(encoding="utf-8"))


def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8")


def write_csv(path,rows,columns=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if columns is None:columns=list(rows[0]) if rows else []
    with path.open("w",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader();writer.writerows(rows)


def local_frames():
    import src.frames as frame_module
    if not Path(frame_module.__file__).resolve().is_relative_to(ORBIT):
        raise RuntimeError("Refusing physics imported outside NEW work/orbit")
    return frame_module.FrameContext


def merge_intervals(intervals):
    merged=[]
    for a,b in sorted((float(a),float(b)) for a,b in intervals if b>=a):
        if merged and a<=merged[-1][1]+1e-9:merged[-1][1]=max(b,merged[-1][1])
        else:merged.append([a,b])
    return merged


def clip_intervals(intervals,left,right):
    return [[max(a,left),min(b,right)] for a,b in intervals if b>=left and a<=right]


def first_hit(intervals,after):
    for a,b in intervals:
        if b>=after:return max(float(a),float(after))
    return math.inf


def packing_upper_bound(intervals,gap_s=600.):
    """Maximum closed-interval event packing, with spacing >=gap."""
    if gap_s<=0:raise ValueError("Positive separation required")
    count=0;after=-math.inf
    for a,b in merge_intervals(intervals):
        hit=max(a,after)
        if hit<=b:
            n=int(math.floor((b-hit)/gap_s+1e-12))+1
            count+=n;after=hit+n*gap_s
    return count


def relaxed_pass_upper_bound(site_intervals,k,gap_s=600.,start_s=None):
    """Earliest-finish relaxation: distinct points, unlimited teleport/slew."""
    if k<1:raise ValueError("k must be positive")
    sets=[merge_intervals(x) for x in site_intervals]
    finite=[a for rows in sets for a,b in rows]
    if not finite or k>sum(bool(x) for x in sets):return 0
    after=min(finite) if start_s is None else float(start_s)
    count=0
    while True:
        hits=sorted(first_hit(rows,after) for rows in sets)
        finish=hits[k-1]
        if not math.isfinite(finish):return count
        count+=1;after=finish+gap_s
        if count>10000:raise RuntimeError("Nonterminating relaxed bound")


def midnight_is_dark(union_intervals,boundary,gap_s=600.):
    return not any(b>boundary-gap_s/2 and a<boundary+gap_s/2 for a,b in union_intervals)


def mask_intervals(mask,times):
    mask=np.asarray(mask,dtype=bool)
    changes=np.diff(np.r_[False,mask,False].astype(np.int8))
    starts=np.flatnonzero(changes==1);ends=np.flatnonzero(changes==-1)
    return [[float(times[a]),float(times[b])] for a,b in zip(starts,ends)]


def refine_enclosure(evaluate,a,b,ha,hb,rate,threshold,tolerance=.5,epsilon=1e-8):
    """Interval-Lipschitz proof: unknown leaves are retained in the outer set."""
    inner=[];outer=[];stack=[(float(a),float(b),float(ha),float(hb))]
    while stack:
        left,right,hl,hr=stack.pop();width=right-left
        upper=min(hl+rate*width,hr+rate*width)+epsilon
        lower=max(hl-rate*width,hr-rate*width)-epsilon
        if upper<threshold:continue
        if lower>=threshold:
            inner.append([left,right]);outer.append([left,right]);continue
        if width<=tolerance:
            outer.append([left,right]);continue
        middle=(left+right)/2;hm=float(evaluate(middle))
        stack.append((middle,right,hm,hr));stack.append((left,middle,hl,hm))
    return merge_intervals(inner),merge_intervals(outer)


def derivative_direction_bounds(coefficients,widths,ground_radius_max=6378137.,rounding=1e-10):
    """Analytic triangle bounds for a literal cubic Sun vector on each segment."""
    c=np.asarray(coefficients);dt=np.asarray(widths)
    component=(np.abs(c[2])+2*np.abs(c[1])*dt[:,None]+3*np.abs(c[0])*dt[:,None]**2)
    speed=np.sqrt(np.sum(component*component,axis=1))*(1+rounding)
    lower_distance=(np.sqrt(np.sum(c[3]*c[3],axis=1))-ground_radius_max-speed*dt)*(1-rounding)
    if np.any(lower_distance<=0):raise ValueError("Cannot enclose topocentric Sun direction")
    return np.rad2deg(speed/lower_distance)*(1+rounding)


class SunCurve:
    def __init__(self,times,coefficients,nodes,ground,up,rates):
        self.times=np.asarray(times);self.c=coefficients;self.nodes=nodes
        self.ground=np.asarray(ground);self.up=np.asarray(up);self.rates=np.asarray(rates)
        if abs(float(np.linalg.norm(self.up))-1)>1e-12:
            raise ValueError("Expected frozen WGS84 unit outward normal")
    def altitude(self,seconds):
        t=float(seconds)
        if t<self.times[0] or t>self.times[-1]:raise ValueError("No Sun-curve extrapolation")
        i=int(np.searchsorted(self.times,t,side="right")-1)
        i=max(0,min(i,len(self.times)-2));tau=t-self.times[i]
        v=((self.c[0,i]*tau+self.c[1,i])*tau+self.c[2,i])*tau+self.c[3,i]-self.ground
        return float(np.rad2deg(np.arcsin(np.clip(v@self.up/np.linalg.norm(v),-1,1))))
    def node_altitudes(self):
        v=np.asarray(self.nodes)-self.ground
        return np.rad2deg(np.arcsin(np.clip(np.einsum("ij,j->i",v,self.up)/np.linalg.norm(v,axis=1),-1,1)))


def solar_enclosure(curve,threshold,tolerance=.5,epsilon=1e-8):
    h=curve.node_altitudes();dt=np.diff(curve.times);rate=curve.rates
    upper=np.minimum(h[:-1]+rate*dt,h[1:]+rate*dt)+epsilon
    lower=np.maximum(h[:-1]-rate*dt,h[1:]-rate*dt)-epsilon
    lit=lower>=threshold;uncertain=(upper>=threshold)&~lit
    inner=mask_intervals(lit,curve.times);outer=list(inner)
    for i in np.flatnonzero(uncertain):
        inside,outside=refine_enclosure(curve.altitude,curve.times[i],curve.times[i+1],
                                      h[i],h[i+1],rate[i],threshold,tolerance,epsilon)
        inner.extend(inside);outer.extend(outside)
    return merge_intervals(inner),merge_intervals(outer),h


def _site_points(root):
    sets={}
    for name,file in [("K63","K68_origin_lat0.0_lon0.0.json"),("N8","N8_sites.json")]:
        data=load(root/"research_sites"/file);sets[name]=data["sites"]
    if len(sets["K63"])!=63 or len(sets["N8"])!=8:raise ValueError("Frozen site counts changed")
    return sets


def prepare_basis(root,output,year,frame_cache=None):
    frames=local_frames()(f"{year}-01-01T00:00:00Z")
    days=(datetime(year+1,1,1)-datetime(year,1,1)).days;extended=days+79
    folder=output/"solar_basis";folder.mkdir()
    main_times=np.arange(0.,extended*DAY+1.,60.)
    source={}
    if frame_cache and (Path(frame_cache)/"sun_itrs.npy").is_file():
        path=Path(frame_cache)
        if not path.resolve().is_relative_to(root):raise ValueError("Frame cache must be copied into NEW root")
        previous=load(path/"metadata.json");available=np.load(path/"times.npy")
        if len(available)<len(main_times) or not np.array_equal(available[:len(main_times)],main_times):
            raise ValueError("Frame cache has different knots/domain")
        # Entire available spline domain is retained: a subset would change
        # not-a-knot boundary coefficients and cease to match frozen access.
        main_times=available;main_sun=np.load(path/"sun_itrs.npy")
        source={"copied_frame_cache":str(path.relative_to(root)),
                "times_sha256":sha(path/"times.npy"),"sun_sha256":sha(path/"sun_itrs.npy"),
                "copied_metadata":previous}
    else:
        main_sun=np.empty((len(main_times),3))
        for left in range(0,len(main_times),12000):
            right=min(left+12000,len(main_times));main_sun[left:right]=frames.sun_itrs(main_times[left:right])
        source={"generated_from":"NEW copied src.frames.FrameContext","epoch_utc":f"{year}-01-01T00:00:00Z"}
    negative_times=np.arange(-DAY-9*3600.,1.,60.)
    negative_sun=frames.sun_itrs(negative_times)
    c_main=CubicSpline(main_times,main_sun,axis=0).c
    c_negative=CubicSpline(negative_times,negative_sun,axis=0).c
    times=np.r_[negative_times[:-1],main_times]
    coefficients=np.concatenate((c_negative,c_main),axis=1)
    nodes=np.vstack((negative_sun[:-1],main_sun))
    rates=derivative_direction_bounds(coefficients,np.diff(times))
    for name,value in [("times",times),("coefficients",coefficients),("sun_itrs",nodes),("rate_deg_s",rates)]:
        np.save(folder/(name+".npy"),value)
    metadata={"year":year,"epoch_utc":f"{year}-01-01T00:00:00Z","annual_days":days,
              "main_positive_domain_days":(main_times[-1]-main_times[0])/DAY,
              "time_origin":"UTC epoch plus physical SI seconds; KST local dates",
              "negative_prefix":"Observer-Sun-only extension; positive-domain spline remains unmodified",
              "solar_model":"Frozen geocentric apparent Sun -> ITRS; observer topocentric correction and WGS84 normal",
              "direction_rate_enclosure_deg_s":{"minimum":float(rates.min()),"maximum":float(rates.max())},
              "source":source,"frame_metadata":frames.metadata(),
              "scope":"Analytical Lipschitz envelope of literal cubic interpolation, not observed atmosphere/weather/EOP truth."}
    save(folder/"metadata.json",metadata)
    return metadata


def site_job(job):
    root=Path(job["root"]);output=Path(job["output"]);folder=output/"solar_basis";facility=job["facility"]
    frames=local_frames();ground,up=frames.ground(facility)
    times=np.load(folder/"times.npy",mmap_mode="r");coeff=np.load(folder/"coefficients.npy",mmap_mode="r")
    nodes=np.load(folder/"sun_itrs.npy",mmap_mode="r");rates=np.load(folder/"rate_deg_s.npy",mmap_mode="r")
    curve=SunCurve(times,coeff,nodes,ground,up,rates)
    year=job["year"];days=(datetime(year+1,1,1)-datetime(year,1,1)).days;rows=[];intervals={}
    for threshold in [30.,25.,20.]:
        inner,outer,h=solar_enclosure(curve,threshold,.5,1e-8)
        intervals[str(int(threshold))]={"inner":inner,"outer":outer}
        for day in range(days):
            left=-9*3600+day*DAY;right=left+DAY;ins=clip_intervals(inner,left,right);outs=clip_intervals(outer,left,right)
            inner_s=sum(b-a for a,b in ins);outer_s=sum(b-a for a,b in outs)
            status="certified_unavailable" if not outs else "certified_positive_window" if inner_s>0 else "numerically_ambiguous"
            date=(datetime(year,1,1)+timedelta(days=day)).date().isoformat()
            start_hour=(outs[0][0]-left)/3600 if outs else None
            end_hour=(outs[-1][1]-left)/3600 if outs else None
            begin=int(np.searchsorted(times,left,side="left"));end=int(np.searchsorted(times,right,side="right"))
            sample=h[begin:end]
            rows.append({"date_kst":date,"month":int(date[5:7]),"site_set":job["site_set"],"facility_id":facility["facility_id"],
                         "latitude_deg":facility["latitude_deg"],"longitude_deg":facility["longitude_deg"],
                         "sun_threshold_deg":threshold,"threshold_role":"headline" if threshold==30 else "labelled_sensitivity_only",
                         "illumination_status":status,"inner_allowed_s":inner_s,"outer_allowed_s":outer_s,
                         "first_allowed_outer_kst_hour":start_hour,"last_allowed_outer_kst_hour":end_hour,
                         "sampled_max_sun_elevation_deg":float(sample.max()),
                         "outer_intervals_epoch_s":json.dumps(outs,separators=(",",":")),
                         "inner_intervals_epoch_s":json.dumps(ins,separators=(",",":"))})
    path=output/"parts"/(facility["facility_id"]+".json")
    save(path,{"site_set":job["site_set"],"facility":facility,"rows":rows,"intervals":intervals})
    return {"path":str(path),"sha256":sha(path),"facility_id":facility["facility_id"],"rows":len(rows)}


def boundary_audit(output,sites,year):
    """Fresh year-specific observer calculation; never reuses the2025 proof."""
    frames=local_frames()(f"{year}-01-01T00:00:00Z")
    times=np.arange(-9*3600.,1.,60.);sun=frames.sun_itrs(times)
    coeff=CubicSpline(times,sun,axis=0).c
    rates=derivative_direction_bounds(coeff,np.diff(times));rows=[]
    for site_set,facilities in sites.items():
        for f in facilities:
            ground,up=frames.ground(f);curve=SunCurve(times,coeff,sun,ground,up,rates);h=curve.node_altitudes()
            upper=np.minimum(h[:-1]+rates*np.diff(times),h[1:]+rates*np.diff(times))+1e-8
            maximum=float(upper.max())
            rows.append({"site_set":site_set,"facility_id":f["facility_id"],
                         "sampled_max_sun_elevation_deg":float(h.max()),"continuous_upper_bound_deg":maximum,
                         "no_sun_ge_30":maximum<30.,"no_sun_ge_25":maximum<25.,"no_sun_ge_20":maximum<20.})
    report={"year":year,"epoch_utc":f"{year}-01-01T00:00:00Z","status":"passed" if all(x["no_sun_ge_30"] for x in rows) else "not_proven",
            "observer_interval_utc":[f"{year-1}-12-31T15:00:00Z",f"{year}-01-01T00:00:00Z"],
            "method":"Independent year-specific literal Sun cubic; conservative per-segment analytic direction-rate Lipschitz bound.",
            "continuous_upper_bound_max_deg":max(x["continuous_upper_bound_deg"] for x in rows),
            "direction_rate_upper_max_deg_s":float(rates.max()),"sites":rows,"frame_metadata":frames.metadata(),
            "limitation":"Observer-Sun boundary proof only; no orbit propagation in the previous year."}
    save(output/f"initial_kst_day_solar_{year}.json",report);return report


def assemble(output,sites,year,parts):
    days=(datetime(year+1,1,1)-datetime(year,1,1)).days
    all_data=[load(p["path"]) for p in parts];solar_rows=[row for d in all_data for row in d["rows"]]
    solar_rows.sort(key=lambda x:(x["sun_threshold_deg"],x["date_kst"],x["site_set"],x["facility_id"]))
    write_csv(output/"daily_solar_windows.csv",solar_rows)
    write_csv(output/"solar_impossible_site_dates.csv",[x for x in solar_rows if x["illumination_status"]=="certified_unavailable"],list(solar_rows[0]))
    monthly_groups=defaultdict(list)
    for row in solar_rows:monthly_groups[row["site_set"],row["latitude_deg"],row["month"],row["sun_threshold_deg"]].append(row)
    monthly=[]
    for (site_set,lat,month,h),rows in sorted(monthly_groups.items()):
        zero=sum(x["illumination_status"]=="certified_unavailable" for x in rows)
        possible=sum(x["illumination_status"]=="certified_positive_window" for x in rows)
        starts=[x["first_allowed_outer_kst_hour"] for x in rows if x["first_allowed_outer_kst_hour"] is not None]
        ends=[x["last_allowed_outer_kst_hour"] for x in rows if x["last_allowed_outer_kst_hour"] is not None]
        monthly.append({"site_set":site_set,"latitude_band_deg":lat,"month":month,"sun_threshold_deg":h,
                        "site_count":len({x["facility_id"] for x in rows}),"site_days":len(rows),
                        "certified_solar_impossible_site_days":zero,"solar_impossible_percent":100*zero/len(rows),
                        "certified_solar_capable_site_days":possible,"ambiguous_site_days":len(rows)-zero-possible,
                        "earliest_outer_start_kst_hour":min(starts) if starts else None,
                        "latest_outer_end_kst_hour":max(ends) if ends else None,
                        "inner_allowed_s_mean":float(np.mean([x["inner_allowed_s"] for x in rows])),
                        "outer_allowed_s_min":min(x["outer_allowed_s"] for x in rows),
                        "outer_allowed_s_median":float(np.median([x["outer_allowed_s"] for x in rows])),
                        "outer_allowed_s_max":max(x["outer_allowed_s"] for x in rows)})
    write_csv(output/"monthly_latitude_bands.csv",monthly)
    bounds=[];dark_checks=[];byset={name:[d for d in all_data if d["site_set"]==name] for name in sites}
    for site_set,data in byset.items():
        n=len(data)
        for threshold in [30,25,20]:
            h=str(threshold);union=merge_intervals([w for d in data for w in d["intervals"][h]["outer"]])
            boundaries=[-9*3600+day*DAY for day in range(days+1)]
            flags=[midnight_is_dark(union,b) for b in boundaries]
            dark_checks.append({"site_set":site_set,"sun_threshold_deg":threshold,"midnights_checked":len(flags),
                                "all_dark_gap_at_least600s":all(flags),"failed_day_indices":[i for i,x in enumerate(flags) if not x]})
            for day in range(days):
                left=boundaries[day];right=boundaries[day+1];windows=[clip_intervals(d["intervals"][h]["outer"],left,right) for d in data]
                positive=sum(bool(w) for w in windows);u=packing_upper_bound([x for w in windows for x in w]);resources=sum(packing_upper_bound(w) for w in windows)
                for tier,fraction in TIERS.items():
                    k=1 if tier=="any" else math.ceil(fraction*n)
                    guarded=flags[day] and flags[day+1]
                    relaxed=relaxed_pass_upper_bound(windows,k,start_s=left) if guarded else u
                    if guarded:
                        # Both are proven relaxations; taking their minimum is safe.
                        relaxed=min(relaxed,u,resources//k)
                    date=(datetime(year,1,1)+timedelta(days=day)).date().isoformat()
                    bounds.append({"date_kst":date,"month":int(date[5:7]),"site_set":site_set,"sun_threshold_deg":threshold,
                                   "threshold_role":"headline" if threshold==30 else "labelled_sensitivity_only",
                                   "tier":tier,"point_count":n,"required_distinct_points":k,
                                   "solar_possible_points_outer":positive,"solar_impossible_points":n-positive,
                                   "midnight_isolation_proved":guarded,"per_satellite_relaxed_upper":relaxed,
                                   "three_satellite_pass_upper":3*relaxed,
                                   "certified_tier_solar_impossible":guarded and positive<k,
                                   "bound_type":"proved_loose_solar_interval_relaxation" if guarded else "start_only_packing_due_to_midnight_bridge",
                                   "no_orbital_period_assumption":True})
    write_csv(output/"daily_relaxed_pass_bounds.csv",bounds)
    winter=[];groups=defaultdict(list)
    for row in bounds:
        if row["month"] in [11,12,1]:groups[row["site_set"],row["sun_threshold_deg"],row["tier"],row["month"]].append(row)
    for (site_set,h,tier,month),rows in sorted(groups.items()):
        vals=[x["three_satellite_pass_upper"] for x in rows]
        zero=sum(x["certified_tier_solar_impossible"] for x in rows)
        winter.append({"site_set":site_set,"sun_threshold_deg":h,"threshold_role":"headline" if h==30 else "sensitivity_only",
                       "tier":tier,"month":month,"calendar_days":len(rows),"upper_pass_count_total":sum(vals),
                       "upper_passes_per_day":sum(vals)/len(rows),"daily_upper_min":min(vals),"daily_upper_max":max(vals),
                       "solar_impossible_tier_days":zero,"solar_impossible_tier_percent":100*zero/len(rows),
                       "interpretation":"Proved loose upper, not attainable or best observed; ignores orbit/pointing/dwell."})
    write_csv(output/"monthly_winter_bounds.csv",winter)
    save(output/"midnight_dark_gap_checks.json",dark_checks)
    return solar_rows,monthly,bounds,winter,dark_checks


def make_figures(root,output,monthly,winter):
    os.environ.setdefault("MPLCONFIGDIR",str(root/"control/matplotlib_bounds_cache"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    candidates=list((root/"assets").glob("*Sans*"))+list((root/"assets/fonts").glob("*Sans*"))
    font=None
    for name in ["Malgun Gothic","Noto Sans CJK KR","NanumGothic"]:
        try:font=font_manager.findfont(name,fallback_to_default=False);break
        except ValueError:pass
    if font is None and candidates:font=str(candidates[0])
    if font is None:return {"status":"not_run","reason":"Korean font unavailable; data and reproducible plot code retained."}
    fp=font_manager.FontProperties(fname=font);plt.rcParams["font.family"]=fp.get_name();plt.rcParams["axes.unicode_minus"]=False
    folder=output/"figures";folder.mkdir();artifacts=[]
    fig,ax=plt.subplots(figsize=(11,6))
    for lat in sorted({x["latitude_band_deg"] for x in monthly if x["site_set"]=="K63"}):
        rows=sorted([x for x in monthly if x["site_set"]=="K63" and x["sun_threshold_deg"]==30 and x["latitude_band_deg"]==lat],key=lambda x:x["month"])
        ax.plot([x["month"] for x in rows],[x["outer_allowed_s_median"]/3600 for x in rows],label=f"{lat:g}°N")
    ax.set(xlabel="2025년 한국 표준시 월",ylabel="태양 고도30도 허용 시간 / 일 (시간)",title="위도별 태양 허용 시간의 보수적 외포락")
    ax.legend(ncol=3);fig.tight_layout();p=folder/"illumination_by_latitude.png";fig.savefig(p,dpi=160);plt.close(fig);artifacts.append(p)
    fig,ax=plt.subplots(figsize=(11,6))
    for tier in TIERS:
        rows=[x for x in winter if x["site_set"]=="K63" and x["sun_threshold_deg"]==30 and x["tier"]==tier]
        values={x["month"]:x["upper_passes_per_day"] for x in rows};ax.plot([0,1,2],[values[m] for m in [11,12,1]],marker="o",label=tier)
    ax.set(xticks=[0,1,2],xticklabels=["11","12","1"],xlabel="월",ylabel="3위성의 통과 / 일 상한",title="겨울 태양 구간의 증명된 느슨한 완화 상한")
    ax.legend();fig.text(.5,.01,"궤도·지향·유한 응시를 무시한 상한. 달성 가능값이나 탐색 최선값이 아니다.",ha="center")
    fig.tight_layout(rect=(0,.04,1,1));p=folder/"winter_relaxed_upper_bounds.png";fig.savefig(p,dpi=160);plt.close(fig);artifacts.append(p)
    return {"status":"passed","font":font,"artifacts":[{"path":str(p.relative_to(output)),"sha256":sha(p)} for p in artifacts]}


def run(root,output,year,workers,frame_cache=None,no_plots=False):
    root=Path(root).resolve();output=Path(output).resolve()
    if not output.is_relative_to(root):raise ValueError("Outputs must stay inside NEW root")
    forbidden=["20261114_orbit_proposal_check","methane_project"]
    if any(x in output.parts for x in forbidden):raise ValueError("Read-only result/original output target")
    if output.exists():raise FileExistsError("Use a fresh Stage1 output folder")
    frozen=root/"control/CONSTELLATION_DEFINITIONS.json";definition=root/"control/BOUNDS_DEFINITIONS_PROPOSED.json"
    freeze=load(frozen);expected=freeze["documents"]["BOUNDS_DEFINITIONS_PROPOSED.json"]["sha256"]
    if sha(definition)!=expected:raise ValueError("Bounds definitions differ from pre-search freeze")
    sites=_site_points(root);output.mkdir(parents=True)
    request={"bounds_request_schema_version":"1.0","year":year,"site_sets":{k:[f["facility_id"] for f in v] for k,v in sites.items()},
             "frozen_definitions":{"path":str(frozen.relative_to(root)),"sha256":sha(frozen)},
             "bounds_definition_sha256":expected,"thresholds_deg":[30,25,20],"workers":workers,
             "source_sha256":sha(Path(__file__)),"scope":"Observer illumination and proved loose interval relaxation; not a candidate search/empirical maximum."}
    save(output/"REQUEST.json",request);begin=time.monotonic()
    basis=prepare_basis(root,output,year,frame_cache);jobs=[]
    for name,facilities in sites.items():
        for f in facilities:jobs.append({"root":str(root),"output":str(output),"year":year,"site_set":name,"facility":f})
    parts=[]
    with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
        for future in as_completed([pool.submit(site_job,j) for j in jobs]):
            parts.append(future.result())
            save(output/"PROGRESS.json",{"completed_sites":len(parts),"total_sites":len(jobs),"elapsed_s":time.monotonic()-begin})
    solar,monthly,bounds,winter,dark=assemble(output,sites,year,parts)
    initial=[boundary_audit(output,sites,y) for y in [2025,2024]]
    constants=load(root/"control/PREVIOUS_DEFINITIONS.json")["constants"]
    periods={str(h):2*math.pi*math.sqrt((constants["equatorial_radius_m"]+h*1000)**3/constants["mu_m3_s2"]) for h in [450,500,550]}
    save(output/"kepler_period_reference.json",{"period_s_by_altitude_km":periods,"status":"two_body_reference_only",
         "not_a_universal_J2_pass_count_bound":True,"reason":"A period alone does not prove one Korea pass per orbit; no ascending/descending/apex simplification is assumed."})
    figures={"status":"not_run","reason":"--no-plots; data and plotting code retained"} if no_plots else make_figures(root,output,monthly,winter)
    summary={"bounds_summary_schema_version":"1.0","status":"passed" if all(x["all_dark_gap_at_least600s"] for x in dark) else "passed_with_midnight_fallback",
             "year":year,"definition_sha256":expected,"unmodified_previous_physics_sha256":freeze["previous_definitions_sha256"],
             "site_counts":{k:len(v) for k,v in sites.items()},"daily_solar_rows":len(solar),"daily_tier_bound_rows":len(bounds),
             "monthly_latitude_rows":len(monthly),"winter_summary_rows":len(winter),"winter_bounds":winter,
             "midnight_dark_gap_checks":dark,"initial_KST_first9h":[{k:v for k,v in x.items() if k!="sites"} for x in initial],
             "solar_basis":basis,"figures":figures,"elapsed_s":time.monotonic()-begin,
             "bound_proof":"At each lower start t select the kth earliest future permitted distinct-site hit Fk(t), count one relaxed pass, continue atFk(t)+600. Every real pass ends no earlier; induction gives a conservative upper. Three satellites multiply count by3.",
             "limitations":["Proved relative to the declared literal cubic Sun interpolation and conservative numerical allowance, not observed atmosphere/refraction truth.",
                            "The relaxation ignores orbital geometry/altitude, finite slew/dwell and mutual phasing; it can be very loose and is not an attainable value.",
                            "Kepler periods are explanatory references only; no one-orbit-one-pass theorem is assumed.",
                            "Solar-capable days need not be reachable by a candidate. Do not call a low achieved/bound share recoverable margin.",
                            "25/20degree values are labelled sensitivity, not mission-specified results."]}
    save(output/"SUMMARY.json",summary)
    artifacts=[{"path":str(p.relative_to(output)),"sha256":sha(p),"size_bytes":p.stat().st_size} for p in sorted(output.rglob("*")) if p.is_file() and p.name!="ARTIFACT_MANIFEST.json"]
    save(output/"ARTIFACT_MANIFEST.json",{"status":"passed","files":artifacts})
    return summary


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--root",required=True);parser.add_argument("--output")
    parser.add_argument("--year",type=int,default=2025);parser.add_argument("--workers",type=int,default=os.cpu_count() or 1)
    parser.add_argument("--frame-cache");parser.add_argument("--no-plots",action="store_true")
    args=parser.parse_args();root=Path(args.root);output=Path(args.output) if args.output else root/"stage1"
    result=run(root,output,args.year,args.workers,args.frame_cache,args.no_plots)
    print(json.dumps({"status":result["status"],"year":result["year"],"rows":result["daily_solar_rows"],"elapsed_s":result["elapsed_s"]}))

