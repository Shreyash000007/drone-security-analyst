"""Transparent text-simulation analyser and stateful security rules.

This is a deliberately bounded rule-based baseline, not a vision/AI model.
Simulation actor IDs are supplied ground truth, never inferred identities.
"""
import hashlib
import math
import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
LOITER_SECONDS = 120
MAX_OBSERVATION_GAP = 120
LOW_BATTERY_PCT = 20
RULES_VERSION = "text-rules-v1"


def extract_objects(frame):
    text = frame["description"].lower()
    # Complex negative statements are left unclassified rather than guessing.
    if re.search(r"\b(no|not|without|neither|nobody|nobody's)\b", text):
        return []
    results = []
    for kind, pattern in [("truck", r"\btrucks?\b"), ("person", r"\b(person|people|persons)\b"), ("car", r"\bcars?\b")]:
        if not re.search(pattern, text):
            continue
        color = None
        if kind != "person":
            match = re.search(r"\b(blue|red|white|black|grey|gray|green|yellow)\s+" + pattern, text)
            color = match.group(1) if match else None
        if re.search(r"\b(left|leaves|leaving|exits?|exited)\b", text):
            activity = "leaving"
        elif re.search(r"\b(enters?|entered|entering)\b", text):
            activity = "entering"
        elif "parked" in text:
            activity = "parked"
        elif re.search(r"\b(standing|stands|remains?|still)\b", text):
            activity = "remaining"
        else:
            activity = "observed"
        results.append({"frame_id": frame["frame_id"], "timestamp": frame["timestamp"],
                        "location": frame["location"], "object_type": kind, "color": color,
                        "activity": activity,
                        "actor_id": frame.get("simulation_actor_id") if kind == "person" else None,
                        "method": RULES_VERSION})
    return results


def analyse_patrol(patrol, extractor=None):
    frames = patrol["frames"]
    seen = set()
    for frame in frames:
        stamp = datetime.fromisoformat(frame["timestamp"])
        if stamp.utcoffset() is None:
            raise ValueError("Every timestamp must include its timezone.")
        if frame["frame_id"] in seen:
            raise ValueError("Frame IDs must be unique within a patrol.")
        seen.add(frame["frame_id"])
        battery = frame["telemetry"]["battery_pct"]
        if isinstance(battery, bool) or not isinstance(battery, (int, float)) or not math.isfinite(battery) or not 0 <= battery <= 100:
            raise ValueError("Battery must be a number from 0 to 100.")
    frames = sorted(frames, key=lambda f: (datetime.fromisoformat(f["timestamp"]).timestamp(), f["frame_id"]))
    events, alerts = [], []
    tracks = {}
    restricted_tracks = {}
    low_battery = False

    def emit(rule, frame, evidence, reason, recommendation, actor=None):
        identity = f"{patrol['patrol_id']}|{rule}|{evidence[0]}|{actor or ''}"
        alerts.append({"alert_id": hashlib.sha256(identity.encode()).hexdigest()[:20],
                       "rule": rule, "severity": "warning", "timestamp": frame["timestamp"],
                       "location": frame["location"], "reason": reason,
                       "recommendation": recommendation, "evidence_frame_ids": evidence.copy(),
                       "method": RULES_VERSION})

    for frame in frames:
        stamp = datetime.fromisoformat(frame["timestamp"]).astimezone(IST)
        now = stamp.timestamp()
        objects = extractor(frame) if extractor is not None else extract_objects(frame)
        events.extend(objects)
        people = [o for o in objects if o["object_type"] == "person" and o["activity"] != "leaving"]
        location = frame["location"]
        # A new observation of a location can explicitly break an old track.
        present = {o["actor_id"] for o in people if o["actor_id"]}
        # Seeing an actor elsewhere proves their earlier location track ended.
        observed_actors = {o["actor_id"] for o in objects if o["object_type"] == "person" and o["actor_id"]}
        for key in list(tracks):
            if (key[0] in observed_actors and key[1] != location) or (key[1] == location and key[0] not in present) or now - tracks[key]["last"] > MAX_OBSERVATION_GAP:
                del tracks[key]
        for key in list(restricted_tracks):
            if (key[0] in observed_actors and key[1] != location) or (key[1] == location and key[0] not in present) or now - restricted_tracks[key] > MAX_OBSERVATION_GAP:
                del restricted_tracks[key]

        night = stamp.hour >= 22 or stamp.hour < 6
        for person in people:
            actor = person["actor_id"]
            if location == "main_gate" and actor and night:
                key = (actor, location)
                track = tracks.setdefault(key, {"start": now, "last": now, "frames": [], "alerted": False})
                track["last"] = now
                track["frames"].append(frame["frame_id"])
                elapsed = now - track["start"]
                if elapsed > LOITER_SECONDS and not track["alerted"]:
                    emit("night_gate_loitering", frame, track["frames"],
                         f"Simulated actor {actor} was repeatedly observed at the main gate over {elapsed / 60:g} minutes during night hours (22:00–06:00 IST), exceeding 2 minutes. Observation gaps are at most 2 minutes; continuous presence is assumed between samples.",
                         "Ask a security operator to review the supporting frames and check the gate.", actor)
                    track["alerted"] = True
            elif actor:
                tracks.pop((actor, location), None)
            if location == "restricted_zone":
                key = (actor or frame["frame_id"], location)
                if key not in restricted_tracks:
                    emit("restricted_zone_presence", frame, [frame["frame_id"]],
                         "A person is described inside the configured restricted zone. This presence rule does not determine whether the person is authorised.",
                         "Review the frame and verify access authorisation with site security.", actor)
                restricted_tracks[key] = now

        battery = frame["telemetry"]["battery_pct"]
        if battery < LOW_BATTERY_PCT and not low_battery:
            emit("low_battery", frame, [frame["frame_id"]],
                 f"Drone battery is {battery:g}%, below the configured 20% threshold.",
                 "Ask the operator to check the drone and its return-to-dock procedure.")
        low_battery = battery < LOW_BATTERY_PCT
    return {"events": events, "alerts": alerts, "rules_version": RULES_VERSION + ("/ai-extraction-v1" if extractor else "")}
