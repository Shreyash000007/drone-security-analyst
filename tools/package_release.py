"""Create a source-only release ZIP with an explicit allowlist."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ["app.py", "analysis.py", "storage.py", "ai_client.py", "assistant.py", "extraction.py", "replay.py", "evaluation.py",
         "requirements.txt", "run.ps1", "README.md", ".gitignore",
         ".streamlit/config.toml", ".streamlit/secrets.example.toml",
         ".github/workflows/checks.yml", "tools/package_release.py", "tools/run_evaluation.py", "data/evaluation_cases.json", "data/evaluation_report.json",
         "data/sample_patrol.json", "data/normal_patrol.json", "data/battery_patrol.json"]


def package(output):
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    files = FILES + [str(p.relative_to(ROOT)).replace("\\", "/") for p in sorted((ROOT / "tests").glob("test_*.py"))]
    for name in files:
        if not (ROOT / name).is_file():
            raise ValueError(f"Missing release source: {name}")
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(ROOT / name, name)
    return {"file_count": len(files), "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "included_files": files,
            "excluded": ["real API keys", "local SQLite databases", "caches", "virtual environments", "assignment PDF"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(package(args.output), indent=2))
