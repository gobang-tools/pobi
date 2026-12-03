"""Public organizer announcements. Shared with the app's unpaired public view."""
import json
from pathlib import Path

EVENTS = json.loads((Path(__file__).resolve().parents[1] / "mobile/assets/public_events.json").read_text(encoding="utf-8"))
