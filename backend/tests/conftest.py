"""Test configuration.

main.py reads its settings from the environment at import time, so fake
values are set here before it is imported. Nothing in the test suite talks to
Twilio, OpenAI or a real database.
"""
import os

os.environ["DATABASE_URL"] = "postgresql://test:test@localhost:5432/test"
os.environ["API_SECRET"] = "test-api-secret"
os.environ["TWILIO_AUTH_TOKEN"] = "test-twilio-token"
os.environ["PUBLIC_BASE_URL"] = "https://example.test"
os.environ["TRANSFER_PHONE_NUMBER"] = "+15555550100"
os.environ.pop("OPENAI_API_KEY", None)

import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

import main

API_HEADERS = {"x-api-key": "test-api-secret"}


@pytest.fixture
def client():
    # raise_server_exceptions=False: the app's own error handler decides
    # what the caller gets, and that is what the tests check.
    return TestClient(main.app, raise_server_exceptions=False)


def twilio_headers(path: str, params: dict) -> dict:
    """A correctly signed Twilio request header for the test auth token."""
    url = os.environ["PUBLIC_BASE_URL"] + path
    signature = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).compute_signature(
        url, params
    )
    return {"x-twilio-signature": signature}


class FakeConnection:
    """Stands in for a psycopg connection; records the SQL it is given."""

    def __init__(self):
        self.executed = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))

    def commit(self):
        pass
