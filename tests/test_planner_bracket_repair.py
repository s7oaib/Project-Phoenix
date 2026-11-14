"""PHX-142 (ADR-323): a plan reply with dropped closing brackets is still parsed."""

import pytest

from phoenix.agents.responders import (
    ResponderErrorCode,
    ResponderOutputError,
    _AssignmentsWire,
    _PlanWire,
    parse_json_object,
)

VALID = '{"steps": [{"objective": "find the file"}, {"objective": "read it"}]}'
OBJECTIVES = ["find the file", "read it"]


def _objectives(text: str) -> list[str]:
    return [step.objective for step in parse_json_object(text, _PlanWire).steps]


@pytest.mark.parametrize(
    "text",
    [
        VALID[:-1],  # final } dropped
        VALID[:-2],  # ] and } dropped
        VALID[:-3],  # the last step's }, then ] and } dropped
        f"```json\n{VALID[:-1]}\n```",  # fenced and unclosed
        '{"steps": [{"objective": "find the file"}, {"objective": "read it"}}',
    ],
)
def test_plan_with_dropped_closers_is_repaired(text: str) -> None:
    assert _objectives(text) == OBJECTIVES


def test_valid_plan_is_parsed_as_before() -> None:
    wire = parse_json_object(VALID, _PlanWire)
    assert wire == _PlanWire.model_validate_json(VALID)
    assert _objectives(f"```json\n{VALID}\n```") == OBJECTIVES


@pytest.mark.parametrize(
    "text",
    [
        "no json here",
        'Here is the plan: {"steps": [{"objective": "x"}',  # prose is not skipped
        '{"steps": [{"objective": "find the fi',  # cut inside a string: not closed
        '{"steps": [{"objective": "x"},',  # cut after a comma
        '[{"objective": "x"}',  # repaired, but not an object
    ],
)
def test_garbage_is_still_not_json(text: str) -> None:
    with pytest.raises(ResponderOutputError) as error:
        parse_json_object(text, _PlanWire)
    assert error.value.code is ResponderErrorCode.NOT_JSON


@pytest.mark.parametrize(
    "text",
    [
        '{"steps": [{"objective": "x", "extra": 1}',  # unknown field
        '{"steps": [',  # repaired to an empty plan
        '{"steps": [{"objective": "x"}], "steps": [{"objective": "y"}]',  # repeated key
    ],
)
def test_repaired_plan_passes_the_same_validation(text: str) -> None:
    with pytest.raises(ResponderOutputError) as error:
        parse_json_object(text, _PlanWire)
    assert error.value.code is ResponderErrorCode.SCHEMA


def test_other_contracts_are_not_repaired() -> None:
    text = '{"assignments": [{"step_id": "s1", "domain": "files"}]'
    with pytest.raises(ResponderOutputError) as error:
        parse_json_object(text, _AssignmentsWire)
    assert error.value.code is ResponderErrorCode.NOT_JSON
