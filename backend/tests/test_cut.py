"""Cuts on complete sentences (M10): the clip starts and ends where a sentence does, never cutting the peak."""

from app.clips.cut import sentence_cut
from app.clips.subtitles import Word

DUR = 55.0
PEAK = 40.0


def said(*parts):
    """("text", start, end) triples -> words."""
    return [Word(t, s, e) for t, s, e in parts]


def test_no_speech_keeps_the_whole_moment():
    assert sentence_cut([], PEAK, DUR) == (0.0, DUR)


def test_clean_start_and_end_keep_the_whole_moment():
    words = said(("olá", 2.0, 2.4), ("malta.", 2.5, 3.0), ("boa!", 41.0, 41.5))
    assert sentence_cut(words, PEAK, DUR) == (0.0, DUR)


def test_a_sentence_cut_at_the_beginning_is_skipped():
    words = said(("problema.", 0.0, 0.6), ("Então", 1.5, 1.9), ("olha", 2.0, 2.3), ("isto", 2.4, 2.8),
                 ("UAU!", 41.0, 41.5))
    start, end = sentence_cut(words, PEAK, DUR)
    assert 0.6 <= start <= 1.5 and end == DUR


def test_a_lowercase_first_word_is_also_mid_sentence():
    words = said(("me,", 0.8, 1.0), ("don't", 1.1, 1.3), ("do", 1.4, 1.6), ("that.", 1.7, 2.0), ("So", 2.6, 2.8),
                 ("UAU!", 41.0, 41.5))
    assert 2.0 <= sentence_cut(words, PEAK, DUR)[0] <= 2.6


def test_a_long_pause_also_ends_a_sentence():
    words = said(("e", 0.0, 0.2), ("depois", 0.3, 0.7), ("vamos", 2.0, 2.4), ("lá", 2.5, 2.8), ("UAU!", 41.0, 41.5))
    assert 0.7 <= sentence_cut(words, PEAK, DUR)[0] <= 2.0


def test_the_start_moves_at_most_twelve_seconds():
    words = said(("isto", 0.0, 0.3), ("continua", 0.4, 0.9), *[(f"w{i}", 1 + i * 0.5, 1.4 + i * 0.5) for i in range(30)],
                 ("fim.", 16.0, 16.4), ("novo", 16.8, 17.0))
    assert sentence_cut(words, PEAK, DUR)[0] == 0.0


def test_a_sentence_cut_at_the_end_finishes_at_the_last_full_sentence_after_the_peak():
    words = said(("UAU!", 41.0, 41.5), ("não", 46.0, 46.3), ("acredito.", 46.4, 47.0), ("agora", 54.0, 54.5),
                 ("vou", 54.6, 55.0))
    start, end = sentence_cut(words, PEAK, DUR)
    assert start == 0.0 and 47.0 <= end <= 47.5


def test_the_reaction_right_after_the_peak_is_never_cut():
    words = said(("já.", 40.5, 41.0), ("e", 53.0, 53.5), ("depois", 53.6, 55.0))
    assert sentence_cut(words, PEAK, DUR)[1] == DUR  # the only sentence end is less than 3 s after the peak


def test_the_start_stays_at_least_five_seconds_before_the_peak():
    words = said(("a", 0.0, 0.3), ("fim.", 0.4, 0.8), ("outra", 1.5, 1.8), ("coisa", 1.9, 2.2))
    assert sentence_cut(words, peak=6.0, duration=DUR)[0] == 0.0  # moving to 1.5 s would leave only 4.5 s


# ---------------------------------------------------------------- the rendered clip
import shutil
import subprocess
import uuid

import pytest

from app.clips.render import ClipJob, RenderConfig, RenderResult, make_clip
from app.clips.subtitles import Transcript
from app.models import Clip
from tests.test_clip_subtitles import clip_with_subtitles, media  # noqa: F401
from tests.test_gameplay import gameplay_clip, run_worker

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
CFG = RenderConfig(preset="ultrafast")


def eight_seconds(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "color=gray:size=320x180:rate=30:duration=8", "-f", "lavfi", "-i", "sine=duration=8",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                    str(src)], check=True)
    return src


@needs_ffmpeg
def test_first_transcription_cuts_on_sentences_and_moves_the_subtitles(tmp_path):
    words = said(("fim.", 0.0, 0.4), ("Agora", 1.2, 1.6), ("vai", 1.7, 2.0), ("UAU!", 7.0, 7.5))
    result = make_clip(eight_seconds(tmp_path), tmp_path / "c.mp4", CFG, lambda p: Transcript("pt", words),
                       ClipJob(peak_seconds=7.0))
    start, end = result.cut
    assert 0.4 <= start <= 1.2 and end == 8.0
    assert result.duration_seconds == pytest.approx(end - start, abs=0.15)
    assert result.cues[0]["text"].startswith("Agora") and result.cues[0]["start"] == pytest.approx(1.2 - start, abs=0.01)


