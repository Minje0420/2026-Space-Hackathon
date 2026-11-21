"""CPU-only queue fixtures. These never import torch or use a graphics card."""
import hashlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "scripts/gpu_queue.py"
spec = importlib.util.spec_from_file_location("tested_v3_gpu_queue", SOURCE)
q = importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)


def sha(path):
    with Path(path).open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


VERIFIER = r'''
import argparse,json,hashlib
from pathlib import Path
ap=argparse.ArgumentParser();ap.add_argument('--project');a=ap.parse_args();root=Path(a.project)
m=json.loads((root/'data/v2/v3_fixed_eval_manifest.json').read_text())
for name,item in m['fixed_files'].items():
 p=root/name
 if hashlib.sha256(p.read_bytes()).hexdigest()!=item['sha256']:
  print(json.dumps({'status':'failed','error':'fixture fixed-input mismatch'}));raise SystemExit(1)
print(json.dumps({'status':'verified','eval_fingerprint':m['eval_fingerprint'],'fixed_files':m['fixed_files']}))
'''

TRAINER = r'''
import argparse,json,hashlib,time,os,fcntl
from pathlib import Path
ap=argparse.ArgumentParser();ap.add_argument('--task');ap.add_argument('--name');ap.add_argument('--device');ap.add_argument('--steps',type=int,default=2);ap.add_argument('--sleep',type=float,default=.3);ap.add_argument('--fail-once',action='store_true');a=ap.parse_args()
root=Path.cwd()
def event(kind):
 with (root/'fixture_events.jsonl').open('a') as f:
  fcntl.flock(f.fileno(),fcntl.LOCK_EX);f.write(json.dumps({'kind':kind,'name':a.name,'gpu':os.environ.get('CUDA_VISIBLE_DEVICES'),'time':time.monotonic()})+'\n');f.flush()
event('start')
marker=root/('fail_once_'+a.name)
if a.fail_once and not marker.exists():
 marker.write_text('failed');print('first failure, preserved log',flush=True);raise SystemExit(7)
time.sleep(a.sleep)
out=root/'outputs/v3/aux'/a.name;out.mkdir(parents=True,exist_ok=False)
def write(name,obj): (out/name).write_text(json.dumps(obj))
def h(name):return hashlib.sha256((out/name).read_bytes()).hexdigest()
(out/'best.pt').write_bytes(('fixture checkpoint '+a.name).encode())
write('train.provenance.json',{'name':a.name,'fixture':True})
write('history.json',[{'optimizer_steps':a.steps}])
write('train.status.json',{'name':a.name,'status':'complete','smoke':False,'optimizer_steps':a.steps,'total_steps_completed':a.steps,'steps':a.steps,'val_split':'cal300','val_count':300})
fp=json.loads((root/'data/v2/v3_fixed_eval_manifest.json').read_text())['eval_fingerprint']
write('completion.json',{'name':a.name,'status':'complete','smoke':False,'val_split':'cal300','val_count':300,'total_steps_completed':a.steps,'selected_checkpoint_step':a.steps,'eval_fingerprint':fp,'checkpoint_sha256':h('best.pt'),'history_sha256':h('history.json'),'provenance_sha256':h('train.provenance.json'),'train_status_sha256':h('train.status.json')})
event('end');print('fixture complete',flush=True)
'''


def project_at(path):
    path.mkdir()
    for name in ("scripts", "configs", "src", "data/v2", "logs"):
        (path / name).mkdir(parents=True, exist_ok=True)
    (path / "scripts/verify_v3_inputs.py").write_text(VERIFIER)
    (path / "train_aux.py").write_text(TRAINER)
    (path / "train_v2.py").write_text("# unused fixture entry\n")
    (path / "scripts/v3_velocity.py").write_text("# unused fixture entry\n")
    (path / "configs/v2.json").write_text("{}")
    (path / "src/fixture.py").write_text("# immutable source fixture\n")
    fixed = {}
    for split in ("val", "val600", "cal300"):
        for suffix in ("_seq.npz", "_seq.meta.jsonl"):
            name = f"data/v2/{split}{suffix}"
            p = path / name
            p.write_bytes((name + " fixture").encode())
            fixed[name] = {"sha256": sha(p), "bytes": p.stat().st_size}
    (path / "data/v2/v3_fixed_eval_manifest.json").write_text(json.dumps({"fixed_files": fixed, "eval_fingerprint": "a" * 64}))
    (path / "data/v2/aux_train_000.npz").write_bytes(b"aux fixture")
    (path / "data/v2/aux_train_000.meta.jsonl").write_text("{}\n")
    return path


