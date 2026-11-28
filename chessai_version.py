"""Project build identity; historical checkpoint/schema versions stay unchanged."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def project_version(root: Path = ROOT) -> str:
    return (root / "VERSION").read_text(encoding="utf-8").strip()
