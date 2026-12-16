"""Caller classification and the voice call flow, with OpenAI and the database faked."""
import json
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

import main
from conftest import twilio_headers


class ScriptedDB:
    """Returns queued rows to fetchone() and records every statement."""

    def __init__(self, *rows):
        self.rows = list(rows)
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def commit(self):
        pass


def use_db(monkeypatch, *rows):
    db = ScriptedDB(*rows)
    monkeypatch.setattr(main, "get_connection", lambda: db)
    return db


def fake_openai(monkeypatch, output=None, error=None):
    seen = {}

    def create(**kwargs):
        seen.update(kwargs)
        if error:
            raise error
        return SimpleNamespace(output_text=output)

    monkeypatch.setattr(main, "openai_client", SimpleNamespace(responses=SimpleNamespace(create=create)))
    return seen


RESULT = {
    "caller_name": "Dana", "company": "Acme", "caller_type": "recruiter",
    "intent": "job opportunity", "priority": "normal", "message": "Please call back.",
    "recommended_action": "Call back today",
}
CALL_ROW = ("Dana from Acme about a role", None, "no", "+15555550123")


@pytest.fixture
def routing(monkeypatch):
    """Capture what the rule engine is asked, and answer TAKE_MESSAGE."""
    asked = []
    monkeypatch.setattr(main, "decide_action_for_call", lambda t, p: asked.append((t, p)) or "TAKE_MESSAGE")
    monkeypatch.setattr(main, "find_contact_by_phone", lambda number: None)
    return asked


def last_params(db):
    return db.executed[-1][1]


def test_classification_asks_for_strict_structured_output_with_a_timeout(monkeypatch, routing):
    use_db(monkeypatch, CALL_ROW)
    seen = fake_openai(monkeypatch, json.dumps(RESULT))
    assert main.classify_call("CA1") == "TAKE_MESSAGE"
    assert seen["text"]["format"]["strict"] is True
    assert seen["timeout"] == 10
    assert routing == [("recruiter", "normal")]


def test_schema_is_closed_and_every_property_is_required():
    schema = main.CALL_CLASSIFICATION_SCHEMA
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["properties"]["caller_type"]["enum"] == main.CALLER_TYPES


def test_a_saved_contact_overrides_the_models_caller_type(monkeypatch, routing):
    use_db(monkeypatch, CALL_ROW)
    fake_openai(monkeypatch, json.dumps(RESULT))
    monkeypatch.setattr(main, "find_contact_by_phone", lambda number: (3, "Mum", "family", "high"))
    main.classify_call("CA1")
    assert routing == [("family", "normal")]


@pytest.mark.parametrize(
    "failure",
    [
        {"error": TimeoutError("openai timed out")},
        {"error": RuntimeError("openai 500")},
        {"output": "not json"},
        {"output": json.dumps({"caller_type": "friend"})},
    ],
    ids=["timeout", "api-error", "malformed-json", "missing-fields"],
)
def test_classification_failures_are_recorded_and_do_not_raise(monkeypatch, routing, failure):
    db = use_db(monkeypatch, CALL_ROW)
    fake_openai(monkeypatch, **failure)
    assert main.classify_call("CA1") is None
    assert "ai_error" in db.executed[-1][0]
    assert last_params(db)[0]


def test_without_an_api_key_classification_is_skipped(monkeypatch):
    db = use_db(monkeypatch)
    monkeypatch.setattr(main, "openai_client", None)
    assert main.classify_call("CA1") is None
    assert "ai_error" in db.executed[-1][0]


def post(client, path, data):
    response = client.post(path, data=data, headers=twilio_headers(path, data))
    assert response.status_code == 200, response.text
    return ET.fromstring(response.text)


def test_silence_is_asked_again_then_gives_up(client, monkeypatch):
    db = use_db(monkeypatch)
    data = {"CallSid": "CA1"}
    root = post(client, "/voice/intro", data)
    assert root.find("Gather").get("action") == "/voice/intro?retry=1"
    root = post(client, f"/voice/intro?retry={main.MAX_SILENCE_RETRIES}", data)
    assert root.find("Hangup") is not None
    assert "no_response" in db.executed[-1][0]


def test_the_caller_is_still_answered_when_classification_fails(client, monkeypatch):
    use_db(monkeypatch)
    monkeypatch.setattr(main, "classify_call", lambda sid: None)
    root = post(client, "/voice/urgency", {"CallSid": "CA1", "SpeechResult": "yes"})
    assert root.find("Dial") is None
    assert root.find("Hangup") is not None


def test_a_transfer_decision_dials_through(client, monkeypatch):
    use_db(monkeypatch, ("Dana",))
    monkeypatch.setattr(main, "classify_call", lambda sid: "TRANSFER")
    root = post(client, "/voice/urgency", {"CallSid": "CA1", "SpeechResult": "yes"})
    assert root.find("Dial").text == "+15555550100"


@pytest.mark.parametrize("status", ["busy", "no-answer", "failed", "canceled"])
def test_an_unanswered_transfer_tells_the_caller(client, monkeypatch, status):
    db = use_db(monkeypatch)
    root = post(client, "/voice/transfer-complete", {"CallSid": "CA1", "DialCallStatus": status})
    assert "isn't available" in root.find("Say").text
    assert last_params(db) == (status, "CA1")


def test_an_answered_transfer_says_nothing_more(client, monkeypatch):
    use_db(monkeypatch)
    root = post(client, "/voice/transfer-complete", {"CallSid": "CA1", "DialCallStatus": "completed"})
    assert list(root) == []


def test_a_webhook_without_required_fields_is_rejected(client):
    data = {"From": "+15555550123"}
    response = client.post("/voice", data=data, headers=twilio_headers("/voice", data))
    assert response.status_code == 422


@pytest.mark.parametrize("name", ["Tom & Jerry", "<Hangup/>", 'A "B" <C>'])
def test_names_are_escaped_in_twiml(name):
    root = ET.fromstring(main.transfer_twiml(name).body.decode())
    assert name in root.find("Say").text
    assert root.find("Hangup") is None


def test_known_contact_name_is_escaped_when_no_transfer_number(client, monkeypatch):
    use_db(monkeypatch)
    monkeypatch.setattr(main, "TRANSFER_PHONE_NUMBER", None)
    monkeypatch.setattr(main, "find_contact_by_phone", lambda n: (1, "Mum & Dad", "family", "high"))
    monkeypatch.setattr(main, "decide_action_for_call", lambda t, p: "TRANSFER")
    root = post(client, "/voice", {"CallSid": "CA1", "From": "+15555550123"})
    assert "Mum & Dad" in root.find("Say").text