@pytest.fixture
def fixture_project(tmp_path):
    root = project_at(tmp_path / "project")
    temp = tmp_path / "temp"
    temp.mkdir()
    env = dict(os.environ, TMPDIR=str(temp), TMP=str(temp), TEMP=str(temp))
    return root, env


def command(name, delay=.3, fail=False):
    return f"python train_aux.py --task vel --name {name} --device cuda --steps 2 --sleep {delay}" + (" --fail-once" if fail else "")


def queue_cmd(root, jobs="logs/jobs.txt", cards="0,1", phase="search", hours=96):
    return [sys.executable, "-B", str(SOURCE), "--project", str(root), "--jobs", jobs, "--gpus", cards,
            "--phase", phase, "--budget-hours", str(hours), "--poll-seconds", "0.05"]


def run_queue(root, env, commands=None, **kwargs):
    if commands is not None:
        (root / "logs/jobs.txt").write_text("\n".join(commands) + "\n")
    return subprocess.run(queue_cmd(root, **kwargs), env=env, text=True, capture_output=True, timeout=30)


def events(root):
    return q.read_events(root / "logs/queue/gpu_jobs.jsonl")


def wait_for(predicate, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.03)
    raise AssertionError("fixture did not reach expected state")


def test_gpu_ids_and_final_are_rejected(fixture_project):
    root, _ = fixture_project
    for ids in ("0,0", "0,", "", "2"):
        with pytest.raises(q.QueueError):
            q.parse_gpus(ids)
    for extra in (" --final", " --split test", " --limit 1", " --val-limit 1", " --val-split val600"):
        with pytest.raises(q.QueueError):
            q.parse_job(root, command("x") + extra)
    with pytest.raises(q.QueueError):
        q.parse_job(root, "python scripts/real_probe.py --device cuda")
    with pytest.raises(q.QueueError):
        q.parse_job(root, command("x") + " && echo bad")
    job = q.parse_job(root, command("x"))
    assert Path(job["argv"][0]).is_absolute() and Path(job["argv"][3]).is_absolute()


def test_duplicate_commands_and_output_claims(fixture_project):
    root, _ = fixture_project
    p = root / "logs/jobs.txt"
    p.write_text(command("same") + "\n" + command("same").replace("python ", "python3 ", 1))
    with pytest.raises(q.QueueError, match="Duplicate"):
        q.load_jobs(root, p)
    p.write_text(command("same", .2) + "\n" + command("same", .4))
    with pytest.raises(q.QueueError, match="same output"):
        q.load_jobs(root, p)


def test_noise_hypothesis_has_its_own_velocity_output(fixture_project):
    root, _ = fixture_project
    base = "python scripts/v3_velocity.py --method raft --tag e05 --device cuda"
    normal = q.parse_job(root, base)
    noise = q.parse_job(root, base + " --noise-scale 0.7")
    assert normal["target"] != noise["target"]
    assert Path(noise["target"]).parent.name == "val600_noise0.7"
    for scale in ("nan", "inf", "0", "-1"):
        with pytest.raises(q.QueueError):
            q.parse_job(root, base + " --noise-scale " + scale)


def test_budget_counts_both_active_cards_failed_and_repro_separately():
    rows = [
        {"event": "ADMIT", "phase": "search", "attempt_id": "a", "monotonic_start": 10, "boot_id": "x"},
        {"event": "PROCESS_END", "phase": "search", "attempt_id": "a", "seconds": 3},
        {"event": "END", "phase": "search", "attempt_id": "a", "seconds": 3, "success": False},
        {"event": "ADMIT", "phase": "search", "attempt_id": "b", "monotonic_start": 20, "boot_id": "x"},
        {"event": "ADMIT", "phase": "repro", "attempt_id": "c", "monotonic_start": 10, "boot_id": "x"},
    ]
    assert q.usage_from_events(rows, "search", mono=25, current_boot="x")["total_seconds"] == 8
    assert q.usage_from_events(rows, "repro", mono=25, current_boot="x")["total_seconds"] == 15


