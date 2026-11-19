"""First title and hashtags of a clip, taken only from what is known: streamer, game and the words said."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.clips.render import ClipJob, RenderResult, make_clip
from app.clips.subtitles import Transcript, Word
from app.clips.suggestions import suggest_hashtags, suggest_title
from app.models import Clip, DetectedEvent
from tests.test_clip_subtitles import CFG, needs_ass, source
from tests.test_clips import fake_render, queued_clip, worker_for

NOW = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)


def cue(start, text):
    return {"start": start, "end": start + 1, "text": text}


# -------------------------------------------------------------------- title
def test_title_is_the_strongest_sentence_said_just_before_the_peak():
    cues = [cue(5, "isto é muito calmo."), cue(30, "vamos andando por aqui."), cue(36, "Ele fugiu de mim!"), cue(50, "Que dia tão longo!")]
    assert suggest_title(cues, peak_seconds=40, streamer="ana", category="GTA") == "Ele fugiu de mim!"


def test_title_joins_the_pieces_of_a_sentence():
    cues = [cue(35, "não acredito"), cue(36, "que ele fez"), cue(37, "isto agora!")]
    assert suggest_title(cues, 40, "ana", None) == "Não acredito que ele fez isto agora!"


def test_title_avoids_swear_words_and_tiny_or_huge_sentences():
    cues = [cue(36, "Que merda foi esta!"), cue(37, "Ei!"), cue(38, "palavra " * 12 + "fim!"), cue(39, "Olha o carro dele.")]
    assert suggest_title(cues, 40, "ana", None) == "Olha o carro dele."


@pytest.mark.parametrize("category, expected", [("Jogo Bom", "ana em Jogo Bom"), (None, "Momento de ana")])
def test_title_falls_back_to_who_and_what_when_nothing_useful_was_said(category, expected):
    assert suggest_title([cue(2, "muito longe do pico, sem nada.")], 40, "ana", category) == expected


# ----------------------------------------------------------------- hashtags
def test_hashtags_have_streamer_game_and_words_repeated_in_the_clip():
    cues = [cue(1, "a polícia chegou"), cue(2, "foge da polícia"), cue(3, "carro novo"), cue(4, "the police")]
    assert suggest_hashtags("RicFazeres", "Grand Theft Auto VI", cues) == "#ricfazeres #GTA6 #GTAVI #policia"


def test_hashtags_skip_common_words_swearing_and_the_names_already_used():
    cues = [cue(1, "porque porque porque"), cue(2, "merda merda"), cue(3, "ricfazeres ricfazeres")]
    assert suggest_hashtags("ricfazeres", None, cues) == "#ricfazeres"


def test_hashtags_are_limited():
    words = ["alfa", "bravo", "charlie", "delta", "echos", "foxtrot"]
    cues = [cue(i, f"{w} {w}") for i, w in enumerate(words)]
    assert len(suggest_hashtags("ana", "Jogo", cues).split()) == 5


# ------------------------------------------------------------- the clip flow
JOB = dict(streamer="ana", category="Jogo Bom", peak_seconds=1.0)


@needs_ass
def test_first_generation_suggests_title_and_hashtags(tmp_path):
    words = [Word("Olha", 0.2, 0.4), Word("o", 0.4, 0.5), Word("carro!", 0.5, 0.8)]
    result = make_clip(source(tmp_path), tmp_path / "c.mp4", CFG, lambda p: Transcript("pt", words), ClipJob(**JOB))
    assert result.title == "Olha o carro!" and result.hashtags == "#ana #JogoBom"


@needs_ass
def test_a_title_written_by_the_user_is_kept(tmp_path):
    job = ClipJob(title="Meu", **JOB)
    result = make_clip(source(tmp_path), tmp_path / "c.mp4", CFG, lambda p: Transcript("pt", []), job)
    assert result.title is None and result.hashtags == "#ana #JogoBom"


@needs_ass
def test_generating_again_with_saved_subtitles_suggests_nothing(tmp_path):
    job = ClipJob(cues=[{"start": 0.1, "end": 1.0, "text": "Olha o carro!"}], **JOB)
    result = make_clip(source(tmp_path), tmp_path / "c.mp4", CFG, None, job)
    assert result.title is None and result.hashtags is None


def run_with(session_factory, tmp_path, result_kw, **clip_fields):
    cid = queued_clip(session_factory, tmp_path)
    with session_factory() as s:
        c = s.get(Clip, cid)
        for k, v in clip_fields.items():
            setattr(c, k, v)
        s.commit()
    jobs = []
    ok = fake_render()

    def render(path, out, job=None):
        jobs.append(job)
        ok(path, out)
        return RenderResult(55.0, 1080, 1920, 4, **result_kw)

    asyncio.run(worker_for(session_factory, tmp_path, render).tick(NOW))
    with session_factory() as s:
        return s.get(Clip, cid), jobs[0]


def test_worker_tells_the_renderer_about_the_moment(session_factory, tmp_path):
    _, job = run_with(session_factory, tmp_path, {})
    assert job.streamer == "ana" and job.category == "Grand Theft Auto VI" and job.peak_seconds == 40


def test_worker_stores_suggestions_only_in_empty_fields(session_factory, tmp_path):
    new = dict(title="Sugerido", hashtags="#sugerido")
    clip, _ = run_with(session_factory, tmp_path, new)
    assert (clip.title, clip.hashtags) == ("Sugerido", "#sugerido")


def test_worker_never_replaces_what_the_user_wrote(session_factory, tmp_path):
    clip, _ = run_with(session_factory, tmp_path, dict(title="Sugerido", hashtags="#sugerido"), title="Meu", hashtags="#meu")
    assert (clip.title, clip.hashtags) == ("Meu", "#meu")
