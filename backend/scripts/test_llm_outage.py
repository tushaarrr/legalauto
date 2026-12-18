"""Check that an unreachable LLM provider is reported as a 502, not a bare 500.

Usage (from backend/):
    python -m scripts.test_llm_outage

No API key needed: the client is pointed at a closed local port.
"""

from __future__ import annotations

import os

os.environ.update(
    JWT_SECRET="test-secret-at-least-32-bytes-long!!",
    OPENAI_API_KEY="sk-test-not-a-real-key",
    OPENAI_BASE_URL="http://127.0.0.1:9/v1",  # discard port: nothing listens
)

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import mint  # noqa: E402
from app.main import app  # noqa: E402


def main() -> None:
    client = TestClient(app, raise_server_exceptions=False)
    auth = {"Authorization": f"Bearer {mint('u', 'intake')}"}
    r = client.post("/process", json={"text": "My landlord kept my deposit."}, headers=auth)
    assert r.status_code == 502, (r.status_code, r.text)
    assert "LLM provider" in r.json()["detail"], r.text
    print("ok — provider outage -> 502 with a reason")


if __name__ == "__main__":
    main()
