"""Validate only the JSON Schema vocabulary used in the bundled schemas.

This is deliberately a bounded validator, not a general JSON Schema engine.
The exported schemas are also checked independently with jsonschema in optional
development checks. Runtime operation requires only the Python standard library.
"""

import csv
import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path

from .errors import InterfaceError


SDK_ROOT = Path(__file__).resolve().parent


def require(condition, message, code="CONTRACT_INVALID"):
    if not condition:
        raise InterfaceError(code, message)


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, f"Duplicate JSON key: {key}")
        value[key] = item
    return value


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"),
                          object_pairs_hook=_pairs,
                          parse_constant=lambda v: require(False, f"Invalid JSON number: {v}"))
    except InterfaceError:
        raise
    except (OSError, ValueError) as exc:
        raise InterfaceError("INPUT_UNREADABLE", f"Cannot read JSON {path}: {exc}") from exc


def canonical_hash(value):
    try:
        data = json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError) as exc:
        raise InterfaceError("CONTRACT_INVALID", f"Invalid JSON data: {exc}") from exc
    return hashlib.sha256(data).hexdigest()


def file_hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError as exc:
        raise InterfaceError("INPUT_UNREADABLE", f"Cannot read artifact {path}: {exc}") from exc


def get_contract():
    return load_json(SDK_ROOT / "contract.json")


def contract_hash():
    """Fingerprint the contract AND every schema, including standalone bundles."""
    paths = [SDK_ROOT / "contract.json", *sorted((SDK_ROOT / "schemas").glob("*.json"))]
    return canonical_hash({p.relative_to(SDK_ROOT).as_posix(): file_hash(p) for p in paths})


def check_schema(value, schema, location="$"):
    expected = schema.get("type")
    types = expected if isinstance(expected, list) else [expected] if expected else []
    predicates = {
        "null": lambda x: x is None,
        "object": lambda x: isinstance(x, dict),
        "array": lambda x: isinstance(x, list),
        "string": lambda x: isinstance(x, str),
        "boolean": lambda x: isinstance(x, bool),
        "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x),
        "integer": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
                             and math.isfinite(x) and int(x) == x,
    }
    if types:
        require(all(t in predicates for t in types), f"Unsupported type at {location}")
        require(any(predicates[t](value) for t in types), f"{location}: expected {types}, got {value!r}")
    if "const" in schema:
        require(value == schema["const"], f"{location}: expected constant {schema['const']!r}")
    if "enum" in schema:
        require(value in schema["enum"], f"{location}: expected one of {schema['enum']!r}")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            require(key in value, f"{location}: missing field {key}")
        for key, item in value.items():
            if key in properties:
                check_schema(item, properties[key], f"{location}.{key}")
            else:
                additional = schema.get("additionalProperties", True)
                require(additional is not False, f"{location}: unexpected field {key}")
                if isinstance(additional, dict):
                    check_schema(item, additional, f"{location}.{key}")
    if isinstance(value, list):
        require(len(value) >= schema.get("minItems", 0), f"{location}: too few items")
        if schema.get("uniqueItems"):
            require(len({canonical_hash(v) for v in value}) == len(value), f"{location}: duplicate items")
        for i, item in enumerate(value):
            if "items" in schema:
                check_schema(item, schema["items"], f"{location}[{i}]")
    if isinstance(value, str):
        require(len(value) >= schema.get("minLength", 0), f"{location}: string too short")
        if "maxLength" in schema:
            require(len(value) <= schema["maxLength"], f"{location}: string too long")
        if "pattern" in schema:
            require(re.search(schema["pattern"], value) is not None, f"{location}: invalid pattern")
        if schema.get("format") == "date-time":
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise InterfaceError("CONTRACT_INVALID", f"{location}: invalid UTC date-time") from exc
            require(value.endswith("Z") and dt.utcoffset().total_seconds() == 0,
                    f"{location}: use UTC ISO 8601 ending in Z")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        require(math.isfinite(value), f"{location}: nonfinite number")
        if "minimum" in schema:
            require(value >= schema["minimum"], f"{location}: below minimum")
        if "maximum" in schema:
            require(value <= schema["maximum"], f"{location}: above maximum")
        if "exclusiveMinimum" in schema:
            require(value > schema["exclusiveMinimum"], f"{location}: must be greater than minimum")


def validate_json(value, schema_name):
    check_schema(value, load_json(SDK_ROOT / "schemas" / schema_name))


def _csv_value(raw, schema, location):
    declared = schema.get("type")
    types = declared if isinstance(declared, list) else [declared]
    if raw == "" and "null" in types:
        return None
    if "number" in types or "integer" in types:
        try:
            value = float(raw)
        except (ValueError, TypeError) as exc:
            raise InterfaceError("CONTRACT_INVALID", f"{location}: invalid numeric cell {raw!r}") from exc
        if "integer" in types:
            require(math.isfinite(value) and value.is_integer(), f"{location}: expected integer")
            value = int(value)
        return value
    if schema.get("type") == "boolean":
        require(raw in ("true", "false"), f"{location}: use lowercase true or false")
        return raw == "true"
    return raw


def validate_artifact(data, artifact_type):
    contract = get_contract()
    require(artifact_type in contract["artifacts"], f"Unknown artifact type {artifact_type}")
    descriptor = contract["artifacts"][artifact_type]
    if descriptor["format"] == "json":
        validate_json(data, descriptor["schema_file"])
    else:
        require(isinstance(data, list), f"{artifact_type}: expected row list")
        require(len(data) >= descriptor.get("min_rows", 0), f"{artifact_type}: empty table")
        columns = descriptor["columns"]
        for index, row in enumerate(data):
            require(isinstance(row, dict) and set(row) == set(columns),
                    f"{artifact_type}[{index}]: incorrect columns")
            for key, schema in columns.items():
                check_schema(row[key], schema, f"{artifact_type}[{index}].{key}")
        groups = [descriptor.get("unique_by", []), *descriptor.get("unique_constraints", [])]
        for keys in filter(None, groups):
            identifiers = [tuple(row[k] for k in keys) for row in data]
            require(len(identifiers) == len(set(identifiers)), f"{artifact_type}: duplicate key {keys}")
    return data


def read_artifact(path, artifact_type):
    descriptor = get_contract()["artifacts"][artifact_type]
    if descriptor["format"] == "json":
        data = load_json(path)
    else:
        try:
            with Path(path).open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                require(reader.fieldnames == list(descriptor["columns"]),
                        f"{artifact_type}: CSV header/order differs from contract")
                data = []
                for index, row in enumerate(reader):
                    require(None not in row and all(v is not None for v in row.values()),
                            f"{artifact_type}[{index}]: incorrect cell count")
                    data.append({key: _csv_value(row[key], spec, f"{artifact_type}[{index}].{key}")
                                 for key, spec in descriptor["columns"].items()})
        except (OSError, csv.Error) as exc:
            raise InterfaceError("INPUT_UNREADABLE", f"Cannot read CSV {path}: {exc}") from exc
    return validate_artifact(data, artifact_type)
