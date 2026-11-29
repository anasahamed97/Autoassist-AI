import io
import pytest
import numpy as np
import scipy.io.wavfile
from fastapi.testclient import TestClient

from backend.app.main import app
from backend.app.schemas.sound_analyzer import (
    SoundCategory,
    AnalysisResultState,
    AudioQualityState,
)
from backend.app.services.sound_analyzer_service import get_sound_analyzer_service


client = TestClient(app)


def _generate_wav(duration: float = 3.0, sample_rate: int = 16000, signal_type: str = "tone") -> bytes:
    """Helper to synthesize test WAV audio bytes."""
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    if signal_type == "tone":
        samples = 0.5 * np.sin(2 * np.pi * 300 * t)
    elif signal_type == "silence":
        samples = np.zeros_like(t)
    elif signal_type == "clipped":
        samples = 5.0 * np.sin(2 * np.pi * 300 * t)
        samples = np.clip(samples, -1.0, 1.0)
    elif signal_type == "noise":
        samples = 0.3 * np.random.randn(len(t))
    elif signal_type == "knock":
        # Rhythmic low-frequency pulses
        samples = np.zeros_like(t)
        for pulse_t in np.arange(0.1, duration - 0.1, 0.25):
            idx = int(pulse_t * sample_rate)
            pulse_len = min(400, len(samples) - idx)
            decay = np.exp(-np.linspace(0, 8, pulse_len))
            samples[idx:idx + pulse_len] = 0.8 * np.sin(2 * np.pi * 180 * np.linspace(0, 0.025, pulse_len)) * decay
    else:
        samples = 0.4 * np.sin(2 * np.pi * 440 * t)

    int_samples = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    bio = io.BytesIO()
    scipy.io.wavfile.write(bio, sample_rate, int_samples)
    return bio.getvalue()


# ==============================================================================
# 1. API Status Endpoint Tests
# ==============================================================================

