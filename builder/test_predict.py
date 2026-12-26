"""Unit tests for src/predict.py and the documented defaults.

CI installs only pytest, so the GPU stack is replaced with stubs.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stub(monkeypatch, name, **attributes):
    module = ModuleType(name)
    module.__dict__.update(attributes)
    monkeypatch.setitem(sys.modules, name, module)


class FakeModel:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio, **options):
        self.calls.append(options)
        return [], SimpleNamespace(language="vi")


@pytest.fixture
def predict(monkeypatch):
    cuda = SimpleNamespace(is_available=lambda: False)
    stub(monkeypatch, "numpy", arange=lambda start, stop, step: [start])
    stub(monkeypatch, "runpod")
    stub(monkeypatch, "runpod.serverless")
    stub(monkeypatch, "runpod.serverless.utils", rp_cuda=cuda)
    stub(monkeypatch, "faster_whisper", WhisperModel=FakeModel)
    stub(monkeypatch, "faster_whisper.utils", format_timestamp=str)
    return load("predict_under_test", ROOT / "src" / "predict.py")


def run(predict, **options):
    predictor = predict.Predictor()
    predictor.model = FakeModel()
    predictor.predict(audio="a.wav", **options)
    return predictor.model.calls


@pytest.mark.parametrize(
    "value, expected",
    [("-1", [-1]), ("-1,50364, 7", [-1, 50364, 7]), ("", []), (None, [-1])],
)
def test_parses_suppress_tokens(predict, value, expected):
    assert predict.parse_suppress_tokens(value) == expected


def test_rejects_suppress_tokens_that_are_not_integers(predict):
    with pytest.raises(ValueError, match="suppress_tokens"):
        predict.parse_suppress_tokens("-1,abc")


def test_passes_suppress_tokens_to_the_model(predict):
    [options] = run(predict, suppress_tokens="1,2")
    assert options["suppress_tokens"] == [1, 2]


def test_translation_uses_the_same_decode_options(predict):
    transcribe, translate = run(
        predict,
        translate=True,
        language="vi",
        beam_size=2,
        enable_vad=True,
        suppress_tokens="3",
        word_timestamps=True,
    )
    assert translate["task"] == "translate"
    assert translate["language"] == "vi"
    assert translate["beam_size"] == 2
    assert translate["vad_filter"] is True
    assert translate["suppress_tokens"] == [3]
    assert "word_timestamps" not in translate
    ignored = {"task", "word_timestamps"}
    assert {k: v for k, v in transcribe.items() if k not in ignored} == {
        k: v for k, v in translate.items() if k not in ignored
    }


@pytest.mark.parametrize("name", ["patience", "length_penalty"])
def test_readme_documents_the_schema_default(name):
    schema = load("rp_schema_under_test", ROOT / "src" / "rp_schema.py")
    readme = (ROOT / "README.md").read_text()
    row = next(line for line in readme.splitlines() if line.startswith(f"| `{name}`"))
    default = schema.INPUT_VALIDATIONS[name]["default"]
    assert row.rstrip(" |").endswith(f"Default: {default}")
