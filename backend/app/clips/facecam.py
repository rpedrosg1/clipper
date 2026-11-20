"""M2: where the streamer's camera is in the stream.

Faces come from YuNet (OpenCV Zoo, MIT licence), run on a dozen frames of the moment. The webcam is the face
that keeps its place: characters of the game move around. Its borders are found where the picture stays sharp
on average, because the game changes behind them. Tested on 14 real streamers on 2026-11-19 (docs/MELHORIAS.md).
The result is only a proposal: the user can move and resize it, or draw it when nothing is found.
"""

import statistics
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FRAMES = 12
FRAME_SIZE = (960, 540)
STEADY_SHARE = 0.5  # the face must be in the same place in at least half of the frames
CAMERA_FILLS = 0.15  # a face wider than this share of the picture: the camera is the picture
MIN_EDGE = 2.5  # a border must stand out this much from the rest of the picture to be trusted


@dataclass(frozen=True)
class Box:
    """Relative to the original picture: 0..1."""

    x: float
    y: float
    w: float
    h: float

    def as_dict(self) -> dict:
        return {"x": float(self.x), "y": float(self.y), "w": float(self.w), "h": float(self.h)}  # not numpy: JSON


@dataclass(frozen=True)
class Detection:
    box: Box | None
    kind: str  # overlay | camera_fills | none
    found: int  # frames where the steady face was seen
    total: int


def chosen_box(options: dict | None, streamer_box: dict | None) -> tuple[dict | None, str]:
    """(box, source) a clip uses, without detecting: set in the clip, the streamer's default, then detection.

    source "unknown": nothing chosen and not detected yet.
    """
    options = options or {}
    if options.get("facecam_source") == "clip":
        return options.get("facecam"), "clip"
    if options.get("facecam_source") == "none":
        return None, "none"
    if streamer_box:
        return streamer_box, "streamer"
    if options.get("facecam_auto") is not None:
        return options["facecam_auto"].get("box"), "auto"
    return None, "unknown"


def detection_dict(found: "Detection") -> dict:
    return {"box": found.box.as_dict() if found.box else None, "kind": found.kind, "found": int(found.found),
            "total": int(found.total)}


def _steady_face(faces: list[tuple], width: int, height: int) -> list[tuple]:
    best: list[tuple] = []
    for a in faces:
        group = [b for b in faces if abs(a[1] - b[1]) < 0.06 * width and abs(a[2] - b[2]) < 0.08 * height]
        if len({b[0] for b in group}) > len({b[0] for b in best}):
            best = group
    return best


def _strongest(profile: np.ndarray, lo: int, hi: int, reference: float) -> tuple[int | None, float]:
    if hi - lo < 3:
        return None, 0.0
    i = int(np.argmax(profile[lo:hi]))
    return lo + i, float(profile[lo + i] / (reference + 1e-3))


def _borders(frames: list[np.ndarray], cx: float, cy: float, face: float, width: int, height: int):
    """(left, top, right, bottom) in pixels, or None for each side without a clear border."""
    gray = np.mean([f.astype(np.float32).mean(axis=2) for f in frames], axis=0)
    gx = np.abs(np.diff(gray, axis=1, append=gray[:, -1:]))
    gy = np.abs(np.diff(gray, axis=0, append=gray[-1:, :]))
    x0, x1 = max(0, int(cx - face * 4.5)), min(width, int(cx + face * 4.5))
    y0, y1 = max(0, int(cy - face * 3)), min(height, int(cy + face * 3))
    columns = gx[y0:y1].mean(axis=0)
    rows = gy[:, x0:x1].mean(axis=1)
    col_ref, row_ref = float(np.median(columns[x0:x1])), float(np.median(rows[y0:y1]))
    sides = [
        _strongest(columns, x0, int(cx - face * 0.8), col_ref),
        _strongest(rows, y0, int(cy - face * 0.8), row_ref),
        _strongest(columns, int(cx + face * 0.8), x1, col_ref),
        _strongest(rows, int(cy + face * 0.8), y1, row_ref),
    ]
    out = []
    for index, (position, strength) in enumerate(sides):
        if position is None or strength < MIN_EDGE:
            out.append(None)
        else:
            out.append(position + 1)
    return out


def find_facecam(frames: list[np.ndarray], detect) -> Detection:
    """`detect(frame)` returns faces as (centre x, centre y, width, height) in pixels."""
    if not frames:
        return Detection(None, "none", 0, 0)
    height, width = frames[0].shape[:2]
    faces = [(i, *face) for i, frame in enumerate(frames) for face in detect(frame)]
    steady = _steady_face(faces, width, height)
    seen = len({f[0] for f in steady})
    if seen < len(frames) * STEADY_SHARE:
        return Detection(None, "none", 0, len(frames))
    cx, cy, face = (statistics.median(f[k] for f in steady) for k in (1, 2, 3))
    if face > width * CAMERA_FILLS:
        return Detection(None, "camera_fills", seen, len(frames))
    # first guess: a 16:9 camera around the face, kept inside the picture
    bw = min(width * 0.45, face * 3.4)
    bh = bw * 9 / 16 * 1.15
    gx = max(0.0, min(width - bw, cx - bw / 2))
    gy = max(0.0, min(height - bh, cy - bh * 0.45))
    guess = [gx, gy, gx + bw, gy + bh]
    # a camera in a corner has the edge of the picture as border
    if cx - face * 2.5 <= 0:
        guess[0] = 0
    if cy - face * 2.5 <= 0:
        guess[1] = 0
    if cx + face * 2.5 >= width:
        guess[2] = width
    if cy + face * 2.5 >= height:
        guess[3] = height
    found = _borders(frames, cx, cy, face, width, height)
    left, top, right, bottom = (g if f is None else f for f, g in zip(found, guess))
    box = Box(round(left / width, 4), round(top / height, 4), round((right - left) / width, 4),
              round((bottom - top) / height, 4))
    return Detection(box, "overlay", seen, len(frames))


def read_frames(path: Path, count: int = FRAMES, size: tuple[int, int] = FRAME_SIZE) -> list[np.ndarray]:
    import cv2

    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        return []
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    frames = []
    for i in range(count):
        capture.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * total / count))
        ok, frame = capture.read()
        if ok:
            frames.append(cv2.resize(frame, size))
    capture.release()
    return frames


class FacecamService:
    def __init__(self, model_path: str | Path):
        self._model = Path(model_path)

    @property
    def available(self) -> bool:
        try:
            if not self._model.is_file():
                return False
        except OSError:  # e.g. not readable by the app's user
            return False
        try:
            import cv2  # noqa: F401
        except ImportError:
            return False
        return True

    def detect(self, path: Path) -> Detection:
        import cv2

        frames = read_frames(path)
        if not frames:
            return Detection(None, "none", 0, 0)
        height, width = frames[0].shape[:2]
        detector = cv2.FaceDetectorYN.create(str(self._model), "", (width, height), score_threshold=0.75)

        def faces(frame):
            _, found = detector.detect(frame)
            return [(f[0] + f[2] / 2, f[1] + f[3] / 2, f[2], f[3]) for f in (found if found is not None else [])]

        return find_facecam(frames, faces)
