"""Downloads the models, about 17 GB, from Hugging Face. Run it once, with the voice environment's Python.

    voice\\.venv\\Scripts\\python.exe download_models.py            everything
    voice\\.venv\\Scripts\\python.exe download_models.py --speech   only the speech models, under 2 GB
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEECH = ROOT / "voice" / "models"
os.environ["HF_HOME"] = str(SPEECH / "hf")  # where speech.py looks for the voice

from huggingface_hub import hf_hub_download

FILES = [  # with the exact version of each that this was tested with
    ("handy-computer/parakeet-unified-en-0.6b-gguf", "parakeet-unified-en-0.6b-Q8_0.gguf", "843b1b175ace04f5a89d379c79e2518c0d065b25", SPEECH),
    ("pipecat-ai/smart-turn-v3", "smart-turn-v3.2-cpu.onnx", "f766f81d3cfdf7737ac64aad813d91bbfd56bf93", SPEECH),
    ("Wespeaker/wespeaker-voxceleb-resnet34-LM", "voxceleb_resnet34_LM.onnx", "f0c48c298fd835726c27956a5d617bad7115627e", SPEECH),
]
if "--speech" not in sys.argv:
    FILES += [("unsloth/Muse-Glimmer-1.5-30B-GGUF", name, "3fd47b689ebdc2e160b537717cae869a85e1811a", ROOT / "models")
              for name in ("Muse-Glimmer-1.5-30B-UD-Q3_K_XL.gguf", "mmproj-Muse-Glimmer-1.5-30B-Q8_0.gguf")]
for repo, name, version, folder in FILES:
    print(f"{name}, from {repo}")
    hf_hub_download(repo, name, revision=version, local_dir=folder)

print("The voice (Pocket TTS)")
from pocket_tts import TTSModel

TTSModel.load_model(language="english").get_state_for_audio_prompt("alba")
print("Done.")
