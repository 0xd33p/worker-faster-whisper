"""Download Whisper model weights into the image at build time.

Only the turbo model is supported. WHISPER_MODELS exists so the build can name
the model explicitly; any other value is rejected.
"""

import os

SUPPORTED_MODELS = ["turbo"]


def selected_models(value):
    if not value:
        return list(SUPPORTED_MODELS)
    models = value.split()
    unknown = [name for name in models if name not in SUPPORTED_MODELS]
    if unknown:
        raise ValueError(f"unknown WHISPER_MODELS: {', '.join(unknown)}")
    return models


def download_model_weights(selected_model):
    """
    Download model weights.
    """
    from faster_whisper.utils import download_model

    print(f"Downloading {selected_model}...")
    download_model(selected_model, cache_dir=None)
    print(f"Finished downloading {selected_model}.")


if __name__ == "__main__":
    for model_name in selected_models(os.environ.get("WHISPER_MODELS")):
        download_model_weights(model_name)

    print("Finished downloading models.")
