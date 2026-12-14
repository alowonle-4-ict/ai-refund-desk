import os
import tempfile

# Configure before the app (and its engine) is imported.
_db = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_db}"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["ADMIN_TOKEN"] = "test-token"
os.environ["SEED_ON_STARTUP"] = "true"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

ADMIN = {"X-Admin-Token": "test-token"}


@pytest.fixture()
def client():
    with TestClient(app) as c:
        # Fresh seed data for every test so approvals don't leak between tests.
        assert c.post("/api/admin/reset-demo", headers=ADMIN).status_code == 200
        yield c
