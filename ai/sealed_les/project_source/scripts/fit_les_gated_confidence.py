"""Fit one explicit confidence attenuation on registered full CAL_RB only.

This does not train/select a model, predict Q, or alter scalar calibration.
The completed DN and detector/G branch are fixed before this operation.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
import les_pipeline as runner
import les_runtime as runtime
from plume_wind import gated_confidence as confidence
from plume_wind.input_pipeline import denoise_after_detection
from v3_velocity import file_lock
import numpy as np


def atomic_new_json(path, value):
    """Publish once by atomic hard-link, never overwrite an existing receipt."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".alpha_pending_", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True, indent=1, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def fit(args, project=ROOT):
    project = Path(project).resolve()
    runner.need(args.split == "les_cal_rb", "Only complete registered les_cal_rb300 may fit attenuation; VAL/TEST/target/real forbidden")
    if args.device == "cuda":
        runner.need(bool(os.environ.get("PLUME_WIND_LES_JOB_ID")), "CUDA fitting needs a root admitted evaluation job")
    output = Path(args.output).resolve()
    runner.need(output.is_relative_to(project / "outputs/les/confidence"), "Keep new receipts in project outputs/les/confidence")
    runner.need(not output.exists(), "Preserve prior fit receipts; never overwrite or refit the same output")
    output.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(str(output) + ".lock", nonblocking=True):
        runner.need(not output.exists(), "Coefficient already exists")
        state = runner.construct(args.spec, args.device, project, for_confidence_fit=True)
        pipeline = state["pipeline"]
        split = runtime.FrozenSplit("les_cal_rb", project)
        runner.need(len(split) == 300 and split.binding["role"] == "cal", "Full registered CAL_RB300 required")
        runner.need(state["profile"]["protocol_uid"] == split.binding["protocol_uid"], "CAL/model protocol mismatch")
        model = state["providers"]["flow_denoiser"]
        runner.need(model is not None, "A fixed completed flow DN is required")
        dn = state["profile"]["models"]["flow_denoiser"]
        files = {name: split.verification["fixed_files"][name] for name in runner.ALPHA_CAL_FILES}
        held = dict(state["held"])
        held.update(split.held)
        held.update({str(project / name): value for name, value in files.items()})
        held[str(project / "scripts/fit_les_gated_confidence.py")] = runner.record(project / "scripts/fit_les_gated_confidence.py")

        def cases():
            for index, meta in enumerate(split.meta):
                raw = split.noisy_frames(index)
                options = {"clean": split.clean[index], "role": "cal"} if pipeline.mode == "oracle" else {}
                observed = pipeline.observe(raw, (meta["source_row"], meta["source_col"]), **options)
                denoised = denoise_after_detection(model, observed, device=args.device)
                yield {"index": index, "raw": raw, "clean": split.clean[index], "gate": observed["gate"],
                       "denoised": np.zeros_like(raw) if denoised is None else denoised}
                if (index + 1) % 25 == 0:
                    print(json.dumps({"split": "les_cal_rb", "completed": index + 1, "total": 300}), flush=True)

        receipt = confidence.fit_denoised_alpha(cases(), calibration_fingerprint=split.binding["split_fingerprint"],
            gate_enabled=pipeline.profile["gate_enabled"], evidence={"model": {"sha256": dn["sha256"],
                "completion_sha256": dn["completion_sha256"], "path": dn["path"]},
                "gate": {"sha256": pipeline.profile_sha256}, "calibration_inputs": files})
        receipt["binding"] = {"protocol_uid": split.binding["protocol_uid"], "split": "les_cal_rb",
            "input_binding": split.binding, "gate_profile_sha256": pipeline.profile_sha256,
            "gate_enabled": pipeline.profile["gate_enabled"], "diagnostic_only": pipeline.mode == "oracle",
            "flow_denoiser_sha256": dn["sha256"], "flow_denoiser_completion_sha256": dn["completion_sha256"]}
        receipt["dependency_files"] = {runner.relative(path, project): value for path, value in held.items()}
        receipt["receipt_sha256"] = confidence.canonical_sha({k: v for k, v in receipt.items() if k != "receipt_sha256"})
        confidence.validate_alpha(receipt, split.binding["split_fingerprint"], gate_enabled=pipeline.profile["gate_enabled"])
        pipeline.verify()
        runtime.assert_held(held)
        split.verify_held()
        runtime.assert_scoring_unchanged()
        atomic_new_json(output, receipt)
        print(json.dumps({"status": "fitted", "output": str(output), "alpha": receipt["alpha"],
                          "samples": 300, "ratios_used": receipt["ratios_used"], "frames_total": 900,
                          "file": runner.record(output)}), flush=True)
        return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True)
    parser.add_argument("--split", choices=("les_cal_rb",), default="les_cal_rb")
    parser.add_argument("--output", required=True)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    return fit(parser.parse_args(argv))


if __name__ == "__main__":
    main()
