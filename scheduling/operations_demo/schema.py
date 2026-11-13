"""Local version 1.0 schemas. No common interface extensions."""
from pathlib import Path
import json

STRING = {"type": "string", "minLength": 1}
UTC = {"type": "string", "format": "date-time"}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def obj(properties, required=None, additional=False):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": additional}


REF = obj({"path": STRING, "sha256": HASH})
SOURCE = obj({"source_kind": {"enum": ["synthetic", "fixture", "derived", "observed"], "type": "string"},
              "description": STRING, "run_id": STRING, "mission_sha256": HASH})
EVIDENCE_REF = obj({"path": STRING, "sha256": HASH, "source_info": SOURCE})
KINDS = ["observation_requested", "satellite_analysis_completed", "ground_message_received",
         "field_action_reported", "repair_reported", "repair_result_received", "methane_observation_received"]
EVENT = obj({"event_id": STRING, "facility_id": STRING, "occurred_at_utc": UTC,
             "received_at_utc": UTC, "kind": {"type": "string", "enum": KINDS},
             "basis": STRING, "simulated": {"type": "boolean"}, "evidence": REF,
             "repair_report": obj({"report_id": STRING,
                                   "status": {"type": "string", "enum": ["completed", "failed", "partial", "unknown"]},
                                   "source_type": {"type": "string", "enum": ["mock_field_message", "field_report"]},
                                   "description": STRING})},
            ["event_id", "facility_id", "occurred_at_utc", "received_at_utc", "kind", "basis", "simulated"])
EVIDENCE = obj({"schema_version": {"type": "string", "const": "1.0"},
                "facility_id": STRING, "observation_id": STRING, "scene_id": STRING,
                "observed_at_utc": UTC,
                "assessment": {"type": "string", "enum": ["positive", "negative", "unknown"]},
                "reason_codes": {"type": "array", "items": STRING, "uniqueItems": True},
                "quality": obj({"cloud_fraction": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
                                "valid_pixel_fraction": {"type": ["number", "null"], "minimum": 0, "maximum": 1},
                                "analysis_valid": {"type": ["boolean", "null"]},
                                "quality_passed": {"type": ["boolean", "null"]}}),
                "evidence_refs": obj({key: EVIDENCE_REF for key in
                                      ("observation_schedule", "grid_metadata", "detection_summary", "source_result")})})
POLICY = obj({"declared_at_utc": UTC, "minimum_delay_s": {"type": "number", "minimum": 0},
              "minimum_valid_negative_observations": {"type": "integer", "minimum": 1},
              "delay_reference": {"type": "string", "const": "latest_valid_negative"}})
QUALITY_POLICY = obj({"maximum_cloud_fraction": {"type": "number", "minimum": 0, "maximum": 1},
                      "minimum_valid_pixel_fraction": {"type": "number", "minimum": 0, "maximum": 1}})
WEIGHTS = obj({key: {"type": "number", "minimum": 0} for key in ("base", "risk", "age", "repair")})
PRIORITY = obj({"base_priority": {"type": "number", "minimum": 0},
                "risk_score": {"type": "number", "minimum": 0},
                "repair_confirmation": {"type": "boolean"}, "priority_weights": WEIGHTS,
                "basis": STRING, "simulated": {"type": "boolean"}})
REQUEST = obj({"schema_version": {"type": "string", "const": "1.0"}, "run_id": STRING, "case_id": STRING,
               "as_of_utc": UTC, "scheduling_request": REF, "baseline_schedule": REF, "baseline_result": REF, "events": REF,
               "recurrence_policy": POLICY, "quality_policy": QUALITY_POLICY, "priority_policy": PRIORITY,
               "history": REF, "registered_scheduling_results": {"type": "array", "items": REF},
               "external": {"type": "object"}},
              ["schema_version", "run_id", "case_id", "as_of_utc", "scheduling_request", "baseline_schedule", "baseline_result",
               "events", "recurrence_policy", "quality_policy", "priority_policy"])
SUMMARY = obj({"validation_schema_version": {"type": "string", "const": "1.0"},
               "module": {"type": "string", "const": "operations_demo"}, "run_id": STRING, "case_id": STRING,
               "status": {"type": "string", "enum": ["passed", "failed", "blocked", "not_run"]},
               "tool_versions": {"type": "object"}, "input_hashes": {"type": "object"},
               "criteria": {"type": "object"}, "metrics": {"type": "object"},
               "artifacts": {"type": "object"}, "limitations": {"type": "array", "items": STRING}})
SCHEMAS = {"event": EVENT, "methane_observation_evidence": EVIDENCE,
           "operations_request": REQUEST, "validation_summary": SUMMARY}


if __name__ == "__main__":
    destination = Path(__file__).parent / "schemas"
    destination.mkdir(exist_ok=True)
    for name, schema in SCHEMAS.items():
        complete = {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
        (destination / f"{name}.schema.json").write_text(
            json.dumps(complete, indent=2) + "\n", encoding="utf-8")
