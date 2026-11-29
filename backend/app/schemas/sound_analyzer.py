from enum import Enum
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field


class SoundCategory(str, Enum):
    KNOCKING_TAPPING = "knocking_tapping"
    RATTLING = "rattling"
    SQUEALING = "squealing"
    GRINDING = "grinding"
    HISSING = "hissing"
    VIBRATION = "vibration"
    CLICKING_TICKING = "clicking_ticking"
    ENGINE_IDLE_RUNNING = "engine_idle_running"
    AMBIENT_NOISE = "ambient_noise"
    INCONCLUSIVE = "inconclusive"


class AnalysisResultState(str, Enum):
    POSSIBLE_PATTERN_DETECTED = "possible_pattern_detected"  # State A
    LOW_CONFIDENCE = "low_confidence"                      # State B
    POOR_QUALITY_OR_UNSUPPORTED = "poor_quality"            # State C


class AudioQualityState(str, Enum):
    VALID = "valid"
    SILENT = "silent"
    CLIPPED = "clipped"
    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"
    EXCESSIVE_NOISE = "excessive_noise"
    CORRUPTED = "corrupted"


class AudioMetrics(BaseModel):
    duration_seconds: float = Field(..., ge=0.0, description="Audio duration in seconds")
    sample_rate: int = Field(..., description="Sample rate in Hz")
    channels: int = Field(default=1, description="Number of audio channels")
    rms_energy: float = Field(..., description="Root-mean-square signal energy")
    peak_amplitude: float = Field(..., description="Peak normalized amplitude (0.0 to 1.0)")
    zero_crossing_rate: float = Field(default=0.0, description="Normalized zero crossing rate")
    spectral_centroid_hz: float = Field(default=0.0, description="Approximate spectral centroid in Hz")
    clipping_ratio: float = Field(default=0.0, description="Fraction of clipped samples")
    quality_state: AudioQualityState = Field(default=AudioQualityState.VALID)
    quality_message: Optional[str] = None


class SoundPrediction(BaseModel):
    category: SoundCategory
    category_name: str
    raw_label: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    confidence_percent: int = Field(..., ge=0, le=100)
    resembles: str
    possible_systems: List[str] = Field(default_factory=list)
    other_explanations: List[str] = Field(default_factory=list)
    safe_preliminary_checks: List[str] = Field(default_factory=list)


class ContextQuestion(BaseModel):
    id: str
    question: str
    options: List[str]


class SoundAnalysisResponse(BaseModel):
    state: AnalysisResultState
    headline: str
    summary: str
    primary_prediction: Optional[SoundPrediction] = None
    top_predictions: List[SoundPrediction] = Field(default_factory=list)
    metrics: AudioMetrics
    suggested_questions: List[ContextQuestion] = Field(default_factory=list)
    disclaimer: str
    urgency_note: str
    can_continue_to_rag: bool = False


class SoundDiagnosticBridgeRequest(BaseModel):
    sound_category: str
    confidence: float = 0.0
    headline: str
    vehicle_make: Optional[str] = "Generic"
    vehicle_model: Optional[str] = "Generic"
    vehicle_year: Optional[int] = 2022
    fuel_type: Optional[str] = "Petrol"
    mileage_km: Optional[int] = 45000
    user_symptoms: Optional[str] = None
    context_answers: Dict[str, str] = Field(default_factory=dict)
    language: Optional[str] = "en"


class SoundDiagnosticBridgeResponse(BaseModel):
    sound_analysis_summary: str
    integrated_query: str
    rag_result: Dict[str, Any]
    audio_rag_alignment: str
    safety_advisory: str
