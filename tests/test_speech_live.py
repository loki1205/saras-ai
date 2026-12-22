"""Live speech tests. Skipped unless Modal credentials, a voice sample and a Meet link are set.

  MODAL_TOKEN_ID / MODAL_TOKEN_SECRET, SARAS_SPEECH_SECRET   (and `saras warm` having been run)
  SARAS_TEST_VOICE=<path to your voice sample>
  SARAS_TEST_MEET_URL=<a Meet link you control>
  SARAS_TEST_CLIPS=<folder with en.wav, hi.wav, ta.wav, no.wav>   (for the language test)
"""

import os
import statistics
import time
from pathlib import Path

import pytest

from saras.settings import load_settings
from saras.speech.client import ModalSpeechService
from saras.speech.gpu import saved_url
from saras.wav import read_wav_16k_mono

NEEDED = ("MODAL_TOKEN_ID", "SARAS_SPEECH_SECRET", "SARAS_TEST_VOICE", "SARAS_TEST_MEET_URL")
pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not all(os.environ.get(k) for k in NEEDED), reason=f"needs {', '.join(NEEDED)}"),
]


@pytest.fixture
async def svc():
    s = load_settings()
    c = ModalSpeechService(saved_url(s), s.speech_secret)
    yield c
    await c.close()


@pytest.mark.parametrize("lang", ["en", "hi", "ta", "no"])
async def test_transcribes_each_language_in_its_own_language(svc, lang):
    clips = os.environ.get("SARAS_TEST_CLIPS")
    if not clips or not (Path(clips) / f"{lang}.wav").is_file():
        pytest.skip("set SARAS_TEST_CLIPS to a folder with en.wav, hi.wav, ta.wav, no.wav")
    t = await svc.transcribe(read_wav_16k_mono(Path(clips) / f"{lang}.wav"))
    assert t.language == lang and t.text.strip()


async def test_latency_on_the_gpu(svc):
    clip = read_wav_16k_mono(Path(os.environ.get("SARAS_TEST_CLIPS", ".")) / "en.wav") if os.environ.get("SARAS_TEST_CLIPS") else bytes(32000 * 3)
    await svc.transcribe(clip)  # warm up
    stt, tts = [], []
    for _ in range(5):
        t0 = time.monotonic()
        await svc.transcribe(clip)
        stt.append(time.monotonic() - t0)
        t0 = time.monotonic()
        await anext(svc.speak("This is a short test of my voice. And a second sentence."))
        tts.append(time.monotonic() - t0)
    print(f"speech end -> transcript: median {statistics.median(stt):.2f}s worst {max(stt):.2f}s")
    print(f"text -> first audio: median {statistics.median(tts):.2f}s worst {max(tts):.2f}s")
    assert statistics.median(tts) < 5
