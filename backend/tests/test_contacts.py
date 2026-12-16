import pytest
from fastapi import HTTPException

import main


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("(443) 555-1234", "+14435551234"),
        ("443-555-1234", "+14435551234"),
        ("4435551234", "+14435551234"),
        ("1 443 555 1234", "+14435551234"),
        ("+1 (443) 555-1234", "+14435551234"),
        ("+44 20 7946 0958", "+442079460958"),
        ("0044 20 7946 0958", "+442079460958"),
    ],
)
def test_phone_numbers_normalize_to_e164(raw, expected):
    assert main.normalize_phone_number(raw) == expected


def _contact(**overrides):
    fields = dict(name="Sam", phone_number="443-555-1234", relationship="friend", priority="normal")
    fields.update(overrides)
    return main.ContactCreate(**fields)


def test_a_valid_contact_passes():
    main.validate_contact(_contact())


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "   "},
        {"phone_number": "12345"},
        {"relationship": "boss"},
        {"priority": "urgent"},
    ],
)
def test_invalid_contacts_are_rejected_with_400(overrides):
    with pytest.raises(HTTPException) as err:
        main.validate_contact(_contact(**overrides))
    assert err.value.status_code == 400
