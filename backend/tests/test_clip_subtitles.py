"""Clip subtitles and texts: speech recognition is optional, a clip never depends on it."""

import asyncio
import shutil
import subprocess
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.clips.render import RenderConfig, RenderResult, make_clip, render_vertical
from app.clips.subtitles import Cue, Transcript, Word, clean_words, group_cues, subtitle_top
from app.models import Clip
from tests.test_clips import fake_render, make_moment, queued_clip, request_clip, ready_clip, worker_for

NOW = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)
needs_ass = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


def raw(word, start, end, probability=0.9):
    return SimpleNamespace(word=word, start=start, end=end, probability=probability)


def w(text, start, end=None):
    return Word(text, start, start + 0.3 if end is None else end)


# ------------------------------------------------------------------ words -> cues
def test_unreliable_and_empty_words_are_dropped():
    words = clean_words([raw(" olá", 0, .3), raw(" talvez", .3, .6, 0.2), raw(" ¤¤¤", .6, .9), raw(" ...", .9, 1),
                         raw(" mundo!", 1, 1.3)])
    assert [x.text for x in words] == ["olá", "mundo!"]


def test_cues_are_short_and_follow_the_speech():
    cues = group_cues([w(t, i * 0.3) for i, t in enumerate("um dois três quatro cinco seis".split())], max_words=4)
    assert [c.text for c in cues] == ["um dois três quatro", "cinco seis"]
    assert cues[0].start == 0 and cues[0].end == pytest.approx(cues[1].start)


def test_a_pause_starts_a_new_cue_and_long_lines_are_split():
    cues = group_cues([w("antes", 0), w("depois", 5)])
    assert [c.text for c in cues] == ["antes", "depois"] and cues[0].end == pytest.approx(0.3)
    long = group_cues([w("extraordinariamente", 0), w("desproporcionadamente", .3)], max_chars=24)
    assert len(long) == 2


def test_subtitles_go_just_below_the_picture_and_stay_clear_of_the_app_buttons():
    assert subtitle_top(1920, 1080) == 1264 + 70  # 16:9 picture ends at y=1264
    assert subtitle_top(1080, 1920) == 1920 - 480  # picture fills the screen


# ---------------------------------------------------------------- whole clip
def source(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=gray:size=320x180:rate=30:duration=2", "-f", "lavfi", "-i", "sine=duration=2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    str(src)], check=True)
    return src


def bright_pixels(path):
    """White-ish pixels in the band where subtitles go, at 1 s."""
    data = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", str(path), "-frames:v",
                           "1", "-vf", "crop=1080:200:0:1320", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                          check=True, capture_output=True).stdout
    return sum(v > 230 for v in data)


CFG = RenderConfig(preset="ultrafast")


@needs_ass
def test_clip_has_the_speech_burned_in_and_reports_it(tmp_path):
    transcribe = lambda path: Transcript("pt", [w("olá", 0.2, 1.8), w("mundo", 0.4, 1.8)])
    out = tmp_path / "with.mp4"
    result = make_clip(source(tmp_path), out, CFG, transcribe)
    plain = tmp_path / "plain.mp4"
    render_vertical(tmp_path / "src.mp4", plain, CFG)
    assert bright_pixels(out) > bright_pixels(plain) + 200
    assert result.language == "pt" and result.cues == [{"start": 0.2, "end": 1.8, "text": "olá mundo"}]
    assert result.subtitle_error is None
    assert sorted(p.name for p in tmp_path.iterdir()) == ["plain.mp4", "src.mp4", "with.mp4"]  # no .ass left


@needs_ass
def test_clip_is_still_made_when_speech_recognition_fails(tmp_path):
    def broken(path):
        raise RuntimeError("no model")

    out = tmp_path / "c.mp4"
    result = make_clip(source(tmp_path), out, CFG, broken)
    assert out.is_file() and result.cues is None and "no model" in result.subtitle_error


