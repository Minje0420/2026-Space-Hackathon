"""Input/mapping and honest failure reporting for the external power runtime.

These tests do not install, emulate, skip-pass, or claim to execute Basilisk.
The mocked subprocess test represents an unavailable engine and must stay
blocked. A successful real native runtime requires its separate raw evidence.
"""
from contextlib import contextmanager
from copy import deepcopy
import csv
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from _interface.validation import file_hash, load_json
from validation.basilisk.mapping import prepare_context
from validation.basilisk.runtime import (PrescribedEphemeris, RuntimeMappingError,
                                         attitude_at, reserve_mapping)
import validate_external

CASES = ROOT / "validation/basilisk/cases"


@contextmanager
def output_directory():
    base = (ROOT / "outputs" / "_tests").resolve()
    if not base.is_relative_to(ROOT.resolve()):
        raise RuntimeError("External tests must stay inside power")
    base.mkdir(parents=True, exist_ok=True)
    target = base / ("external-" + uuid4().hex)
    target.mkdir()
    try:
        yield target
    finally:
        resolved = target.resolve()
        if resolved == base or not resolved.is_relative_to(base):
            raise RuntimeError("Refusing cleanup outside external test outputs")
        if resolved.exists():
            shutil.rmtree(resolved)


def battery_parameters(**changes):
    p = dict(battery_capacity_wh=120, initial_soc_fraction=.8,
             minimum_soc_fraction=.3, maximum_soc_fraction=.95,
             charge_efficiency=1, discharge_efficiency=1)
    p.update(changes)
    return p


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def copied_attitude_case(directory):
    """Only copy mutable test inputs; model/criteria remain read-only sources."""
    original = CASES / "attitude_independent.json"
    spec = deepcopy(load_json(original))
    spec["model_request_path"] = str((CASES/spec["model_request_path"]).resolve())
    spec["criteria_path"] = str((CASES/spec["criteria_path"]).resolve())
    trace = directory / "trace.csv"
    metadata_path = directory / "trace.metadata.json"
    source_trace = CASES / spec["attitude_trace_path"]
    source_metadata = CASES / spec["attitude_metadata_path"]
    trace.write_bytes(source_trace.read_bytes())
    metadata_path.write_bytes(source_metadata.read_bytes())
    spec.update(attitude_trace_path=str(trace), attitude_metadata_path=str(metadata_path))
    wrapper = directory / "case.json"
    write_json(wrapper, spec)
    return wrapper, spec, trace, metadata_path


class ExternalBatteryMappingTests(unittest.TestCase):
    def test_reserve_window_is_an_energy_offset_in_joules(self):
        mapped = reserve_mapping(battery_parameters())
        self.assertEqual(36, mapped["floor_wh"])
        self.assertEqual(114, mapped["ceiling_wh"])
        self.assertEqual(216000, mapped["bsk_initial_j"])
        self.assertEqual(280800, mapped["bsk_capacity_j"])
        self.assertAlmostEqual(.8, (mapped["bsk_initial_j"]/3600+mapped["floor_wh"])/120)

    def test_full_capacity_requires_explicit_zero_one_bounds(self):
        with self.assertRaises(RuntimeMappingError):
            reserve_mapping(battery_parameters(), "full_capacity")
        mapped = reserve_mapping(battery_parameters(minimum_soc_fraction=0, maximum_soc_fraction=1), "full_capacity")
        self.assertEqual(432000, mapped["bsk_capacity_j"])
        self.assertEqual(345600, mapped["bsk_initial_j"])
        self.assertEqual(0, mapped["floor_wh"])

    def test_below_floor_and_nonunit_efficiency_are_not_silently_repaired(self):
        for changes in ({"initial_soc_fraction": .2}, {"charge_efficiency": .9},
                        {"discharge_efficiency": .9}):
            with self.subTest(changes=changes), self.assertRaises(RuntimeMappingError):
                reserve_mapping(battery_parameters(**changes))


