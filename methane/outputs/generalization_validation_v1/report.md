# Fixed-profile geometry/region validation

No new tuning: k=2.5 and raw threshold=100 come from the historical four tuning scenes. Physical filter=14400 m2, min_pixels=1.
The full profile, source/profile hashes, and fixed lock were saved before evaluation. New data are mathematical fields, not observed facilities.

Split audit: passed; legacy/new translated-shape, projected-region and synthetic-facility overlaps=0. Paired mitigation is intentionally repeated and excluded from aggregate performance.

| Scene | Group | TP | FP | FN | F1 | IoU |
|---|---|---:|---:|---:|---:|---:|
| new_rotated_ellipse | geometry_holdout | 163 | 0 | 0 | 1.0000 | 1.0000 |
| new_tapered | geometry_holdout | 304 | 0 | 2 | 0.9967 | 0.9935 |
| new_curved_tube | geometry_holdout | 277 | 0 | 0 | 1.0000 | 1.0000 |
| new_multi_lobe | geometry_holdout | 181 | 0 | 0 | 1.0000 | 1.0000 |
| new_edge_plume | geometry_holdout | 126 | 0 | 0 | 1.0000 | 1.0000 |
| new_missing_rotated | geometry_holdout | 143 | 2 | 0 | 0.9931 | 0.9862 |
| new_l_shape | geometry_holdout | 144 | 2 | 0 | 0.9931 | 0.9863 |
| new_weak_tapered | geometry_holdout | 0 | 0 | 316 | 0.0000 | 0.0000 |
| new_blank_noise | geometry_holdout | 0 | 0 | 0 | null | null |
| new_blank_gradient | geometry_holdout | 0 | 0 | 0 | null | null |
| new_blank_missing | geometry_holdout | 0 | 0 | 0 | null | null |
| new_blank_impulses | geometry_holdout | 0 | 0 | 0 | null | null |
| stress_broad_allgrid | stress | 0 | 0 | 2838 | 0.0000 | 0.0000 |
| stress_curve_positive | stress | 167 | 315 | 0 | 0.5146 | 0.3465 |
| stress_curve_blank | stress | 0 | 335 | 0 | 0.0000 | 0.0000 |
| stress_stripe_blank | stress | 0 | 342 | 0 | 0.0000 | 0.0000 |
| physical_25m_23px | physical_area | 0 | 0 | 23 | 0.0000 | 0.0000 |
| physical_25m_24px | physical_area | 24 | 0 | 0 | 1.0000 | 1.0000 |
| physical_60m_3px | physical_area | 0 | 0 | 3 | 0.0000 | 0.0000 |
| physical_60m_4px | physical_area | 4 | 0 | 0 | 1.0000 | 1.0000 |
| physical_120m_1px | physical_area | 1 | 0 | 0 | 1.0000 | 1.0000 |
| mitigation_broad_clean_strip | mitigation | 2838 | 1 | 0 | 0.9998 | 0.9996 |

geometry_holdout: model `{'scene_count': 12, 'pixel_counts': {'tp': 1338, 'fp': 4, 'fn': 318, 'tn': 45154}, 'micro_metrics': {'precision': 0.9970193740685543, 'recall': 0.8079710144927537, 'f1': 0.8925950633755837, 'iou': 0.8060240963855422}, 'positive_scenes': 8, 'detected_positive_scenes': 7, 'negative_scenes': 4, 'false_alarm_scenes': 0, 'scene_detection_rate': 0.875, 'negative_scene_false_alarm_rate': 0.0, 'truth_components': 10, 'matched_components': 9, 'unmatched_prediction_components': 0}`
Raw-threshold baseline: `{'scene_count': 12, 'pixel_counts': {'tp': 1354, 'fp': 1492, 'fn': 302, 'tn': 43666}, 'micro_metrics': {'precision': 0.47575544624033733, 'recall': 0.8176328502415459, 'f1': 0.6015104398045313, 'iou': 0.4301143583227446}, 'positive_scenes': 8, 'detected_positive_scenes': 8, 'negative_scenes': 4, 'false_alarm_scenes': 2, 'scene_detection_rate': 1.0, 'negative_scene_false_alarm_rate': 0.5, 'truth_components': 10, 'matched_components': 9, 'unmatched_prediction_components': 27}`

