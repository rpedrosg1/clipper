"""M2: where the streamer's camera is in the stream, found automatically and corrected by hand."""

import shutil
import subprocess
import uuid
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select

from app.clips.facecam import Detection, find_facecam
from app.models import Clip, DetectedEvent, Streamer
from tests.test_clip_subtitles import media, source  # noqa: F401
from tests.test_clips import ready_clip

W, H = 960, 540
CAM = (48, 54, 240, 162)  # x, y, w, h in pixels: a webcam in the top-left corner


def frames_with_camera(n=12, cam=CAM, seed=3):
    """Game footage changes every frame; the webcam keeps its place (a person in front of a wall)."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        frame = rng.integers(0, 256, (H, W, 3), dtype=np.uint8)
        x, y, w, h = cam
        frame[y:y + h, x:x + w] = 205
        out.append(frame)
    return out


def face_at(cx, cy, size=40):
    return lambda frame: [(cx, cy, size, size)]


def close(box, expected, tolerance=0.02):
    x, y, w, h = expected
    want = (x / W, y / H, w / W, h / H)
    return all(abs(a - b) <= tolerance for a, b in zip((box.x, box.y, box.w, box.h), want))


def test_the_borders_of_a_steady_webcam_are_found():
    found = find_facecam(frames_with_camera(), face_at(150, 120))
    assert found.kind == "overlay" and found.found == 12 and found.total == 12
    assert close(found.box, CAM)


def test_faces_that_move_around_are_the_game_not_the_webcam():
    rng = np.random.default_rng(1)
    jumping = lambda frame: [(float(rng.integers(100, 860)), float(rng.integers(100, 440)), 40, 40)]
    assert find_facecam(frames_with_camera(cam=(0, 0, 0, 0)), jumping) == Detection(None, "none", 0, 12)


def test_a_face_seen_in_few_frames_is_not_enough():
    calls = iter(range(100))
    sometimes = lambda frame: [(150, 120, 40, 40)] if next(calls) % 4 == 0 else []
    assert find_facecam(frames_with_camera(), sometimes).box is None


def test_a_camera_that_fills_the_picture_is_reported_as_such():
    found = find_facecam(frames_with_camera(cam=(0, 0, 0, 0)), face_at(480, 270, size=280))
    assert found.kind == "camera_fills" and found.box is None


def test_without_clear_borders_the_box_is_estimated_around_the_face():
    found = find_facecam(frames_with_camera(cam=(0, 0, 0, 0)), face_at(500, 300))
    b = found.box
    assert found.kind == "overlay" and b.x < 500 / W < b.x + b.w and b.y < 300 / H < b.y + b.h
    assert 0.08 < b.w < 0.3


# ---------------------------------------------------------------------- api
BOX = {"x": 0.05, "y": 0.1, "w": 0.25, "h": 0.3}
AUTO = {"x": 0.7, "y": 0.05, "w": 0.2, "h": 0.25}


class FakeFacecam:
    available = True

    def __init__(self):
        self.calls = 0

    def detect(self, path):
        from app.clips.facecam import Box

        self.calls += 1
        return Detection(Box(**AUTO), "overlay", 11, 12)


@pytest.fixture
def cam_client(client, app):
    app.state.facecam = FakeFacecam()
    return client


def test_the_detected_facecam_is_proposed_and_remembered(cam_client, app, session_factory, media):  # noqa: F811
    cid = ready_clip(cam_client, session_factory, media)
    r = cam_client.get(f"/api/clips/{cid}/facecam").json()
    assert r["box"] == AUTO and r["source"] == "auto" and r["detection"] == {"kind": "overlay", "found": 11, "total": 12}
    cam_client.get(f"/api/clips/{cid}/facecam")
    assert app.state.facecam.calls == 1  # detected once per clip


def test_a_box_adjusted_by_hand_wins_and_can_go_back_to_automatic(cam_client, session_factory, media):  # noqa: F811
    cid = ready_clip(cam_client, session_factory, media)
    r = cam_client.put(f"/api/clips/{cid}/facecam", json={"box": BOX}).json()
    assert r["box"] == BOX and r["source"] == "clip"
    assert cam_client.get(f"/api/clips/{cid}/facecam").json()["source"] == "clip"
    r = cam_client.put(f"/api/clips/{cid}/facecam", json={"box": None}).json()
    assert r["box"] is None and r["source"] == "none"  # "this clip has no facecam"
    r = cam_client.delete(f"/api/clips/{cid}/facecam").json()
    assert r["box"] == AUTO and r["source"] == "auto"


def test_the_streamer_default_comes_before_the_detection(cam_client, app, session_factory, media):  # noqa: F811
    cid = ready_clip(cam_client, session_factory, media)
    sid = cam_client.get("/api/clips").json()[0]["streamer_id"]
    assert cam_client.put(f"/api/streamers/{sid}/facecam", json={"box": BOX}).status_code == 200
    r = cam_client.get(f"/api/clips/{cid}/facecam").json()
    assert r["box"] == BOX and r["source"] == "streamer" and app.state.facecam.calls == 0
    with session_factory() as s:
        assert s.get(Streamer, uuid.UUID(sid)).facecam_box == BOX


def test_detecting_again_replaces_the_box_of_the_clip(cam_client, app, session_factory, media):  # noqa: F811
    cid = ready_clip(cam_client, session_factory, media)
    cam_client.put(f"/api/clips/{cid}/facecam", json={"box": BOX})
    r = cam_client.post(f"/api/clips/{cid}/facecam/detect").json()
    assert r["box"] == AUTO and r["source"] == "auto" and app.state.facecam.calls == 1


@pytest.mark.parametrize("box", [{"x": -0.1, "y": 0, "w": 0.2, "h": 0.2}, {"x": 0.9, "y": 0, "w": 0.2, "h": 0.2},
                                 {"x": 0, "y": 0, "w": 0.01, "h": 0.2}])
def test_boxes_must_be_inside_the_picture(cam_client, session_factory, media, box):  # noqa: F811
    cid = ready_clip(cam_client, session_factory, media)
    assert cam_client.put(f"/api/clips/{cid}/facecam", json={"box": box}).status_code == 422


def test_without_the_detection_model_the_user_can_still_draw_the_box(client, app, session_factory, media):  # noqa: F811
    class Missing:
        available = False

    app.state.facecam = Missing()
    cid = ready_clip(client, session_factory, media)
    r = client.get(f"/api/clips/{cid}/facecam").json()
    assert r["box"] is None and r["source"] == "unavailable"
    assert client.put(f"/api/clips/{cid}/facecam", json={"box": BOX}).json()["source"] == "clip"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_a_frame_of_the_original_video_to_draw_on(cam_client, session_factory, media, tmp_path):  # noqa: F811
    cid = ready_clip(cam_client, session_factory, media)
    with session_factory() as s:
        shutil.copy(source(tmp_path), s.scalars(select(DetectedEvent)).one().footage_path)
    r = cam_client.get(f"/api/clips/{cid}/source-frame?at=0.5")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"


MODEL = Path("/srv/models/face_detection_yunet_2023mar.onnx")


@pytest.mark.skipif(not MODEL.is_file() or not shutil.which("ffmpeg"), reason="detection model not installed")
def test_the_real_detector_finds_a_drawn_face_box_or_nothing(tmp_path):
    from app.clips.facecam import FacecamService

    src = tmp_path / "plain.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(src)], check=True)
    assert FacecamService(MODEL).detect(src).kind in {"none", "overlay"}
