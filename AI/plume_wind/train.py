"""Fine-tune RAFT on the synthetic plume pairs. Run on the server (needs torch + torchvision).

Selection uses VAL endpoint error only. TEST and the stress splits are never read here.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "default.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "synthetic"))
    ap.add_argument("--output-dir", default=str(ROOT / "outputs" / "raft_small_synthetic_v1"))
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--epochs", type=int)
    ap.add_argument("--batch-size", type=int)
    ap.add_argument("--num-workers", type=int)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--no-pretrained", action="store_true", help="start from random weights (no download)")
    ap.add_argument("--limit-train", type=int, help="smoke runs only")
    ap.add_argument("--limit-val", type=int, help="smoke runs only")
    args = ap.parse_args()

    import numpy as np
    import torch
    from torch.utils.data import DataLoader

    from plume_wind.data import Split, load_config
    from plume_wind.raft_model import PairDataset, build_raft, endpoint_error, sequence_loss

    cfg = load_config(args.config)
    tr = cfg["train"]
    epochs = args.epochs or tr["epochs"]
    batch = args.batch_size or tr["batch_size"]
    workers = tr["num_workers"] if args.num_workers is None else args.num_workers
    if args.no_pretrained:
        cfg["raft"]["pretrained"] = False
    smoke = args.limit_train is not None or args.limit_val is not None

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(tr["seed"])
    np.random.seed(tr["seed"])
    device = args.device

    train_set = PairDataset(Split(args.data_dir, "train"), cfg, train=True, limit=args.limit_train, seed=tr["seed"])
    val_set = PairDataset(Split(args.data_dir, "val"), cfg, train=False, limit=args.limit_val)
    train_loader = DataLoader(train_set, batch_size=batch, shuffle=True, num_workers=workers, drop_last=True)
    val_loader = DataLoader(val_set, batch_size=batch, shuffle=False, num_workers=workers)

    model = build_raft(cfg["raft"]["variant"], cfg["raft"]["pretrained"]).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=tr["lr"], weight_decay=tr["weight_decay"])
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=tr["lr"], total_steps=epochs * len(train_loader) + 10,
                                                pct_start=0.05, anneal_strategy="linear")
    state = {"epoch": 0, "optimizer_steps": 0, "best_val_epe": float("inf"), "history": []}
    last = out / "last.pt"
    if args.resume and last.exists():
        ck = torch.load(last, map_location=device, weights_only=False)
        model.load_state_dict(ck["model"])
        opt.load_state_dict(ck["optimizer"])
        sched.load_state_dict(ck["scheduler"])
        state = {k: ck[k] for k in state}
        print(f"resumed at epoch {state['epoch']}")

    def save(path):
        torch.save({"model": model.state_dict(), "optimizer": opt.state_dict(), "scheduler": sched.state_dict(),
                    "config": cfg, "smoke": smoke, **state}, path)

    def write_status(status):
        (out / "train.status.json").write_text(json.dumps(
            {"status": status, "epoch": state["epoch"], "epochs": epochs, "optimizer_steps": state["optimizer_steps"],
             "best_val_epe_px": state["best_val_epe"], "smoke": smoke, "pretrained": cfg["raft"]["pretrained"],
             "torch": torch.__version__, "device": device}, indent=2), encoding="utf-8")

    iters = int(cfg["raft"]["iterations"])
    up = int(cfg["raft"]["input_upsample"])
    write_status("running")
    for epoch in range(state["epoch"], epochs):
        train_set.epoch = epoch
        model.train()
        t0, running, batches = time.time(), 0.0, 0
        for a, b, flow, valid in train_loader:
            a, b, flow, valid = a.to(device), b.to(device), flow.to(device), valid.to(device)
            preds = model(a, b, num_flow_updates=iters)
            loss = sequence_loss(preds, flow, valid, tr["gamma"])
            if not torch.isfinite(loss):
                raise RuntimeError("non-finite loss; stopping instead of saving a broken model")
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            state["optimizer_steps"] += 1
            running += float(loss.detach())
            batches += 1
        model.eval()
        tot, cnt = 0.0, 0.0
        with torch.no_grad():
            for a, b, flow, valid in val_loader:
                pred = model(a.to(device), b.to(device), num_flow_updates=iters)[-1]
                s, c = endpoint_error(pred, flow.to(device), valid.to(device))
                tot += s
                cnt += c
        val_epe = tot / max(cnt, 1.0) / up  # in native pixels
        state["epoch"] = epoch + 1
        state["history"].append({"epoch": epoch + 1, "train_loss": running / max(batches, 1), "val_epe_px": val_epe,
                                 "seconds": time.time() - t0})
        if val_epe < state["best_val_epe"] and state["optimizer_steps"] > 0:
            state["best_val_epe"] = val_epe
            save(out / "best.pt")
        save(last)
        (out / "history.json").write_text(json.dumps(state["history"], indent=2), encoding="utf-8")
        write_status("running")
        print(f"epoch {epoch + 1}/{epochs} loss {running / max(batches, 1):.4f} val_epe {val_epe:.4f}px "
              f"({time.time() - t0:.0f}s)", flush=True)
    if state["optimizer_steps"] <= 0:
        write_status("failed_no_updates")
        raise SystemExit("no optimizer steps were taken")
    write_status("smoke_complete" if smoke else "complete")


if __name__ == "__main__":
    main()