def test_runtime_binding_uses_actual_cohort_not_mutable_manifest(fixture_project):
    root, _ = fixture_project
    verified = json.loads((root / "data/v2/v3_fixed_eval_manifest.json").read_text())
    job = q.parse_job(root, command("x"))
    _, before = q.bindings(root, job, verified)
    (root / "data/v2/v3_manifest.json").write_text('{"mutable_training_entries":true}')
    (root / "data/v2/train_001.npz").write_bytes(b"unused v2 training cohort")
    assert q.bindings(root, job, verified)[1] == before
    (root / "data/v2/aux_train_001.npz").write_bytes(b"new actual auxiliary cohort")
    (root / "data/v2/aux_train_001.meta.jsonl").write_text("{}\n")
    assert q.bindings(root, job, verified)[1] != before


def test_explicit_aux_subset_survives_pool_growth_and_has_sorted_order(fixture_project):
    root, _ = fixture_project
    verified = json.loads((root / "data/v2/v3_fixed_eval_manifest.json").read_text())
    job = q.parse_job(root, command("fixed") + " --train-shards aux_train_000.npz")
    payload, before = q.bindings(root, job, verified)
    assert [Path(x["path"]).name for x in payload["cohort"]] == ["aux_train_000.npz", "aux_train_000.meta.jsonl"]
    (root / "data/v2/aux_train_001.npz").write_bytes(b"unselected new pool shard")
    (root / "data/v2/aux_train_001.meta.jsonl").write_text("{}\n")
    (root / "data/v2/v3_manifest.json").write_text('{"new_pool_entry":true}')
    assert q.bindings(root, job, verified)[1] == before
    both = q.parse_job(root, command("both") + " --train-shards aux_train_001.npz,aux_train_000.npz")
    selected, _ = q.bindings(root, both, verified)
    assert [Path(x["path"]).name for x in selected["cohort"] if x["path"].endswith(".npz")] == ["aux_train_000.npz", "aux_train_001.npz"]
    (root / "data/v2/aux_train_000.npz").write_bytes(b"changed selected shard")
    assert q.bindings(root, job, verified)[1] != before


@pytest.mark.parametrize("selector", ["", "aux_train_000.npz,", ",aux_train_000.npz", "../aux_train_000.npz",
                                     "train_000.npz", "aux_train_000.npz,aux_train_000.npz", "aux_train_999.npz"])
def test_aux_subset_rejects_empty_duplicate_unknown_and_nonbasename(fixture_project, selector):
    root, _ = fixture_project
    verified = json.loads((root / "data/v2/v3_fixed_eval_manifest.json").read_text())
    job = q.parse_job(root, command("bad") + " --train-shards " + q.shlex.quote(selector))
    with pytest.raises(q.QueueError):
        q.bindings(root, job, verified)


def test_aux_subset_requires_the_selected_metadata(fixture_project):
    root, _ = fixture_project
    verified = json.loads((root / "data/v2/v3_fixed_eval_manifest.json").read_text())
    (root / "data/v2/aux_train_001.npz").write_bytes(b"selected but missing metadata")
    job = q.parse_job(root, command("badmeta") + " --train-shards aux_train_001.npz")
    with pytest.raises(q.QueueError):
        q.bindings(root, job, verified)


def raft_command(name="newraft", cohort="data/cohort"):
    return f"python train_v2.py --name {name} --selection-split cal300 --data-dir {cohort} --steps 32 --device cuda"


