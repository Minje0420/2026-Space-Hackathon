"""Optional weak-LES RAFT experiment: official model, forward proxy labels only.

This module never calls an endpoint-error scorer. Its selection metric is a
clearly named approximate-forward sequence-L1 proxy, not physical pixel EPE.
No backward array, time reversal or negative-backward label is constructed.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import re
import sys

import numpy as np
import torch
import torch.nn.functional as F
from torch.utils.data import Dataset

from .data import augment_pair
from .raft_model import build_raft, normalize_pair, sequence_loss, to_input
from .les_nets import ARTIFACTS, bound_path, history_selection, read_json, record, state_sha256
from .v2 import noise_v2

PROJECT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT / "scripts"), str(PROJECT)]
from verify_les_inputs import canonical_sha, verify_inputs  # noqa: E402

SCHEMA = "plume_wind_les_raft_completion_v1"
PROVENANCE_SCHEMA = "plume_wind_les_raft_provenance_v1"
CHECKPOINT_SCHEMA = "plume_wind_les_raft_checkpoint_v1"
PROXY_METRIC = "mean_approximate_forward_sequence_l1_native_px_proxy_not_epe"
INITIALIZERS = {"9e1cf33913e606e7482b22fd6912ebe35a684a111c9a816388dbba8d7f99ab44": "e06",
                "1132c0b716a517c0f98421f4ce16b28ff65d802f3204d28276f568efaffd9ed5": "e05"}


def weak_pair(frames, clean, forward, pair, cfg, *, spatial_code=None):
    """Prepare a forward-only approximate target with original RAFT transforms."""
    if pair not in (0, 1):
        raise ValueError("only adjacent forward pair0 or1 is permitted")
    target = np.asarray(forward[pair], dtype=np.float32)
    first = np.asarray(clean[pair], dtype=np.float32)
    if target.shape != (2, *first.shape) or frames.shape != clean.shape or len(frames) != 3:
        raise ValueError("weak LES forward pair shape differs")
    peak = float(np.percentile(first, 99.9))
    valid = np.isfinite(target).all(axis=0) & (first > max(0.03 * peak, 1e-9))
    valid &= np.hypot(target[0], target[1]) < cfg["train"]["max_flow_px"]
    if not valid.any():
        raise ValueError("empty approximate forward-label support; do not reward or drop a case")
    a, b = normalize_pair(frames[pair], frames[pair + 1], cfg["raft"]["scale_percentile"])
    if spatial_code is not None:
        a, b, target, valid = augment_pair(a, b, target, valid, int(spatial_code))
    scale = int(cfg["raft"]["input_upsample"])
    image_a, image_b = to_input(a, b, scale)
    flow = torch.from_numpy(np.ascontiguousarray(target))[None]
    mask = torch.from_numpy(valid.astype(np.float32))[None, None]
    if scale > 1:
        flow = F.interpolate(flow, scale_factor=scale, mode="bilinear", align_corners=False) * scale
        mask = F.interpolate(mask, scale_factor=scale, mode="nearest")
    return image_a[0], image_b[0], flow[0], mask[0, 0]


class WeakForwardTrain(Dataset):
    def __init__(self, clean, forward, cfg, seed, samples):
        self.clean, self.forward, self.cfg, self.seed, self.samples = clean, forward, cfg, seed, samples
        if clean.shape[0] != forward.shape[0] or clean.shape[1] != 3 or forward.shape[1:3] != (2, 2):
            raise ValueError("TRAIN weak-label cohort shape differs")

    def __len__(self):
        return self.samples

    def __getitem__(self, index):
        rng = np.random.default_rng([self.seed, int(index)])
        case = int(rng.integers(len(self.clean)))
        pair = int(rng.integers(2))
        noisy, _ = noise_v2(self.clean[case], self.cfg, rng)
        return weak_pair(noisy, self.clean[case], self.forward[case], pair, self.cfg,
                         spatial_code=int(rng.integers(8)))


def proxy_report(model, clean, noisy, forward, cfg, device, *, test_only=False):
    n = len(clean)
    if not test_only and n != 300:
        raise ValueError("weak proxy selection requires all300 les_cal cases")
    if not (len(noisy) == len(forward) == n):
        raise ValueError("weak proxy arrays truncate the calibration population")
    model.eval()
    scores = []
    with torch.no_grad():
        for i in range(n):
            for pair in range(2):
                a, b, flow, mask = weak_pair(noisy[i], clean[i], forward[i], pair, cfg)
                predictions = model(a[None].to(device), b[None].to(device), num_flow_updates=int(cfg["raft"]["iterations"]))
                loss = sequence_loss(predictions, flow[None].to(device), mask[None].to(device), cfg["train"]["gamma"])
                value = float(loss) / cfg["raft"]["input_upsample"]
                if not math.isfinite(value):
                    raise ValueError("nonfinite weak proxy prediction; never drop the calibration case")
                scores.append(value)
    model.train()
    return {"split": "les_cal", "samples": n, "pairs_evaluated": len(scores), "metric": PROXY_METRIC,
            "val_metric": float(np.mean(scores)), "forward_truth": "approximate", "backward_truth": "none",
            "pixel_epe_claim": False, "test_only": test_only}


def load_forward_cohort(project, names, verified):
    files, clean, flows = {}, [], []
    for name in names:
        if not re.fullmatch(r"aux_train_[0-9]{3,}\.npz", name):
            raise ValueError("D admits explicit registered LES TRAIN shards only")
        relative = "data/les/" + name
        for rel in (relative, relative.replace(".npz", ".meta.jsonl"), "data/les/generation/" + name.removesuffix(".npz") + ".json"):
            actual = record(bound_path(project, rel))
            if verified["training_files"].get(rel) != actual:
                raise ValueError("unregistered/changed LES TRAIN input")
            files[rel] = actual
        meta = [json.loads(line) for line in bound_path(project, relative.replace(".npz", ".meta.jsonl")).read_text().splitlines()]
        if any(m.get("les_role") != "train" or m.get("flow_truth") != "instantaneous_flux_over_column" or m.get("backward_flow_truth") != "none" for m in meta):
            raise ValueError("TRAIN role or weak/absent label semantics differ")
        with np.load(bound_path(project, relative), allow_pickle=False) as z:
            # Do not even access flow_bw: no backward truth is admitted.
            c, f = z["clean"], z["flow"]
        if len(meta) != len(c) or f.shape != (len(c), 2, 2, 128, 128) or c.shape != (len(c), 3, 128, 128):
            raise ValueError("full ordered LES TRAIN weak-label arrays differ")
        clean.append(c); flows.append(f)
    return np.concatenate(clean), np.concatenate(flows), files


def initialize_raft(path, project=PROJECT):
    from v3_velocity import require_raft_complete
    from .raft_model import load_checkpoint
    path = Path(path).resolve()
    before = record(path)
    if before["sha256"] not in INITIALIZERS or not path.is_relative_to(Path(project).resolve()):
        raise ValueError("D must initialize the exact frozen E06 or E05 checkpoint")
    proof = require_raft_complete(path, before["sha256"])
    model, cfg, ck = load_checkpoint(path, "cpu")
    if record(path) != before or state_sha256(model.state_dict()) != state_sha256(ck["model"]):
        raise ValueError("frozen RAFT initialization changed")
    return model, copy.deepcopy(cfg), {"kind": "exact_frozen_legacy_raft", "name": INITIALIZERS[before["sha256"]],
        "path": path.relative_to(project).as_posix(), "checkpoint": before, "completion": proof,
        "state_sha256": state_sha256(model.state_dict())}


def load_les_raft(path, device="cpu", project=None):
    path, project = Path(path).resolve(), Path(project or PROJECT).resolve()
    if path.name != "best.pt" or not path.is_relative_to(project):
        raise ValueError("D inference requires a project-local proven best.pt")
    folder = path.parent
    held = {name: record(folder / name) for name in (*ARTIFACTS, "completion.json")}
    completion, provenance = read_json(folder / "completion.json"), read_json(folder / "train.provenance.json")
    if (completion.get("schema") != SCHEMA or completion.get("status") != "complete" or completion.get("test_only") is not False
            or completion.get("smoke") is not False or provenance.get("schema") != PROVENANCE_SCHEMA):
        raise ValueError("incomplete/toy D model cannot enter inference")
    for filename, key in ARTIFACTS.items():
        if held[filename]["sha256"] != completion.get(key):
            raise ValueError("D completion artifact changed: " + filename)
    effective, status, history = read_json(folder / "effective_config.json"), read_json(folder / "train.status.json"), read_json(folder / "history.json")
    if (effective != provenance["effective_protocol"] or canonical_sha(effective) != completion.get("protocol_fingerprint")
            or provenance["protocol_fingerprint"] != completion["protocol_fingerprint"]):
        raise ValueError("D actual optimizer/source/cohort protocol differs")
    for key in ("training_files", "calibration_files", "source_files", "protocol_uid", "les_cal_fingerprint", "initialization"):
        if effective.get(key) != provenance.get(key):
            raise ValueError("D effective and actual scientific dependencies differ")
    for kind in ("training", "source"):
        value = canonical_sha(provenance[kind + "_files"])
        if provenance.get(kind + "_fingerprint") != value or completion.get(kind + "_fingerprint") != value:
            raise ValueError("D actual source/training fingerprint differs")
    for item in (completion, provenance, status):
        if (item.get("selection_split") != "les_cal" or item.get("selection_count") != 300 or item.get("selection_metric") != PROXY_METRIC
                or item.get("protocol_uid") != provenance["protocol_uid"] or item.get("les_cal_fingerprint") != provenance["les_cal_fingerprint"]
                or item.get("forward_truth") != "approximate" or item.get("backward_truth") != "none" or item.get("pixel_epe_claim") is not False
                or item.get("test_only") is not False):
            raise ValueError("D must select only full les_cal using a declared forward weak proxy")
    verified = verify_inputs(project, required_splits=("les_cal",))
    if verified["protocol_uid"] != provenance["protocol_uid"] or verified["split_fingerprints"]["les_cal"] != provenance["les_cal_fingerprint"]:
        raise ValueError("D physical protocol or exact calibration population differs")
    expected_files = set()
    for name in effective["train_shards"]:
        if not re.fullmatch(r"aux_train_[0-9]{3,}\.npz", name):
            raise ValueError("D cannot train on old/evaluation data")
        expected_files.update({"data/les/" + name, "data/les/" + name.replace(".npz", ".meta.jsonl"), "data/les/generation/" + name.removesuffix(".npz") + ".json"})
    if set(provenance["training_files"]) != expected_files or not expected_files:
        raise ValueError("D explicit actual TRAIN cohort binding is incomplete")
    for rel, row in provenance["training_files"].items():
        if verified["training_files"].get(rel) != row or record(bound_path(project, rel)) != row:
            raise ValueError("D original registered TRAIN input changed")
    for rel, row in provenance["calibration_files"].items():
        if rel not in ("data/les/les_cal_seq.npz", "data/les/les_cal_seq.meta.jsonl") or verified["fixed_files"].get(rel) != row or record(project / rel) != row:
            raise ValueError("D calibration is not exact full les_cal")
    if len(provenance["calibration_files"]) != 2:
        raise ValueError("D calibration array/metadata binding is incomplete")
    for rel, row in provenance["source_files"].items():
        if record(bound_path(folder / "source_snapshot", rel)) != row:
            raise ValueError("D archived training source changed")
    for rel in ("src/plume_wind/raft_model.py", "src/plume_wind/v2.py", "src/plume_wind/v3.py"):
        if provenance["source_files"].get(rel) != record(project / rel):
            raise ValueError("official RAFT normalization/inference/scoring semantics changed")
    best, total, reason = history_selection(history, "vel", effective["steps"], effective["patience_evals"])
    if (status.get("status") != "complete" or completion.get("total_steps_completed") != total or status.get("optimizer_steps") != total
            or completion.get("selected_checkpoint_step") != best["optimizer_steps"] or completion.get("stop_reason") != reason
            or any(r.get("split") != "les_cal" or r.get("samples") != 300 or r.get("pairs_evaluated") != 600 for r in history)):
        raise ValueError("D budget/selection/weak-proxy history differs")
    expected_steps = list(range(effective["eval_every"], total + 1, effective["eval_every"]))
    if total == effective["steps"] and (not expected_steps or expected_steps[-1] != total):
        expected_steps.append(total)
    if [r["optimizer_steps"] for r in history] != expected_steps:
        raise ValueError("D calibration schedule was altered")
    initial = torch.load(folder / "initial_state.pt", map_location="cpu", weights_only=False)
    init = provenance["initialization"]
    if state_sha256(initial["model"]) != init["state_sha256"] or init["checkpoint"]["sha256"] not in INITIALIZERS:
        raise ValueError("D did not begin with the frozen E06/E05 weights")
    origin = bound_path(project, init["path"])
    if record(origin) != init["checkpoint"] or state_sha256(torch.load(origin, map_location="cpu", weights_only=False)["model"]) != init["state_sha256"]:
        raise ValueError("D original initializer is not bitwise preserved")
    from v3_velocity import require_raft_complete
    if require_raft_complete(origin, init["checkpoint"]["sha256"]) != init["completion"]:
        raise ValueError("D original completion receipt changed")
    ck = torch.load(path, map_location="cpu", weights_only=False)
    last, resume = (torch.load(folder / name, map_location="cpu", weights_only=False) for name in ("last.pt", "resume.pt"))
    for checkpoint, step in ((ck, best["optimizer_steps"]), (last, total)):
        if (checkpoint.get("schema") != CHECKPOINT_SCHEMA or checkpoint.get("optimizer_steps") != step
                or checkpoint.get("protocol_fingerprint") != completion["protocol_fingerprint"] or checkpoint.get("provenance_sha256") != completion["provenance_sha256"]
                or checkpoint.get("config") != effective["config"] or checkpoint.get("test_only") is not False):
            raise ValueError("D checkpoint model/source/configuration differs")
    report = read_json(folder / "best_val_report.json")
    if ck["val_metric"] != best["val_metric"] or report.get("val_metric") != best["val_metric"] or report.get("metric") != PROXY_METRIC or report.get("pairs_evaluated") != 600:
        raise ValueError("D selected weak-proxy report differs")
    if resume.get("optimizer_steps") != total or resume.get("next_sample_index") != total * effective["batch_size"] or state_sha256(resume["model"]) != state_sha256(last["model"]):
        raise ValueError("D optimizer resume/last states disagree")
    states = resume.get("optimizer", {}).get("state", {})
    if not states or any(float(s.get("step", -1)) != total for s in states.values()) or resume.get("scheduler", {}).get("last_epoch") != total:
        raise ValueError("D actual optimizer/scheduler counters differ")
    import inspect
    import torchvision
    from torchvision.models.optical_flow.raft import RAFT
    if (provenance["environment"].get("torchvision") != torchvision.__version__
            or provenance["environment"].get("raft_definition") != record(inspect.getfile(RAFT))):
        raise ValueError("official torchvision RAFT implementation/version changed")
    if any(record(folder / name) != row for name, row in held.items()):
        raise ValueError("D model/proof changed during strict loading")
    model = build_raft(ck["config"]["raft"]["variant"], pretrained=False)
    model.load_state_dict(ck["model"], strict=True)
    ck.update(_protocol_verified=True, _checkpoint_sha256=held["best.pt"]["sha256"],
              _completion_sha256=held["completion.json"]["sha256"], _completion=completion,
              protocol_uid=provenance["protocol_uid"], les_cal_fingerprint=provenance["les_cal_fingerprint"])
    return model.to(device).eval(), ck["config"], ck