def test_clip_without_speech_recognition_configured_has_no_subtitles(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    result = make_clip(source(tmp_path), tmp_path / "c.mp4", CFG, None)
    assert result.cues is None and result.subtitle_error is None


# ------------------------------------------------------------- worker and api
def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def media(settings):
    from pathlib import Path

    return Path(settings.media_dir)


def test_worker_keeps_language_and_text_of_the_subtitles(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    ok = fake_render()

    def render(source_path, out, job=None):
        ok(source_path, out)
        return RenderResult(55.0, 1080, 1920, 4, language="pt", cues=[{"start": 0, "end": 1, "text": "olá"}])

    run(worker_for(session_factory, tmp_path, render).tick(NOW))
    with session_factory() as s:
        c = s.get(Clip, cid)
        assert c.subtitle_language == "pt" and c.subtitle_cues[0]["text"] == "olá"


def test_api_shows_the_transcript(client, session_factory, media):
    moment = make_moment(session_factory, media)
    request_clip(client, moment)
    ok = fake_render()

    def render(source_path, out, job=None):
        ok(source_path, out)
        return RenderResult(55.0, 1080, 1920, 4, language="en", subtitle_error=None,
                            cues=[{"start": 0, "end": 1, "text": "hello"}, {"start": 1, "end": 2, "text": "there"}])

    run(worker_for(session_factory, media, render).tick(NOW))
    c = client.get("/api/clips").json()[0]
    assert c["subtitle_language"] == "en" and c["transcript"] == "hello there" and c["subtitle_error"] is None


def test_title_caption_and_hashtags_can_be_edited_without_touching_the_review(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    client.patch(f"/api/clips/{cid}", json={"status": "APPROVED"})
    r = client.patch(f"/api/clips/{cid}", json={"title": "Que susto", "caption": "Olha isto", "hashtags": "#gta #clip"})
    assert r.status_code == 200
    c = r.json()
    assert (c["title"], c["caption"], c["hashtags"], c["status"]) == ("Que susto", "Olha isto", "#gta #clip", "APPROVED")
    assert client.patch(f"/api/clips/{cid}", json={"title": "x" * 101}).status_code == 422


def test_texts_can_be_edited_before_the_clip_is_ready(client, session_factory, media):
    cid = request_clip(client, make_moment(session_factory, media)).json()["id"]
    assert client.patch(f"/api/clips/{cid}", json={"title": "Depois"}).status_code == 200


def test_a_clip_can_be_made_again_and_goes_back_to_review(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    client.patch(f"/api/clips/{cid}", json={"status": "APPROVED", "title": "Fica"})
    r = client.post(f"/api/clips/{cid}/render")
    assert r.status_code == 200 and r.json()["status"] == "DETECTED"
    assert r.json()["has_video"] is True and r.json()["title"] == "Fica"  # the old video stays until replaced
    assert client.post(f"/api/clips/{cid}/render").status_code == 409  # already queued
    run(worker_for(session_factory, media, fake_render()).tick(NOW))
    c = client.get("/api/clips").json()[0]
    assert c["status"] == "READY_FOR_REVIEW" and c["reviewed_at"] is None


def test_speech_recognition_turns_off_library_telemetry_before_loading(monkeypatch, tmp_path):
    import sys

    from app.clips.subtitles import WhisperTranscriber

    calls = []
    onnx = SimpleNamespace(disable_telemetry_events=lambda: calls.append("telemetry off"))

    class Model:
        def __init__(self, *a, **kw):
            calls.append("model loaded")

    monkeypatch.setitem(sys.modules, "onnxruntime", onnx)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    WhisperTranscriber(download_root=tmp_path)._load()
    assert calls == ["telemetry off", "model loaded"]


# --------------------------------------------- better cues, title on the video, editing
def words(text, step=0.3):
    return [w(t, i * step) for i, t in enumerate(text.split())]


def test_cues_end_with_the_sentence_and_lose_trailing_commas():
    texts = [c.text for c in group_cues(words("me, don't talk like that. Who do you work for?"))]
    assert texts == ["me, don't talk like", "that.", "Who do you work", "for?"]
    assert [c.text for c in group_cues(words("olha para isto, vamos lá"))] == ["olha para isto", "vamos lá"]
    assert [c.text for c in group_cues(words("caras,"))] == ["caras"]


def test_title_sits_above_the_picture_for_the_whole_clip():
    from app.clips.subtitles import title_bottom

    assert title_bottom(1920, 1080) == 656 - 70  # 16:9 picture starts at y=656
    assert title_bottom(1080, 1920) == 420  # picture fills the screen: stay below the app's top bar


def job_for(title=None, cues=None, language=None):
    from app.clips.render import ClipJob

    return ClipJob(title=title, cues=cues, language=language)


def top_bright(path):
    data = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", str(path), "-frames:v",
                           "1", "-vf", "crop=1080:260:0:340", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                          check=True, capture_output=True).stdout
    return sum(v > 230 for v in data)


@needs_ass
def test_title_is_burned_in_the_top_part(tmp_path):
    src = source(tmp_path)
    plain, titled = tmp_path / "p.mp4", tmp_path / "t.mp4"
    render_vertical(src, plain, CFG)
    make_clip(src, titled, CFG, None, job_for(title="Que susto"))
    assert top_bright(titled) > top_bright(plain) + 200


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_saved_subtitles_are_reused_instead_of_transcribing_again(tmp_path):
    def must_not_run(path):
        raise AssertionError("transcribed again")

    result = make_clip(source(tmp_path), tmp_path / "c.mp4", CFG, must_not_run, job_for(cues=[], language="pt"))
    assert result.cues == [] and result.language == "pt" and result.subtitle_error is None


def test_worker_gives_the_renderer_the_title_and_the_edited_subtitles(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    cues = [{"start": 0, "end": 1, "text": "editado"}]
    with session_factory() as s:
        c = s.get(Clip, cid)
        c.title, c.subtitle_cues, c.subtitle_language = "Que susto", cues, "pt"
        s.commit()
    jobs = []
    ok = fake_render()

    def render(source_path, out, job=None):
        jobs.append(job)
        return ok(source_path, out, job)

    run(worker_for(session_factory, tmp_path, render).tick(NOW))
    assert (jobs[0].title, jobs[0].cues, jobs[0].language) == ("Que susto", cues, "pt")


def clip_with_subtitles(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    with session_factory() as s:
        c = s.get(Clip, __import__("uuid").UUID(cid))
        c.subtitle_cues = [{"start": 0.0, "end": 1.0, "text": "ola"}, {"start": 1.0, "end": 2.0, "text": "lixo"}]
        c.subtitle_language = "pt"
        s.commit()
    return cid


def test_subtitles_can_be_corrected_and_emptied_lines_disappear(client, session_factory, media):
    cid = clip_with_subtitles(client, session_factory, media)
    assert client.get("/api/clips").json()[0]["subtitles"][0]["text"] == "ola"
    r = client.patch(f"/api/clips/{cid}", json={"subtitles": [{"start": 0, "end": 1, "text": " Olá! "},
                                                              {"start": 1, "end": 2, "text": "  "}]})
    assert r.status_code == 200
    assert r.json()["subtitles"] == [{"start": 0.0, "end": 1.0, "text": "Olá!", "styles": []}] and r.json()["transcript"] == "Olá!"


@pytest.mark.parametrize("cue", [{"start": 2, "end": 1, "text": "x"}, {"start": -1, "end": 1, "text": "x"},
                                 {"start": 0, "end": 1, "text": "x" * 121}])
def test_invalid_subtitles_are_refused(client, session_factory, media, cue):
    cid = clip_with_subtitles(client, session_factory, media)
    assert client.patch(f"/api/clips/{cid}", json={"subtitles": [cue]}).status_code == 422


def test_making_a_clip_again_keeps_the_subtitles_unless_asked_to_transcribe(client, session_factory, media):
    cid = clip_with_subtitles(client, session_factory, media)
    assert len(client.post(f"/api/clips/{cid}/render").json()["subtitles"]) == 2
    run(worker_for(session_factory, media, lambda s, o, job=None: fake_render()(s, o)).tick(NOW))
    with session_factory() as s:  # the fake renderer returns none: the real one returns what it was given
        c = s.scalars(__import__("sqlalchemy").select(Clip)).one()
        c.subtitle_cues = [{"start": 0.0, "end": 1.0, "text": "ola"}]
        s.commit()
    r = client.post(f"/api/clips/{cid}/render", json={"retranscribe": True})
    assert r.status_code == 200 and r.json()["subtitles"] is None


# ------------------------------------------------- words without duration (seen in real transcriptions)
ZERO_LENGTH = [{"start": 9.27, "end": 9.27, "text": "está"}, {"start": 9.5, "end": 11.0, "text": "Posso usar"}]


def test_a_word_without_duration_still_gets_time_on_screen():
    cues = group_cues([Word("está.", 9.27, 9.27), Word("Posso", 9.5, 10.0)])
    assert cues[0].start == 9.27 and cues[0].end == 9.5  # as long as possible without covering the next one
    last = group_cues([Word("fim", 3.0, 3.0)])[0]
    assert last.end == pytest.approx(3.5)


def test_saved_subtitles_without_duration_do_not_break_the_clip_list(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    with session_factory() as s:
        s.get(Clip, __import__("uuid").UUID(cid)).subtitle_cues = ZERO_LENGTH
        s.commit()
    r = client.get("/api/clips")
    assert r.status_code == 200
    cues = r.json()[0]["subtitles"]
    assert cues[0]["end"] == 9.5
    assert client.patch(f"/api/clips/{cid}", json={"subtitles": cues}).status_code == 200  # the page sends them back


def test_generating_again_repairs_saved_subtitles_without_duration(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    with session_factory() as s:
        s.get(Clip, cid).subtitle_cues = ZERO_LENGTH
        s.commit()
    jobs = []
    ok = fake_render()

    def render(source_path, out, job=None):
        jobs.append(job)
        return ok(source_path, out)

    run(worker_for(session_factory, tmp_path, render).tick(NOW))
    assert jobs[0].cues[0]["end"] == 9.5


# ------------------------------------------------- fine-tuning subtitles by hand
def cue(start, end, text="x"):
    return {"start": start, "end": end, "text": text}


def save_cues(client, cid, cues):
    return client.patch(f"/api/clips/{cid}", json={"subtitles": cues})


def test_added_subtitles_are_put_in_time_order(client, session_factory, media):
    cid = clip_with_subtitles(client, session_factory, media)
    r = save_cues(client, cid, [cue(5, 6, "depois"), cue(0, 1, "antes"), cue(2, 3, "nova")])
    assert r.status_code == 200 and [c["text"] for c in r.json()["subtitles"]] == ["antes", "nova", "depois"]


def test_subtitles_can_be_added_to_a_clip_that_had_none_and_clear_the_old_failure(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    with session_factory() as s:
        s.get(Clip, __import__("uuid").UUID(cid)).subtitle_error = "no model"
        s.commit()
    c = save_cues(client, cid, [cue(1, 2, "à mão")]).json()
    assert c["transcript"] == "à mão" and c["subtitle_error"] is None


def test_a_subtitle_ends_when_the_next_one_starts(client, session_factory, media):
    cid = clip_with_subtitles(client, session_factory, media)
    cues = save_cues(client, cid, [cue(0, 3), cue(2, 4)]).json()["subtitles"]
    assert cues[0]["end"] == 2 and cues[1] == {**cue(2, 4), "styles": []}


def test_subtitles_stay_inside_the_clip(client, session_factory, media):
    cid = clip_with_subtitles(client, session_factory, media)  # 55 s
    assert save_cues(client, cid, [cue(54, 70)]).json()["subtitles"][0]["end"] == 55
    r = save_cues(client, cid, [cue(55, 56)])
    assert r.status_code == 422 and "depois do fim" in r.json()["detail"]


def test_two_subtitles_cannot_start_at_the_same_time(client, session_factory, media):
    cid = clip_with_subtitles(client, session_factory, media)
    r = save_cues(client, cid, [cue(1, 2, "a"), cue(1, 3, "b")])
    assert r.status_code == 422 and "mesmo tempo" in r.json()["detail"]


# ------------------------------------------------- blurred background, adjustable per clip
def split_source(tmp_path):
    src = tmp_path / "split.mp4"  # left half red, right half blue
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=red:size=320x180:rate=30:duration=1", "-f", "lavfi", "-i",
                    "color=blue:size=320x180:rate=30:duration=1", "-filter_complex", "[0][1]hstack",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(src)], check=True)
    return src


def rgb_at(path, x, y):
    raw_frame = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-frames:v", "1",
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], check=True, capture_output=True).stdout
    i = (y * 1080 + x) * 3
    return tuple(raw_frame[i:i + 3])


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")


@needs_ffmpeg
def test_stronger_blur_mixes_the_background_more(tmp_path):
    src = split_source(tmp_path)
    soft, strong = tmp_path / "soft.mp4", tmp_path / "strong.mp4"
    make_clip(src, soft, CFG, None, job_for_background(blur=4, dim=0))
    make_clip(src, strong, CFG, None, job_for_background(blur=40, dim=0))
    assert rgb_at(strong, 440, 200)[2] > rgb_at(soft, 440, 200)[2] + 30


@needs_ffmpeg
def test_darker_background_leaves_the_picture_alone(tmp_path):
    src = split_source(tmp_path)
    light, dark = tmp_path / "light.mp4", tmp_path / "dark.mp4"
    make_clip(src, light, CFG, None, job_for_background(blur=12, dim=0))
    make_clip(src, dark, CFG, None, job_for_background(blur=12, dim=60))
    assert sum(rgb_at(dark, 100, 200)) < sum(rgb_at(light, 100, 200)) - 60
    assert rgb_at(dark, 100, 960)[0] > 180  # the picture itself keeps its colour


def job_for_background(blur, dim):
    from app.clips.render import ClipJob

    return ClipJob(background_blur=blur, background_dim=dim)


def test_worker_gives_the_renderer_the_background_of_the_clip(session_factory, tmp_path):
    cid = queued_clip(session_factory, tmp_path)
    with session_factory() as s:
        c = s.get(Clip, cid)
        c.background_blur, c.background_dim = 30, 40
        s.commit()
    jobs = []
    ok = fake_render()

    def render(source_path, out, job=None):
        jobs.append(job)
        return ok(source_path, out)

    run(worker_for(session_factory, tmp_path, render).tick(NOW))
    assert (jobs[0].background_blur, jobs[0].background_dim) == (30, 40)


def test_background_starts_with_the_defaults_and_can_be_changed(client, session_factory, media):
    cid = ready_clip(client, session_factory, media)
    c = client.get("/api/clips").json()[0]
    assert (c["background_blur"], c["background_dim"]) == (12, 8)
    c = client.patch(f"/api/clips/{cid}", json={"background_blur": 25, "background_dim": 40}).json()
    assert (c["background_blur"], c["background_dim"]) == (25, 40)


@pytest.mark.parametrize("body", [{"background_blur": 3}, {"background_blur": 41}, {"background_dim": -1},
                                  {"background_dim": 71}])
def test_background_values_have_limits(client, session_factory, media, body):
    cid = ready_clip(client, session_factory, media)
    assert client.patch(f"/api/clips/{cid}", json=body).status_code == 422


@needs_ffmpeg
def test_background_preview_is_an_image_of_the_moment(client, session_factory, media, tmp_path):
    from app.models import DetectedEvent

    cid = ready_clip(client, session_factory, media)
    with session_factory() as s:
        event = s.scalars(__import__("sqlalchemy").select(DetectedEvent)).one()
        shutil.copy(split_source(tmp_path), event.footage_path)
    r = client.get(f"/api/clips/{cid}/background-preview?blur=20&dim=30&at=0.2")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    assert client.get(f"/api/clips/{cid}/background-preview?blur=99").status_code == 422


def test_background_preview_without_the_moment_video(client, session_factory, media):
    from app.models import DetectedEvent

    cid = ready_clip(client, session_factory, media)
    with session_factory() as s:
        s.scalars(__import__("sqlalchemy").select(DetectedEvent)).one().footage_path = None
        s.commit()
    assert client.get(f"/api/clips/{cid}/background-preview").status_code == 404
