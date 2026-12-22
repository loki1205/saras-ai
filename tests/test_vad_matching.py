import numpy as np

from saras.speech.fake import FakeSpeechService, tone
from saras.speech.matching import match_speaker
from saras.speech.sentences import split_sentences
from saras.speech.vad import VadSegmenter, segments
from saras.types import AudioFrame, Caption


def silence(ms: int) -> bytes:
    return bytes(16000 * 2 * ms // 1000)


def frames_of(pcm: bytes, chunk_ms: int = 100):
    size = 16000 * 2 * chunk_ms // 1000
    return [AudioFrame(pcm[i : i + size], i // 2 * 1000 // 16000) for i in range(0, len(pcm), size)]


def run(pcm: bytes, **kw):
    seg = VadSegmenter(**kw)
    out = []
    for f in frames_of(pcm):
        out += seg.feed(f)
    return out + seg.flush()


def test_two_utterances_split_on_pause():
    pcm = silence(500) + tone(1000) + silence(800) + tone(600) + silence(600)
    segs = run(pcm)
    assert len(segs) == 2
    assert abs(segs[0].start - 0.5) < 0.25 and abs(segs[0].end - 1.5) < 0.25
    assert abs(segs[1].start - 2.3) < 0.25 and abs(segs[1].end - 2.9) < 0.25
    assert segs[0].end < segs[1].start


def test_short_pause_does_not_split():
    pcm = silence(300) + tone(500) + silence(250) + tone(500) + silence(600)
    assert len(run(pcm)) == 1


def test_blip_shorter_than_minimum_is_ignored():
    assert run(silence(300) + tone(60) + silence(800)) == []


def test_flush_emits_unfinished_utterance():
    segs = run(silence(200) + tone(800))
    assert len(segs) == 1 and segs[0].end > 0.9


def test_segment_audio_length_matches_times():
    s = run(silence(300) + tone(700) + silence(700))[0]
    assert abs(len(s.pcm) / 32000 - (s.end - s.start)) < 0.01


def test_utterance_ends_after_400ms_silence():
    seg = VadSegmenter()
    pcm = silence(200) + tone(500) + silence(300)
    out = [s for f in frames_of(pcm) for s in seg.feed(f)]
    assert out == []  # only 300 ms of silence so far
    out = seg.feed(AudioFrame(silence(200), 1000))
    assert len(out) == 1


def test_timestamps_follow_frame_timestamps():
    pcm = tone(500) + silence(600)
    offset = [AudioFrame(f.pcm, f.timestamp_ms + 10_000) for f in frames_of(pcm)]
    seg = VadSegmenter()
    out = [s for f in offset for s in seg.feed(f)]
    assert out and 9.9 < out[0].start < 10.2


async def test_async_segments():
    async def gen():
        for f in frames_of(tone(500) + silence(600)):
            yield f

    assert len([s async for s in segments(gen())]) == 1


def caps(*items):
    return [Caption(s, "x", a, b) for s, a, b in items]


def test_speaker_is_largest_overlap():
    c = caps(("Ada", 0, 3), ("Bob", 2.5, 6))
    assert match_speaker(1, 5, c) == "Bob"  # Ada overlaps 2s, Bob 2.5s
    assert match_speaker(0, 2, c) == "Ada"


def test_no_overlap_is_unknown():
    assert match_speaker(10, 12, caps(("Ada", 0, 3))) == "Unknown"
    assert match_speaker(3, 4, caps(("Ada", 0, 3))) == "Unknown"  # touching is not overlapping
    assert match_speaker(0, 1, []) == "Unknown"


def test_two_people_at_once_picks_the_longer_overlap_and_is_stable():
    c = caps(("Ada", 0, 4), ("Bob", 0, 4))
    assert match_speaker(0, 4, c) == "Ada"
    assert match_speaker(0, 4, list(reversed(c))) == "Ada"
    c = caps(("Ada", 0, 2), ("Bob", 1, 4))
    assert match_speaker(0.5, 3.5, c) == "Bob"


def test_gap_between_captions():
    c = caps(("Ada", 0, 2), ("Bob", 5, 7))
    assert match_speaker(2.2, 4.8, c) == "Unknown"
    assert match_speaker(1.5, 5.5, c) == "Ada"  # 0.5s vs 0.5s tie -> earliest


def test_split_sentences():
    assert split_sentences("Hello there. How are you? Fine!") == ["Hello there.", "How are you?", "Fine!"]
    assert split_sentences("  ") == []
    long = split_sentences("word " * 200, max_chars=100)
    assert all(len(s) <= 100 for s in long) and len(long) > 1


async def test_fake_service_streams_per_sentence():
    f = FakeSpeechService(["hi"])
    t = await f.transcribe(b"\0\0")
    assert (t.text, t.language) == ("hi", "en")
    chunks = [c async for c in f.speak("One. Two. Three.")]
    assert len(chunks) == 3 and isinstance(np.frombuffer(chunks[0], "<i2"), np.ndarray)
