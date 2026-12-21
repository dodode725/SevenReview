"""Open standalone media and PlayLow sources with their saved review state."""

import json
from dataclasses import dataclass
from pathlib import Path

from sevenreview.analysis.stairs import FINGERS
from sevenreview.core.storage import metadata, state_path
from sevenreview.playback.direct_review import DirectMovie
from sevenreview.playback.movie import Movie
from sevenreview.recording.mixdown import input_events


@dataclass
class ReviewSession:
    movie: Movie | DirectMovie
    settings_path: Path
    data: dict
    metadata: dict | None
    direct: bool


def load_review(root: Path, path: str | Path, direct: dict | None = None) -> ReviewSession:
    p = Path(path)
    if direct is None and p.name.lower() == "game.mp4" and p.with_name("session.json").is_file():
        try:
            meta = json.loads(p.with_name("session.json").read_text("utf8"))
            if (
                meta.get("schema") == "SevenReview2"
                and meta.get("settings", {}).get("play_low")
                and (not meta["settings"].get("camera") or p.with_name("camera.mp4").exists())
                and (not meta.get("log") or Path(meta["log"]).name == meta["log"])
            ):
                direct = meta
                path = p.parent
        except (OSError, ValueError, AttributeError, TypeError):
            pass
    if direct:
        m = DirectMovie(path, direct)
        session = dict(direct, crops=m.crops())
    else:
        m = Movie(path)
        session = metadata(m.path)
    try:
        return _restore(root, m, session, bool(direct))
    except Exception:
        m.close()
        raise


def _restore(
    root: Path, m: Movie | DirectMovie, session: dict | None, direct: bool
) -> ReviewSession:
    fp = state_path(root, m.path, session)
    d = dict(
        events=[],
        usb=[],
        points=[],
        cam=0,
        game=0,
        crops=m.crops(),
        rotate=False,
        boxes={},
        fingers=FINGERS.copy(),
        a=0,
        b=m.end,
        i=0,
        loop=False,
    )
    if session:
        crops = session["crops"]
        if all(
            len(b) == 4
            and min(b) >= 0
            and b[2] * b[3] > 0
            and b[0] + b[2] <= m.w
            and b[1] + b[3] <= m.h
            for b in crops
        ):
            d.update(crops=crops, rotate=False)
        try:
            events = input_events(m.path.parent, session)
        except (ValueError, KeyError, OSError):
            events = []
        if events:
            d.update(usb=events, points=[[0, 0]], logname=session["log"])
        if session.get("auto_notes"):
            d["auto_notes"] = session["auto_notes"]
    if fp.exists():
        d.update(json.loads(fp.read_text("utf-8")))
    cache = fp.with_suffix(".lane.json")
    if "auto_notes" not in d and cache.exists():
        d["auto_notes"] = json.loads(cache.read_text("utf8"))
    m.frame(d["i"])
    return ReviewSession(m, fp, d, session, direct)