def test_sound_analyzer_status():
    resp = client.get("/api/sound-analyzer/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] in ("ready", "unavailable")
    assert "YAMNet" in data["model_name"]
    assert data["audio_requirements"]["target_sample_rate"] == 16000
    assert data["audio_requirements"]["max_file_size_mb"] == 15
    assert "experimental_notice" in data


# ==============================================================================
# 2. File Validation & Error Handling Tests
# ==============================================================================

def test_analyze_empty_file_rejected():
    resp = client.post(
        "/api/sound-analyzer/analyze",
        files={"audio_file": ("empty.wav", b"", "audio/wav")}
    )
    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"].lower()


def test_analyze_corrupted_audio():
    corrupted_bytes = b"RIFF" + b"\x00" * 30 + b"WAVEfmt not real audio data"
    resp = client.post(
        "/api/sound-analyzer/analyze",
        files={"audio_file": ("corrupt.wav", corrupted_bytes, "audio/wav")}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED
    assert data["can_continue_to_rag"] is False


def test_analyze_silent_recording():
    silent_wav = _generate_wav(duration=3.0, signal_type="silence")
    resp = client.post(
        "/api/sound-analyzer/analyze",
        files={"audio_file": ("silent.wav", silent_wav, "audio/wav")}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED
    assert data["metrics"]["quality_state"] == AudioQualityState.SILENT
    assert "quiet or silent" in data["summary"].lower()


def test_analyze_too_short_recording():
    short_wav = _generate_wav(duration=0.5, signal_type="tone")
    resp = client.post(
        "/api/sound-analyzer/analyze",
        files={"audio_file": ("short.wav", short_wav, "audio/wav")}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] == AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED
    assert data["metrics"]["quality_state"] == AudioQualityState.TOO_SHORT
    assert "too brief" in data["summary"].lower()


def test_analyze_clipped_audio():
    clipped_wav = _generate_wav(duration=3.0, signal_type="clipped")
    resp = client.post(
        "/api/sound-analyzer/analyze",
        files={"audio_file": ("clipped.wav", clipped_wav, "audio/wav")}
    )
    assert resp.status_code == 200
    data = resp.json()
    # Clipped audio is detected and flagged
    assert data["metrics"]["clipping_ratio"] > 0.05
    if data["metrics"]["quality_state"] == AudioQualityState.CLIPPED:
        assert data["state"] == AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED


# ==============================================================================
# 3. Valid Classification & Confidence States
# ==============================================================================

def test_analyze_valid_audio():
    tone_wav = _generate_wav(duration=3.0, signal_type="tone")
    resp = client.post(
        "/api/sound-analyzer/analyze",
        files={"audio_file": ("engine.wav", tone_wav, "audio/wav")}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"] in (AnalysisResultState.POSSIBLE_PATTERN_DETECTED, AnalysisResultState.LOW_CONFIDENCE)
    assert data["metrics"]["duration_seconds"] == pytest.approx(3.0, rel=0.1)
    assert data["metrics"]["sample_rate"] == 16000
    assert len(data["disclaimer"]) > 20
    assert len(data["urgency_note"]) > 10
    assert data["can_continue_to_rag"] is True


def test_service_stereo_to_mono_normalization():
    service = get_sound_analyzer_service()
    # Generate stereo audio (2 channels)
    sr = 16000
    t = np.linspace(0, 2.0, int(sr * 2.0), endpoint=False)
    left = (0.4 * np.sin(2 * np.pi * 200 * t) * 32767).astype(np.int16)
    right = (0.4 * np.sin(2 * np.pi * 300 * t) * 32767).astype(np.int16)
    stereo = np.column_stack((left, right))

    bio = io.BytesIO()
    scipy.io.wavfile.write(bio, sr, stereo)

    samples, metrics = service.decode_and_normalize_audio(bio.getvalue())
    assert metrics.channels == 2
    assert samples.ndim == 1  # Downmixed to 1D mono
    assert metrics.sample_rate == 16000
    assert metrics.duration_seconds == pytest.approx(2.0, rel=0.1)


def test_service_resampling():
    service = get_sound_analyzer_service()
    # Generate 44.1 kHz audio
    sr = 44100
    t = np.linspace(0, 2.0, int(sr * 2.0), endpoint=False)
    audio = (0.5 * np.sin(2 * np.pi * 250 * t) * 32767).astype(np.int16)

    bio = io.BytesIO()
    scipy.io.wavfile.write(bio, sr, audio)

    samples, metrics = service.decode_and_normalize_audio(bio.getvalue())
    assert metrics.sample_rate == 16000
    assert len(samples) == pytest.approx(16000 * 2.0, abs=100)


# ==============================================================================
# 4. RAG Diagnostic Bridge Integration Tests
# ==============================================================================

def test_bridge_to_rag():
    bridge_payload = {
        "sound_category": "squealing",
        "confidence": 0.72,
        "headline": "Possible Squealing Sound Pattern Detected",
        "vehicle_make": "Honda",
        "vehicle_model": "Civic",
        "vehicle_year": 2022,
        "fuel_type": "Petrol",
        "mileage_km": 45000,
        "user_symptoms": "Loud high-pitched screech from engine bay on startup",
        "context_answers": {
            "q_ac": "Starts when A/C is turned ON",
            "q_steer": "No relation to steering"
        },
        "language": "en"
    }

    resp = client.post("/api/sound-analyzer/bridge-to-rag", json=bridge_payload)
    assert resp.status_code == 200
    data = resp.json()

    assert "squealing" in data["sound_analysis_summary"].lower()
    assert "Honda" in data["integrated_query"]
    assert "A/C is turned ON" in data["integrated_query"]
    assert "rag_result" in data
    assert data["rag_result"]["total_matches"] >= 1
    assert "simple_explanation" in data["rag_result"]

    exp = data["rag_result"]["simple_explanation"]
    assert "what_does_it_mean" in exp
    assert "why_does_it_happen" in exp
    assert "safety_warnings" in exp
    assert len(exp["suggested_mechanic_questions"]) >= 1

    assert "audio_rag_alignment" in data
    assert "safety_advisory" in data
    assert "CRITICAL SAFETY WARNING" in data["safety_advisory"]


def test_bridge_to_rag_multilingual():
    bridge_payload = {
        "sound_category": "knocking_tapping",
        "confidence": 0.68,
        "headline": "Possible Knocking Sound Pattern Detected",
        "vehicle_make": "Generic",
        "vehicle_model": "Car",
        "user_symptoms": "Metallic knock at idle",
        "language": "hi"
    }
    resp = client.post("/api/sound-analyzer/bridge-to-rag", json=bridge_payload)
    assert resp.status_code == 200
    data = resp.json()
    assert "rag_result" in data
