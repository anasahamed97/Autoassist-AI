import logging
from typing import Dict, Any, Optional
from fastapi import APIRouter, UploadFile, File, HTTPException, status, Depends

from backend.app.schemas.sound_analyzer import (
    SoundAnalysisResponse,
    SoundDiagnosticBridgeRequest,
    SoundDiagnosticBridgeResponse,
    AnalysisResultState,
)
from backend.app.services.sound_analyzer_service import get_sound_analyzer_service
from backend.app.services.explanation_service import ExplanationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/sound-analyzer", tags=["Engine Sound Analyzer (Experimental)"])

# 15 MB maximum upload limit
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


@router.get("/status", summary="Get Engine Sound Analyzer status & capabilities")
async def get_sound_analyzer_status():
    service = get_sound_analyzer_service()
    return {
        "status": "ready" if service.is_available() else "unavailable",
        "model_name": "YAMNet (AudioSet Pretrained)",
        "framework": "ONNX Runtime (CPUExecutionProvider)",
        "license": "Apache-2.0 (Google Research)",
        "architecture": "MobileNet-v1 depthwise separable convolutions over log-mel spectrograms",
        "audio_requirements": {
            "format": "WAV (Linear PCM or IEEE Float)",
            "target_sample_rate": 16000,
            "channels": "Mono or Stereo (auto-downmixed to mono)",
            "min_duration_sec": 1.0,
            "max_duration_sec": 20.0,
            "max_file_size_mb": 15,
        },
        "experimental_notice": (
            "This feature provides preliminary sound-pattern classification, not a certified physical diagnosis. "
            "No validated automotive diagnostic accuracy benchmark has been established for consumer microphones."
        ),
    }


@router.post("/analyze", response_model=SoundAnalysisResponse, summary="Analyze engine sound audio clip")
async def analyze_engine_sound(audio_file: UploadFile = File(...)):
    """
    Receives an audio file (recorded via microphone or uploaded), executes validation,
    DSP quality checks, neural sound-pattern inference, and returns calibrated results.
    """
    if not audio_file:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No audio file provided.")

    # Validate file size safely during streaming read
    chunk_size = 1024 * 64  # 64 KB
    content = bytearray()
    total_bytes = 0

    try:
        while True:
            chunk = await audio_file.read(chunk_size)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="Audio file exceeds maximum allowed size of 15 MB."
                )
            content.extend(chunk)
    finally:
        await audio_file.close()

    if total_bytes == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded audio file is empty (0 bytes)."
        )

    service = get_sound_analyzer_service()
    response = service.analyze_audio(bytes(content))
    return response


@router.post("/bridge-to-rag", response_model=SoundDiagnosticBridgeResponse, summary="Bridge audio findings into RAG diagnostic engine")
async def bridge_sound_to_rag(request: SoundDiagnosticBridgeRequest):
    """
    Integrates sound analysis observations with vehicle profile, reported symptoms,
    and user contextual answers into the existing AutoAssist AI RAG knowledge base.
    """
    # 1. Synthesize a comprehensive diagnostic query
    parts = []
    if request.headline:
        parts.append(f"Engine acoustic observation: {request.headline}.")
    if request.user_symptoms:
        parts.append(f"Driver reported symptoms: {request.user_symptoms}.")

    # Add vehicle details
    v_info = f"Vehicle: {request.vehicle_year or 2022} {request.vehicle_make or 'Generic'} {request.vehicle_model or 'Car'} ({request.fuel_type or 'Petrol'}, {request.mileage_km or 45000} km)"
    parts.append(v_info)

    # Add contextual operating condition answers
    if request.context_answers:
        context_str = "; ".join([f"{k}: {v}" for k, v in request.context_answers.items()])
        parts.append(f"Operating conditions: {context_str}.")

    integrated_query = " ".join(parts)

    # 2. Query the existing RAG knowledge base via ExplanationService
    explanation_service = ExplanationService()
    rag_result = explanation_service.explain_query(
        query=integrated_query,
        manufacturer=request.vehicle_make,
        vehicle_model=request.vehicle_model,
        top_k=5,
        language=request.language or "en",
    )

    # 3. Format alignment explanation
    audio_rag_alignment = (
        f"Audio pattern '{request.headline}' was evaluated alongside retrieved technical factory service manuals. "
        "The diagnostic assistant searched for correlating mechanical subsystems (e.g. valvetrain clearances, "
        "accessory drive belt tension, exhaust heat shields, and engine mounting). Note: Audio observations represent "
        "acoustic pattern resemblances, whereas factory service manuals define verified physical inspection procedures."
    )

    safety_advisory = (
        "CRITICAL SAFETY WARNING: Never touch or position recording equipment near moving serpentine belts, "
        "alternator pulleys, or radiator fan blades. If warning lamps illuminate or rattling turns into heavy knocking, "
        "have the vehicle inspected by a qualified professional mechanic before highway driving."
    )

    return SoundDiagnosticBridgeResponse(
        sound_analysis_summary=f"{request.headline} (Confidence: {int(round(request.confidence * 100))}%)",
        integrated_query=integrated_query,
        rag_result=rag_result.model_dump(),
        audio_rag_alignment=audio_rag_alignment,
        safety_advisory=safety_advisory,
    )
