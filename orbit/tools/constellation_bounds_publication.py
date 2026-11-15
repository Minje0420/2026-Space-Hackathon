"""Publish Stage1 joins/figures and resolve retained uncertainty without rerunning physics."""
from pathlib import Path
from collections import defaultdict,Counter
from datetime import datetime,timezone
import argparse,csv,hashlib,json,math,shutil,sys
import numpy as np
ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/"tools"));sys.path.insert(0,str(ORBIT))
import constellation_bounds as bounds


def power_to_bernstein(power):
    power=np.asarray(power,dtype=float);n=len(power)-1
    return np.array([sum(power[k]*math.comb(i,k)/math.comb(n,k) for k in range(i+1)) for i in range(n+1)])


def polynomial_solar_exclusion(coefficients,ground,up,width=60.,threshold_deg=30.,scale=1.5e11):
    """P=(up.v)^2-sin(H)^2(v.v)<0 suffices to disprove h>=H."""
    c=np.asarray(coefficients)
    v=np.stack([(c[3]-ground)/scale,c[2]*width/scale,c[1]*width**2/scale,c[0]*width**3/scale])
    w=v@up;p=np.polynomial.polynomial.polymul(w,w)
    squared=sum(np.polynomial.polynomial.polymul(v[:,j],v[:,j]) for j in range(3))
    p=p-math.sin(math.radians(threshold_deg))**2*squared
    bernstein=power_to_bernstein(p)
    # A fixed1e-10 outward allowance is the frozen numerical safety scale.
    upper=float(bernstein.max())+1e-10
    return {"power_coefficients":p.tolist(),"bernstein_coefficients":bernstein.tolist(),
            "outward_allowance":1e-10,"polynomial_upper_bound":upper,
            "certified_excluded":upper<0}


def supplementary_ambiguity_certificates(root,output,solar):
    basis=root/"stage1/solar_basis";times=np.load(basis/"times.npy",mmap_mode="r")
    coefficients=np.load(basis/"coefficients.npy",mmap_mode="r")
    sites={f["facility_id"]:f for fs in bounds._site_points(root).values() for f in fs}
    records=[]
    for row in solar:
        if row["illumination_status"]!="numerically_ambiguous":continue
        ground,up=bounds.local_frames().ground(sites[row["facility_id"]])
        outer=json.loads(row["outer_intervals_epoch_s"]);indices=set()
        for a,b in outer:
            start=max(0,int(np.searchsorted(times,a,side="right")-1))
            end=min(len(times)-2,int(np.searchsorted(times,b,side="left")))
            indices.update(range(start,end+1))
        pieces=[]
        for i in sorted(indices):
            proof=polynomial_solar_exclusion(coefficients[:,i,:],ground,up,
                                             float(times[i+1]-times[i]),float(row["sun_threshold_deg"]))
            pieces.append(dict(proof,segment_start_s=float(times[i]),segment_end_s=float(times[i+1])))
        proved=bool(pieces) and all(x["certified_excluded"] for x in pieces)
        records.append({"date_kst":row["date_kst"],"facility_id":row["facility_id"],"site_set":row["site_set"],
                        "threshold_deg":float(row["sun_threshold_deg"]),"status":"certified_unavailable_supplement" if proved else "still_ambiguous",
                        "original_status":row["illumination_status"],"original_outer_intervals":outer,
                        "same_frozen_predicate":True,"primary_CSV_and_bounds_unchanged":True,
                        "coefficient_file_sha256":bounds.sha(basis/"coefficients.npy"),"segments":pieces,
                        "proof":"All times outside the retained outer interval were already excluded by the primary Lipschitz proof. Bernstein convex-hull upper bounds exclude every cubic segment covering the retained interval. No threshold/epoch/site or primary bound is changed."})
    result={"status":"passed","supplement_schema_version":"1.0","kind":"Additional numerical proof only; primary Stage1 outputs remain unchanged.",
            "primary_summary_sha256":bounds.sha(root/"stage1/SUMMARY.json"),"records":records}
    bounds.save(output/"ambiguity_polynomial_certificates.json",result)
    return records


def site_day_attribution(daily,solar):
    counts={(x["facility_id"],x["date_kst"]):int(x["p_count"]) for x in daily}
    rows=[]
    for item in solar:
        if float(item["sun_threshold_deg"])!=30:continue
        count=counts[item["facility_id"],item["date_kst"]]
        state=item["illumination_status"]
        rows.append({"date_kst":item["date_kst"],"month":int(item["month"]),"site_set":item["site_set"],
                     "facility_id":item["facility_id"],"P_opportunities":count,"solar_status":state,
                     "zero_due_to_certified_solar_impossibility":state=="certified_unavailable" and count==0,
                     "zero_on_solar_capable_day":state=="certified_positive_window" and count==0,
                     "two_or_more_on_solar_capable_day":state=="certified_positive_window" and count>=2,
                     "ambiguous_solar_day":state=="numerically_ambiguous"})
        if state=="certified_unavailable" and count:
            raise ValueError("Observed access on a certified dark day; investigate: "+str(rows[-1]))
    return rows


