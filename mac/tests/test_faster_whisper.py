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


def test_controller_does_not_prefilter_for_whisper():
    # Whisper's own VAD decides; s2t must not drop quiet speech before it.
    import queue
    import s2t.core.controller as ctl
    from s2t.core.config import MeetingConfig
    c = ctl.SpeechToTextController.__new__(ctl.SpeechToTextController)
    c.config = types.SimpleNamespace(meeting=MeetingConfig(), model=types.SimpleNamespace(provider="faster_whisper"))
    c._queue = queue.Queue(maxsize=32)
    quiet = (np.sin(np.arange(SR * 2) / 5) * 0.01).astype(np.float32)  # far below the loudness rule
    c._on_segment("me", quiet)
    assert c._queue.qsize() == 1


def test_qwen_keeps_its_loudness_gate():
    import queue
    import s2t.core.controller as ctl
    from s2t.core.config import MeetingConfig
    c = ctl.SpeechToTextController.__new__(ctl.SpeechToTextController)
    c.config = types.SimpleNamespace(meeting=MeetingConfig(), model=types.SimpleNamespace(provider="qwen3_asr"))
    c._queue = queue.Queue(maxsize=32)
    c._on_segment("me", (np.sin(np.arange(SR * 2) / 5) * 0.01).astype(np.float32))
    assert c._queue.qsize() == 0
