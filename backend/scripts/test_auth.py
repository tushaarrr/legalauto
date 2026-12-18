"""JWT auth: every protected route rejects bad tokens with the right status.

    python -m scripts.test_auth      # no network, no API key
"""

from __future__ import annotations

import os
import tempfile

os.environ["JWT_SECRET"] = "test-secret-at-least-32-bytes-long!!"
os.environ["STORAGE_BACKEND"] = "csv"
os.environ["CRM_CSV_PATH"] = os.path.join(tempfile.mkdtemp(), "crm.csv")

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import mint  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
NAMES = {"client_name": "Nobody Whatsoever", "opposing_party": "Somebody Else"}
RECORD = {"intake_id": "LF-auth0001", "received_at": "2026-01-01", "draft_reply": "",
          "matter_type": "Other", "matter_type_confidence": "low", "summary": "x"}
# Every route except /health and the docs needs a token. (method, path, body)
PROTECTED = [("get", "/stats", None), ("post", "/process", {"text": "x"}),
             ("post", "/conflicts/check", NAMES), ("post", "/ask", {"record": RECORD, "question": "x"}),
             ("post", "/approve", RECORD)]


def call(method, path, body, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return getattr(client, method)(path, json=body, headers=headers) if body else getattr(client, method)(path, headers=headers)


def main() -> None:
    expired = mint("u", "approver", ttl_seconds=-10)
    wrong_sig = mint("u", "approver", secret="not-the-secret-but-also-32-bytes-long")
    no_role = jwt.encode({"sub": "u", "exp": 2_000_000_000}, "test-secret-at-least-32-bytes-long!!", algorithm="HS256")
    alg_none = jwt.encode({"sub": "u", "role": "approver", "exp": 2_000_000_000}, None, algorithm="none")

    for method, path, body in PROTECTED:
        for label, token in [("no token", None), ("expired", expired), ("wrong signature", wrong_sig),
                             ("missing role", no_role), ("alg none", alg_none), ("garbage", "abc.def.ghi")]:
            r = call(method, path, body, token)
            assert r.status_code == 401, f"{path} {label}: {r.status_code}"
            assert r.headers.get("www-authenticate") == "Bearer", f"{path} {label}"
    assert call("post", "/approve", RECORD, mint("u", "approver", ttl_seconds=-10)).json()["detail"] == "Token expired."

    # Wrong role: intake staff can screen but cannot approve.
    intake = mint("u", "intake")
    assert call("post", "/approve", RECORD, intake).status_code == 403
    assert call("post", "/conflicts/check", NAMES, intake).status_code == 200
    assert call("post", "/approve", RECORD, mint("u", "approver")).status_code == 200
    assert call("post", "/conflicts/check", NAMES, mint("u", "admin")).status_code == 403  # unknown role

    assert client.get("/health").status_code == 200  # public

    # Fail closed: with no secret configured, nothing gets through.
    del os.environ["JWT_SECRET"]
    assert call("post", "/conflicts/check", NAMES, intake).status_code == 500
    # A guessable secret is refused too, even for a token it signed itself.
    os.environ["JWT_SECRET"] = "secret"
    assert call("post", "/conflicts/check", NAMES, mint("u", "intake", secret="secret")).status_code == 500
    os.environ["JWT_SECRET"] = "test-secret-at-least-32-bytes-long!!"
    print(f"ok — {len(PROTECTED)} protected routes x 6 bad tokens -> 401; wrong role -> 403")


if __name__ == "__main__":
    main()
