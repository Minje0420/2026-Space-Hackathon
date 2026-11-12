"""Scope policy for the version 1.1 reference power model.

The reference model assumes ideal Sun tracking: the panel incidence factor is
one while illuminated, but Sun distance and Earth occultation must still be
calculated by the scientific implementation. It does not evaluate generation
losses caused by imaging attitudes, panel gimbal limits, or self-shadowing.

The two energy labels describe the common accounting boundary; checking these
labels does not validate the future model's numerical energy calculations.
"""

from .validation import require


_REQUIRED_POWER_POLICY = (
    ("solar_pointing_model", "ideal_sun_tracking"),
    ("attitude_power_coupling", "not_modelled"),
    ("maneuver_energy_basis", "incremental_bus_wh_above_baseline"),
    ("usable_energy_basis", "deliverable_bus_wh_above_soc_floor"),
)


def validate_power_parameters(parameters):
    """Require the shared reference-model assumptions without changing input.

    Additional hardware, load, integration, and model parameters are allowed.
    A caller selecting an actual attitude-coupled or another pointing model
    needs a different, explicitly reviewed interface policy.

    Returns None on success; raises InterfaceError with POWER_POLICY_INVALID
    for a missing or incompatible mandatory field.
    """
    require(isinstance(parameters, dict), "Power parameters must be a JSON object",
            "POWER_POLICY_INVALID")
    for field, expected in _REQUIRED_POWER_POLICY:
        require(field in parameters, f"Power parameters are missing required policy field '{field}'",
                "POWER_POLICY_INVALID")
        value = parameters[field]
        require(isinstance(value, str) and value == expected,
                f"Power policy requires {field}={expected!r}; received {value!r}",
                "POWER_POLICY_INVALID")