def publish(root,previous,output):
    root=Path(root).resolve();previous=Path(previous).resolve();output=Path(output).resolve()
    if not output.is_relative_to(root) or previous==root:raise ValueError("Separate read-only prior input/new output required")
    if output.exists():raise FileExistsError("New publication output folder required")
    output.mkdir(parents=True)
    with (root/"stage1/daily_solar_windows.csv").open(encoding="utf-8") as f:solar=list(csv.DictReader(f))
    certificates=supplementary_ambiguity_certificates(root,output,solar)
    attribution=[];input_records=[]
    for label,key in [("K63","K68_origin_lat0.0_lon0.0"),("N8","N8_sites")]:
        source=previous/"runs/baseline__inc40/daily_counts"/(key+"__year.csv")
        target=output/"inputs"/source.name;target.parent.mkdir(exist_ok=True)
        shutil.copyfile(source,target)
        if bounds.sha(source)!=bounds.sha(target):raise RuntimeError("Prior data copy failed")
        input_records.append({"source_read_only_path":str(source),"copy_path":str(target.relative_to(root)),"sha256":bounds.sha(target)})
        with target.open(encoding="utf-8") as f:daily=list(csv.DictReader(f))
        attribution.extend(site_day_attribution(daily,[x for x in solar if x["site_set"]==label]))
    bounds.write_csv(output/"original_site_day_attribution.csv",attribution)
    grouped=defaultdict(list)
    for row in attribution:
        grouped[row["site_set"],row["month"]].append(row);grouped[row["site_set"],"year"].append(row)
    summaries=[]
    for (label,period),rows in sorted(grouped.items(),key=lambda x:str(x[0])):
        alln=len(rows);dark=sum(x["solar_status"]=="certified_unavailable" for x in rows)
        capable=sum(x["solar_status"]=="certified_positive_window" for x in rows)
        ambiguous=alln-dark-capable;zeros=sum(x["P_opportunities"]==0 for x in rows)
        design_zero=sum(x["zero_on_solar_capable_day"] for x in rows);two=sum(x["P_opportunities"]>=2 for x in rows)
        qualified_two=sum(x["two_or_more_on_solar_capable_day"] for x in rows)
        summaries.append({"site_set":label,"period":period,"all_site_days":alln,"solar_impossible_site_days":dark,
                          "solar_impossible_percent_all":100*dark/alln,"solar_capable_site_days":capable,
                          "ambiguous_site_days":ambiguous,"zero_opportunity_site_days":zeros,
                          "zero_on_solar_capable_days":design_zero,
                          "zero_on_solar_capable_percent":100*design_zero/capable if capable else None,
                          "two_or_more_all_count":two,"two_or_more_all_percent":100*two/alln,
                          "two_or_more_solar_capable_count":qualified_two,
                          "two_or_more_solar_capable_percent":100*qualified_two/capable if capable else None,
                          "classification":"Primary conservative statuses; supplementary polynomial resolution is reported separately, not retroactively substituted."})
    bounds.write_csv(output/"original_solar_vs_design_shortage.csv",summaries)
    # Join official Stage0 pass counts, not the informal numbers from the prompt.
    with (root/"stage1/daily_relaxed_pass_bounds.csv").open(encoding="utf-8") as f:boundrows=list(csv.DictReader(f))
    achieved={};source_records=[]
    for label,key in [("K63","K68_origin_lat0.0_lon0.0"),("N8","N8_sites")]:
        path=root/"stage0/cases/baseline__inc40"/key/"daily_counts.csv"
        with path.open(encoding="utf-8") as f:rows=list(csv.DictReader(f))
        for row in rows:
            if row["period"]=="year" and row["kind"]=="pass":achieved[label,row["date_kst"],row["tier"]]=int(row["count"])
        source_records.append({"path":str(path.relative_to(root)),"sha256":bounds.sha(path)})
    mapping={"any":"any","25pct":"25_percent","50pct":"50_percent","75pct":"75_percent"};joined=[];month_groups=defaultdict(list)
    for row in boundrows:
        if float(row["sun_threshold_deg"])!=30:continue
        count=achieved[row["site_set"],row["date_kst"],mapping[row["tier"]]];upper=int(row["three_satellite_pass_upper"])
        if count>upper:raise ValueError("Original design exceeds proved bound: "+str(row))
        joined.append({"date_kst":row["date_kst"],"month":int(row["month"]),"site_set":row["site_set"],"tier":row["tier"],
                       "achieved_passes":count,"proved_loose_upper":upper,"achieved_over_bound_percent":100*count/upper if upper else None,
                       "bound_type":row["bound_type"],"candidate_class":"A_original"})
        month_groups[row["site_set"],row["tier"],int(row["month"])].append(joined[-1])
    bounds.write_csv(output/"original_achieved_vs_bound_daily.csv",joined)
    monthly=[]
    for (site_set,tier,month),rows in sorted(month_groups.items()):
        got=sum(x["achieved_passes"] for x in rows);upper=sum(x["proved_loose_upper"] for x in rows)
        monthly.append({"site_set":site_set,"tier":tier,"month":month,"calendar_days":len(rows),
                        "achieved_pass_count":got,"proved_loose_upper_count":upper,
                        "achieved_per_day":got/len(rows),"proved_loose_upper_per_day":upper/len(rows),
                        "achieved_over_bound_percent":100*got/upper if upper else None,
                        "interpretation":"A conservative ceiling with no orbit/pointing/dwell constraints; unused gap is not recoverable design margin."})
    bounds.write_csv(output/"original_achieved_vs_bound_monthly.csv",monthly)
    with (root/"stage1/monthly_latitude_bands.csv").open(encoding="utf-8") as stream:
        plot_monthly=list(csv.DictReader(stream))
    with (root/"stage1/monthly_winter_bounds.csv").open(encoding="utf-8") as stream:
        plot_winter=list(csv.DictReader(stream))
    for row in plot_monthly:
        for key in ["latitude_band_deg","sun_threshold_deg","outer_allowed_s_median"]:row[key]=float(row[key])
        row["month"]=int(row["month"])
    for row in plot_winter:
        row["sun_threshold_deg"]=float(row["sun_threshold_deg"]);row["upper_passes_per_day"]=float(row["upper_passes_per_day"])
        row["month"]=int(row["month"])
    figures=bounds.make_figures(root,output,plot_monthly,plot_winter)
    if figures["status"]=="passed":
        import matplotlib.pyplot as plt
        fig,axes=plt.subplots(1,2,figsize=(12,5))
        for tier in bounds.TIERS:
            selected={x["month"]:x for x in monthly if x["site_set"]=="K63" and x["tier"]==tier}
            axes[0].plot([0,1,2],[selected[m]["achieved_per_day"] for m in [11,12,1]],marker="o",label=tier)
            axes[1].plot([0,1,2],[selected[m]["proved_loose_upper_per_day"] for m in [11,12,1]],marker="o",label=tier)
        for ax in axes:ax.set(xticks=[0,1,2],xticklabels=["11","12","1"],xlabel="월",ylabel="통과 / 일");ax.legend()
        axes[0].set_title("원안 실제 기하학적 통과")
        axes[1].set_title("증명된 느슨한 태양 완화 상한")
        fig.text(.5,.01,"두 패널의 세로축 범위는 다르다. 상한과 실제값의 차이는 회복 가능한 설계 여유가 아니다.",ha="center")
        fig.tight_layout(rect=(0,.05,1,1));path=output/"figures/winter_bound_vs_achieved.png";fig.savefig(path,dpi=160);plt.close(fig)
        figures["artifacts"].append({"path":str(path.relative_to(output)),"sha256":bounds.sha(path)})
    result={"status":"passed","kind":"Publication/additional proof only; no orbit or access rerun.",
            "primary_summary_sha256":bounds.sha(root/"stage1/SUMMARY.json"),"prior_data_copies":input_records,
            "stage0_pass_sources":source_records,"yearly_attribution":[x for x in summaries if x["period"]=="year"],
            "additional_ambiguity_certificates":len(certificates),"all_extra_certificates_excluded":all(x["status"]=="certified_unavailable_supplement" for x in certificates),
            "achieved_bound_daily_rows":len(joined),"figures":figures,"source_sha256":bounds.sha(Path(__file__)),
            "limitations":["The certified bound is loose and cannot prove attainability.","The primary conservative statuses and bounds are unchanged; the polynomial proof separately resolves retained ambiguity.","Prior files were only read and copied to this new publication folder; no prior-root code was imported."]}
    bounds.save(output/"SUMMARY.json",result);return result


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--root",required=True);p.add_argument("--prior-root",required=True);p.add_argument("--output",required=True)
    args=p.parse_args();result=publish(args.root,args.prior_root,args.output)
    print(json.dumps({"status":result["status"],"yearly":result["yearly_attribution"]}))

