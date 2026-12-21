"""Persistent filenames are compatible with the 2.6.1 desktop release."""

import hashlib
import json
from pathlib import Path


def state_path(root: Path, media: Path, session: dict | None) -> Path:
    """A source recording and its first composite share an editing session."""
    if session and session.get("review_id"):
        fingerprint = f"{str(media.parent).casefold()}|{session['review_id']}"
    else:
        stat = media.stat()
        fingerprint = f"{str(media).casefold()}|{stat.st_size}|{stat.st_mtime_ns}"
    token = hashlib.sha256(fingerprint.encode()).hexdigest()[:24]
    return root / (token + ".json")


def write_json(path: Path, obj: object, *, indent: int = 1) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), "utf-8")
    tmp.replace(path)


def save(path: Path, data: object) -> None:
    write_json(path, data, indent=2)


def metadata(path: Path) -> dict | None:
    fp = Path(path).with_suffix(".json")
    if not fp.is_file() or fp.stat().st_size > 1_000_000:
        return None
    try:
        d = json.loads(fp.read_text("utf-8"))
        if d.get("schema") == "SevenReview2" and len(d.get("crops", [])) == 3:
            return d
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None
