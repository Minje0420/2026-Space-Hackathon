"""Compare table 11 load duties with the unchanged bus energy model."""
import argparse
import csv
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import file_hash, load_json
from src.model import simulate
from analyze_cases import plot, summarize, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(ROOT) or out.exists():
        parser.error("Choose a new analysis directory inside power")
    out.mkdir(parents=True)
    summary = {}
    for operation in ("budget", "verify"):
        path = ROOT / f"examples/proposal_cases/request_{operation}.json"
        request = load_json(path)
        _, inputs, _ = load_inputs(request, path)
        result = simulate(request, inputs)
        item = summarize(request, inputs, result)
        item.update(request=path.relative_to(ROOT).as_posix(), request_sha256=file_hash(path),
                    model_sha256=file_hash(ROOT / "src/model.py"))
        for sat, d in item["diagnostics"].items():
            d["mean_demand_w"] = d["load_wh"] * 3600 / request["mission"]["duration_s"]
            rows = [r for r in result["trace"] if r["satellite_id"] == sat]
            with (out / f"proposal_{operation}_{sat}_trace.csv").open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            p = request["parameters"]
            item["plot_engine"] = plot(out / f"proposal_{operation}_{sat}", f"Proposal table 11 / {operation}",
                rows, p["initial_soc_fraction"], p["minimum_soc_fraction"], p["maximum_soc_fraction"])
        summary[operation] = item
    assert summary["budget"]["parameters_sha256"] == summary["verify"]["parameters_sha256"]
    summary["sizing_reference"] = dict(mean_demand_w=25, concept_sunlit_fraction=2/3,
        concept_margin=2, sunlit_generation_requirement_w=75,
        note="Concept sizing, not measured hardware or a demonstrated margin at the bus/BOL/EOL boundary.")
    write_json(out / "summary.json", summary)
    print(out)


if __name__ == "__main__":
    main()
