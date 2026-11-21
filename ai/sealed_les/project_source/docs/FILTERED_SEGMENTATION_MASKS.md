# Optional segmentation of emission-filtered frames

`segf:<alias>=<checkpoint>` is an opt-in mask definition. It applies the same completed segmentation checkpoint to the **current emission-filter output** for each filter. This makes it possible to compare learned and threshold masks on the same denoised images. The existing `seg:` definition, original keys, correction signatures and inference behavior remain unchanged.

| Mask kind | Images supplied to mask inference | Temporal-mean filter |
|---|---|---|
| `thresh` | Current emission-filtered frames | Threshold the one mean frame |
| `seg:<alias>` | Original noisy sequence, inferred once before emission-filter loop | Existing union of original sequence masks |
| `segf:<alias>` | Each current emission-filtered sequence | Repeat its one observed mean frame three times for existing `apply_seg`, then use the first returned mask |

Both learned mask paths retain the existing source-attachment rule, logit threshold, frozen weights and strict checkpoint/task/completion proof. `segf` supplies only the observed filtered images. Clean simulator frames, true masks, true wind and emission labels are not inference inputs. No `nets.py` or `apply_seg` change is needed. Two/three-frame filtered sequences use the existing API; one-frame repetition is explicit in the new helper.

The aliases are separate keys, for example `seg:mask` and `segf:mask` can use the same checkpoint without being merged. New auxiliary metadata includes `input_source:"emission_filtered_repeat_single_v1"` and `input_preprocessing_sha256`, binding the actual repeat/inference helper source. Existing model/apply/scale/padding runtime and completion hashes remain bound. The combination's emission filter and any learned denoiser proof remain part of its normal method binding. This gives `segf` its own calibration identity; an old `seg:` correction must not be reused as though the inputs were identical.

The observed ablation did not establish a general segmentation failure: learned masks won many paired comparisons, while threshold masks under learned denoising had benefited from a different mask input. This option tests that preprocessing difference. It does not promise an accuracy gain and does not change model weights or the selection protocol.

## Scoped comparison

Select only the desired learned emission filter to avoid rerunning segmentation on every classical filter:

```bash
python scripts/v3_grid.py --split cal300 --tags <completed-velocity-tag> \
  --emis-filters learned:dn=<completed-denoiser.pt> \
  --masks seg:mask=<completed-segmenter.pt>,segf:mask=<completed-segmenter.pt>,thresh \
  --write-calibration --output-dir <fresh-project-outputs/v3/results/cal300-directory>
```

Then evaluate the same definitions on fullval600with a fresh result directory. Calibration fitting remains fullcal300only. TEST remains sealed, final-only and one exact key; this option does not authorize any extra TEST use.

Without `segf`, no extra neural inference runs. With it, each selected segmentation checkpoint is inferred once per sequence **per selected emission filter**. Old `seg:` still runs once per original sequence. Restricting filters is therefore useful for this comparison. Raw original-noisy results and filtered-input results must be labeled separately in reports.

`tests/test_v3_seg_filtered.py` contains artificial guards for alias separation, exact observed-frame repetition, bad outputs, helper/input-source bindings, unchanged old signatures and actual main-loop wiring across unfiltered, learned-denoised and temporal-mean inputs. It also verifies no added inference calls when `segf` is absent. These tests and this option have not been executed locally or deployed as part of preparation.
