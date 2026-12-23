from app.processing import suggest_fields, validate_record


def test_suggest_fields_extracts_email_phone_and_reference():
    result = suggest_fields(
        "Reference: POL-12345\nContact: demo@example.com\nPhone: +94 77 123 4567"
    )
    assert result["reference"] == "POL-12345"
    assert result["email"] == "demo@example.com"
    assert result["phone"]


def test_validate_record_flags_invalid_email():
    assert "Email address format looks invalid." in validate_record(
        {
            "reference": "R-1234",
            "person_name": "",
            "email": "bad",
            "phone": "",
            "notes": "",
        }
    )


def test_validate_record_requires_identifying_field():
    assert validate_record(
        {"reference": "", "person_name": "", "email": "", "phone": "", "notes": ""}
    )
