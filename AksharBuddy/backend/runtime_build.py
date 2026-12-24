"""Fingerprint running code once, so a stale process cannot claim new code."""
import hashlib
from pathlib import Path
import subprocess


def fingerprint():
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    files = list(root.glob("*.py")) + [root / "requirements.txt"]
    for folder in ("routes", "modules", "services", "document_intelligence",
                   "input_processing", "ocr_providers"):
        files.extend((root / folder).rglob("*.py"))
    for path in sorted(files):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=root, stderr=subprocess.DEVNULL,
            timeout=3, text=True).strip()
    except (OSError, subprocess.SubprocessError):
        revision = "archive"
    return revision + "-" + digest.hexdigest()[:20]


BUILD = fingerprint()
if __name__ == "__main__":
    print(BUILD)
