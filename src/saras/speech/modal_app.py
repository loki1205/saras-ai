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

# No `from __future__ import annotations` here: FastAPI reads the type hints of the routes below (Request,
# WebSocket), which are imported inside web(). As strings it cannot resolve them, so it took `socket` and
# `request` for query parameters and refused every connection (the HTTP 500 and 422 errors).

import asyncio
import io
import os
import time
import traceback

import modal

GPU = os.environ.get("SARAS_GPU", "T4")
IDLE = int(os.environ.get("SARAS_GPU_IDLE_SECONDS", "300"))
VOLUME = os.environ.get("SARAS_VOICE_VOLUME", "saras-voice")
VOICE_PATH = "/voice/voice.wav"
WHISPER_MODEL = os.environ.get("SARAS_WHISPER_MODEL", "large-v3-turbo")
WHISPER_BEAM = int(os.environ.get("SARAS_WHISPER_BEAM", "1") or 1)
# Shown in the logs so you can tell which version of the speech app is running.
PROTOCOL_NOTE = "voice reload, v9"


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
    # faster-whisper (CTranslate2) needs CUDA's cuBLAS and cuDNN. torch already installs them as pip packages,
    # but CTranslate2 only finds them through the library path.
    .env({"LD_LIBRARY_PATH": "/usr/local/lib/python3.12/site-packages/nvidia/cublas/lib:"
                             "/usr/local/lib/python3.12/site-packages/nvidia/cudnn/lib"})
    .env({"SARAS_WHISPER_MODEL": WHISPER_MODEL, "SARAS_WHISPER_BEAM": str(WHISPER_BEAM)})  # the container loads the model this image downloaded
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
        # Never raise here: a crash while loading only shows up as "HTTP 500" on your computer. Keep the
        # error instead, so GET /health can report it and `saras warm` can print it.
        self.load_error = None
        self.last_activity = time.monotonic()
        try:
            import numpy as np
            import torch
            from chatterbox.tts_turbo import ChatterboxTurboTTS
            from faster_whisper import WhisperModel

            self.torch = torch
            self.whisper = WhisperModel(WHISPER_MODEL, device="cuda", compute_type="float16")
            # One second of silence: makes the GPU libraries load now, so a missing one fails here, not mid-meeting.
            list(self.whisper.transcribe(np.zeros(16000, dtype=np.float32), language="en")[0])
            self.tts = ChatterboxTurboTTS.from_pretrained(device="cuda")
            self._voice_mtime = None
            print(f"saras-speech: models loaded, ready ({PROTOCOL_NOTE})", flush=True)
        except Exception:
            self.load_error = traceback.format_exc()[-3000:]
            print(f"saras-speech: LOADING FAILED ({PROTOCOL_NOTE}):\n{self.load_error}", flush=True)

    def voice_ready(self, path: str | None) -> bool:
        """Prepare the cloned voice once, and again only if the sample changes (`saras voice init`)."""
        if not path:
            return False
        try:
            if time.monotonic() - getattr(self, "_reloaded", 0.0) > 60:  # see a new `saras voice set`
                voice_volume.reload()
                self._reloaded = time.monotonic()
            mtime = os.path.getmtime(path)
            if mtime != getattr(self, "_voice_mtime", None):
                self.tts.prepare_conditionals(path)
                self._voice_mtime = mtime
            return True
        except Exception:  # noqa: BLE001 - fall back to passing the sample with each reply
            return False

    @modal.asgi_app()
    def web(self):
        from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
        from fastapi.responses import JSONResponse

        from saras.speech.protocol import SECRET_HEADER, check_secret, serve, why_refused

        api = FastAPI()
        engine = _Engine(self)

        def _authorized(headers) -> bool:
            given = headers.get(SECRET_HEADER.lower()) or headers.get("authorization")
            return check_secret(given, os.environ.get("SARAS_SPEECH_SECRET", ""))

        @api.get("/health")
        def health(request: Request):
            # Plain HTTP, checked by `saras warm` before the websocket: reports a loading error in words.
            if not _authorized(request.headers):
                return JSONResponse({"ready": False, "error": "unauthorized"}, status_code=401)
            return {"ready": self.load_error is None, "error": self.load_error, "version": PROTOCOL_NOTE}

        @api.websocket("/ws")
        async def ws(socket: WebSocket) -> None:
            try:
                await _ws(socket)
            except WebSocketDisconnect:
                pass
            except Exception:
                print(f"saras-speech: websocket handler crashed:\n{traceback.format_exc()[-3000:]}", flush=True)
                raise

        async def _ws(socket: WebSocket) -> None:
            # Header names only, never values: enough to see whether the secret header arrived.
            print(f"saras-speech: connection attempt, headers: {sorted(socket.headers.keys())}", flush=True)
            if not _authorized(socket.headers):
                print(f"saras-speech: refused a connection: {why_refused(socket.headers, os.environ.get('SARAS_SPEECH_SECRET', ''))}", flush=True)
                # A reason string is required: Modal cannot send a close whose reason is None.
                await socket.close(code=1008, reason="unauthorized")
                return
            if self.load_error is not None:
                await socket.close(code=1011, reason="models failed to load; see GET /health")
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

    async def transcribe(self, pcm: bytes, languages=None, prompt=None):
        from saras.speech.hints import choose_language
        from saras.speech.types import Transcription

        langs = list(languages or [])

        def run() -> Transcription:
            import numpy as np

            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
            seconds = len(audio) / 16000
            opts = dict(vad_filter=False, beam_size=WHISPER_BEAM, initial_prompt=prompt or None, condition_on_previous_text=False)
            # One language listed, or too short to guess: no guessing at all.
            first = choose_language("", None, langs, seconds) if (len(langs) == 1 or (langs and seconds < 1.0)) else None
            segments, info = self.o.whisper.transcribe(audio, language=first, **opts)
            if not first and langs:  # Whisper guessed: keep it only if it is one of the listed languages
                lang = choose_language(info.language, getattr(info, "all_language_probs", None), langs, seconds)
                if lang:
                    segments, info = self.o.whisper.transcribe(audio, language=lang, **opts)
            return Transcription(" ".join(s.text.strip() for s in segments).strip(), info.language)

        return await asyncio.to_thread(run)

    async def speak(self, text: str):
        import numpy as np

        from saras.speech.sentences import natural_chunks
        from saras.wav import resample

        prompt = VOICE_PATH if os.path.exists(VOICE_PATH) else None
        for sentence in natural_chunks(text):
            def make(sentence=sentence) -> bytes:
                # the voice is prepared once (see voice()), not re-read from the sample for every reply
                kwargs = {} if self.o.voice_ready(prompt) else ({"audio_prompt_path": prompt} if prompt else {})
                wav = self.o.tts.generate(sentence, **kwargs)
                samples = wav.squeeze().detach().cpu().numpy().astype(np.float32)
                samples = resample(samples, self.o.tts.sr, 16000)
                return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()

            yield await asyncio.to_thread(make)  # each sentence is sent as soon as it is ready
