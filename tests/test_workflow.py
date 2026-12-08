"""End-to-end recovery workflow through the HTTP API."""
from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import make_client, make_image

NOW = datetime.now(UTC).replace(microsecond=0)
SECRET = "Cat sticker on the back; name 'Riya K' written inside the front pocket"


def report(client, kind, *, title, description, location="Main Library", when=NOW,
           secret="", image=None, category=""):
    data = {"kind": kind, "title": title, "description": description, "location": location,
            "occurred_at": when.isoformat(), "secret_details": secret, "category": category}
    files = {"image": ("photo.png", image, "image/png")} if image else None
    return client.post("/api/items", data=data, files=files)


@pytest.fixture
def matched(owner, finder):
    """A lost report and a later found report that the agents should pair up."""
    lost = report(owner, "lost", title="Blue backpack", when=NOW - timedelta(hours=5),
                  description="Navy blue Wildcraft backpack with a laptop sleeve and water bottle pocket",
                  image=make_image())
    assert lost.status_code == 201, lost.text
    found = report(finder, "found", title="Blue Wildcraft backpack", location="Central Cafeteria",
                   when=NOW - timedelta(hours=1), secret=SECRET, image=make_image(),
                   description="Blue backpack left on a cafeteria bench, has a laptop sleeve")
    assert found.status_code == 201, found.text
    matches = found.json()["matches"]
    assert len(matches) == 1
    return lost.json(), found.json(), matches[0]["id"]


def test_report_is_enriched_by_agents(owner):
    r = report(owner, "lost", title="Black phone", description="Black Samsung phone with a clear case",
               image=make_image(color=(10, 10, 10), shape_color=(10, 10, 10)))
    body = r.json()
    assert r.status_code == 201
    assert body["category"] == "phone"            # inferred by IntakeAgent
    assert "black" in body["colors"]              # from text + VisionAgent
    assert body["image_url"].startswith("/uploads/") and body["image_url"].endswith(".jpg")
    detail = owner.get(f"/api/items/{body['id']}").json()
    agents = {e["agent"] for e in detail["timeline"]}
    assert {"VisionAgent", "IntakeAgent", "MatchingAgent"} <= agents


def test_full_recovery_flow(app, owner, finder, matched):
    lost, found, match_id = matched

    # Both sides notified
    assert any(n["kind"] == "match" for n in owner.get("/api/notifications").json())
    assert any(n["kind"] == "match" for n in finder.get("/api/notifications").json())

    # Owner sees the match with explanation; finder's private details are not exposed
    detail = owner.get(f"/api/matches/{match_id}").json()
    assert detail["viewer_role"] == "owner" and detail["reasons"]
    assert "secret_details" not in detail["counterpart"]
    assert "Riya" not in str(detail)

    # Finder cannot claim; owner can
    assert finder.post(f"/api/matches/{match_id}/claim").status_code == 403
    questions = owner.post(f"/api/matches/{match_id}/claim").json()["questions"]
    assert len(questions) == 2

    # Wrong answers -> attempt consumed
    wrong = owner.post(f"/api/matches/{match_id}/answers", json={"answers": ["none", "no idea"]}).json()
    assert wrong == {"passed": False, "score": wrong["score"], "attempts_left": 2, "pickup_code": None}

    # Correct answers -> verified + pickup code
    right = owner.post(f"/api/matches/{match_id}/answers",
                       json={"answers": ["a cat sticker on the back", "Riya K written in the front pocket"]}).json()
    assert right["passed"] and len(right["pickup_code"]) == 6

    # The finder must not be able to read the code anywhere (it would defeat the hand-over check)
    assert right["pickup_code"] not in str(finder.get(f"/api/matches/{match_id}").json())
    assert right["pickup_code"] not in str(finder.get("/api/notifications").json())

    # Owner cannot confirm their own hand-over; finder with wrong code fails
    assert owner.post(f"/api/matches/{match_id}/confirm-return", json={"code": right["pickup_code"]}).status_code == 403
    bad = "000000" if right["pickup_code"] != "000000" else "111111"
    assert finder.post(f"/api/matches/{match_id}/confirm-return", json={"code": bad}).status_code == 409

    assert finder.post(f"/api/matches/{match_id}/confirm-return",
                       json={"code": right["pickup_code"]}).status_code == 200
    assert owner.get(f"/api/items/{lost['id']}").json()["status"] == "returned"
    assert finder.get(f"/api/items/{found['id']}").json()["status"] == "returned"
    assert any(n["kind"] == "returned" for n in owner.get("/api/notifications").json())


def test_three_failed_attempts_reject_claim(owner, matched):
    _, _, match_id = matched
    owner.post(f"/api/matches/{match_id}/claim")
    for _ in range(3):
        owner.post(f"/api/matches/{match_id}/answers", json={"answers": ["nope", "nope"]})
    assert owner.get(f"/api/matches/{match_id}").json()["status"] == "rejected"
    r = owner.post(f"/api/matches/{match_id}/answers", json={"answers": ["cat sticker", "Riya K"]})
    assert r.status_code == 409


def test_outsiders_cannot_see_private_data(app, owner, matched):
    lost, _, match_id = matched
    stranger = make_client(app, "stranger@campus.edu")
    assert stranger.get(f"/api/matches/{match_id}").status_code == 404
    assert stranger.get(f"/api/items/{lost['id']}").status_code == 404  # lost reports are private
    browse = stranger.get("/api/items/found").json()
    assert browse and all("secret_details" not in i for i in browse)


def test_found_report_requires_private_details(finder):
    r = report(finder, "found", title="Keys", description="Bunch of keys with a red keychain", secret="")
    assert r.status_code == 422


def test_invalid_upload_rejected(owner):
    r = report(owner, "lost", title="Phone", description="A black phone with case", image=b"not an image")
    assert r.status_code == 422


def test_future_dates_rejected(owner):
    r = report(owner, "lost", title="Phone", description="A black phone with case", when=NOW + timedelta(days=2))
    assert r.status_code == 422


def test_dismissed_match_and_admin_console(app, owner, matched):
    _, _, match_id = matched
    assert owner.post(f"/api/matches/{match_id}/dismiss").status_code == 200
    assert owner.get("/api/admin/overview").status_code == 403
    admin = make_client(app, "admin@campus.edu", "Desk Admin")
    overview = admin.get("/api/admin/overview").json()
    assert overview["stats"]["matches"] == 1
    assert any(e["agent"] == "Coordinator" and e["action"] == "dismiss" for e in overview["events"])
