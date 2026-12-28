"""Test speech recognition, end-of-turn detection and the full spoken round trip.

Run test_tts.py first: it writes the spoken test phrases. They are computer-made,
clean speech, so real voices across a room will score worse than this.
"""

import os
import re
import time
from pathlib import Path

VOICE_DIR = Path(__file__).resolve().parent.parent
MODELS = VOICE_DIR / "models"
os.environ.setdefault("HF_HOME", str(MODELS / "hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import onnxruntime as ort
import soundfile as sf
import soxr
import transcribe_cpp
from transformers import WhisperFeatureExtractor

RATE = 16000


def load(path):
    audio, rate = sf.read(path, dtype="float32")
    return soxr.resample(audio, rate, RATE).astype(np.float32)


def with_noise(audio, snr_db, rng):
    noise = np.cumsum(rng.standard_normal(len(audio)))  # low rumble
    noise = noise - np.convolve(noise, np.ones(400) / 400, "same")
    noise = noise / noise.std() + 0.5 * rng.standard_normal(len(audio))
    noise *= audio.std() / noise.std() / 10 ** (snr_db / 20)
    return (audio + noise).astype(np.float32)


def words(text):
    text = text.lower().replace("68", "sixty eight").replace("30%", "thirty percent").replace("30", "thirty")
    return re.sub(r"[^a-z' ]", " ", text).split()


def errors(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1]


def stream_text(session, audio, chunk_ms=560, right_ms=560):
    """Feed audio in chunks. Returns the text, slowest chunk, and delay after the last word."""
    options = transcribe_cpp.ParakeetBufferedStreamOptions(left_ms=5600, chunk_ms=chunk_ms, right_ms=right_ms)
    step, slowest = RATE * 80 // 1000, 0.0
    with session.stream(family=options) as stream:
        for i in range(0, len(audio), step):
            t = time.perf_counter()
            stream.feed(audio[i : i + step])
            slowest = max(slowest, time.perf_counter() - t)
        t = time.perf_counter()
        stream.finalize()
        text = stream.text().committed.strip()
        return text, slowest, time.perf_counter() - t


def main():
    folder = VOICE_DIR / "tests" / "phrases"
    clips = [(load(p), p.with_suffix(".txt").read_text()) for p in sorted(folder.glob("*.wav"))]
    rng = np.random.default_rng(0)

    model = transcribe_cpp.Model(str(MODELS / "parakeet-unified-en-0.6b-Q8_0.gguf"), backend="cpu")
    print("speech recognition running on:", model.backend)
    session = model.session()
    session.run(clips[0][0])

    for label, snr in (("clean", None), ("noise 10 dB", 10), ("noise 5 dB", 5)):
        for mode in ("whole", "streaming"):
            wrong = total = 0
            delays, slow, misses = [], 0.0, []
            for audio, ref in clips:
                clip = audio if snr is None else with_noise(audio, snr, rng)
                if mode == "whole":
                    t = time.perf_counter()
                    hyp = session.run(clip).text.strip()
                    delays.append(time.perf_counter() - t)
                else:
                    hyp, s, d = stream_text(session, clip)
                    delays.append(d)
                    slow = max(slow, s)
                e = errors(words(ref), words(hyp))
                wrong, total = wrong + e, total + len(words(ref))
                if e:
                    misses.append(f"{ref!r} -> {hyp!r}")
            extra = f", slowest chunk {slow * 1000:.0f} ms" if mode == "streaming" else ""
            print(f"[{label}, {mode}] {wrong}/{total} words wrong, median delay {np.median(delays) * 1000:.0f} ms{extra}")
            for m in misses[:4]:
                print("    ", m)

    extractor = WhisperFeatureExtractor(chunk_length=8)
    opts = ort.SessionOptions()
    opts.inter_op_num_threads = 1
    opts.intra_op_num_threads = 2
    turn = ort.InferenceSession(str(MODELS / "smart-turn-v3.2-cpu.onnx"), opts, providers=["CPUExecutionProvider"])

    def finished(audio):
        audio = np.concatenate([audio, np.zeros(RATE // 5, np.float32)])[-8 * RATE :]
        audio = np.pad(audio, (8 * RATE - len(audio), 0))  # the model expects silence first, speech last
        f = extractor(audio, sampling_rate=RATE, return_tensors="np", padding="max_length",
                      max_length=8 * RATE, truncation=True, do_normalize=True).input_features
        return float(turn.run(None, {"input_features": f.astype(np.float32)})[0][0].item())

    finished(clips[0][0])
    times, full, cut = [], [], []
    for audio, _ in clips:
        t = time.perf_counter()
        full.append(finished(audio))
        times.append(time.perf_counter() - t)
        cut += [finished(audio[: int(len(audio) * part)]) for part in (0.4, 0.55, 0.7)]
    print(f"[turn detection] finished sentences recognised {sum(p > 0.5 for p in full)}/{len(full)}, "
          f"cut-off sentences recognised {sum(p <= 0.5 for p in cut)}/{len(cut)}, {np.median(times) * 1000:.0f} ms each")

    from openai import OpenAI
    from pocket_tts import TTSModel

    key = os.environ.get("MUSE_API_KEY") or (VOICE_DIR.parent / "api-key.txt").read_text().strip()
    llm = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key=key, timeout=60)
    tts = TTSModel.load_model(language="english")
    voice = tts.get_state_for_audio_prompt("alba")
    list(tts.generate_audio_stream(voice, "Warming up."))
    history = [{"role": "system", "content": "You are a voice assistant. Answer in one or two short spoken sentences without symbols or formatting."}]
    print("[round trip] time from the end of speech, not counting the pause used to detect it")
    for i in (3, 4, 9):
        audio, ref = clips[i]
        heard, _, t_stt = stream_text(session, audio)
        t0 = time.perf_counter()
        t_turn = finished(audio) and time.perf_counter() - t0
        history.append({"role": "user", "content": heard})
        t0 = time.perf_counter()
        reply, sentence_at = "", None
        for part in llm.chat.completions.create(model="muse-glimmer-1.5", messages=history, max_tokens=600, stream=True,
                                                 extra_body={"thinking_budget_tokens": 0}):  # no hidden thinking for voice
            if part.choices and part.choices[0].delta.content:
                reply += part.choices[0].delta.content
                if sentence_at is None and re.search(r"[.!?](\s|$)", reply) and not re.search(r"\d\.$", reply):
                    sentence_at, first_sentence = time.perf_counter() - t0, reply
        if sentence_at is None:
            sentence_at, first_sentence = time.perf_counter() - t0, reply
        history.append({"role": "assistant", "content": reply})
        t0 = time.perf_counter()
        next(iter(tts.generate_audio_stream(voice, first_sentence)))
        t_tts = time.perf_counter() - t0
        print(f"  heard {heard!r}\n  reply {reply!r}\n  listen {t_stt:.2f}s + turn {t_turn:.2f}s + "
              f"think {sentence_at:.2f}s + voice {t_tts:.2f}s = {t_stt + t_turn + sentence_at + t_tts:.2f}s")


if __name__ == "__main__":
    main()