class ExternalGeometryInputTests(unittest.TestCase):
    def test_hermite_preserves_constant_velocity_geometry(self):
        rows = [dict(satellite_id="external-test", time_s=t, x_m=7e6+2*t,
                     y_m=-4*t, z_m=9+t, vx_m_s=2, vy_m_s=-4, vz_m_s=1)
                for t in (0, 10)]
        ephemeris = PrescribedEphemeris(rows, "external-test")
        for time_s in (0, 2.5, 8, 10):
            with self.subTest(time_s=time_s):
                position, velocity = ephemeris.state(time_s)
                for actual, expected in zip(position, (7e6+2*time_s, -4*time_s, 9+time_s)):
                    self.assertAlmostEqual(expected, actual, places=8)
                for actual, expected in zip(velocity, (2, -4, 1)):
                    self.assertAlmostEqual(expected, actual, places=8)
        with self.assertRaises(RuntimeMappingError):
            ephemeris.state(11)

    def test_hamilton_slerp_and_antipodal_sign_preserve_orientation(self):
        samples = [dict(time_s=0, q_w=1, q_x=0, q_y=0, q_z=0),
                   dict(time_s=10, q_w=0, q_x=0, q_y=0, q_z=1)]
        q = attitude_at(samples, 5)
        self.assertAlmostEqual(math.sqrt(.5), q[0])
        self.assertAlmostEqual(math.sqrt(.5), q[3])
        self.assertAlmostEqual(1, sum(v*v for v in q))
        opposite = deepcopy(samples)
        opposite[1] = dict(time_s=10, q_w=0, q_x=0, q_y=0, q_z=-1)
        # Use a non-antipodal half-turn sample to test the shortest equivalent
        # quaternion sign without the inherent 180-degree path ambiguity.
        samples[1].update(q_w=math.sqrt(.5), q_z=math.sqrt(.5))
        opposite[1].update(q_w=-math.sqrt(.5), q_z=-math.sqrt(.5))
        self.assertEqual(attitude_at(samples, 5), attitude_at(opposite, 5))

    def test_attitude_metadata_and_trace_are_validated(self):
        path = CASES / "attitude_independent.json"
        context, hashes = prepare_context(load_json(path), path)
        self.assertEqual("trace", context["attitude_mode"])
        self.assertEqual("independent_synthetic_not_ADCS", context["attitude_source"])
        self.assertEqual(0, context["attitude_samples"][0]["time_s"])
        self.assertEqual(context["request"]["mission"]["duration_s"], context["attitude_samples"][-1]["time_s"])
        self.assertEqual(load_json(path)["attitude_trace_sha256"], hashes["attitude_trace"])

    def test_attitude_byte_tampering_rejects_before_runtime(self):
        with output_directory() as directory:
            wrapper, spec, trace, _ = copied_attitude_case(directory)
            trace.write_bytes(trace.read_bytes()+b"\n")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                prepare_context(spec, wrapper)

    def test_adcs_metadata_can_bind_to_common_ephemeris_without_power_request(self):
        with output_directory() as directory:
            wrapper, spec, _, metadata_path = copied_attitude_case(directory)
            model_request = load_json(spec["model_request_path"])
            metadata = load_json(metadata_path)
            metadata["input_hashes"] = {"ephemeris_sha256": model_request["inputs"]["ephemeris"]["sha256"]}
            write_json(metadata_path, metadata)
            spec["attitude_metadata_sha256"] = file_hash(metadata_path)
            write_json(wrapper, spec)
            context, _ = prepare_context(spec, wrapper)
            self.assertEqual("trace", context["attitude_mode"])
            metadata["input_hashes"]["ephemeris_sha256"] = "0"*64
            write_json(metadata_path, metadata)
            spec["attitude_metadata_sha256"] = file_hash(metadata_path)
            write_json(wrapper, spec)
            with self.assertRaisesRegex(ValueError, "hash binding mismatch"):
                prepare_context(spec, wrapper)

    def test_rehashed_wrong_frame_and_nonincreasing_times_are_rejected(self):
        with output_directory() as directory:
            wrapper, spec, trace, metadata_path = copied_attitude_case(directory)
            metadata = load_json(metadata_path)
            metadata["quaternion_convention"] = "Hamilton_wxyz_GCRS_to_body"
            write_json(metadata_path, metadata)
            spec["attitude_metadata_sha256"] = file_hash(metadata_path)
            write_json(wrapper, spec)
            with self.assertRaisesRegex(ValueError, "convention/epoch/satellite/units mismatch"):
                prepare_context(spec, wrapper)
            metadata["quaternion_convention"] = "Hamilton_wxyz_body_to_GCRS"
            with trace.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                fieldnames, samples = reader.fieldnames, list(reader)
            samples[1]["time_s"] = samples[0]["time_s"]
            with trace.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(samples)
            metadata["attitude_trace_sha256"] = file_hash(trace)
            write_json(metadata_path, metadata)
            spec.update(attitude_trace_sha256=file_hash(trace), attitude_metadata_sha256=file_hash(metadata_path))
            write_json(wrapper, spec)
            with self.assertRaisesRegex(ValueError, "strictly increase"):
                prepare_context(spec, wrapper)

    def test_rehashed_bad_quaternion_and_incomplete_coverage_are_rejected(self):
        for field, value, expected in (("q_w", ".5", "quaternion norm"),
                                       ("time_s", "1", "cover exactly")):
            with self.subTest(field=field), output_directory() as directory:
                wrapper, spec, trace, metadata_path = copied_attitude_case(directory)
                with trace.open(encoding="utf-8", newline="") as stream:
                    reader = csv.DictReader(stream)
                    columns, rows = reader.fieldnames, list(reader)
                rows[0][field] = value
                with trace.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=columns)
                    writer.writeheader()
                    writer.writerows(rows)
                metadata = load_json(metadata_path)
                metadata["attitude_trace_sha256"] = file_hash(trace)
                write_json(metadata_path, metadata)
                spec.update(attitude_trace_sha256=file_hash(trace), attitude_metadata_sha256=file_hash(metadata_path))
                write_json(wrapper, spec)
                with self.assertRaisesRegex(ValueError, expected):
                    prepare_context(spec, wrapper)


