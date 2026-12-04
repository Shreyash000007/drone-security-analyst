"""Score object presence and full per-frame extraction against explicit labels."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from analysis import extract_objects
from extraction import extract_batch

DATASET = Path(__file__).resolve().parent / "data" / "evaluation_cases.json"


def normalise(objects):
    return sorted([{k: obj[k] for k in ("object_type", "color", "activity")} for obj in objects], key=lambda o: o["object_type"])


def score(cases, predictions):
    expected_pairs = {(c["frame_id"], obj["object_type"]) for c in cases for obj in c["expected"]}
    predicted_pairs = {(fid, obj["object_type"]) for fid, objects in predictions.items() for obj in objects}
    tp = len(expected_pairs & predicted_pairs)
    fp = len(predicted_pairs - expected_pairs)
    fn = len(expected_pairs - predicted_pairs)
    precision = tp / (tp + fp) if tp + fp else (1.0 if not expected_pairs else 0.0)
    recall = tp / (tp + fn) if tp + fn else 1.0
    exact = sum(normalise(c["expected"]) == normalise(predictions.get(c["frame_id"], [])) for c in cases)
    return {"true_positives": tp, "false_positives": fp, "false_negatives": fn,
            "object_precision": precision, "object_recall": recall,
            "object_f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
            "exact_frames": exact, "total_frames": len(cases), "exact_frame_accuracy": exact / len(cases) if cases else 0.0}


def run_evaluation(client):
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    cases = dataset["cases"]
    started = perf_counter()
    baseline = {case["frame_id"]: normalise(extract_objects({**case, "timestamp": "2026-12-04T12:00:00+05:30", "location": "evaluation"})) for case in cases}
    baseline_seconds = perf_counter() - started
    # Gold labels are deliberately excluded from the model input.
    frames = [{"frame_id": c["frame_id"], "description": c["description"]} for c in cases]
    started = perf_counter()
    response = extract_batch(frames, client)
    ai_seconds = perf_counter() - started
    ai = {f["frame_id"]: f["objects"] for f in response["frames"]}
    return {"dataset_version": dataset["version"], "dataset_sha256": hashlib.sha256(DATASET.read_bytes()).hexdigest(),
            "generated_at": datetime.now(timezone.utc).isoformat(), "case_count": len(cases),
            "provider": response["provider"], "model": response["model"], "fallback_used": response["fallback_used"],
            "baseline": {**score(cases, baseline), "batch_seconds": baseline_seconds},
            "ai": {**score(cases, ai), "batch_seconds": ai_seconds},
            "method": "Object metrics are micro scores over (frame ID, type). Exact frame accuracy also checks colour and activity. One AI batch request; latency includes network and any fallback. No labels were sent to the model.",
            "limitation": "Small synthetic set with labels authored during AI-assisted development and matching the prompt definitions; no independent annotation or held-out split. This is not real video or evidence of production accuracy or alert precision.",
            "cases": [{**c, "baseline": baseline[c["frame_id"]], "ai": ai[c["frame_id"]],
                       "baseline_exact": normalise(c["expected"]) == baseline[c["frame_id"]],
                       "ai_exact": normalise(c["expected"]) == normalise(ai[c["frame_id"]])} for c in cases]}
