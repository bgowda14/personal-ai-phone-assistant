"""HTTP behaviour: API-key auth, Twilio signatures, TwiML, and failure handling."""
import xml.etree.ElementTree as ET

import pytest

import main
from conftest import API_HEADERS, FakeConnection, twilio_headers

CALL = {"CallSid": "CA123", "From": "+15555550123"}


def test_health_needs_no_key(client):
    assert client.get("/health").json() == {"status": "online"}


def test_app_api_requires_the_key(client):
    assert client.get("/status").status_code == 401
    assert client.get("/status", headers={"x-api-key": "wrong"}).status_code == 401


def test_app_api_accepts_the_key(client, monkeypatch):
    monkeypatch.setattr(main, "get_full_status", lambda: ("busy", None, None, None, None))
    monkeypatch.setattr(main, "get_connection", FakeConnection)
    assert client.get("/status", headers=API_HEADERS).status_code == 200


def test_config_reports_booleans_never_secrets(client):
    body = client.get("/config", headers=API_HEADERS).json()
    assert set(body.values()) <= {True, False}
    assert "test-twilio-token" not in str(body)
    assert "test-api-secret" not in str(body)


def test_voice_rejects_a_missing_signature(client):
    assert client.post("/voice", data=CALL).status_code == 403


def test_voice_rejects_a_bad_signature(client):
    response = client.post("/voice", data=CALL, headers={"x-twilio-signature": "AAAA"})
    assert response.status_code == 403


def test_voice_signature_covers_the_parameters(client):
    headers = twilio_headers("/voice", CALL)
    tampered = {**CALL, "From": "+15555559999"}
    assert client.post("/voice", data=tampered, headers=headers).status_code == 403


def test_known_spam_number_is_hung_up_on(client, monkeypatch):
    db = FakeConnection()
    monkeypatch.setattr(main, "get_connection", lambda: db)
    monkeypatch.setattr(main, "find_contact_by_phone", lambda number: (7, "Robo", "spam", "low"))
    response = client.post("/voice", data=CALL, headers=twilio_headers("/voice", CALL))
    assert response.status_code == 200
    assert ET.fromstring(response.text).find("Hangup") is not None
    assert any("REJECT" in sql for sql, _ in db.executed)


def test_database_failure_mid_call_sounds_like_an_apology_not_an_error(client, monkeypatch):
    def boom(number):
        raise RuntimeError("database is down")

    monkeypatch.setattr(main, "find_contact_by_phone", boom)
    response = client.post("/voice", data=CALL, headers=twilio_headers("/voice", CALL))
    assert response.status_code == 200
    root = ET.fromstring(response.text)
    assert "trouble right now" in root.find("Say").text
    assert root.find("Hangup") is not None


def test_database_failure_in_the_app_api_is_a_json_500(client, monkeypatch):
    def boom():
        raise RuntimeError("database is down")

    monkeypatch.setattr(main, "get_full_status", boom)
    response = client.get("/status", headers=API_HEADERS)
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


def test_transfer_twiml_dials_the_configured_number_with_a_completion_callback():
    root = ET.fromstring(main.transfer_twiml("Sam").body.decode())
    dial = root.find("Dial")
    assert dial.text == "+15555550100"
    assert dial.get("action") == "/voice/transfer-complete"
    assert "Sam" in root.find("Say").text


def test_gather_twiml_is_well_formed_and_posts_to_the_given_action():
    root = ET.fromstring(main.gather_response("Who is calling?", "/voice/intro").body.decode())
    gather = root.find("Gather")
    assert gather.get("action") == "/voice/intro"
    assert gather.find("Say").text == "Who is calling?"
