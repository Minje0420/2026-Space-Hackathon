"""Export presentation figures from already sealed/reported scores, on the server.

Input JSON: {"records": [{"label", "split", "key", "result_json"}, ...]}.
Never runs models or changes selection. All rates include abstentions in their denominator.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--manifest', required=True)
    ap.add_argument('--output-dir', required=True)
    args = ap.parse_args()
    manifest = Path(args.manifest).resolve()
    spec = json.loads(manifest.read_text(encoding='utf-8'))
    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=False)
    expected = {'val600': 600, 'val': 150, 'test': 250}
    thresholds = ['10', '15', '20', '25', '30', '40', '50']
    rows, sources = [], []
    for entry in spec['records']:
        path = Path(entry['result_json'])
        if not path.is_absolute():
            path = manifest.parent / path
        raw = path.read_bytes()
        doc = json.loads(raw)
        records = [r for r in doc['records'] if r['key'] == entry['key']]
        if len(records) != 1:
            raise ValueError(f'Expected one exact score key: {entry}')
        score = records[0]['subsets']
        if score['all']['n'] != expected[entry['split']]:
            raise ValueError('Full split denominator mismatch')
        if entry['key'].split('|')[0] == 'oracle' or entry['key'].split('|')[4] == 'oracle':
            raise ValueError('Primary comparison figure cannot contain oracle methods')
        rows.append({**entry, 'score': score})
        sources.append({'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest(), 'key': entry['key']})
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import numpy as np
    plt.rcParams.update({'font.size': 11, 'axes.grid': True, 'grid.alpha': 0.2, 'savefig.dpi': 220})
    with (out / 'plotted_scores.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['label', 'split', 'key', 'subset', 'n', 'reported', 'wrong_over_50pct', *['within_' + t + 'pct' for t in thresholds]])
        for row in rows:
            for subset, s in row['score'].items():
                writer.writerow([row['label'], row['split'], row['key'], subset, s['n'], s['reported'], s['wrong_over_50pct'], *[s['success'][t] for t in thresholds]])
    splits = [s for s in ('val600', 'val', 'test') if any(r['split'] == s for r in rows)]
    fig, axes = plt.subplots(1, len(splits), figsize=(5.2 * len(splits), 4.2), squeeze=False, sharey=True)
    for ax, split in zip(axes[0], splits):
        for row in rows:
            if row['split'] != split:
                continue
            s = row['score']['all']
            rates = [100 * s['success'][t] / s['n'] for t in thresholds]
            ax.plot(list(map(int, thresholds)), rates, marker='o', label=row['label'])
        ax.set(title=f'{split} (N={expected[split]})', xlabel='Allowed absolute relative error (%)', ylim=(0, 100))
        ax.axvline(20, color='grey', linestyle=':', linewidth=1)
        ax.axhline(80, color='grey', linestyle=':', linewidth=1)
        ax.legend(fontsize=9)
    axes[0][0].set_ylabel('Success among ALL samples (%)')
    fig.suptitle('Synthetic methane emission estimates; abstentions count as failures')
    fig.tight_layout()
    fig.savefig(out / 'success_by_tolerance.png')
    fig.savefig(out / 'success_by_tolerance.pdf')
    plt.close(fig)
    final_rows = [r for r in rows if r['split'] == 'test']
    if final_rows:
        fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.8))
        labels = [r['label'] for r in final_rows]
        x = np.arange(len(labels))
        success = [r['score']['all']['success']['20'] for r in final_rows]
        wrong = [r['score']['all']['wrong_over_50pct'] for r in final_rows]
        missing = [r['score']['all']['n'] - r['score']['all']['reported'] for r in final_rows]
        moderate = [r['score']['all']['reported'] - a - b for r, a, b in zip(final_rows, success, wrong)]
        bottom = np.zeros(len(labels))
        for values, label, color in [(success, 'Within20%', '#1b9e77'), (moderate, 'Error20-50%', '#e6ab02'), (wrong, 'Error>50%', '#d95f02'), (missing, 'No estimate', '#bdbdbd')]:
            axes[0].bar(x, values, bottom=bottom, label=label, color=color)
            bottom += values
        axes[0].set_xticks(x, labels, rotation=12)
        axes[0].set(title='Held-out TEST: every sample accounted for', ylabel='Count (N=250)')
        axes[0].legend(fontsize=8)
        subsets = [('all', 'All'), ('gsd_ge10', 'GSD>=10m'), ('snr_ge4', 'SNR>=4'), ('gsd_ge10_snr_ge4', 'Both')]
        width = 0.8 / len(final_rows)
        for k, row in enumerate(final_rows):
            rates = [100 * row['score'][s]['success']['20'] / max(1, row['score'][s]['n']) for s, _ in subsets]
            axes[1].bar(np.arange(4) - 0.4 + width / 2 + k * width, rates, width=width, label=row['label'])
        axes[1].set_xticks(np.arange(4), [name for _, name in subsets])
        axes[1].set(title='TEST success within20% by subset', ylabel='Full-subset success (%)', ylim=(0, 100))
        axes[1].legend(fontsize=8)
        fig.suptitle('Synthetic data only; known source location is an input assumption')
        fig.tight_layout()
        fig.savefig(out / 'test_outcomes_and_subsets.png')
        fig.savefig(out / 'test_outcomes_and_subsets.pdf')
        plt.close(fig)
    (out / 'figure_provenance.json').write_text(json.dumps({'manifest': str(manifest), 'sources': sources, 'selection_changed': False, 'model_calls': 0, 'missing_estimate_is_failure': True}, indent=2) + '\n')
    print(json.dumps({'status': 'figures_exported', 'output_dir': str(out), 'input_records': len(rows)}))


if __name__ == '__main__':
    main()
