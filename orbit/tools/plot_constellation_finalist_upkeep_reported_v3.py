"""Regenerate Korean figures from completed, immutable actual Stage3 experiments."""
from pathlib import Path
import argparse
import csv
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constellation_gmat as g
import numpy as np


def run(root, output):
    root = g.verify_gates(root)
    g.configure_environment(root)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.colors import ListedColormap, BoundaryNorm
    from matplotlib.lines import Line2D

    for font in [Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                 Path("C:/Windows/Fonts/malgun.ttf")]:
        if font.exists():
            font_manager.fontManager.addfont(str(font))
            plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font)).get_name()
            font_path = str(font)
            break
    else:
        raise FileNotFoundError("A readable Korean font is required; do not publish missing-glyph figures")
    plt.rcParams.update({"font.size": 11, "axes.titlesize": 15, "axes.unicode_minus": False,
                         "savefig.facecolor": "white", "svg.fonttype": "path"})
    output = Path(output).resolve()
    if not output.is_relative_to(root) or output.exists():
        raise ValueError("Choose a fresh figure folder under the isolated study")
    selection_path = root / "control/FINALISTS_FROZEN_2025.json"
    selected = json.loads(selection_path.read_text())
    # The labels describe the selection roles, not a claim that the targets passed.
    designs = [
        ("original", "원안 · Class A\n500 km"),
        ("search_a_combined_abbb1e1395cf", "배수 후보 · Class B\n제안서와 다름 · 120° 이탈\n500 km"),
        ("search_b_altitude_ffb052c89fff", "지연 후보 · Class B\n제안서와 다름 · 530 km"),
        ("search_a_phase_6c1c92df754c", "겨울 후보 · Class A\n500 km"),
    ]
    frozen_ids = {row["case_id"] for row in selected["selected"]}
    if frozen_ids != {cid for cid, _ in designs[1:]}:
        raise ValueError("Figure labels do not match the frozen selection")
    class_map_path = root / "control/STAGE3_REPORTED_CLASSIFICATION_V3.json"
    class_map = json.loads(class_map_path.read_text())
    records, inputs = [], [{"path": p.relative_to(root).as_posix(), "sha256": g.sha256(p)} for p in [selection_path, class_map_path]]
    for cid, label in designs:
        base = root / "stage3" / cid
        mp, lp = base / "MAINTENANCE_FULL_GRID_SUMMARY.json", base / "COAST_FULL_GRID_SUMMARY.json"
        maintenance, life = json.loads(mp.read_text()), json.loads(lp.read_text())
        if maintenance["actual_completed_force_scenarios"] != 9 or life["actual_complete_satellite_cases"] != 27:
            raise ValueError("All actual nine scenarios and 27 lifetime cases are required")
        if maintenance["execution_status"] != "passed" or life["status"] != "passed":
            raise ValueError("An execution failed; never graph missing calculations as passing")
        inputs.extend({"path": p.relative_to(root).as_posix(), "sha256": g.sha256(p)} for p in [mp, lp])
        records.append({"case_id": cid, "label": label, "maintenance": maintenance, "life": life})
    output.mkdir(parents=True)
    artifacts = []

    def save(fig, name):
        fig.tight_layout()
        for extension in ["png", "svg"]:
            p = output / (name + "." + extension)
            fig.savefig(p, dpi=190, bbox_inches="tight")
            artifacts.append({"path": p.relative_to(root).as_posix(), "sha256": g.sha256(p)})
        plt.close(fig)

    labels = [r["label"] for r in records]
    nominal = [next(c for c in r["maintenance"]["cases"] if c["area_m2"] == .25 and c["flux_sfu"] == 150) for r in records]
    colors = ["#52616d", "#2879b8", "#e29b2f", "#52896a"]
    values = np.array([r["constellation_delta_v_m_s"] for r in nominal])
    low = np.array([min(c["constellation_delta_v_m_s"] for c in r["maintenance"]["cases"]) for r in records])
    high = np.array([max(c["constellation_delta_v_m_s"] for c in r["maintenance"]["cases"]) for r in records])
    fig, ax = plt.subplots(figsize=(12, 6.1))
    ax.bar(labels, values, color=colors, width=.56)
    ax.errorbar(labels, values, yerr=np.stack([values-low, high-values]), fmt="none", ecolor="#222222", capsize=8)
    for i, value in enumerate(values):
        ax.text(i, high[i] + high.max()*.035, f"{value:.1f}", ha="center")
    ax.set(title="실제 GMAT 365일 유지 예산: 위성 3기 Δv 합계", ylabel="비최적 충격기동 Δv [m/s/년]", ylim=(0, high.max()*1.22))
    ax.grid(axis="y", alpha=.2)
    fig.text(.5, -.025, "막대: 면적 0.25 m² · F107=150 / 오차막대: 고정 9조합 범위 · RAAN 간격 유지이며 위상 보존 비용이 아님", ha="center", fontsize=10)
    save(fig, "annual_delta_v_original_finalists_ko")

    fig, axes = plt.subplots(1, 3, figsize=(17, 6.3))
    for ax, isp in zip(axes, [60, 220, 1000]):
        key = str(isp)
        value = np.array([c["constellation_ideal5year_propellant_kg"][key] for c in nominal])
        lower = np.array([min(c["constellation_ideal5year_propellant_kg"][key] for c in r["maintenance"]["cases"]) for r in records])
        upper = np.array([max(c["constellation_ideal5year_propellant_kg"][key] for c in r["maintenance"]["cases"]) for r in records])
        ax.bar(range(4), value, color=colors, width=.6)
        ax.errorbar(range(4), value, yerr=np.stack([value-lower, upper-value]), fmt="none", ecolor="#222222", capsize=5)
        ax.set(xticks=range(4), xticklabels=["원안 A", "배수 B\n제안서와 다름\n120° 이탈", "지연 B\n제안서와 다름\n530 km", "겨울 A"], title=f"예시 비추력 {isp} s", ylabel="3기 이상 연료 합계 [kg]", ylim=(0, upper.max()*1.18))
        ax.tick_params(axis="x", rotation=20)
        ax.grid(axis="y", alpha=.2)
    fig.suptitle("실제 연간 Δv를 5배 적용한 이상 로켓방정식: 위성별 초기 습윤질량 50 kg", fontsize=16, y=1.02)
    fig.text(.5, -.02, "명목 막대와 9조합 범위 · 실제 5년 질량감소 운용 결과가 아니며 탱크·건조질량·하드웨어 타당성은 별도", ha="center", fontsize=11)
    save(fig, "ideal_five_year_fuel_original_finalists_ko")

    fig, axes = plt.subplots(1, 4, figsize=(19, 6.3))
    cmap = ListedColormap(["#197c58", "#edc458", "#c24147"])
    norm = BoundaryNorm([-.5, .5, 1.5, 2.5], 3)
    areas, fluxes = [.15, .25, .5], [100, 150, 200]
    for ax, record in zip(axes, records):
        grid = np.zeros((3, 3)); text = {}
        for i, area in enumerate(areas):
            for j, flux in enumerate(fluxes):
                rows = [c for c in record["life"]["cases"] if c["area_m2"] == area and c["flux_sfu"] == flux]
                if len(rows) != 3:
                    raise ValueError("Incomplete physical lifetime grid")
                passed25 = all(c["lifetime_guard_25y"] for c in rows)
                passed5 = all(c["secondary_5y_comparison"] for c in rows)
                grid[i, j] = 0 if passed5 else 1 if passed25 else 2
                text[i, j] = f"{max(c['elapsed_years_365_2425'] for c in rows):.2f}년" if passed25 else "25년\n검열"
        ax.imshow(grid, cmap=cmap, norm=norm, aspect="auto")
        for (i, j), label in text.items():
            ax.text(j, i, label, ha="center", va="center", fontsize=12, color="white" if grid[i, j] != 1 else "black")
        ax.set(xticks=range(3), xticklabels=fluxes, yticks=range(3), yticklabels=areas, title=record["label"], xlabel="고정 F107=F107A [sfu]", ylabel="항력 면적 [m²]")
    fig.suptitle("무추력 실제 EOL 적분: 각 조합에서 위성 3기 중 최장 수명", fontsize=17, y=1.05)
    fig.legend(handles=[Line2D([0], [0], color=color, lw=8, label=label) for color, label in zip(cmap.colors, ["5년 이내", "5년 초과·25년 이내", "25년 시점 검열"])], loc="lower center", bbox_to_anchor=(.5, -.05), ncol=3)
    fig.text(.5, -.08, "120 km 사건 또는 원래 25역년에서 종료 · 배치 상태의 고정 미래기상 가정 · 법적 폐기 인증 및 5년 유지 후 종말상태 검증이 아님", ha="center", fontsize=11)
    save(fig, "actual_EOL_grid_original_finalists_ko")

    fig, ax = plt.subplots(figsize=(13, 6.5))
    for i, record in enumerate(records):
        cases = sorted(record["maintenance"]["cases"], key=lambda c:(c["area_m2"], c["flux_sfu"]))
        x = np.arange(9) + (i-1.5)*.17
        lower = np.array([min(v["min_m"] for v in c["WGS84_refined_height"].values())/1000 for c in cases])
        upper = np.array([max(v["max_m"] for v in c["WGS84_refined_height"].values())/1000 for c in cases])
        middle = (lower+upper)*.5
        ax.errorbar(x, middle, yerr=np.stack([middle-lower, upper-middle]), fmt="o", capsize=3, color=colors[i], label=record["label"].replace("\n", " "), lw=1.6)
    ax.axhline(450, color="#b42330", ls="--")
    ax.axhline(550, color="#b42330", ls="--")
    ax.set(xticks=range(9), xticklabels=[f"A{a:g}\nF{f}" for a in areas for f in fluxes], ylabel="정밀 극값 탐색 WGS84 지표 고도 [km]", title="실제 유지 궤적 고도 범위와 동결된 450–550 km 조건")
    ax.legend(loc="lower center", bbox_to_anchor=(.5, -.3), ncol=2, fontsize=10)
    ax.grid(axis="y", alpha=.2)
    fig.text(.5, -.11, "평균 반장축 ±5 km와 지표 고도는 별도 지표 · 유지 조건 통과는 관측 위상·촬영·검출 성공을 보장하지 않음", ha="center", fontsize=11)
    save(fig, "controlled_height_original_finalists_ko")

    captions = (
        "# 궤도 유지·EOL 비교 그림\n\n"
        "- 모든 그림은 동결된 원안과 최종후보의 실제 GMAT 실행 요약을 읽어 재생성한다. 입력 경로·해시는 FIGURES.json에 있다.\n"
        "- 최신 목표의 Class A는 500 km·40°·정확한 120° 면간격이다. 배수 후보는 115°/130°/115° 간격이므로 보고 분류 B이며 제안서와 다름을 모든 해당 표시에서 명시한다. 과거 실행 분류 A는 변경하지 않았다. 530 km 후보도 고도가 제안서와 다르다. 후보 역할은 목표 달성 판정과 다르다.\n"
        "- annual_delta_v: 실제 365일, 질량 50 kg 고정, 평균 a ±5 km·선택 RAAN 간격 ±2°를 유지한 비최적 충격기동 예산이다. 최소 필요량이나 위상 유지 비용이 아니다.\n"
        "- ideal_five_year_fuel: 위성별 초기 습윤질량 50 kg에 실제 연간 Δv의 5배를 이상 로켓방정식으로 적용했다. 실물 추력기·추력시간·건조질량·5년 질량감소 운용은 검증하지 않았다.\n"
        "- actual_EOL_grid: 고정 MSISE90·F107·Kp 가정에서 각 위성의 실제 120 km 사건 또는 원래 25역년 종료를 사용했다. 검열값은 재진입을 관측한 값이 아니다. 표시는 365.2425일 단위 연수이며 색상은 실제 역년 5/25년 기준이다. 법적 인증이나 수명 예측 정확도를 뜻하지 않는다.\n"
        "- controlled_height: 세 위성의 실제 유지 궤적 WGS84 고도 극값을 합친 범위다. 평균 a 밴드와 구분하고 450/550 km 경계 밖의 사례도 그대로 표시한다.\n"
        "- 고정 기상은 실제 관측자료가 아니다. 장기간 적분 수렴·미래 EOP·공력·중력 근사를 수명 정확도로 확대 해석하지 않는다.\n"
        "- free-J2 관측 성능, free-full-force 계절 관측 성능, controlled 유지 예산은 서로 다른 실행 경로다. RAAN 유지가 along-track 위상이나 기하 이득을 유지했다고 주장하지 않는다.\n"
    )
    caption = output / "CAPTIONS_KO.md"
    caption.write_text(captions, encoding="utf-8")
    artifacts.append({"path": caption.relative_to(root).as_posix(), "sha256": g.sha256(caption)})
    report = {"status": "passed", "inputs": inputs, "source_sha256": g.sha256(__file__), "font_path": font_path, "font_sha256": g.sha256(font_path), "artifacts": artifacts,
              "reported_classification": class_map, "source_frozen_renderer_sha256": g.sha256(Path(__file__).with_name("plot_constellation_finalist_upkeep.py")), "scope": "Read-only figures of completed actual execution and guard outcomes. Report-only class amendment; physical source labels/data stay frozen. No new propagation, optimization or numerical certification."}
    g.save_json(output / "FIGURES.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    run(args.root, args.output)