stress: model `{'scene_count': 4, 'pixel_counts': {'tp': 167, 'fp': 992, 'fn': 2838, 'tn': 13203}, 'micro_metrics': {'precision': 0.14408973252804141, 'recall': 0.05557404326123128, 'f1': 0.08021133525456292, 'iou': 0.0417813360020015}, 'positive_scenes': 2, 'detected_positive_scenes': 1, 'negative_scenes': 2, 'false_alarm_scenes': 2, 'scene_detection_rate': 0.5, 'negative_scene_false_alarm_rate': 1.0, 'truth_components': 2, 'matched_components': 1, 'unmatched_prediction_components': 3}`
Raw-threshold baseline: `{'scene_count': 4, 'pixel_counts': {'tp': 3005, 'fp': 653, 'fn': 0, 'tn': 13542}, 'micro_metrics': {'precision': 0.8214871514488792, 'recall': 1.0, 'f1': 0.9019960978538196, 'iou': 0.8214871514488792}, 'positive_scenes': 2, 'detected_positive_scenes': 2, 'negative_scenes': 2, 'false_alarm_scenes': 2, 'scene_detection_rate': 1.0, 'negative_scene_false_alarm_rate': 1.0, 'truth_components': 2, 'matched_components': 2, 'unmatched_prediction_components': 3}`

physical_area: model `{'scene_count': 5, 'pixel_counts': {'tp': 29, 'fp': 0, 'fn': 26, 'tn': 7625}, 'micro_metrics': {'precision': 1.0, 'recall': 0.5272727272727272, 'f1': 0.6904761904761905, 'iou': 0.5272727272727272}, 'positive_scenes': 5, 'detected_positive_scenes': 3, 'negative_scenes': 0, 'false_alarm_scenes': 0, 'scene_detection_rate': 0.6, 'negative_scene_false_alarm_rate': None, 'truth_components': 5, 'matched_components': 3, 'unmatched_prediction_components': 0}`
Raw-threshold baseline: `{'scene_count': 5, 'pixel_counts': {'tp': 29, 'fp': 0, 'fn': 26, 'tn': 7625}, 'micro_metrics': {'precision': 1.0, 'recall': 0.5272727272727272, 'f1': 0.6904761904761905, 'iou': 0.5272727272727272}, 'positive_scenes': 5, 'detected_positive_scenes': 3, 'negative_scenes': 0, 'false_alarm_scenes': 0, 'scene_detection_rate': 0.6, 'negative_scene_false_alarm_rate': None, 'truth_components': 5, 'matched_components': 3, 'unmatched_prediction_components': 0}`

All evaluation cases, including unsupported stress and physical oracles: `{'model': {'scene_count': 21, 'pixel_counts': {'tp': 1534, 'fp': 996, 'fn': 3182, 'tn': 65982}, 'micro_metrics': {'precision': 0.6063241106719368, 'recall': 0.32527565733672603, 'f1': 0.4234060171128899, 'iou': 0.26855742296918766}, 'positive_scenes': 15, 'detected_positive_scenes': 11, 'negative_scenes': 6, 'false_alarm_scenes': 2, 'scene_detection_rate': 0.7333333333333333, 'negative_scene_false_alarm_rate': 0.3333333333333333, 'truth_components': 17, 'matched_components': 13, 'unmatched_prediction_components': 3}, 'fixed_threshold_baseline': {'scene_count': 21, 'pixel_counts': {'tp': 4388, 'fp': 2145, 'fn': 328, 'tn': 64833}, 'micro_metrics': {'precision': 0.6716669217817236, 'recall': 0.9304495335029687, 'f1': 0.78015823628767, 'iou': 0.6395569159014721}, 'positive_scenes': 15, 'detected_positive_scenes': 13, 'negative_scenes': 6, 'false_alarm_scenes': 4, 'scene_detection_rate': 0.8666666666666667, 'negative_scene_false_alarm_rate': 0.6666666666666666, 'truth_components': 17, 'matched_components': 14, 'unmatched_prediction_components': 30}}`

The broad all-grid and curved/stripe background failures remain visible. A predeclared clean-strip background is a conditional mitigation, not automatic broad-plume recognition.
Physical oracles prove projected-area settings across pixel spacing; they do not prove sensor resolution or retrieval sensitivity.
Known stress cases were motivated by the prior audit. The suite was specified before model evaluation, but this is not a blinded real-observation holdout.
All masks/candidates/summary statistics were independently checked, and truth removal and inversion leave detection unchanged.
Each case contains a portable request, runner artifacts, independent_metrics.json and SVG panels/coordinate diagnostics.
