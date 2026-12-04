"""Runpod Serverless handler entrypoint."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from rp_handler import run_whisper_job

if __name__ == "__main__":
    import runpod

    runpod.serverless.start({"handler": run_whisper_job})