def _raft_evidence(root, name="newraft"):
    """Metadata/bytes fixture only; never pretends to contain trained tensors."""
    folder = root / "outputs/v2" / name
    folder.mkdir(parents=True)
    cohort = root / "data/cohort/train_000.npz"
    cohort.parent.mkdir(parents=True, exist_ok=True)
    cohort.write_bytes(b"actual selected training marker")
    manifest_path = root / "data/v2/v3_fixed_eval_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["split_fingerprints"] = {"cal300": "c" * 64}
    manifest_path.write_text(json.dumps(manifest))
    source = {}
    for relative in ("train_v2.py", "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py",
                     "src/plume_wind/raft_model.py", "scripts/verify_v3_inputs.py", "configs/v2.json"):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("# artificial source fixture\n")
        source[relative] = {key: q.file_info(path)[key] for key in ("sha256", "bytes")}
        snapshot = folder / "source_snapshot" / relative
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_bytes(path.read_bytes())
    training_files = {"data/cohort/train_000.npz": {key: q.file_info(cohort)[key] for key in ("sha256", "bytes")}}
    config = {"train": {"seed": 7, "steps": 32}, "raft": {"variant": "raft_small", "pretrained": False}}
    protocol = {"config": {"train": {"steps": 32}, "raft": config["raft"]}, "source_files": source, "training_files": training_files,
                "selection": {"split": "cal300", "count": 300, "metric": q.RAFT_SELECTION_METRIC, "cal300_fingerprint": "c" * 64}}
    def write(member, value):
        (folder / member).write_text(json.dumps(value, sort_keys=True))
    for member in ("best.pt", "last.pt", "initial_state.pt"):
        (folder / member).write_bytes(("artificial " + member).encode())
    write("effective_config.json", config)
    provenance = {"schema": "plume_wind_v3_raft_provenance_v1", "name": name, "effective_config": config, "seed": 7,
                  "initializer": {"state_sha256": "1" * 64}, "initial_state_artifact_sha256": sha(folder / "initial_state.pt"),
                  "source_files": source, "training_files": training_files, "effective_protocol": protocol,
                  "eval_fingerprint": manifest["eval_fingerprint"], "protocol_fingerprint": q.digest(protocol),
                  "source_fingerprint": q.digest(source), "training_fingerprint": q.digest(training_files)}
    write("train.provenance.json", provenance)
    write("history.json", [{"optimizer_steps": 16, "selection_score": 0.2}, {"optimizer_steps": 32, "selection_score": 0.3}])
    write("train.status.json", {"name": name, "status": "complete", "smoke": False, "steps": 32, "optimizer_steps": 32,
          "total_steps_completed": 32, "selected_checkpoint_step": 16, "selection_split": "cal300", "selection_count": 300,
          "selection_metric": q.RAFT_SELECTION_METRIC})
    write("best_val_report.json", {"split": "cal300", "samples": 300, "pairs_evaluated": 600,
          "metric": q.RAFT_SELECTION_METRIC, "optimizer_steps": 16, "selection_score": 0.2,
          "eval_fingerprint": manifest["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"],
          "backward_diagnostic": {"total_pairs": 600, "covered_pairs": 590, "empty_pairs": 10,
                                  "empty_pair_indices": [{"sequence": i, "pair": 0} for i in range(10)]}})
    completion = {"schema": "plume_wind_v3_raft_completion_v1", "status": "complete", "name": name, "smoke": False,
                  "selection_split": "cal300", "selection_count": 300, "selection_metric": q.RAFT_SELECTION_METRIC,
                  "total_steps_completed": 32, "selected_checkpoint_step": 16, "initial_state_sha256": "1" * 64,
                  **{key: provenance[key] for key in ("eval_fingerprint", "protocol_fingerprint", "source_fingerprint", "training_fingerprint")}}
    artifacts = {"checkpoint_sha256": "best.pt", "last_checkpoint_sha256": "last.pt", "history_sha256": "history.json",
                 "selection_report_sha256": "best_val_report.json", "provenance_sha256": "train.provenance.json",
                 "train_status_sha256": "train.status.json", "initial_state_artifact_sha256": "initial_state.pt",
                 "effective_config_sha256": "effective_config.json"}
    completion.update({key: sha(folder / member) for key, member in artifacts.items()})
    write("completion.json", completion)
    return folder, manifest