@needs_ffmpeg
def test_a_chosen_cut_is_rendered_with_the_saved_subtitles(tmp_path):
    def must_not_run(path):
        raise AssertionError("transcribed again")

    job = ClipJob(cues=[{"start": 0.5, "end": 1.0, "text": "olá"}], language="pt", cut=(2.0, 5.0))
    result = make_clip(eight_seconds(tmp_path), tmp_path / "c.mp4", CFG, must_not_run, job)
    assert result.duration_seconds == pytest.approx(3.0, abs=0.15) and result.cut is None


# ---------------------------------------------------------------- worker
def with_cues(session_factory, cid):
    with session_factory() as s:
        s.get(Clip, cid).subtitle_cues = [{"start": 0.0, "end": 1.0, "text": "a"}]
        s.commit()


def test_worker_gives_the_renderer_the_chosen_cut(session_factory, tmp_path):
    with_cues(session_factory, gameplay_clip(session_factory, tmp_path, {"cut_auto": [1.0, 50.0]}))
    assert run_worker(session_factory, tmp_path).cut == (1.0, 50.0)


def test_the_cut_chosen_by_hand_wins(session_factory, tmp_path):
    with_cues(session_factory, gameplay_clip(session_factory, tmp_path, {"cut_auto": [1.0, 50.0], "cut": [3.0, 40.0]}))
    assert run_worker(session_factory, tmp_path).cut == (3.0, 40.0)


def test_transcribing_again_finds_the_automatic_cut_again(session_factory, tmp_path):
    gameplay_clip(session_factory, tmp_path, {"cut_auto": [1.0, 50.0]})
    assert run_worker(session_factory, tmp_path).cut is None


def test_transcribing_again_keeps_a_cut_chosen_by_hand(session_factory, tmp_path):
    gameplay_clip(session_factory, tmp_path, {"cut_auto": [1.0, 50.0], "cut": [3.0, 40.0]})
    assert run_worker(session_factory, tmp_path).cut == (3.0, 40.0)


def test_worker_saves_the_cut_found_on_the_first_transcription(session_factory, tmp_path):
    from tests.test_clip_subtitles import NOW, queued_clip, run as run_async
    from tests.test_clips import fake_render, worker_for

    cid = queued_clip(session_factory, tmp_path)
    ok = fake_render()

    def render(source_path, out, job=None):
        ok(source_path, out)
        return RenderResult(45.0, 1080, 1920, 4, language="pt", cues=[], cut=(2.5, 47.5))

    run_async(worker_for(session_factory, tmp_path, render).tick(NOW))
    with session_factory() as s:
        assert s.get(Clip, cid).template_options["cut_auto"] == [2.5, 47.5]


# ---------------------------------------------------------------- editor
def cut_clip(client, session_factory, media, auto=(1.0, 50.0)):  # noqa: F811
    cid = clip_with_subtitles(client, session_factory, media)  # cues at 0-1 and 1-2 s, 55 s of video
    with session_factory() as s:
        c = s.get(Clip, uuid.UUID(cid))
        c.template_options = {**(c.template_options or {}), "cut_auto": list(auto)}
        c.subtitle_cues = [{"start": 0.0, "end": 1.0, "text": "a"}, {"start": 3.0, "end": 4.0, "text": "b"}]
        s.commit()
    return cid


def test_the_editor_sees_the_cut_and_the_length_of_the_moment(client, session_factory, media):  # noqa: F811
    cid = cut_clip(client, session_factory, media)
    [c] = [x for x in client.get("/api/clips").json() if x["id"] == cid]
    assert c["cut"] is None and c["cut_auto"] == [1.0, 50.0] and c["source_seconds"] == 55


def test_changing_the_start_moves_the_subtitles_with_the_picture(client, session_factory, media):  # noqa: F811
    cid = cut_clip(client, session_factory, media)
    r = client.patch(f"/api/clips/{cid}", json={"cut": [3.0, 50.0]}).json()  # 2 s later than the automatic start
    assert r["cut"] == [3.0, 50.0]
    assert [(x["text"], x["start"]) for x in r["subtitles"]] == [("b", 1.0)]  # "a" was before the new start


def test_going_back_to_the_automatic_cut(client, session_factory, media):  # noqa: F811
    cid = cut_clip(client, session_factory, media)
    client.patch(f"/api/clips/{cid}", json={"cut": [3.0, 50.0]})
    r = client.patch(f"/api/clips/{cid}", json={"cut": None}).json()
    assert r["cut"] is None and r["subtitles"][0]["start"] == 3.0  # back by 2 s


@pytest.mark.parametrize("cut", [[5.0, 4.0], [-1.0, 20.0], [0.0, 56.0], [10.0, 12.0]])
def test_impossible_cuts_are_refused(client, session_factory, media, cut):  # noqa: F811
    assert client.patch(f"/api/clips/{cut_clip(client, session_factory, media)}", json={"cut": cut}).status_code == 422
