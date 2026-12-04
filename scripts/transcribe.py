#!/usr/bin/env python3
"""Send one audio file through Cloudflare R2 and Runpod, then print the transcript."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
import time
import uuid
from pathlib import Path

import boto3
import requests
from botocore.config import Config

ALLOWED_SUFFIXES = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".webm", ".mp4"}
MAX_UPLOAD_BYTES = 200 * 1024 * 1024
PRESIGN_SECONDS = 1800
FINISHED = {"COMPLETED", "FAILED", "CANCELLED", "TIMED_OUT"}
RUNPOD_BASE = "https://api.runpod.ai/v2"
REPO_ROOT = Path(__file__).resolve().parents[1]


def load_env_file(path: Path) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip('"').strip("'"))


def require_env(*names: str) -> None:
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"missing environment variables: {', '.join(missing)}")


def build_r2_client():
    return boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 3}),
    )


def upload_audio(client, bucket: str, audio: Path) -> str:
    key = f"uploads/{time.strftime('%Y%m%d')}/{uuid.uuid4().hex}{audio.suffix.lower()}"
    content_type = mimetypes.guess_type(audio.name)[0] or "application/octet-stream"
    client.upload_file(str(audio), bucket, key, ExtraArgs={"ContentType": content_type})
    return key


def presign_download(client, bucket: str, key: str) -> str:
    return client.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=PRESIGN_SECONDS,
    )


def call_runpod(method: str, path: str, api_key: str, **kwargs) -> dict:
    url = f"{RUNPOD_BASE}/{path}"
    headers = {"Authorization": f"Bearer {api_key}"}
    delay = 2.0
    for attempt in range(5):
        response = requests.request(method, url, headers=headers, timeout=60, **kwargs)
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 4:
                response.raise_for_status()
            time.sleep(delay)
            delay = min(delay * 2, 30)
            continue
        response.raise_for_status()
        return response.json()
    raise RuntimeError("unreachable")


def build_input(audio_url: str, args: argparse.Namespace) -> dict:
    payload = {
        "audio": audio_url,
        "model": args.model,
        "transcription": args.transcription,
        "translate": args.translate,
        "temperature": 0,
        "best_of": 5,
        "beam_size": 5,
        "suppress_tokens": "-1",
        "condition_on_previous_text": False,
        "temperature_increment_on_fallback": 0.2,
        "compression_ratio_threshold": 2.4,
        "logprob_threshold": -1,
        "no_speech_threshold": 0.6,
        "enable_vad": args.vad,
        "word_timestamps": False,
    }
    if args.language:
        payload["language"] = args.language
    if args.prompt:
        payload["initial_prompt"] = args.prompt
    return payload


def wait_for_result(endpoint_id: str, api_key: str, runpod_id: str, deadline: float) -> dict:
    interval = 1.0
    while time.monotonic() < deadline:
        status = call_runpod("GET", f"{endpoint_id}/status/{runpod_id}", api_key)
        state = status.get("status")
        print(f"[runpod] {state}", file=sys.stderr)
        if state in FINISHED:
            return status
        time.sleep(interval)
        interval = min(interval * 1.6, 10)
    raise SystemExit("timed out waiting for the Runpod job")


def print_result(status: dict) -> int:
    output = status.get("output") or {}
    if status.get("status") != "COMPLETED":
        print(f"job ended with {status.get('status')}", file=sys.stderr)
        print(json.dumps(status, ensure_ascii=False, indent=2)[:2000], file=sys.stderr)
        return 1
    if not isinstance(output, dict):
        print(json.dumps(output, ensure_ascii=False), file=sys.stderr)
        return 1
    if output.get("error"):
        print(f"worker error: {output['error']}", file=sys.stderr)
        return 1
    delay = status.get("delayTime") or 0
    execution = status.get("executionTime") or 0
    print(f"[timing] wait={delay}ms run={execution}ms", file=sys.stderr)
    print(f"[meta] language={output.get('detected_language')} device={output.get('device')}", file=sys.stderr)
    print(output.get("transcription", ""))
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Transcribe one audio file through Runpod.")
    parser.add_argument("audio", type=Path, help="path to an audio or video file")
    parser.add_argument("--model", default="turbo")
    parser.add_argument("--language", default=None, help="language code, omit to detect automatically")
    parser.add_argument("--transcription", default="plain_text", choices=["plain_text", "formatted_text", "srt", "vtt"])
    parser.add_argument("--translate", action="store_true")
    parser.add_argument("--vad", action="store_true", help="skip silent parts before transcribing")
    parser.add_argument("--prompt", default=None, help="hint text for the first window")
    parser.add_argument("--keep", action="store_true", help="keep the uploaded object in R2")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds to wait for the job")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    load_env_file(REPO_ROOT / ".env")
    require_env("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET_NAME", "RUNPOD_API_KEY", "RUNPOD_ENDPOINT_ID")

    audio = args.audio.expanduser().resolve()
    if not audio.is_file():
        raise SystemExit(f"file not found: {audio}")
    if audio.suffix.lower() not in ALLOWED_SUFFIXES:
        raise SystemExit(f"unsupported file type: {audio.suffix}")
    size = audio.stat().st_size
    if size > MAX_UPLOAD_BYTES:
        raise SystemExit(f"file too large: {size} bytes, limit {MAX_UPLOAD_BYTES} bytes")

    bucket = os.environ["R2_BUCKET_NAME"]
    endpoint_id = os.environ["RUNPOD_ENDPOINT_ID"]
    api_key = os.environ["RUNPOD_API_KEY"]
    client = build_r2_client()

    key = None
    try:
        print(f"[r2] uploading {audio.name} ({size / 1e6:.1f} MB)", file=sys.stderr)
        key = upload_audio(client, bucket, audio)
        audio_url = presign_download(client, bucket, key)
        print(f"[r2] uploaded key={key}", file=sys.stderr)

        submitted = call_runpod("POST", f"{endpoint_id}/run", api_key, json={"input": build_input(audio_url, args)})
        runpod_id = submitted["id"]
        print(f"[runpod] submitted id={runpod_id}", file=sys.stderr)

        deadline = time.monotonic() + args.timeout
        return print_result(wait_for_result(endpoint_id, api_key, runpod_id, deadline))
    finally:
        if key and not args.keep:
            client.delete_object(Bucket=bucket, Key=key)
            print(f"[r2] deleted key={key}", file=sys.stderr)
        elif key:
            print(f"[r2] kept key={key}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