def test_new_raft_binds_cal300_from_canonical_dir_and_training_from_actual_cohort(fixture_project):
    root, _ = fixture_project
    _, verified = _raft_evidence(root)
    job = q.parse_job(root, raft_command())
    assert job["split"] == "cal300"
    payload, before = q.bindings(root, job, verified)
    assert {Path(row["path"]).parent for row in payload["selected_eval"]} == {root / "data/v2"}
    assert {Path(row["path"]).parent for row in payload["cohort"]} == {root / "data/cohort"}
    assert not list((root / "data/cohort").glob("cal300*"))
    (root / "data/cohort/train_000.npz").write_bytes(b"changed actual cohort")
    assert q.bindings(root, job, verified)[1] != before
    default = q.parse_job(root, raft_command().replace(" --selection-split cal300", ""))
    assert default["split"] == "cal300"
    for split in ("val", "val600", "test"):
        with pytest.raises(q.QueueError, match="full cal300"):
            q.parse_job(root, raft_command().replace("--selection-split cal300", "--selection-split " + split))


def test_new_raft_queue_hashes_full_proof_and_accepts_earlier_best(fixture_project):
    root, _ = fixture_project
    folder, verified = _raft_evidence(root)
    outputs = q.outputs(root, q.parse_job(root, raft_command()), verified["eval_fingerprint"])
    assert {Path(path).name for path in outputs} >= {"best.pt", "last.pt", "initial_state.pt", "effective_config.json",
                                                   "train.provenance.json", "completion.json", "best_val_report.json"}
    assert str(folder / "source_snapshot/train_v2.py") in outputs
    (folder / "initial_state.pt").write_bytes(b"tampered initializer")
    with pytest.raises(q.QueueError, match="artifact hashes"):
        q.outputs(root, q.parse_job(root, raft_command()), verified["eval_fingerprint"])


def test_new_raft_queue_rejects_legacy_selection_and_changed_archived_source(fixture_project):
    root, _ = fixture_project
    folder, verified = _raft_evidence(root)
    completion = json.loads((folder / "completion.json").read_text())
    completion["selection_metric"] = "legacy_gate_score"
    (folder / "completion.json").write_text(json.dumps(completion))
    with pytest.raises(q.QueueError, match="selection/budget"):
        q.outputs(root, q.parse_job(root, raft_command()), verified["eval_fingerprint"])
    completion["selection_metric"] = q.RAFT_SELECTION_METRIC
    (folder / "completion.json").write_text(json.dumps(completion))
    (folder / "source_snapshot/train_v2.py").write_text("changed")
    with pytest.raises(q.QueueError, match="source snapshot"):
        q.outputs(root, q.parse_job(root, raft_command()), verified["eval_fingerprint"])


def test_velocity_new_raft_proof_is_strict_and_legacy_return_payload_is_preserved(fixture_project, monkeypatch):
    root, _ = fixture_project
    folder, _ = _raft_evidence(root)
    sys.path.insert(0, str(SOURCE.parent))
    import v3_velocity
    monkeypatch.setattr(v3_velocity, "ROOT", root)
    proof = v3_velocity.require_raft_complete(folder / "best.pt", sha(folder / "best.pt"))
    assert proof["kind"] == "completed_cal300_raft" and proof["selection_metric"] == q.RAFT_SELECTION_METRIC
    (folder / "last.pt").write_bytes(b"tampered full-budget checkpoint")
    with pytest.raises(ValueError, match="artifact hashes"):
        v3_velocity.require_raft_complete(folder / "best.pt", sha(folder / "best.pt"))
    legacy = root / "legacy_v2_evidence/V2_HANDOFF_BEFORE_V3.json"
    legacy.parent.mkdir()
    legacy.write_text(json.dumps({"runs": [{"name": "historical", "checkpoint": "outputs/v2/newraft/best.pt",
                                           "checkpoint_sha256": sha(folder / "best.pt"), "requested_steps": 32,
                                           "completed_optimizer_steps": 32, "selected_checkpoint_step": 16}]}))
    old = v3_velocity.require_raft_complete(folder / "best.pt", sha(folder / "best.pt"))
    assert old == {"kind": "verified_legacy_handoff", "handoff_sha256": sha(legacy), "run": "historical"}


