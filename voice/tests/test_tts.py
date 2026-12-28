"""Measure Pocket TTS start-up delay and speed on the CPU, and write sample clips."""

import os
import time
from pathlib import Path

VOICE_DIR = Path(__file__).resolve().parent.parent
os.environ.setdefault("HF_HOME", str(VOICE_DIR / "models" / "hf"))

import numpy as np
import soundfile as sf
from pocket_tts import TTSModel

OUT = VOICE_DIR / "samples"
OUT.mkdir(exist_ok=True)

SAMPLES = {
    "1-short-reply": "The kitchen light is now on.",
    "2-numbers": "It's 68 degrees inside, and the garage door has been open since 4:35 PM.",
    "3-moon-answer": (
        "The Moon is about 384,400 kilometers from Earth on average. "
        "That distance changes a little through the month, because its orbit isn't a perfect circle."
    ),
    "4-question": "I can turn the heat down before bed. Would you like me to do that every night?",
}

# Spoken test phrases for the speech recognition test.
PHRASES = [
    "Turn on the kitchen light.",
    "Set the thermostat to sixty eight degrees.",
    "Turn off all the lights downstairs except the hallway.",
    "What is the distance from the earth to the moon?",
    "And what about to Mars?",
    "Is the garage door closed?",
    "Remind me to take out the trash tomorrow morning.",
    "Dim the living room lamp to thirty percent.",
    "Lock the front door and turn on the porch light.",
    "What will the weather be like this afternoon?",
]


def main() -> None:
    t = time.perf_counter()
    model = TTSModel.load_model(language="english")
    voice = model.get_state_for_audio_prompt("alba")
    print(f"load (includes first download): {time.perf_counter() - t:.1f}s, {model.sample_rate} Hz")
    list(model.generate_audio_stream(voice, "Warming up."))

    for name, text in SAMPLES.items():
        firsts, rtfs = [], []
        for _ in range(3):
            t = time.perf_counter()
            first, chunks = None, []
            for chunk in model.generate_audio_stream(voice, text):
                first = first or time.perf_counter() - t
                chunks.append(chunk.numpy())
            total = time.perf_counter() - t
            audio = np.concatenate(chunks)
            firsts.append(first)
            rtfs.append(len(audio) / model.sample_rate / total)
        sf.write(OUT / f"{name}.wav", audio, model.sample_rate)
        print(
            f"{name}: first audio {np.median(firsts) * 1000:.0f} ms, "
            f"{np.median(rtfs):.1f}x real time, {len(audio) / model.sample_rate:.1f}s of speech"
        )

    phrases_dir = VOICE_DIR / "tests" / "phrases"
    phrases_dir.mkdir(exist_ok=True)
    for i, text in enumerate(PHRASES):
        audio = model.generate_audio(voice, text).numpy()
        sf.write(phrases_dir / f"{i:02d}.wav", audio, model.sample_rate)
        (phrases_dir / f"{i:02d}.txt").write_text(text)
    print(f"wrote {len(PHRASES)} test phrases")


if __name__ == "__main__":
    main()
