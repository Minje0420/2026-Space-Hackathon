# Yang author architecture integration

This optional comparison uses exact author source from [Yang et al.2026](https://www.nature.com/articles/s41612-026-01387-8), DOI `10.1038/s41612-026-01387-8`, and [the pinned author repository](https://github.com/yangsy1509/Hyperspectral-DualPath-CH4-Plume/tree/fdb487b8f1ed5b31f628a56f01d0e8cfb7b5312a). Commit: `fdb487b8f1ed5b31f628a56f01d0e8cfb7b5312a`.

The source was copied from the project's existing verified local snapshot. All12original files under `src/plume_wind/vendor/yang2026/` retain their exact bytes and Git blob SHA. `UPSTREAM_PROVENANCE.json` records their SHA256, size, Git blob SHA, origin and paper reference. The new namespace `__init__.py` files are integration files. Original author train/dataset/builder/configuration/requirements are retained for comparison; only selected author model/loss modules are called. No author file was patched.

The conditional goal calls for these comparisons because a learned segmentation mask had not clearly improved downstream emission success over the best threshold-mask physics method. Better synthetic cal300IoU alone is not evidence of improved emission estimates. These models must still be evaluated with the same full-population downstream metric and frozen method-selection protocol. No performance improvement has been established by adding this code.

## Exact models and the adapter

| CLI architecture | Unchanged author implementation and ENH parameters | Author output | Project adapter |
|---|---|---|---|
| `paper_cnn_aspp` | `CNN_ASPP(in_channels=1, dropout_rate=0.5, atrous_rates=[3,6,12,18], activation="leakyrelu", negative_slope=0.01)` | Sigmoid probability | Probability→finite logit |
| `paper_inception_unet` | `InceptionUNetStandard(n_channels=1,n_classes=1)` | Sigmoid probability | Probability→finite logit |
| `paper_segformer` | `build_segformer(in_channels=1,num_labels=1,config_overrides=None)` | Logits at decoder resolution | Exact author `resize_logits` to input resolution |

BothCNN-ASPP and Inception U-Net end in sigmoid in the actual author files; the author's builder marks both `from_logits=False`. SegFormer returns logits. The common project pipeline expects logits and thresholds at0. Probability conversion uses `torch.logit(p.clamp(eps,1-eps))`, where eps is the tensor dtype's machine epsilon. This prevents infinite logits at saturated endpoints. BCE operates on logits; Tversky applies one sigmoid inside the exact author loss. There is no second sigmoid on the already probabilistic author outputs.

Each wrapper accepts `B×3×H×W` noisy frames, reshapes them into `3B×1×H×W`, runs a **single shared** author network and returns `B×3×H×W` logits. Frames are separate1-channel ENH examples; this is not a new3-channel author model or a temporal encoder. Train-time BatchNorm statistics include all3Bframes. Inference receives only the noisy images. Clean images, masks, wind, source locations and true emission are not model inputs.

`width=32` remains a checkpoint-interface marker for paper models. Their actual original channel counts are fixed. Other width values are rejected rather than silently resizing the paper model. CNN-ASPP uses its native spatial shape; Inception is padded to a multiple of16and SegFormer to32when necessary, then cropped back. Replicate padding keeps existing128×128inputs unchanged. The common `apply_seg` API, two-frame repetition, crop and logit threshold remain usable. Existing UNet/ASPP, denoising, regressors, correlation/relative velocity and their default forward behavior are retained.

The original ENH YAML specifies **noSegFormer configuration overrides**. The integration records `config_overrides:null` and the full instantiated `SegformerConfig.to_dict()` in effective run provenance. `transformers==4.55.0` is required at runtime for this architecture, so its default configuration cannot silently change with an unpinned library release. No pretrained weights or external download is requested.

## Intentional data and training differences

This is an application of author architectures/loss to the plume-wind task, not reproduction of the paper's dataset or reported results.

| Item | Author code / existing paper preparation | This comparison |
|---|---|---|
| Data | Real hyperspectral ENH patches, normally64×64, with supplied masks | Existing synthetic noisy enhancement sequences, normally128×128 |
| Input normalization | Author dataset uses supplied common min/max; paper description discusses patch/channel min/max | Each noisy frame gets min/max normalization inside the wrapper, after existing common frame-scale normalization; denominator adds1e-8 |
| Target mask | Supplied paper annotations | Existing clean-simulator `truth_mask(frame,mask_fraction)`, defaultfraction0.03; this is a training/selection target only |
| Temporal use | Single ENH patch | Same network shared over3independent frames; no added temporal input channels |
| Augmentation | Author dataset includes horizontal/vertical flips and90°rotations | Existing v3noising and horizontal/vertical flips remain unchanged |
| Optimizer/budget | Author ENH YAML uses AdamW1e-4, WD0.01, batch8, up to500epochs, cosine schedule, clipping2 | Existing project AdamW/OneCycle/step budget/clipping1remain; actual CLI values are recorded |
| Checkpoint selection | Public author train.py selects minimum validation loss | Existing full300cal300mean IoU maximum, with complete requested optimizer budget |
| Final scoring | Paper detection/segmentation scores | Frozen full600val600downstream emission success, existing150sanity and sealed250TEST |

The optional `--seg-loss tversky` calls the unchanged author's `TverskyLoss(alpha=0.3,beta=0.7,from_logits=True)`: FNweight0.3, FPweight0.7, epsilon1e-7, flattening the whole minibatch and its frames. The default `--seg-loss bce` preserves the existing `binary_cross_entropy_with_logits` call. These options and paper architectures are accepted only for `task=seg`. Synthetic mask fraction is a project parameter, not a paper threshold. Better IoU on this target does not establish real infrared segmentation accuracy or corrected physical plume mass.

## Dependencies and source proofs

CNN-ASPP, Inception and Tversky use existing PyTorch only. SegFormer is imported lazily, and only its optional `requirements-yang2026.txt` addition, `transformers==4.55.0`, is needed. The preserved author `requirements.txt` is reference material; installing it wholesale would request unrelated packages and different numerical-library versions.

The author README reports Python3.10.13, torch2.5.1, torchvision0.20.1 and CUDA12.1. The current server project pins its own existing torch/torchvision/numpy/scipy versions. Those are **not changed by this integration**. Future installation must preserve those existing pins using an explicit constraints file. No installation, model execution or local test run was performed while preparing this change. The4.55.0pin is author-reported; integration checks remain for the server barrier.

Every optional run snapshots the selected exact author model source and ENH YAML, namespace initializers, attribution/hash manifest, author requirements, project optional requirements and project server requirements. Tversky runs additionally snapshot the exact author loss. The full SegFormer configuration and actual torch/numpy/transformers versions are recorded for paper models. All source/dependency snapshots, selected original training shard/meta hashes, cal300hashes and actual arguments enter provenance. Runtime completion checks all listed source/dependency hashes again. A modified author file is rejected against the attribution manifest. Source/protocol fingerprints are honestly new; old source versions must be used for old-model seed reproduction.

## Server validation before a paper training wave

At an idle wave barrier, install only the optional extension under constraints preserving existing torch/torchvision/numpy/scipy, then run the full project tests and the new `tests/test_v3_paper_seg.py` without SegFormer skips. New artificial fixtures cover source/Git blob identity, allowed task/loss combinations, exact FN/FPweights, probability→logit behavior, shared128×128and odd-size inputs, finite gradients, two-frame `apply_seg`, dependency laziness and source-corruption rejection. These are interface/training guards, not scientific accuracy results.

Suggested separate named trials, with unchanged frozen data and fullcal300selection:

```bash
python train_aux.py --task seg --arch paper_cnn_aspp --seg-loss tversky --width 32 --train-shards aux_train_000.npz --name yang_cnn_s7 --device cuda
python train_aux.py --task seg --arch paper_inception_unet --seg-loss tversky --width 32 --train-shards aux_train_000.npz --name yang_inception_s7 --device cuda
python train_aux.py --task seg --arch paper_segformer --seg-loss tversky --width 32 --train-shards aux_train_000.npz --name yang_segformer_s7 --device cuda
```

Use the GPU queue and a frozen explicit budget/batch plan. The commands show model/loss selection, not a validated memory setting or learning-rate recommendation. A sequence batch contains3times as many single frames in these wrappers, and the full-resolutionCNN-ASPP can require a smaller batch. Record an out-of-memory failure before any fresh-name batch adjustment. No TEST or real-scene values may guide model tuning.
