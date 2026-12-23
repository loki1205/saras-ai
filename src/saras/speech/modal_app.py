"""The Modal app `saras-speech`: one GPU container serving both Whisper and Chatterbox Turbo.

Deployed by `saras warm` (`modal deploy -m saras.speech.modal_app`). Not imported by the rest of
Saras and not run in tests (it needs Modal and a GPU). Configuration comes from environment
variables set at deploy time (see saras.speech.gpu.modal_env):

  SARAS_GPU                 "T4" by default; "L4" if replies are too slow
  SARAS_GPU_IDLE_SECONDS    scale to zero this long after the last request (300)
  SARAS_SPEECH_SECRET       the shared secret for the websocket
  SARAS_VOICE_VOLUME        name of the private volume holding the voice sample

The voice sample lives only in the private volume (`saras voice set`), never in the image.
"""

from __future__ import annotations

import asyncio
import io
import os
import time

import modal

GPU = os.environ.get("SARAS_GPU", "T4")
IDLE = int(os.environ.get("SARAS_GPU_IDLE_SECONDS", "300"))
VOLUME = os.environ.get("SARAS_VOICE_VOLUME", "saras-voice")
VOICE_PATH = "/voice/voice.wav"
WHISPER_MODEL = "large-v3-turbo"
# Shown in the logs so you can tell which version of the speech app is running.
PROTOCOL_NOTE = "secret via X-Saras-Secret, v2"


def _download_models() -> None:
    """Runs once at image build so container starts do not download weights."""
    from chatterbox.tts_turbo import ChatterboxTurboTTS
    from faster_whisper import WhisperModel

    import perth

    # Chatterbox watermarks every line it speaks with perth. perth swallows its own import errors and leaves
    # this as None (it needs pkg_resources, gone from setuptools 82), which only surfaced later as
    # "'NoneType' object is not callable". Fail here with the reason instead.
    if perth.PerthImplicitWatermarker is None:
        raise RuntimeError("perth's watermarker could not be imported (is setuptools<82 installed in the image?)")
    WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    ChatterboxTurboTTS.from_pretrained(device="cpu")


image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "libsndfile1")
    # setuptools<82: perth (Chatterbox's watermarker) imports pkg_resources, removed in setuptools 82
    .pip_install("faster-whisper>=1.1", "chatterbox-tts", "fastapi[standard]", "numpy", "torchaudio", "setuptools<82")
    .run_function(_download_models)
    .add_local_python_source("saras")
)
app = modal.App("saras-speech", image=image)
voice_volume = modal.Volume.from_name(VOLUME, create_if_missing=True)


@app.cls(
    gpu=GPU,
    volumes={"/voice": voice_volume},
    secrets=[modal.Secret.from_dict({"SARAS_SPEECH_SECRET": os.environ.get("SARAS_SPEECH_SECRET", "")})],
    scaledown_window=IDLE,  # scales to zero this long after the last request
    min_containers=0,
    timeout=60 * 60 * 2,
)
@modal.concurrent(max_inputs=8)
class Speech:
    @modal.enter()
    def load(self) -> None:
        import numpy as np  # noqa: F401
        import torch
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        from faster_whisper import WhisperModel

        self.whisper = WhisperModel(WHISPER_MODEL, device="cuda", compute_type="float16")
        self.tts = ChatterboxTurboTTS.from_pretrained(device="cuda")
        self.torch = torch
        self.last_activity = time.monotonic()
        print(f"saras-speech: models loaded, ready ({PROTOCOL_NOTE})", flush=True)

    @modal.asgi_app()
    def web(self):
        from fastapi import FastAPI, WebSocket, WebSocketDisconnect

        from saras.speech.protocol import SECRET_HEADER, check_secret, serve, why_refused

        api = FastAPI()
        engine = _Engine(self)

        @api.websocket("/ws")
        async def ws(socket: WebSocket) -> None:
            secret = os.environ.get("SARAS_SPEECH_SECRET", "")
            given = socket.headers.get(SECRET_HEADER.lower()) or socket.headers.get("authorization")
            # Header names only, never values: enough to see whether the secret header arrived.
            print(f"saras-speech: connection attempt, headers: {sorted(socket.headers.keys())}", flush=True)
            if not check_secret(given, secret):
                print(f"saras-speech: refused a connection: {why_refused(socket.headers, secret)}", flush=True)
                # A reason string is required: Modal cannot send a close whose reason is None.
                await socket.close(code=1008, reason="unauthorized")
                return
            await socket.accept()
            print("saras-speech: connection accepted", flush=True)

            async def receive() -> str | None:
                try:
                    return await socket.receive_text()
                except WebSocketDisconnect:
                    return None

            await serve(receive, socket.send_text, engine)

        return api


class _Engine:
    """Adapts the loaded models to the SpeechService interface (run on the GPU container)."""

    def __init__(self, owner: Speech):
        self.o = owner

    async def transcribe(self, pcm: bytes):
        from saras.speech.types import Transcription

        def run() -> Transcription:
            import numpy as np

            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            # language=None: detected automatically for every utterance
            segments, info = self.o.whisper.transcribe(audio, language=None, vad_filter=False, beam_size=1)
            return Transcription(" ".join(s.text.strip() for s in segments).strip(), info.language)

        return await asyncio.to_thread(run)

    async def speak(self, text: str):
        import numpy as np

        from saras.speech.sentences import split_sentences
        from saras.wav import resample

        prompt = VOICE_PATH if os.path.exists(VOICE_PATH) else None
        for sentence in split_sentences(text):
            def make(sentence=sentence) -> bytes:
                kwargs = {"audio_prompt_path": prompt} if prompt else {}
                wav = self.o.tts.generate(sentence, **kwargs)
                samples = wav.squeeze().detach().cpu().numpy().astype(np.float32)
                samples = resample(samples, self.o.tts.sr, 16000)
                return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()

            yield await asyncio.to_thread(make)  # each sentence is sent as soon as it is ready
