from __future__ import annotations

import types
import wave
from pathlib import Path

import numpy as np
import pytest

from s2t.core.config import ModelConfig, _parse_config, normalize_model_config

pytest.importorskip("faster_whisper")

SR = 16000
SAMPLE = Path(__file__).resolve().parents[1] / "test-output" / "spk_other_voice.wav"


def _load(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    if ch > 1:
        a = a.reshape(-1, ch).mean(1)
    return np.interp(np.linspace(0, a.size - 1, int(a.size * SR / sr)), np.arange(a.size), a).astype(np.float32)


def test_provider_defaults_to_small_and_ignores_qwen_ids():
    cfg = normalize_model_config(ModelConfig(provider="faster_whisper", path_or_id="Qwen/Qwen3-ASR-0.6B", variant="0.6b"))
    assert (cfg.path_or_id, cfg.device, cfg.variant) == ("small", "cpu", "")
    custom = normalize_model_config(ModelConfig(provider="faster_whisper", path_or_id="/models/my-whisper"))
    assert custom.path_or_id == "/models/my-whisper"


def test_config_file_selects_whisper():
    cfg = _parse_config({"language": "English", "model": {"provider": "faster_whisper"}})
    assert cfg.model.provider == "faster_whisper" and cfg.model.path_or_id == "small"


def test_silero_separates_speech_from_silence():
    from s2t.core.voice import silero_speech_ratio
    if not SAMPLE.exists():
        pytest.skip("sample recording not present")
    speech = _load(SAMPLE)
    assert silero_speech_ratio(speech) > 0.2
    assert silero_speech_ratio(speech * 0.02 / np.sqrt(np.mean(speech**2))) > 0.2  # quiet voice still speech
    assert silero_speech_ratio(np.zeros(SR * 3, np.float32)) == 0.0


def test_language_names_map_to_whisper_codes(monkeypatch):
    from s2t.core import backend as b
    seen = {}

    class FakeModel:
        def transcribe(self, audio, language=None, **kw):
            seen["language"] = language
            return iter([types.SimpleNamespace(text=" hello"), types.SimpleNamespace(text=" world")]), None

    be = b.FasterWhisperBackend(config=ModelConfig(provider="faster_whisper", path_or_id="small"))
    be._model = FakeModel()
    assert be.transcribe(np.zeros(SR, np.float32), "English") == "hello world"
    assert seen["language"] == "en"
    be.transcribe(np.zeros(SR, np.float32), None)
    assert seen["language"] is None  # auto-detect


def test_controller_uses_silero_gate_for_whisper(monkeypatch):
    import queue
    import s2t.core.controller as ctl
    from s2t.core.config import MeetingConfig
    calls = []
    monkeypatch.setattr(ctl, "silero_speech_ratio", lambda a: calls.append(a.size) or 0.9)
    c = ctl.SpeechToTextController.__new__(ctl.SpeechToTextController)
    c.config = types.SimpleNamespace(meeting=MeetingConfig(), model=types.SimpleNamespace(provider="faster_whisper"))
    c._queue = queue.Queue(maxsize=32)
    quiet = (np.sin(np.arange(SR * 2) / 5) * 0.01).astype(np.float32)  # far below the loudness rule
    c._on_segment("me", quiet)
    assert calls and c._queue.qsize() == 1  # kept: Silero said speech
