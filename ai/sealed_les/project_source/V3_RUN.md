# Active v3 run

The authoritative instructions are the run-level GOAL_SPEC_SNAPSHOT.md and CONTROL_README.md. This isolated project supersedes the legacy v2 eight-gate search. Historical README/config gate descriptions are retained as reference, not the active completion criterion.

Target: maximize synthetic methane emission estimates within20% of truth among ALL600 validation samples. Missing output counts as failure. The held-out TEST250 and the previously development-observed real AVIRIS-3 event are used only after the final composition is sealed. Synthetic performance is not real satellite accuracy.

Data: fixed val600 for method-composition comparison; fixed cal300 for correction coefficients and AUX checkpoints; legacy val150 for baseline sanity and rank crosscheck; aux_train for training. Initial AUX cohort: aux_train_000.npz,8000 simulated sequences. No claim of a new external real training dataset. Known source coordinates are assumed inputs.

All training, data generation, tests, scoring and scientific figures run on7970X. The local mirror is for source editing and static inspection. The local original AI/plume_wind is unchanged.

Run commands with the absolute project .venv/bin/python. scripts/gpu_queue.py assigns one owned job per physical GPU and records search/repro phases, active+finished search job-wall and complete attempt logs. Search stops admitting work at96 summed GPU job-wall hours, or moves to mandatory reproducibility once an eligible80% composition is found. Final work uses a separate sealed once-only controller.

Grid commands require explicit completed --tags and fresh --output-dir namespaces. Report commands accept repeatable --results-dir inputs. AUX training uses explicit --train-shards for a reproducible cohort; completed models require their completion.json, train.provenance.json and source_snapshot/. Never replace frozen evaluation hashes to resolve a mismatch.

Code changes and exact diffs: logs/CHANGES.md and logs/source_deployments/. Actual attempts: logs/queue/, logs/EXPERIMENTS.md and per-command logs. Results: outputs/v3/. Final selected composition and complete provenance will be in FINAL_COMBO.json once final evaluation is complete.
