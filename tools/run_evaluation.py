"""Run one live structured extraction comparison and save its actual results."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_client import AIClient, settings
from evaluation import run_evaluation

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--secrets", type=Path)
    args = parser.parse_args()
    result = run_evaluation(AIClient(settings(args.secrets)))
    target = Path(__file__).resolve().parents[1] / "data" / "evaluation_report.json"
    target.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("case_count", "provider", "model", "baseline", "ai")}, indent=2))
