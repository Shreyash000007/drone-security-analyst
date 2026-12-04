"""Replay commits only the received prefix; no future frames enter storage/AI."""
from datetime import datetime

from storage import DB_PATH, process_patrol, read_results


def replay_step(patrol, received, extractor=None, db_path=DB_PATH):
    frames = sorted(patrol["frames"], key=lambda f: (datetime.fromisoformat(f["timestamp"]).timestamp(), f["frame_id"]))
    if not 0 <= received < len(frames):
        raise ValueError("Replay has no next frame.")
    before = {a["alert_id"] for a in read_results(patrol["patrol_id"], db_path)["alerts"]}
    prefix = {**patrol, "frames": frames[:received + 1]}
    result = process_patrol(prefix, db_path, extractor=extractor)
    return {**result, "received": received + 1, "current_frame": frames[received],
            "new_alerts": [a for a in result["alerts"] if a["alert_id"] not in before]}
