"""Domain vocabulary: item categories, colours and the campus location map.

Kept as plain data so it is easy to adapt to a different campus or event venue.
"""
from __future__ import annotations

import math
from enum import StrEnum


class ItemKind(StrEnum):
    LOST = "lost"
    FOUND = "found"


class ItemStatus(StrEnum):
    OPEN = "open"            # waiting for a match
    MATCHED = "matched"      # has at least one candidate match
    VERIFIED = "verified"    # ownership verified, awaiting handover
    RETURNED = "returned"    # closed — back with the owner
    CLOSED = "closed"        # withdrawn by the reporter


class MatchStatus(StrEnum):
    SUGGESTED = "suggested"
    CLAIMED = "claimed"          # owner started verification
    VERIFIED = "verified"        # passed verification, handover pending
    REJECTED = "rejected"        # failed verification
    DISMISSED = "dismissed"      # owner said "not mine" / item went to someone else
    RETURNED = "returned"


ACTIVE_ITEM_STATUSES = (ItemStatus.OPEN, ItemStatus.MATCHED)

# category -> keywords used for text classification
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "id_card": ("id", "card", "identity", "student", "badge", "lanyard", "aadhaar", "license", "pass"),
    "phone": ("phone", "mobile", "iphone", "smartphone", "android", "samsung", "pixel", "redmi", "oneplus"),
    "laptop": ("laptop", "macbook", "notebook computer", "chromebook", "thinkpad", "dell", "hp laptop"),
    "electronics": ("earbuds", "airpods", "headphones", "charger", "cable", "powerbank", "power bank",
                     "calculator", "tablet", "ipad", "mouse", "pendrive", "usb", "earphones", "smartwatch"),
    "wallet": ("wallet", "purse", "cardholder", "card holder", "billfold"),
    "keys": ("key", "keys", "keychain", "keyring", "fob"),
    "bag": ("bag", "backpack", "rucksack", "tote", "handbag", "sling", "pouch", "satchel"),
    "book": ("book", "notebook", "textbook", "diary", "journal", "file", "folder", "register", "novel"),
    "bottle": ("bottle", "flask", "tumbler", "sipper", "mug"),
    "clothing": ("jacket", "hoodie", "sweater", "cap", "hat", "scarf", "shirt", "coat", "shoe", "shoes"),
    "accessory": ("watch", "glasses", "spectacles", "sunglasses", "ring", "bracelet", "chain",
                  "necklace", "earring", "umbrella", "belt"),
    "other": (),
}
CATEGORIES = tuple(CATEGORY_KEYWORDS)

# Categories that are easily confused by reporters get partial credit.
RELATED_CATEGORIES: dict[str, frozenset[str]] = {
    "phone": frozenset({"electronics"}),
    "laptop": frozenset({"electronics", "bag"}),
    "electronics": frozenset({"phone", "laptop", "accessory"}),
    "wallet": frozenset({"id_card", "bag"}),
    "id_card": frozenset({"wallet"}),
    "bag": frozenset({"wallet", "laptop"}),
    "book": frozenset({"bag"}),
    "accessory": frozenset({"electronics", "clothing"}),
    "clothing": frozenset({"accessory"}),
}

COLOR_WORDS: dict[str, str] = {
    "black": "black", "white": "white", "grey": "gray", "gray": "gray", "silver": "gray",
    "red": "red", "maroon": "red", "crimson": "red", "orange": "orange", "yellow": "yellow",
    "gold": "yellow", "golden": "yellow", "green": "green", "olive": "green", "teal": "green",
    "blue": "blue", "navy": "blue", "cyan": "blue", "purple": "purple", "violet": "purple",
    "pink": "pink", "brown": "brown", "beige": "brown", "tan": "brown",
}


def category_similarity(a: str, b: str) -> float:
    """1.0 for same category, 0.5 for commonly-confused ones, 0.3 if either is 'other'."""
    if a == b:
        return 1.0
    if "other" in (a, b):
        return 0.3
    if b in RELATED_CATEGORIES.get(a, frozenset()):
        return 0.5
    return 0.0


def compatible_categories(category: str) -> set[str]:
    """Categories worth comparing against (used to pre-filter candidates in SQL)."""
    if category == "other":
        return set(CATEGORIES)
    return {category, "other", *RELATED_CATEGORIES.get(category, frozenset())}


# Campus map: name -> (x, y) in metres. Replace with real coordinates for a deployment.
CAMPUS_LOCATIONS: dict[str, tuple[float, float]] = {
    "Main Library": (0, 0),
    "Admin Building": (50, -60),
    "Academic Block A": (100, 150),
    "Auditorium": (150, -120),
    "Central Cafeteria": (200, 50),
    "Academic Block B": (250, 180),
    "Computer Labs": (300, 120),
    "Sports Complex": (450, -100),
    "Hostels": (500, 300),
    "Parking Lot": (-150, 100),
    "Main Gate / Bus Stop": (-200, -150),
    "Other / Off-campus": (math.nan, math.nan),
}
LOCATIONS = tuple(CAMPUS_LOCATIONS)
LOCATION_DECAY_METRES = 250.0


def location_similarity(a: str, b: str) -> float:
    """Exponential decay with walking distance; neutral 0.3 when a location is unknown."""
    if a == b and a in CAMPUS_LOCATIONS and not math.isnan(CAMPUS_LOCATIONS[a][0]):
        return 1.0
    pa, pb = CAMPUS_LOCATIONS.get(a), CAMPUS_LOCATIONS.get(b)
    if pa is None or pb is None or math.isnan(pa[0]) or math.isnan(pb[0]):
        return 0.3
    return math.exp(-math.dist(pa, pb) / LOCATION_DECAY_METRES)
