"""Measure cubic-frame interpolation and direct-frame event-root residuals.

This synthetic summer case isolates numerical geometry from uncertain future
EOP. It is not a performance claim about real facilities or clear weather.
"""
from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.model import AccessAnalysis
from _interface.validation import canonical_hash, contract_hash, file_hash


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    output=(args.output or ROOT/"outputs"/("access_validation_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))).resolve()
    if not output.is_relative_to(ROOT):
        parser.error("Outputs must remain within orbit")
    output.mkdir(parents=True,exist_ok=False)
    request=json.loads((ROOT/"examples/request.json").read_text(encoding="utf-8-sig"))
    request["run_id"]="access-numerical-validation"
    request["mission"]["mission_id"]="synthetic-summer-numerical-validation"
    request["mission"]["epoch_utc"]="2025-06-21T00:00:00Z"
    request["mission"]["duration_s"]=86400.
    request["mission"]["assumptions"]={"facilities":"Both target sites are synthetic, not actual facilities.",
        "cloud":"cloud_fraction=0 is an assumed clear sky, not weather observations.",
        "initial_phase":"All zero; a numerical validation case, not optimized revisit design."}
    request["parameters"]={"force_model":"j2","event_step_s":60.,"event_tolerance_s":.001,
                           "ephemeris_step_s":120.,"frame_interpolation_step_s":60.,"cloud_fraction":0.}
    request_path=output/"request.json"
    request_path.write_text(json.dumps(request,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    analysis=AccessAnalysis(request)
    windows=analysis.windows()
    rng=np.random.default_rng(726)
    times=np.r_[.5,30.,86370.,86399.5,rng.uniform(0,86400,128)]
    direct=analysis.frames.rotation(times)
    interpolated=analysis.rotation_at(times)
    probes=np.array([[7000000.,-2000000.,3000000.],analysis.frames.ground(request["mission"]["facilities"][0])[0]])
    errors=np.einsum("nij,kj->nki",direct-interpolated,probes)
    direct_sun=analysis.frames.sun_itrs(times)
    sun_errors=np.linalg.norm(direct_sun-analysis.sun_at(times),axis=1)
    facilities={f["facility_id"]:f for f in request["mission"]["facilities"]}
    residuals=[]
    for window in windows:
        facility=facilities[window["facility_id"]]
        for boundary,t in (("start",window["start_s"]),("end",window["end_s"])):
            if t<=.1 or t>=86400-.1:
                continue
            probes=np.array([t-.01,t,t+.01])
            state=analysis.propagator.state(window["satellite_id"],probes)
            pos=np.einsum("nij,nj->ni",analysis.frames.rotation(probes),state[:,:3])
            margin=analysis.geometry(pos,analysis.frames.sun_itrs(probes),facility)[0]
            slope=(margin[2]-margin[0])/.02
            residuals.append({"window_id":window["window_id"],"boundary":boundary,
                              "time_s":t,"exact_margin":float(margin[1]),
                              "local_slope_per_s":float(slope),
                              "time_equivalent_residual_s":float(abs(margin[1]/slope))})
    result={"request_sha256":file_hash(request_path),"mission_sha256":canonical_hash(request["mission"]),
            "parameters_sha256":canonical_hash(request["parameters"]),"contract_sha256":contract_hash(),
            "random_seed":726,"frame_comparison_sample_count":len(times),
            "max_interpolated_probe_position_error_m":float(np.max(np.linalg.norm(errors,axis=-1))),
            "max_interpolated_sun_position_error_m":float(np.max(sun_errors)),
            "max_interpolated_sun_relative_vector_error":float(np.max(sun_errors/np.linalg.norm(direct_sun,axis=1))),
            "event_tolerance_s":analysis.tolerance,
            "max_direct_frame_boundary_time_residual_s":max(r["time_equivalent_residual_s"] for r in residuals),
            "windows":windows,"boundary_residuals":residuals,"frames":analysis.frames.metadata(),
            "scope":"Numerical interpolation/event validation at an EOP-covered epoch, not actual weather/terrain/pointing/mission performance."}
    (output/"access_validation.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    os.environ["MPLCONFIGDIR"]=str(output/".matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(11,4),layout="constrained")
    axes[0].bar(np.arange(len(windows)),[w["end_s"]-w["start_s"] for w in windows])
    axes[0].axhline(80,color="tab:red",linestyle="--",label="80 s target")
    axes[0].set_xlabel("Synthetic-target satellite access window")
    axes[0].set_ylabel("Continuous geometric duration (s)")
    axes[0].legend()
    axes[1].bar(np.arange(len(residuals)),[r["time_equivalent_residual_s"] for r in residuals])
    axes[1].axhline(analysis.tolerance,color="tab:red",linestyle="--",label="Event tolerance")
    axes[1].set_xlabel("Refined boundary")
    axes[1].set_ylabel("Direct-frame time-equivalent residual (s)")
    axes[1].set_yscale("log")
    axes[1].legend()
    fig.suptitle("2025-06-21 synthetic sites: access and numerical root validation")
    fig.savefig(output/"access_validation.png",dpi=170)
    plt.close(fig)
    print(json.dumps({k:v for k,v in result.items() if k not in {"windows","boundary_residuals","frames"}},indent=2))


if __name__=="__main__":
    main()