class ExternalUnavailableEngineTests(unittest.TestCase):
    def assert_summary_contract(self, summary):
        self.assertEqual("1.0", summary["validation_schema_version"])
        self.assertEqual("power", summary["module"])
        self.assertTrue({"run_id", "case_id", "status", "tool_versions", "input_hashes",
                         "criteria", "metrics", "artifacts", "limitations"} <= summary.keys())
        self.assertNotEqual("passed", summary["status"])
        self.assertEqual("not_executed", summary["tool_versions"]["basilisk"])

    def test_missing_engine_is_blocked_and_never_fabricates_runtime_success(self):
        failure = subprocess.CompletedProcess(args=["unavailable-engine"], returncode=2,
            stdout="", stderr="ModuleNotFoundError: No module named 'Basilisk'\n")
        with output_directory() as directory, patch("validate_external.subprocess.run", return_value=failure) as execute, \
                patch("validate_external.plot"):
            summary = validate_external.execute_case(CASES/"normal_verify.json", directory)
            self.assert_summary_contract(summary)
            self.assertEqual("blocked", summary["status"])
            self.assertIsNone(summary["metrics"]["external"])
            self.assertEqual(1, execute.call_count)
            self.assertFalse((directory/"runtime_result.json").exists())
            self.assertFalse((directory/"basilisk_raw_outputs.csv").exists())
            self.assertIn("ModuleNotFoundError", (directory/"runtime.stderr.log").read_text("utf-8"))
            saved = load_json(directory/"validation_summary.json")
            self.assertEqual("blocked", saved["status"])

    def test_unsupported_policy_cases_are_not_run_without_launching_basilisk(self):
        for case in ("native_efficiency", "initial_below_floor"):
            with self.subTest(case=case), output_directory() as directory, \
                    patch("validate_external.subprocess.run") as execute, patch("validate_external.plot"):
                summary = validate_external.execute_case(CASES/(case+".json"), directory)
                self.assert_summary_contract(summary)
                self.assertEqual("not_run", summary["status"])
                self.assertIn("original_model", summary["metrics"])
                self.assertTrue((directory/"original_model_diagnostics.json").exists())
                execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
