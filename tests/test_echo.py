import asyncio
import shutil
import subprocess

import pytest

from saras.speech.echo import EchoCall, Latency, format_utterance
from saras.speech.fake import FakeSpeechService, tone
from saras.speech.local import LocalSpeechService
from saras.speech.types import Utterance
from saras.speech.vad import VadSegmenter
from saras.types import JoinMode
from tests.conftest import MEET


def chunks(pcm: bytes) -> list[bytes]:
    return [pcm[i : i + 3200] for i in range(0, len(pcm), 3200)]


def quiet(ms: int) -> bytes:
    return bytes(32 * ms)


SCRIPT = chunks(tone(1000) + quiet(900) + tone(1000) + quiet(900) + tone(1200) + quiet(1200))


async def test_echo_call_prints_speakers_and_repeats_the_previous_sentence(fake, make_adapter):
    fake.audio_script = SCRIPT
    a = await make_adapter()
    speech = FakeSpeechService(["We shipped the login fix.", "Saras, repeat that", ""], sentence_ms=200)
    out = []
    call = EchoCall(a, speech, a.settings, echo=out.append, caption_wait=0.05)
    run = asyncio.create_task(call.run(MEET, JoinMode.SIGNED_IN))
    await asyncio.wait_for(call.session.joined.wait(), 5)
    # captions say Bob spoke first, Ada second (times are the audio's times)
    fake.add_caption("Bob", "we shipped", 0, 1200)
    fake.add_caption("Ada", "saras repeat", 1900, 1300)
    for _ in range(200):
        await asyncio.sleep(0.05)
        if len(call.utterances) >= 2 and fake.output_pcm():
            break
    await asyncio.sleep(0.3)
    await call.session.close("test over")
    await asyncio.wait_for(run, 5)

    assert [u.text for u in call.utterances][:2] == ["We shipped the login fix.", "Saras, repeat that"]
    assert [u.speaker for u in call.utterances][:2] == ["Bob", "Ada"]
    assert out[0] == "Bob: We shipped the login fix." and out[1] == "Ada: Saras, repeat that"
    assert "Saras, repeat that" not in speech.spoken  # repeats the previous sentence, not the command
    assert speech.spoken == ["We shipped the login fix."]
    assert len(fake.output_pcm()) >= 6400  # the tone arrived in the call
    assert any(line.startswith("Latency summary") for line in out)
    assert len(call.latency.transcript_s) >= 2 and len(call.latency.first_audio_s) == 1


async def test_unknown_speaker_and_language_kept(fake, make_adapter):
    fake.audio_script = SCRIPT[:25]
    a = await make_adapter()
    speech = FakeSpeechService(["नमस्ते सब लोग"], language="hi")
    call = EchoCall(a, speech, a.settings, echo=lambda _: None, caption_wait=0.01)
    run = asyncio.create_task(call.run(MEET))
    for _ in range(200):
        await asyncio.sleep(0.05)
        if call.utterances:
            break
    await call.session.close("done")
    await asyncio.wait_for(run, 5)
    u = call.utterances[0]
    assert (u.speaker, u.text, u.language) == ("Unknown", "नमस्ते सब लोग", "hi")


async def test_speech_starts_before_whole_reply_is_generated(fake, make_adapter):
    a = await make_adapter()
    speech = FakeSpeechService(sentence_delay=0.15, sentence_ms=300)
    call = EchoCall(a, speech, a.settings, echo=lambda _: None)
    await call.session.start(MEET)
    await call.session.wait_joined(5)
    task = asyncio.create_task(call.say("One. Two. Three. Four."))
    for _ in range(100):
        await asyncio.sleep(0.02)
        if fake.output_chunks:
            break
    assert fake.output_chunks and speech.sentences_made < 4  # audio already flowing mid-generation
    await task
    assert speech.sentences_made == 4
    assert call.latency.first_audio_s and call.latency.first_audio_s[0] < 0.4
    await call.session.close()


def test_latency_summary():
    lat = Latency([0.2, 0.4, 1.4], [0.5])
    s = lat.summary()
    assert "median 0.40s, worst 1.40s (3 samples)" in s and "median 0.50s, worst 0.50s" in s
    assert "no samples" in Latency().summary()


def test_format_utterance():
    assert format_utterance(Utterance("Ada", "hi", "en", 0, 1)) == "Ada: hi"


async def test_local_service_explains_missing_libraries():
    pytest.importorskip("numpy")
    try:
        import faster_whisper  # noqa: F401
        pytest.skip("faster-whisper is installed here")
    except ImportError:
        pass
    with pytest.raises(RuntimeError, match=r"\.\[local\]"):
        await LocalSpeechService().transcribe(bytes(3200))


def test_local_mode_needs_no_modal_settings(settings):
    from saras.cli import make_speech
    assert isinstance(make_speech(settings, local=True), LocalSpeechService)
    assert settings.speech_secret == "" and settings.modal_url == ""


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_mp3_sample_is_accepted(tmp_path):
    from saras.speech.voice import load_sample
    wav = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=200:duration=12", str(wav)], check=True)
    mp3 = tmp_path / "a.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(wav), str(mp3)], check=True)
    assert 11.5 < len(load_sample(mp3)) / 24000 < 12.5
