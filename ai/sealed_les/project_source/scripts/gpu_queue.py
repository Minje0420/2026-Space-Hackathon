"""V3 GPU queue: one job per card, verified inputs/outputs and durable attempts.

Only single Python train_aux/train_v2/v3_velocity commands are accepted. CPU
LK/grid and all TEST/real/final work remain outside this retry queue. Dependencies
are arranged in waves. Search sums both cards' completed and active subprocess
wall time (default96h); --phase repro records mandatory reproduction separately.
"""
from __future__ import annotations
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

SCRIPT = Path(__file__).resolve()
PYTHON = os.path.abspath(sys.executable)  # keep the venv symlink, not resolve()
SUPPORTED = {"train_aux.py": "aux", "train_v2.py": "raft", "scripts/v3_velocity.py": "velocity"}
COUNTS = {"val": 150, "test": 250, "cal300": 300, "val600": 600}
RAFT_SELECTION_METRIC = "median_sequence_mean_forward_relative_epe"

class QueueError(RuntimeError):
    pass

class FixedInputError(QueueError):
    pass

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def file_info(path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise QueueError(f"Expected an ordinary file: {path}")
    with path.open("rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    return {"path": str(path.absolute()), "sha256": sha, "bytes": path.stat().st_size}

def atomic_json(path, value, exclusive=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n"
    if exclusive:
        with path.open("x", encoding="utf-8") as fh:
            fh.write(text); fh.flush(); os.fsync(fh.fileno())
        return
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as fh:
            fh.write(text); fh.flush(); os.fsync(fh.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()

@contextlib.contextmanager
def locked(path, nonblocking=False, unlock=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as fh:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
        except BlockingIOError as exc:
            raise QueueError(f"Resource already owned: {path}") from exc
        try:
            yield fh
        finally:
            if unlock:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

def process_info(pid):
    try:
        proc = Path("/proc") / str(pid)
        stat = proc.joinpath("stat").read_text()
        tail = stat[stat.rfind(")") + 2:].split()
        if tail[0] == "Z":
            return None
        return {"pid": int(pid), "start_ticks": int(tail[19]), "boot_id": boot_id(),
                "pgid": os.getpgid(pid), "cwd": str(proc.joinpath("cwd").resolve()),
                "argv": [x.decode() for x in proc.joinpath("cmdline").read_bytes().split(b"\0") if x]}
    except (OSError, ValueError, IndexError):
        return None

def alive(expected):
    now = process_info(expected.get("pid", 0)) if expected else None
    return bool(now and all(now.get(k) == expected.get(k) for k in ("pid", "start_ticks", "boot_id")))

def stop_owned(expected, sig=signal.SIGINT):
    now = process_info(expected.get("pid", 0)) if expected else None
    keys = ("pid", "start_ticks", "boot_id", "pgid", "cwd", "argv")
    if not now or not all(now.get(k) == expected.get(k) for k in keys):
        return False
    if now["pgid"] != now["pid"]:
        raise QueueError("Refusing to signal a process outside its own session")
    os.killpg(now["pgid"], sig)
    return True

def read_events(path):
    path = Path(path)
    if not path.exists():
        return []
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (ValueError, OSError) as exc:
        raise QueueError(f"Ledger is not intact; preserve and inspect it: {path}") from exc

def append_unlocked(path, event):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, sort_keys=True, allow_nan=False) + "\n")
        fh.flush(); os.fsync(fh.fileno())

def record(spec, event, **fields):
    rec = {"schema": "plume_wind_gpu_queue_v1", "event": event, "utc": utc(),
           "run_id": spec["run_id"], "phase": spec["phase"], **fields}
    with locked(spec["ledger"] + ".lock"):
        append_unlocked(spec["ledger"], rec)
        append_unlocked(spec["status_path"], rec)
    return rec

def usage_from_events(events, phase, mono=None, current_boot=None, now=None):
    mono = time.monotonic() if mono is None else mono
    current_boot = boot_id() if current_boot is None else current_boot
    now = dt.datetime.now(dt.timezone.utc) if now is None else now
    starts, finished = {}, {}
    for event in events:
        if event.get("phase") != phase or "attempt_id" not in event:
            continue
        key = event["attempt_id"]
        if event["event"] == "ADMIT":
            starts[key] = event
        elif event["event"] in ("PROCESS_END", "END"):
            finished[key] = float(event["seconds"])
    done = sum(max(0.0, value) for value in finished.values())
    active = 0.0
    for key, event in starts.items():
        if key in finished:
            continue
        if event["boot_id"] == current_boot:
            active += max(0.0, mono - event["monotonic_start"])
        else:
            active += max(0.0, (now - dt.datetime.fromisoformat(event["utc"])).total_seconds())
    return {"completed_seconds": done, "active_seconds": active, "total_seconds": done + active}

def budget(spec):
    with locked(spec["ledger"] + ".lock"):
        return usage_from_events(read_events(spec["ledger"]), "search")

def value(args, flag, default=None):
    found = []
    for i, arg in enumerate(args):
        if arg == flag:
            if i + 1 >= len(args):
                raise QueueError(f"Missing value for {flag}")
            found.append(args[i + 1])
        elif arg.startswith(flag + "="):
            found.append(arg.split("=", 1)[1])
    if len(found) > 1:
        raise QueueError(f"Duplicate option: {flag}")
    return found[0] if found else default

def path_at(project, text):
    path = Path(text)
    return (project / path).resolve() if not path.is_absolute() else path.resolve()

def parse_job(project, command):
    args = shlex.split(command)
    if not args or not re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", Path(args[0]).name):
        raise QueueError("Each job must be a Python script command")
    rest = args[1:]
    while rest and rest[0] in ("-B", "-u"):
        rest.pop(0)
    if not rest or rest[0].startswith("-") or any(x in ("&&", ";", "|", "||", "&", ">", "<") for x in rest):
        raise QueueError("Shell commands, python -c/-m and pipelines are not admitted")
    script = path_at(project, rest[0])
    try:
        relative = script.relative_to(project).as_posix()
    except ValueError as exc:
        raise QueueError("The entry script must belong to this project") from exc
    if relative not in SUPPORTED:
        raise QueueError(f"Unsupported GPU entry script (real/final/CPU work stays outside): {relative}")
    opts = rest[1:]
    if any(x == "--final" or x.startswith("--final=") for x in opts) or value(opts, "--split") == "test":
        raise QueueError("TEST/final commands are forbidden in the retry queue")
    if value(opts, "--limit") is not None or value(opts, "--val-limit") is not None or "--resume" in opts:
        raise QueueError("Partial evaluation and implicit resume are forbidden")
    if value(opts, "--device") != "cuda":
        raise QueueError("GPU jobs must explicitly use --device cuda")
    kind = SUPPORTED[relative]
    if kind == "velocity":
        if value(opts, "--method") == "lk":
            raise QueueError("LK is a CPU job; keep GPU slots for neural work")
        split = value(opts, "--split", "val600")
        if split not in ("val", "val600", "cal300"):
            raise QueueError("Unsupported velocity split")
        name = value(opts, "--tag")
        noise_scale = float(value(opts, "--noise-scale", "1.0"))
        if not math.isfinite(noise_scale) or noise_scale <= 0:
            raise QueueError("Noise scale must be positive and finite")
        folder = split if noise_scale == 1.0 else f"{split}_noise{noise_scale:g}"
        target = project / "outputs/v3/velocity" / folder / f"{name}.json"
    else:
        split = value(opts, "--val-split" if kind == "aux" else "--selection-split", "cal300")
        if split != "cal300":
            raise QueueError("New training selection must use full cal300 only")
        name = value(opts, "--name")
        target = project / ("outputs/v3/aux" if kind == "aux" else "outputs/v2") / str(name)
    if not name or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise QueueError("A unique plain --name/--tag is required")
    argv = [PYTHON, "-u", "-B", str(script), *opts]
    return {"original_command": command, "argv": argv, "kind": kind, "name": name,
            "split": split, "noise_scale": noise_scale if kind == "velocity" else 1.0,
            "target": str(target), "job_id": digest({"argv": argv, "cwd": str(project)})}

def load_jobs(project, path):
    commands = [x.strip() for x in Path(path).read_text(encoding="utf-8-sig").splitlines() if x.strip() and not x.lstrip().startswith("#")]
    jobs = [parse_job(project, command) for command in commands]
    if len({x["job_id"] for x in jobs}) != len(jobs):
        raise QueueError("Duplicate normalized commands in jobs file")
    if len({x["target"] for x in jobs}) != len(jobs):
        raise QueueError("Different jobs claim the same output name/tag")
    return jobs

def verify_inputs(project):
    if not (project / "data/v2/v3_fixed_eval_manifest.json").is_file():
        raise QueueError("Freeze and verify fixed evaluation inputs before starting a queue")
    result = subprocess.run([PYTHON, "-B", str(project / "scripts/verify_v3_inputs.py"), "--project", str(project)],
                            cwd=project, text=True, capture_output=True)
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise FixedInputError(f"Verifier did not return JSON: {result.stdout[-1000:]} {result.stderr[-1000:]}") from exc
    if result.returncode or data.get("status") != "verified" or not re.fullmatch(r"[a-f0-9]{64}", data.get("eval_fingerprint", "")):
        raise FixedInputError(f"Fixed-input verification failed: {data}")
    return data

def checkpoint_info(path, project):
    path = path_at(project, path)
    status_path = path.parent / "train.status.json"
    if path.is_relative_to(project / "outputs/v3/aux") and (not status_path.is_file() or not (path.parent / "completion.json").is_file()):
        raise QueueError(f"Auxiliary checkpoint producer lacks complete provenance: {path}")
    if status_path.exists():
        status = json.loads(status_path.read_text())
        if status.get("status") != "complete" or status.get("smoke"):
            raise QueueError(f"Checkpoint producer is not complete: {path}")
        if path.is_relative_to(project / "outputs/v3/aux") and not (path.parent / "completion.json").is_file():
            raise QueueError(f"Auxiliary checkpoint lacks completion.json: {path}")
    return file_info(path)

def bindings(project, job, verified):
    opts = job["argv"][4:]
    data_dir = path_at(project, value(opts, "--data-dir", "data/v2"))
    config = path_at(project, value(opts, "--config", "configs/v2.json"))
    verifier = project / "scripts/verify_v3_inputs.py"
    files = {str(config): file_info(config), job["argv"][3]: file_info(job["argv"][3]), str(verifier): file_info(verifier)}
    for path in sorted((project / "src").rglob("*.py")):
        files[str(path)] = file_info(path)
    for flag in ("--checkpoint", "--init"):
        path = value(opts, flag)
        if path:
            item = checkpoint_info(path, project); files[item["path"]] = item
    flow_filter = value(opts, "--flow-filter", "none")
    if flow_filter.startswith("learned:"):
        item = checkpoint_info(flow_filter.split(":", 1)[1], project); files[item["path"]] = item
    cohort = []
    if job["kind"] in ("aux", "raft"):
        selected = value(opts, "--train-shards") if job["kind"] == "aux" else None
        if selected is not None:
            names = selected.split(",")
            if (not names or any(not re.fullmatch(r"aux_train_[0-9]+\.npz", name) for name in names)
                    or len(set(names)) != len(names)):
                raise QueueError("--train-shards requires unique nonempty auxiliary NPZ basenames")
            # Do not glob or bind unselected pool files: future pool growth must
            # leave this run's exact reproducibility cohort unchanged.
            training_paths = [data_dir / name for name in sorted(names)]
            if any(not path.is_file() for path in training_paths):
                raise QueueError("A selected auxiliary training shard is missing")
        else:
            pattern = "aux_train_*.npz" if job["kind"] == "aux" else "train_*.npz"
            training_paths = sorted(data_dir.glob(pattern))
        for path in training_paths:
            cohort.append(file_info(path))
            if job["kind"] == "aux":
                cohort.append(file_info(path.with_suffix(".meta.jsonl")))
        if not cohort:
            raise QueueError(f"No actual training cohort for {job['kind']}: {data_dir}")
    selected_eval = []
    eval_dir = project / "data/v2" if job["kind"] == "raft" else data_dir
    for relative, expected in verified.get("fixed_files", {}).items():
        path = Path(relative)
        if path.parent.as_posix() == "data/v2" and path.name.startswith(job["split"] + "_"):
            info = file_info(eval_dir / path.name)
            if info["sha256"] != expected["sha256"] or info["bytes"] != expected["bytes"]:
                raise FixedInputError(f"Actual data-dir differs from frozen evaluation input: {info['path']}")
            selected_eval.append(info)
    if not selected_eval:
        raise FixedInputError(f"Verifier has no frozen files for {job['split']}")
    versions = {}
    for name in ("numpy", "scipy", "torch", "torchvision", "opencv-python"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    payload = {"argv": job["argv"], "cwd": str(project), "eval_fingerprint": verified["eval_fingerprint"],
               "files": files, "cohort": cohort, "selected_eval": selected_eval,
               "python": sys.version, "python_executable": PYTHON, "packages": versions}
    return payload, digest(payload)

def outputs(project, job, expected_eval):
    target = Path(job["target"])
    if job["kind"] == "velocity":
        table = json.loads(target.read_text())
        if (table.get("split") != job["split"] or table.get("tag") != job["name"]
                or table.get("noise_scale", 1.0) != job["noise_scale"]
                or table.get("limit") is not None or table.get("samples") != COUNTS[job["split"]]):
            raise QueueError("Velocity output metadata/count differs from the admitted job")
        if not table.get("variants") or any(len(col) != table["samples"] for col in table["variants"].values()):
            raise QueueError("Incomplete velocity output")
        return {str(target): file_info(target)}
    names = ["best.pt", "history.json", "train.status.json"]
    names += ["train.provenance.json", "completion.json"]
    if job["kind"] == "raft":
        names += ["best_val_report.json", "last.pt", "initial_state.pt", "effective_config.json"]
    result = {str(target / name): file_info(target / name) for name in names}
    status = json.loads((target / "train.status.json").read_text())
    history = json.loads((target / "history.json").read_text())
    if status.get("status") != "complete" or status.get("smoke") or status.get("name") != job["name"]:
        raise QueueError("Training output is not a full completed run")
    total = status.get("total_steps_completed", status.get("optimizer_steps"))
    requested = int(value(job["argv"][4:], "--steps", str(status.get("steps", total))))
    if total != requested or total <= 0 or not history or history[-1].get("optimizer_steps") != total:
        raise QueueError("Completed training step counts differ")
    if job["kind"] == "aux":
        completion = json.loads((target / "completion.json").read_text())
        checks = {"checkpoint_sha256": "best.pt", "history_sha256": "history.json", "provenance_sha256": "train.provenance.json", "train_status_sha256": "train.status.json"}
        if any(completion.get(key) != result[str(target / name)]["sha256"] for key, name in checks.items()):
            raise QueueError("Auxiliary completion hashes differ")
        if (completion.get("status") != "complete" or completion.get("smoke") or completion.get("name") != job["name"]
                or completion.get("eval_fingerprint") != expected_eval or completion.get("val_split") != "cal300"
                or completion.get("val_count") != 300 or completion.get("total_steps_completed") != total
                or not 0 < completion.get("selected_checkpoint_step", 0) <= total):
            raise QueueError("Auxiliary completion provenance differs")
    else:
        completion = json.loads((target / "completion.json").read_text())
        provenance = json.loads((target / "train.provenance.json").read_text())
        report = json.loads((target / "best_val_report.json").read_text())
        config = json.loads((target / "effective_config.json").read_text())
        checks = {"checkpoint_sha256": "best.pt", "last_checkpoint_sha256": "last.pt", "history_sha256": "history.json",
                  "selection_report_sha256": "best_val_report.json", "provenance_sha256": "train.provenance.json",
                  "train_status_sha256": "train.status.json", "initial_state_artifact_sha256": "initial_state.pt",
                  "effective_config_sha256": "effective_config.json"}
        if any(completion.get(key) != result[str(target / name)]["sha256"] for key, name in checks.items()):
            raise QueueError("RAFT completion artifact hashes differ")
        selected = completion.get("selected_checkpoint_step", 0)
        if (completion.get("schema") != "plume_wind_v3_raft_completion_v1" or completion.get("status") != "complete"
                or completion.get("smoke") is not False or completion.get("name") != job["name"]
                or completion.get("eval_fingerprint") != expected_eval or completion.get("selection_split") != "cal300"
                or completion.get("selection_count") != 300 or completion.get("selection_metric") != RAFT_SELECTION_METRIC
                or completion.get("total_steps_completed") != total or not isinstance(selected, int) or not 0 < selected <= total
                or status.get("selected_checkpoint_step") != selected or status.get("selection_split") != "cal300"
                or status.get("selection_count") != 300 or status.get("selection_metric") != RAFT_SELECTION_METRIC):
            raise QueueError("RAFT completion selection/budget differs")
        if (provenance.get("schema") != "plume_wind_v3_raft_provenance_v1" or provenance.get("name") != job["name"]
                or provenance.get("effective_config") != config or provenance.get("seed") != config.get("train", {}).get("seed")
                or provenance.get("initial_state_artifact_sha256") != completion["initial_state_artifact_sha256"]
                or provenance.get("initializer", {}).get("state_sha256") != completion.get("initial_state_sha256")):
            raise QueueError("RAFT initializer/effective config provenance differs")
        for field, payload in (("protocol_fingerprint", "effective_protocol"), ("source_fingerprint", "source_files"),
                               ("training_fingerprint", "training_files")):
            if provenance.get(field) != digest(provenance.get(payload)) or completion.get(field) != provenance.get(field):
                raise QueueError("RAFT provenance content fingerprints differ")
        if provenance.get("eval_fingerprint") != expected_eval:
            raise QueueError("RAFT provenance evaluation differs")
        protocol = provenance.get("effective_protocol", {})
        frozen = json.loads((project / "data/v2/v3_fixed_eval_manifest.json").read_text())
        required_sources = {"train_v2.py", "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py",
                            "src/plume_wind/raft_model.py", "scripts/verify_v3_inputs.py", "configs/v2.json"}
        if (not provenance.get("training_files") or not required_sources.issubset(provenance.get("source_files", {}))
                or protocol.get("training_files") != provenance["training_files"] or protocol.get("source_files") != provenance["source_files"]
                or protocol.get("selection", {}).get("split") != "cal300" or protocol["selection"].get("count") != 300
                or protocol["selection"].get("metric") != RAFT_SELECTION_METRIC
                or protocol["selection"].get("cal300_fingerprint") != frozen.get("split_fingerprints", {}).get("cal300")):
            raise QueueError("RAFT actual cohort/source/selection protocol is incomplete")
        chosen = [row for row in history if row.get("optimizer_steps") == selected]
        backward = report.get("backward_diagnostic", {})
        if (len(chosen) != 1 or report.get("split") != "cal300" or report.get("samples") != 300
                or report.get("metric") != RAFT_SELECTION_METRIC or report.get("pairs_evaluated") != 600
                or report.get("optimizer_steps") != selected or chosen[0].get("selection_score") != report.get("selection_score")
                or not math.isfinite(float(report.get("selection_score", math.nan)))
                or report.get("eval_fingerprint") != expected_eval or report.get("protocol_fingerprint") != provenance["protocol_fingerprint"]
                or backward.get("total_pairs") != 600 or not isinstance(backward.get("covered_pairs"), int)
                or not isinstance(backward.get("empty_pairs"), int) or backward["covered_pairs"] + backward["empty_pairs"] != 600
                or len(backward.get("empty_pair_indices", [])) != backward["empty_pairs"]):
            raise QueueError("RAFT selected report or diagnostic denominator differs")
        for relative, expected in provenance.get("source_files", {}).items():
            snapshot = (target / "source_snapshot" / relative).resolve()
            if not snapshot.is_relative_to((target / "source_snapshot").resolve()):
                raise QueueError("RAFT source snapshot path escapes output")
            actual = file_info(snapshot)
            if any(actual.get(key) != expected.get(key) for key in ("sha256", "bytes")):
                raise QueueError("RAFT source snapshot differs from provenance")
            result[str(snapshot)] = actual
    return result

def matching_success(spec, job, fingerprint):
    with locked(spec["ledger"] + ".lock"):
        events = read_events(spec["ledger"])
    for event in reversed(events):
        if event.get("event") == "END" and event.get("job_id") == job["job_id"] and event.get("success") and event.get("binding_sha256") == fingerprint:
            try:
                return event if all(file_info(path) == desc for path, desc in event["outputs"].items()) else None
            except (OSError, QueueError):
                return None
    return None

def abort(spec, reason):
    try:
        atomic_json(spec["abort_file"], {"utc": utc(), "reason": reason, "run_id": spec["run_id"]}, exclusive=True)
    except FileExistsError:
        pass

def run_job(spec, job, gpu, slot_fd, stop):
    project = Path(spec["project"])
    attempt = uuid.uuid4().hex
    base = {"attempt_id": attempt, "job_id": job["job_id"], "command": job["original_command"], "gpu": gpu}
    admitted = False
    child, identity = None, None
    t0, seconds, rc, reason = None, 0.0, None, None
    try:
        verified = verify_inputs(project)
        before, fingerprint = bindings(project, job, verified)
        previous = matching_success(spec, job, fingerprint)
        if previous:
            record(spec, "SKIP_VERIFIED", **base, previous_attempt=previous["attempt_id"], binding_sha256=fingerprint)
            return True
        artifact_lock = Path(spec["log_dir"]) / "locks" / (digest(job["target"]) + ".output.lock")
        with locked(artifact_lock, nonblocking=True) as artifact:
            if Path(job["target"]).exists():
                raise QueueError("Output already exists without matching verified success; preserve it and choose a new name/tag")
            if Path(spec["abort_file"]).exists() or stop[0]:
                return False
            t0 = time.monotonic()
            admission = {**base, "monotonic_start": t0, "boot_id": boot_id(), "worker": process_info(os.getpid()),
                         "binding_sha256": fingerprint, "inputs": before, "job": job, "runner_sha256": file_info(SCRIPT)["sha256"]}
            with locked(spec["ledger"] + ".lock"):
                current = usage_from_events(read_events(spec["ledger"]), "search")
                if spec["phase"] == "search" and current["total_seconds"] >= spec["budget_seconds"]:
                    atomic_json(Path(spec["log_dir"]) / f"{spec['run_id']}.budget_stop.json", current)
                    return False
                event = {"schema": "plume_wind_gpu_queue_v1", "event": "ADMIT", "utc": utc(), "run_id": spec["run_id"], "phase": spec["phase"], **admission}
                append_unlocked(spec["ledger"], event); append_unlocked(spec["status_path"], event)
            admitted = True
            log_path = Path(spec["log_dir"]) / f"{job['job_id'][:12]}.{attempt}.log"
            env = dict(os.environ, CUDA_VISIBLE_DEVICES=gpu, OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
            with log_path.open("x", encoding="utf-8") as log:
                log.write(f"# GPU {gpu}; phase {spec['phase']}; attempt {attempt}\n# {shlex.join(job['argv'])}\n"); log.flush()
                child = subprocess.Popen(job["argv"], cwd=project, env=env, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True, pass_fds=(slot_fd, artifact.fileno()))
                for _ in range(50):
                    identity = process_info(child.pid)
                    if identity or child.poll() is not None:
                        break
                    time.sleep(0.01)
                record(spec, "START", **base, process=identity, pid=child.pid, start_ticks=identity.get("start_ticks") if identity else None,
                       pgid=child.pid, device=gpu, log=str(log_path), binding_sha256=fingerprint)
                atomic_json(Path(spec["slot_dir"]) / f"gpu{gpu}.active.json", {**base, "project": str(project), "process": identity,
                            "worker": process_info(os.getpid()), "phase": spec["phase"], "log": str(log_path)})
                interrupted_at = None
                while child.poll() is None:
                    limit = spec["phase"] == "search" and budget(spec)["total_seconds"] >= spec["budget_seconds"]
                    if stop[0] or Path(spec["abort_file"]).exists() or limit:
                        reason = "search_budget_exhausted" if limit else ("fixed_input_abort" if Path(spec["abort_file"]).exists() else "controller_interrupted")
                        if interrupted_at is None:
                            stop_owned(identity); interrupted_at = time.monotonic()
                        elif time.monotonic() - interrupted_at > 30:
                            stop_owned(identity, signal.SIGTERM)
                        if time.monotonic() - interrupted_at > 45:
                            stop_owned(identity, signal.SIGKILL)
                    time.sleep(spec["poll_seconds"])
                rc = child.wait()
            seconds = max(0.0, time.monotonic() - t0)
            record(spec, "PROCESS_END", **base, returncode=rc, seconds=seconds, reason=reason)
            after_verified = verify_inputs(project)
            after, after_fingerprint = bindings(project, job, after_verified)
            if after_fingerprint != fingerprint:
                raise QueueError("Runtime code/config/checkpoint/cohort changed during the attempt")
            artifact_info = outputs(project, job, verified["eval_fingerprint"]) if rc == 0 and reason is None else {}
            success = rc == 0 and reason is None
            record(spec, "END", **base, returncode=rc, seconds=seconds, success=success, reason=reason,
                   binding_sha256=fingerprint, outputs=artifact_info, log=str(log_path), post_inputs_sha256=digest(after))
            atomic_json(Path(spec["slot_dir"]) / f"gpu{gpu}.active.json", {"status": "ended", **base})
            return success
    except Exception as exc:
        if child is not None and child.poll() is None:
            stop_owned(identity)
            try:
                child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                stop_owned(identity, signal.SIGKILL); child.wait()
        if isinstance(exc, FixedInputError):
            abort(spec, str(exc))
        if admitted:
            seconds = seconds or max(0.0, time.monotonic() - t0)
            record(spec, "END", **base, returncode=rc, seconds=seconds, success=False, reason=repr(exc), outputs={})
        else:
            record(spec, "REJECT", **base, reason=repr(exc))
        return False

def worker(spec_path, gpu, slot_fd):
    spec = json.loads(Path(spec_path).read_text())
    project = Path(spec["project"]); os.chdir(project)
    stop = [False]
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.__setitem__(0, True))
    ready = Path(spec["ready_path"])
    while not ready.exists():
        if stop[0] or not alive(spec["controller"]):
            return 1
        time.sleep(0.1)
    if json.loads(ready.read_text())["spec_sha256"] != file_info(spec_path)["sha256"]:
        raise QueueError("Immutable dispatch spec changed")
    failures = 0
    while not stop[0] and not Path(spec["abort_file"]).exists():
        if spec["phase"] == "search" and budget(spec)["total_seconds"] >= spec["budget_seconds"]:
            break
        with locked(spec["dispatch_path"] + ".lock"):
            dispatch = json.loads(Path(spec["dispatch_path"]).read_text())
            index = dispatch["next"]
            if index >= len(spec["jobs"]):
                break
            atomic_json(spec["dispatch_path"], {"next": index + 1})
        if not run_job(spec, spec["jobs"][index], gpu, slot_fd, stop):
            failures += 1
    record(spec, "WORKER_END", gpu=gpu, worker_pid=os.getpid(), failures=failures)
    return 1 if failures or stop[0] or Path(spec["abort_file"]).exists() else 0

def recover_dead_attempts(spec):
    with locked(spec["ledger"] + ".lock"):
        events = read_events(spec["ledger"])
    admits = {x["attempt_id"]: x for x in events if x.get("event") == "ADMIT"}
    starts = {x["attempt_id"]: x for x in events if x.get("event") == "START"}
    ended = {x["attempt_id"] for x in events if x.get("event") == "END"}
    process_ends = {x["attempt_id"]: x for x in events if x.get("event") == "PROCESS_END"}
    for key, event in admits.items():
        if key in ended:
            continue
        start = starts.get(key, {})
        if alive(event.get("worker")) or alive(start.get("process")):
            raise QueueError(f"An unfinished registered attempt is still live: {key}")
        process_end = process_ends.get(key)
        seconds = process_end["seconds"] if process_end else usage_from_events([event], event["phase"])["total_seconds"]
        # Missing supervisor exits are never fabricated as rc0 or auto-trusted.
        record({**spec, "phase": event["phase"]}, "END", attempt_id=key, job_id=event["job_id"], gpu=event["gpu"], command=event["command"],
               seconds=seconds, returncode=process_end.get("returncode") if process_end else None, success=False,
               reason="recovered_dead_supervisor; preserve artifacts and inspect before using a new name/tag",
               recovered_duration_is_upper_bound=process_end is None, outputs={})

def parse_gpus(text):
    cards = [x.strip() for x in text.split(",")]
    if not cards or any(x not in ("0", "1") for x in cards) or len(set(cards)) != len(cards):
        raise QueueError("Use unique GPU IDs 0 and/or 1 without empty entries")
    return cards

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--jobs")
    ap.add_argument("--project", default=str(SCRIPT.parents[1]))
    ap.add_argument("--gpus", default="0,1")
    ap.add_argument("--phase", choices=["search", "repro"], default="search")
    ap.add_argument("--budget-hours", type=float, default=96)
    ap.add_argument("--poll-seconds", type=float, default=0.5)
    ap.add_argument("--log-dir", default="logs/queue")
    ap.add_argument("--_worker-spec", help=argparse.SUPPRESS)
    ap.add_argument("--_gpu", help=argparse.SUPPRESS)
    ap.add_argument("--_slot-fd", type=int, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args._worker_spec:
        return worker(args._worker_spec, args._gpu, args._slot_fd)
    if not args.jobs or not 0 < args.budget_hours <= 96 or not 0.05 <= args.poll_seconds <= 2:
        raise QueueError("--jobs, a positive budget<=96h and poll interval0.05..2s are required")
    project = Path(args.project).resolve(); os.chdir(project)
    jobs_path = path_at(project, args.jobs)
    if not jobs_path.is_relative_to(project):
        raise QueueError("Keep jobs/status files within the project archive")
    jobs = load_jobs(project, jobs_path); cards = parse_gpus(args.gpus)
    verify_inputs(project)  # never freeze automatically
    log_dir = path_at(project, args.log_dir)
    if not log_dir.is_relative_to(project):
        raise QueueError("Keep queue logs within the project archive")
    log_dir.mkdir(parents=True, exist_ok=True)
    slot_dir = Path(tempfile.gettempdir()) / f"plume_wind_gpu_slots_uid{os.getuid()}"
    run_id = uuid.uuid4().hex
    spec_path = log_dir / "runs" / f"{run_id}.json"
    spec = {"run_id": run_id, "project": str(project), "jobs": jobs, "jobs_file": file_info(jobs_path),
            "status_path": str(jobs_path) + ".status.jsonl", "ledger": str(log_dir / "gpu_jobs.jsonl"),
            "abort_file": str(log_dir / "FIXED_INPUT_ABORT.json"), "log_dir": str(log_dir), "slot_dir": str(slot_dir),
            "phase": args.phase, "budget_seconds": args.budget_hours * 3600, "poll_seconds": args.poll_seconds,
            "dispatch_path": str(log_dir / "runs" / f"{run_id}.dispatch.json"),
            "ready_path": str(log_dir / "runs" / f"{run_id}.ready.json"), "controller": process_info(os.getpid())}
    if Path(spec["abort_file"]).exists():
        raise FixedInputError("A prior fixed-input abort requires inspection; do not erase it silently")
    recover_dead_attempts(spec)
    if args.phase == "search" and budget(spec)["total_seconds"] >= spec["budget_seconds"]:
        print(json.dumps({"status": "search_budget_exhausted", **budget(spec)}), flush=True); return 2
    stopped = [False]
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.__setitem__(0, True))
    workers = []
    with contextlib.ExitStack() as stack:
        # Closing the parent's copy must not LOCK_UN the shared open-file
        # description: each worker and its actual job inherit this same lease.
        leases = {gpu: stack.enter_context(locked(slot_dir / f"gpu{gpu}.lock", nonblocking=True, unlock=False)) for gpu in cards}
        for gpu in cards:
            registry = slot_dir / f"gpu{gpu}.active.json"
            if registry.exists():
                old = json.loads(registry.read_text())
                if alive(old.get("process")):
                    raise QueueError(f"An inherited live GPU process must finish first: {old}")
        atomic_json(spec_path, spec, exclusive=True)
        atomic_json(spec["dispatch_path"], {"next": 0}, exclusive=True)
        for gpu in cards:
            worker_log = log_dir / f"{run_id}.gpu{gpu}.worker.log"
            with worker_log.open("x", encoding="utf-8") as fh:
                child = subprocess.Popen([PYTHON, "-u", "-B", str(SCRIPT), "--_worker-spec", str(spec_path), "--_gpu", gpu,
                                          "--_slot-fd", str(leases[gpu].fileno())], cwd=project, stdout=fh, stderr=subprocess.STDOUT,
                                         start_new_session=True, pass_fds=(leases[gpu].fileno(),))
            workers.append((gpu, child, str(worker_log)))
        atomic_json(spec["ready_path"], {"spec_sha256": file_info(spec_path)["sha256"]}, exclusive=True)
        record(spec, "QUEUE_START", controller=spec["controller"], workers=[{"gpu": g, "pid": c.pid, "log": log} for g, c, log in workers])
    print(json.dumps({"status": "running", "run_id": run_id, "phase": args.phase, "workers": [{"gpu": g, "pid": c.pid, "log": log} for g, c, log in workers]}), flush=True)
    sent = False
    while any(c.poll() is None for _, c, _ in workers):
        if stopped[0] and not sent:
            for _, child, _ in workers:
                if child.poll() is None:
                    os.kill(child.pid, signal.SIGINT)
            sent = True
        time.sleep(0.2)
    codes = [c.wait() for _, c, _ in workers]
    final_usage = budget(spec)
    exhausted = args.phase == "search" and final_usage["total_seconds"] >= spec["budget_seconds"]
    record(spec, "QUEUE_END", returncodes=codes, interrupted=stopped[0], search_usage=final_usage, budget_exhausted=exhausted)
    status = "search_budget_exhausted" if exhausted else ("complete" if not any(codes) else "complete_with_failures")
    print(json.dumps({"status": status, "run_id": run_id, "returncodes": codes, "search_usage": final_usage}), flush=True)
    return 2 if exhausted else (1 if any(codes) else 0)

if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except QueueError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}), file=sys.stderr, flush=True)
        raise SystemExit(1)
