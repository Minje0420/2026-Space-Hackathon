"""Rolling GPU data generation, cal2-only design choice and mandatory training.

This controller operates only within the new v4 root. It never opens a main-run
test source, never predicts new test2, and never signals any other process.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess
import time

SELECTION_RULE = {
    'schema': 'plume_wind_predeclared_velocity_selection_v1', 'choice_set': 'cal2',
    'choice_uses_emission': False, 'ordering': 'lexicographic ascending; counts negated',
    'priority': ['mass_weighted_vector_epe_mps_mean', '-global_speed_within_20_pct',
                 '-global_speed_within_10_pct', 'mass_weighted_speed_error_mps_mean',
                 'direction_error_deg_mean'],
    'rationale': 'Vector EPE is primary because both magnitude and direction enter transect flux. Requested speed10/20, pixel speed error and direction remain explicit tie breakers. No emission, validation or test result enters choice.'}


def freeze_common_pilot_pool(root, sources):
    path = root / 'model/PILOT_SOURCE_POOL.json'
    if path.is_file():
        return read(path)
    rows = [row for row in sources if row.get('role') == 'train'
            and row.get('accepted') and row.get('origin') == 'v4']
    groups = defaultdict(list)
    for row in rows:
        groups[row.get('flow_run_id', row['run_id'])].append(row)
    if len(groups) < 2 or any(len(value) != 3 or {r['tracer_id'] for r in value} != {'s1', 's2', 's3'} for value in groups.values()):
        raise ValueError('Common pilot pool requires complete accepted three-tracer physical flows')
    rows = sorted(rows, key=lambda row: (row.get('flow_run_id', row['run_id']), row['run_id']))
    pool = {'schema': 'plume_wind_frozen_pilot_source_pool_v1', 'role': 'train', 'origin': 'v4',
            'flow_run_ids': sorted(groups), 'source_run_ids': [row['run_id'] for row in rows],
            'source_bindings': {row['run_id']: row['files'] for row in rows},
            'created_unix': time.time(), 'selection_outcomes_observed': False,
            'policy': 'Both designs use this exact ordered list even if unrelated train sources are accepted later'}
    with path.open('x', encoding='utf-8') as stream:
        json.dump(pool, stream, indent=2);stream.write('\n')
    return pool


def read(path, default=None):
    return json.loads(path.read_text()) if path.is_file() else default


def save(path, value):
    temporary = path.with_suffix('.pending.json')
    temporary.write_text(json.dumps(value, indent=2)+'\n')
    temporary.replace(path)


def gpu_state():
    output = subprocess.check_output(['nvidia-smi', '--query-gpu=index,uuid,memory.used', '--format=csv,noheader,nounits'], text=True)
    return {int(fields[0]): {'uuid': fields[1].strip(), 'memory_gib': float(fields[2])/1024}
            for line in output.splitlines() if (fields := line.split(','))}


def physical_card_hours(ledger):
    """Plain whole-project job ledger, union by physical card, including live jobs."""
    if not ledger.is_file():
        return 0.
    starts, spans = {}, defaultdict(list)
    lines = ledger.read_text().splitlines()
    for i, line in enumerate(lines):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            if i == len(lines)-1:
                continue
            raise
        if event.get('event') not in ('start', 'end'):
            continue
        device = str(event['device']).removeprefix('GPU-')
        key = (device, event['job_id'], event['pid'])
        if event['event'] == 'start':
            starts[key] = event['time_unix']
        elif key in starts:
            spans[device].append((starts.pop(key), event['time_unix']))
    now = time.time()
    for (device, _, _), start in starts.items():
        spans[device].append((start, now))
    total = 0.
    for values in spans.values():
        merged = []
        for start, end in sorted(values):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        total += sum(end-start for start, end in merged)
    return total/3600


class Controller:
    def __init__(self, root, python, *, train_reserve_gib=24., max_train_per_card=3):
        self.root, self.python = root, python
        self.train_reserve_gib, self.max_train_per_card = train_reserve_gib, max_train_per_card
        self.folder = root / 'model/orchestration'
        self.folder.mkdir(exist_ok=True)
        self.plan = self.folder / 'JOBS.json'
        self.jobs = read(self.plan, {})
        self.live = {}
        self.ledger = root / 'control/gpu_jobs.jsonl'
        self.gpus = gpu_state()
        # An existing active controller is never silently duplicated. A normal
        # restart requires all its recorded children to be terminal first.
        for name, job in self.jobs.items():
            if job['status'] == 'running' and Path('/proc/'+str(job['pid'])).exists():
                raise RuntimeError('Original owned child remains alive; do not duplicate controller: '+name)
            if job['status'] == 'running':
                job.update(status='failed', failure='Controller lost before terminal return; inspect preserved log')

    def emit(self, kind, job):
        with self.ledger.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': job['pid'],
                'stage': job['stage'], 'device': self.gpus[job['device']]['uuid'], 'job_id': job['name']})+'\n')

    def poll(self):
        for name, process in list(self.live.items()):
            code = process.poll()
            if code is None:
                continue
            job = self.jobs[name]
            job.update(status='complete' if code == 0 else 'failed', returncode=code, ended_unix=time.time())
            self.emit('end', job)
            del self.live[name]
            print(json.dumps({'job': name, 'returncode': code, 'status': job['status']}), flush=True)
        save(self.plan, self.jobs)

    def launch(self, name, arguments, *, stage, reserve_gib=None, preferred=None):
        if name in self.jobs:
            return False
        if reserve_gib is None:
            reserve_gib = self.train_reserve_gib if stage == 'train' else 11.
        if (self.root / 'control/STOP_GPU').exists() or (self.root / 'STOP_GPU').exists():
            return False
        estimate = 2.5 if name.startswith('final_seed') else (.5 if stage == 'train' else .25)
        used = physical_card_hours(self.ledger)
        projected = sum(max(0., j.get('estimated_card_hours', .25)-(time.time()-j['started_unix'])/3600)
                        for j in self.jobs.values() if j['status'] == 'running')
        if used + projected + estimate > 80.:
            return False
        states = gpu_state()
        own_reserved = {i: sum(j['reserve_gib'] for j in self.jobs.values() if j['status'] == 'running' and j['device'] == i) for i in states}
        own_count = {i: sum(j['status'] == 'running' and j['device'] == i for j in self.jobs.values()) for i in states}
        own_train = {i: sum(j['status'] == 'running' and j['device'] == i and j['stage'] == 'train' for j in self.jobs.values()) for i in states}
        choices = [i for i in states if own_count[i] < 3 and (stage != 'train' or own_train[i] < self.max_train_per_card)
                   and own_reserved[i]+reserve_gib <= 75 and states[i]['memory_gib']+reserve_gib <= 90]
        if not choices:
            return False
        device = min(choices, key=lambda i: (0 if i == preferred else 1, own_reserved[i], states[i]['memory_gib'])) if preferred is not None else min(choices, key=lambda i: (own_reserved[i], states[i]['memory_gib']))
        command = [self.python, '-B', *arguments, '--device', f'cuda:{device}']
        log_path = self.folder / (name+'.log')
        env = dict(os.environ)
        for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
            env[key] = '1'
        with log_path.open('xb') as log:
            process = subprocess.Popen(command, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=log, start_new_session=True)
        job = {'name': name, 'pid': process.pid, 'command': command, 'stage': stage, 'device': device,
               'reserve_gib': reserve_gib, 'started_unix': time.time(), 'status': 'running',
               'estimated_card_hours': estimate,
               'log': str(log_path.relative_to(self.root))}
        self.jobs[name], self.live[name] = job, process
        self.emit('start', job)
        save(self.plan, self.jobs)
        print(json.dumps({'admitted': name, 'pid': process.pid, 'device': device}), flush=True)
        return True

    def complete(self, name):
        return self.jobs.get(name, {}).get('status') == 'complete'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--python', default='/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python')
    p.add_argument('--initialiser', default='interval/capsules/selected_cc501528b6bb9755/weights/flow/best.pt')
    p.add_argument('--pilot-steps', type=int, default=2000)
    p.add_argument('--checkpoint-steps', type=int, default=2000)
    p.add_argument('--final-steps', type=int, default=20000)
    p.add_argument('--batch-size', type=int, default=16)
    p.add_argument('--flow-updates', type=int, default=12)
    p.add_argument('--training-field-gib', type=float, default=8.)
    p.add_argument('--train-reserve-gib', type=float, default=24.)
    p.add_argument('--max-train-jobs-per-card', type=int, default=3)
    a = p.parse_args()
    root = a.root.resolve()
    if root.name != '20261116_plume_wind_velocity_v4' or a.final_steps < 20000:
        p.error('Dedicated root and full final training schedule required')
    c = Controller(root, a.python, train_reserve_gib=a.train_reserve_gib, max_train_per_card=a.max_train_jobs_per_card)
    selection_path = root / 'model/CAL2_SELECTION_RULE.json'
    if selection_path.exists():
        if read(selection_path) != SELECTION_RULE:
            raise ValueError('Predeclared velocity selection rule changed')
    else:
        save(selection_path, SELECTION_RULE)
    if not (root / a.initialiser).is_file():
        raise FileNotFoundError('Copied E06/StageD initialiser absent')
    started = time.time()
    generation = root / 'data/freeze_evaluation.py'
    training = root / 'model/train_velocity.py'
    evaluation = root / 'model/evaluate_velocity.py'
    common = ['--root', str(root)]
    train_base = [str(training), *common, '--initialiser', a.initialiser, '--batch-size', str(a.batch_size),
                  '--cal-batch-size', str(a.batch_size), '--flow-updates', str(a.flow_updates),
                  '--field-gib', str(a.training_field_gib), '--bf16', '--new-only']
    while True:
        c.poll()
        if (root / 'control/STOP_GPU').exists() or (root / 'STOP_GPU').exists():
            save(root / 'model/STAGES2_3_BUDGET_STOP.json', {'status': 'budget stop; incomplete',
                 'unix': time.time(), 'jobs_running': list(c.live), 'no_new_admissions': True,
                 'final_training_scope_reduced': False})
            if not c.live:
                break
            time.sleep(10)
            continue
        sources = read(root / 'data/LES_SOURCES.json', {'sources': []})['sources']
        counts = {role: len({s.get('flow_run_id', s['run_id']) for s in sources if s['role'] == role and s.get('accepted') and s.get('origin') == 'v4'})
                  for role in ('train', 'cal', 'val', 'test')}
        for name, role, needed, seed in (('cal2', 'cal', 6, 712601), ('val2', 'val', 12, 712602),
                                          ('tval2', 'val', 12, 712603), ('test2', 'test', 6, 712604), ('ttest2', 'test', 6, 712605)):
            if counts[role] >= needed:
                command = [str(generation), *common, '--name', name, '--role', role, '--seed', str(seed), '--field-gib', '8', '--batch-size', '8']
                if role == 'test':
                    command.append('--allow-new-test-generation')
                c.launch('generate_'+name, command, stage='data', reserve_gib=11.)
        cal_ready = (root / 'data/evaluation/cal2/DATASET.json').is_file()
        if cal_ready and counts['train'] >= 2:
            freeze_common_pilot_pool(root, sources)
            for design in ('middle_anchor', 'forward_pairs'):
                c.launch('pilot_'+design, [*train_base, '--design', design, '--schedule', 'pilot', '--steps', str(a.pilot_steps),
                         '--eval-every', str(min(500, a.pilot_steps)), '--source-list', 'model/PILOT_SOURCE_POOL.json',
                         '--seed', '7', '--output', 'model/pilots/'+design], stage='train')
        # Pilot reports fill the mandatory 25m reporting split after the original
        # completed pilots. They cannot change the already chosen aggregate key.
        for design in ('middle_anchor', 'forward_pairs'):
            if c.complete('pilot_'+design):
                c.launch('cal2_report_'+design, [str(evaluation), *common,
                         '--dataset', 'data/evaluation/cal2', '--checkpoint', 'model/pilots/'+design+'/best.pt',
                         '--batch-size', str(a.batch_size), '--output', 'model/pilots/'+design+'/cal2_report'],
                         stage='eval', reserve_gib=12.)
        choice_file = root / 'model/DESIGN_CHOICE.json'
        if not choice_file.exists() and all(c.complete('pilot_'+design) for design in ('middle_anchor', 'forward_pairs')):
            choices = []
            pilot_pool = read(root / 'model/PILOT_SOURCE_POOL.json')
            for design in ('middle_anchor', 'forward_pairs'):
                value = read(root / 'model/pilots' / design / 'COMPLETE.json')
                if (value.get('training_source_run_ids') != pilot_pool['source_run_ids']
                        or value.get('source_list') != 'model/PILOT_SOURCE_POOL.json'):
                    raise ValueError('Pilot designs did not use the common frozen training source pool')
                m = value['best_cal2_velocity']
                key = (m['mass_weighted_vector_epe_mps_mean'], -m['global_speed_within_20_pct'],
                       -m['global_speed_within_10_pct'], m['mass_weighted_speed_error_mps_mean'], m['direction_error_deg_mean'])
                choices.append((key, design, m))
            _, design, metrics = min(choices)
            save(choice_file, {'chosen_design': design, 'flow_updates': a.flow_updates, 'batch_size': a.batch_size,
                 'initialiser': a.initialiser, 'choice_set': 'cal2', 'choice_uses_emission': False,
                 'selection_rule': SELECTION_RULE, 'pilot_source_pool': 'model/PILOT_SOURCE_POOL.json',
                 'pilot_flow_run_ids': pilot_pool['flow_run_ids'], 'pilot_source_run_ids': pilot_pool['source_run_ids'],
                 'chosen_cal2_velocity': metrics, 'comparisons': [{'design': d, 'key': k, 'cal2': m} for k, d, m in choices]})
        choice = read(choice_file)
        if choice:
            design = choice['chosen_design']
            for count in (24, 48):
                if counts['train'] >= count:
                    name = 'checkpoint'+str(count)
                    c.launch(name, [*train_base, '--design', design, '--schedule', name, '--steps', str(a.checkpoint_steps),
                         '--eval-every', str(min(500, a.checkpoint_steps)), '--train-flow-limit', str(count), '--seed', '7',
                         '--output', 'model/checkpoints/'+name], stage='train')
                    if c.complete(name) and (root / 'data/evaluation/val2/DATASET.json').is_file():
                        c.launch('val2_'+name, [str(evaluation), *common, '--dataset', 'data/evaluation/val2',
                                 '--checkpoint', 'model/checkpoints/'+name+'/best.pt', '--batch-size', str(a.batch_size),
                                 '--output', 'model/checkpoint_reports/'+name], stage='eval', reserve_gib=12.)
            final = read(root / 'les/FINAL_RUN_COUNT.json')
            final_allowed = final and final.get('les_stage_complete') and (final['final_train_runs'] >= 48 or
                            (final['final_train_runs'] >= 24 and 'budget' in final['stop_reason'].lower()))
            if final_allowed:
                for seed in (7, 17, 27):
                    arguments = [*train_base, '--design', design, '--schedule', 'final',
                         '--steps', str(a.final_steps), '--eval-every', '1000', '--train-flow-limit', str(final['final_train_runs']),
                         '--seed', str(seed), '--output', 'model/final/seed'+str(seed)]
                    if final['final_train_runs'] < 48:
                        arguments.append('--allow-reduced-final-budget')
                    c.launch('final_seed'+str(seed), arguments, stage='train')
        failures = [name for name, job in c.jobs.items() if job['status'] == 'failed']
        state = {'unix': time.time(), 'elapsed_seconds': time.time()-started, 'accepted_new_physical_runs': counts,
                 'jobs_running': [name for name, job in c.jobs.items() if job['status'] == 'running'],
                 'jobs_complete': [name for name, job in c.jobs.items() if job['status'] == 'complete'],
                 'failures': failures, 'test_prediction_started': False, 'choice_set': 'cal2 only'}
        state['physical_card_hours_total'] = physical_card_hours(c.ledger)
        state['training_resource_plan'] = {'batch_size': a.batch_size, 'field_gib': a.training_field_gib,
              'reserve_gib_per_job': a.train_reserve_gib, 'max_train_jobs_per_card': a.max_train_jobs_per_card,
              'owned_reserved_cap_gib': 75, 'total_admission_cap_gib': 90}
        save(root / 'model/STAGES2_3_STATE.json', state)
        required = ['generate_cal2', 'generate_val2', 'generate_tval2', 'generate_test2', 'generate_ttest2',
                    'final_seed7', 'final_seed17', 'final_seed27', 'val2_checkpoint24',
                    'cal2_report_middle_anchor', 'cal2_report_forward_pairs']
        final_count = read(root / 'les/FINAL_RUN_COUNT.json')
        if not final_count or final_count['final_train_runs'] >= 48:
            required.append('val2_checkpoint48')
        if all(c.complete(name) for name in required):
            save(root / 'model/STAGES2_3_COMPLETE.json', {**state, 'status': 'complete', 'final_seed_optimizer_steps': a.final_steps})
            break
        if failures and not c.live:
            save(root / 'model/STAGES2_3_FAILED.json', {**state, 'status': 'failed; logs preserved; no silent retry'})
            raise RuntimeError('Owned child failed; repair the concrete error and preserve prior attempt: '+','.join(failures))
        time.sleep(20)


if __name__ == '__main__':
    main()
