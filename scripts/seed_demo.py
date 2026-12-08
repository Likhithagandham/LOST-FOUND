"""Populate the database with a realistic demo scenario.

    python -m scripts.seed_demo            # adds demo users + reports (idempotent per email)

Reports go through the real RecoveryCoordinator, so every agent runs exactly as in
production and the agent console shows a genuine audit trail.
"""
from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta

from PIL import Image, ImageDraw

from app.agents.base import AgentContext
from app.agents.coordinator import RecoveryCoordinator
from app.agents.intake import ItemReport
from app.agents.llm import ClaudeClient
from app.config import settings
from app.db import connect, init_db
from app.domain import ItemKind
from app.security import hash_password

DEMO_PASSWORD = "Demo@1234"  # local demo only
USERS = {
    "aarav@campus.edu": ("Aarav Sharma", "member"),
    "meera@campus.edu": ("Meera Iyer", "member"),
    "kabir@campus.edu": ("Kabir Singh", "member"),
    "desk@campus.edu": ("Lost & Found Desk", "admin"),
}


def picture(bg: tuple[int, int, int], fg: tuple[int, int, int], shape: str) -> bytes:
    img = Image.new("RGB", (480, 360), bg)
    d = ImageDraw.Draw(img)
    if shape == "phone":
        d.rounded_rectangle((180, 50, 300, 310), 18, fill=fg)
        d.rounded_rectangle((192, 70, 288, 280), 8, fill=(40, 40, 60))
    elif shape == "bag":
        d.rounded_rectangle((130, 90, 350, 330), 40, fill=fg)
        d.arc((180, 30, 300, 150), 180, 360, fill=fg, width=14)
        d.rectangle((170, 200, 310, 290), outline=(255, 255, 255), width=4)
    elif shape == "wallet":
        d.rounded_rectangle((110, 110, 370, 270), 16, fill=fg)
        d.line((110, 190, 370, 190), fill=(0, 0, 0), width=3)
    elif shape == "bottle":
        d.rounded_rectangle((200, 90, 280, 320), 20, fill=fg)
        d.rectangle((215, 50, 265, 95), fill=(60, 60, 60))
    elif shape == "card":
        d.rounded_rectangle((100, 100, 380, 270), 12, fill=fg)
        d.rectangle((120, 130, 200, 230), fill=(200, 200, 200))
        d.line((220, 150, 350, 150), fill=(60, 60, 60), width=6)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def main() -> None:
    init_db(settings.database_path)
    now = datetime.now(UTC)
    with connect(settings.database_path) as repo:
        ids: dict[str, int] = {}
        for email, (name, role) in USERS.items():
            user = repo.get_user_by_email(email)
            ids[email] = user["id"] if user else repo.create_user(email, name, hash_password(DEMO_PASSWORD), role)
        if repo.list_items(limit=1):
            print("Demo data already present — skipping reports.")
            return

        coord = RecoveryCoordinator(AgentContext(repo=repo, settings=settings, llm=ClaudeClient(settings)))

        def file(kind: ItemKind, email: str, hours_ago: float, image: bytes | None, **fields: str) -> None:
            coord.submit_report(ItemReport(kind=kind, owner_id=ids[email],
                                           occurred_at=now - timedelta(hours=hours_ago),
                                           location_detail=fields.pop("location_detail", ""), **fields), image)

        # Found items already at the desk
        file(ItemKind.FOUND, "kabir@campus.edu", 30, picture((235, 235, 240), (25, 25, 30), "phone"),
             title="Black smartphone", location="Central Cafeteria", location_detail="table near the window",
             description="Black Samsung phone in a transparent case, screen locked.",
             secret_details="Lock screen shows a golden retriever; small crack in the top-right corner")
        file(ItemKind.FOUND, "meera@campus.edu", 20, picture((240, 238, 230), (170, 30, 40), "bottle"),
             title="Red steel water bottle", location="Sports Complex",
             description="Red Milton steel bottle with a dent near the bottom.",
             secret_details="Name 'K.S.' engraved under the base; Manchester United sticker on the cap")
        file(ItemKind.FOUND, "kabir@campus.edu", 6, picture((230, 235, 240), (30, 60, 170), "card"),
             title="Student ID card", location="Main Library", location_detail="2nd floor reading room",
             description="Blue student ID card on a lanyard, B.Tech CSE.",
             secret_details="Roll number ends in 0457; lanyard has a keychain of the Eiffel tower")
        file(ItemKind.FOUND, "meera@campus.edu", 3, picture((236, 236, 236), (30, 50, 120), "bag"),
             title="Navy blue backpack", location="Academic Block A",
             description="Navy blue Wildcraft backpack with a laptop sleeve, left in room A-204.",
             secret_details="Inside: a Physics notebook; a cat sticker on the front pocket")

        # Lost reports — these trigger live matches
        file(ItemKind.LOST, "aarav@campus.edu", 34, picture((235, 235, 240), (20, 20, 25), "phone"),
             title="Lost my black Samsung phone", location="Central Cafeteria",
             description="Black Samsung Galaxy with a clear case. Probably left it at lunch.")
        file(ItemKind.LOST, "aarav@campus.edu", 5, None,
             title="Blue backpack", location="Academic Block B",
             description="Navy Wildcraft backpack, has my laptop sleeve and a physics notebook inside.")
        file(ItemKind.LOST, "kabir@campus.edu", 48, None,
             title="Brown leather wallet", location="Parking Lot",
             description="Brown leather wallet with college ID and some cash.")
    print("Demo data created. Sign in with any of these (password: %s):" % DEMO_PASSWORD)
    for email, (name, role) in USERS.items():
        print(f"  {email:22} {name} ({role})")


if __name__ == "__main__":
    main()