def test_two_workers_one_job_per_card_and_verified_skip(fixture_project):
    root, env = fixture_project
    result = run_queue(root, env, [command(x, .6) for x in ("a", "b", "c", "d")])
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [json.loads(x) for x in (root / "fixture_events.jsonl").read_text().splitlines()]
    active = {}
    seen = set()
    for row in sorted(rows, key=lambda x: x["time"]):
        gpu = row["gpu"]
        assert gpu in ("0", "1")
        if row["kind"] == "start":
            assert gpu not in active
            active[gpu] = row["name"]
            seen.add(gpu)
        else:
            assert active.pop(gpu) == row["name"]
    assert seen == {"0", "1"} and not active
    old_starts = len([x for x in events(root) if x["event"] == "START"])
    assert run_queue(root, env).returncode == 0
    assert len([x for x in events(root) if x["event"] == "START"]) == old_starts
    assert len([x for x in events(root) if x["event"] == "SKIP_VERIFIED"]) == 4
    (root / "outputs/v3/aux/a/best.pt").write_bytes(b"tampered")
    assert run_queue(root, env).returncode != 0
    assert len([x for x in events(root) if x["event"] == "START"]) == old_starts


def test_failed_retry_preserves_log_and_continues(fixture_project):
    root, env = fixture_project
    first = run_queue(root, env, [command("fail", fail=True), command("ok")])
    assert first.returncode != 0
    assert (root / "outputs/v3/aux/ok/completion.json").is_file()
    starts = [x for x in events(root) if x["event"] == "START" and "--name fail " in x["command"]]
    first_log = Path(starts[0]["log"])
    old = first_log.read_bytes()
    assert b"first failure" in old
    second = run_queue(root, env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert first_log.read_bytes() == old
    starts = [x for x in events(root) if x["event"] == "START" and "--name fail " in x["command"]]
    assert len(starts) == 2 and starts[0]["log"] != starts[1]["log"]


def test_interprocess_gpu_lock_blocks_another_project(fixture_project, tmp_path):
    root, env = fixture_project
    (root / "logs/jobs.txt").write_text(command("long", 1.5))
    first = subprocess.Popen(queue_cmd(root, cards="0"), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for(lambda: any(x["event"] == "START" for x in events(root)))
        second_root = project_at(tmp_path / "other")
        second = run_queue(second_root, env, [command("other")], cards="0")
        assert second.returncode != 0
        assert not (second_root / "fixture_events.jsonl").exists()
        stdout, stderr = first.communicate(timeout=15)
        assert first.returncode == 0, stdout + stderr
    finally:
        if first.poll() is None:
            first.send_signal(signal.SIGINT)
            first.communicate(timeout=15)


def test_budget_watchdog_stops_owned_dummy_work(fixture_project):
    root, env = fixture_project
    result = run_queue(root, env, [command("a", 4), command("b", 4)], hours=.00015)
    assert result.returncode != 0
    ends = [x for x in events(root) if x["event"] == "END"]
    assert ends and any(x.get("reason") == "search_budget_exhausted" for x in ends)
    assert all(not x.get("success") for x in ends)
    assert q.usage_from_events(events(root), "search")["total_seconds"] < 4
    assert not any(alive.get("success") for alive in ends)


def test_owner_identity_check_does_not_signal_unrelated_process():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"], start_new_session=True)
    try:
        identity = q.process_info(child.pid)
        wrong = {**identity, "start_ticks": identity["start_ticks"] + 1}
        assert q.stop_owned(wrong) is False and child.poll() is None
    finally:
        q.stop_owned(q.process_info(child.pid), signal.SIGTERM)
        child.wait(timeout=5)


def test_fixed_input_mismatch_prevents_all_child_jobs(fixture_project):
    root, env = fixture_project
    (root / "data/v2/cal300_seq.npz").write_bytes(b"wrong frozen bytes")
    result = run_queue(root, env, [command("a"), command("b")])
    assert result.returncode != 0
    assert not (root / "fixture_events.jsonl").exists()
