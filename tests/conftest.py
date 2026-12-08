import io
import os

# Must be set before the app is imported.
os.environ.setdefault("PBKDF2_ITERATIONS", "1000")
os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-1234567890")
os.environ.pop("ANTHROPIC_API_KEY", None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

HEADERS = {"X-Requested-With": "fetch"}


@pytest.fixture
def settings(tmp_path):
    return Settings(database_path=tmp_path / "test.db", upload_dir=tmp_path / "uploads",
                    admin_emails=frozenset({"admin@campus.edu"}))


@pytest.fixture
def app(settings):
    return create_app(settings)


def make_client(app, email, name="Test User", password="s3cret-pass"):
    client = TestClient(app, headers=HEADERS)
    r = client.post("/api/auth/register", json={"email": email, "name": name, "password": password})
    assert r.status_code == 201, r.text
    return client


@pytest.fixture
def owner(app):
    return make_client(app, "owner@campus.edu", "Olivia Owner")


@pytest.fixture
def finder(app):
    return make_client(app, "finder@campus.edu", "Fin Finder")


def make_image(color=(30, 60, 200), shape_color=(250, 250, 250), size=(320, 240)) -> bytes:
    img = Image.new("RGB", size, color)
    draw = ImageDraw.Draw(img)
    draw.rectangle((80, 60, 240, 180), fill=shape_color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
