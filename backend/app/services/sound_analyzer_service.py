import io
import os
import csv
import wave
import uuid
import logging
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional

import numpy as np
import scipy.io.wavfile
import scipy.signal
import onnxruntime as ort

from backend.app.config import settings
from backend.app.schemas.sound_analyzer import (
    SoundCategory,
    AnalysisResultState,
    AudioQualityState,
    AudioMetrics,
    SoundPrediction,
    ContextQuestion,
    SoundAnalysisResponse,
)

logger = logging.getLogger(__name__)

# Model configuration paths
MODEL_DIR = Path(__file__).resolve().parent.parent / "models"
YAMNET_MODEL_PATH = MODEL_DIR / "yamnet.onnx"
YAMNET_CLASS_MAP_PATH = MODEL_DIR / "yamnet_class_map.csv"

# Category Knowledge Base: descriptions, mechanical systems, safe checks
CATEGORY_METADATA: Dict[SoundCategory, Dict[str, Any]] = {
    SoundCategory.KNOCKING_TAPPING: {
        "name": "Knocking or Tapping Sound Pattern",
        "resembles": "Repetitive rhythmic metallic knocking, tapping, or heavy thudding synchronized with engine RPM.",
        "systems": [
            "Internal reciprocating assembly (connecting rod bearings, main crankshaft bearings)",
            "Piston slap (excessive piston-to-cylinder-wall clearance)",
            "Valvetrain components (hydraulic valve lifter tick, loose rocker arm)",
            "Pre-ignition or engine detonation (spark knock from low octane or carbon deposits)",
        ],
        "other_explanations": [
            "Normal direct-injection high-pressure fuel injector ticking (especially at idle)",
            "EVAP canister purge valve pulsing (normal emissions operation)",
            "Exhaust manifold heat shield vibration mimicking a tap",
        ],
        "safe_checks": [
            "Check engine oil dipstick level when the engine is cold and parked on level ground.",
            "Inspect instrument cluster for oil pressure warning or check-engine lamps.",
            "Note whether the sound is louder during cold start or after reaching operating temperature.",
        ],
        "questions": [
            ContextQuestion(
                id="q_temp",
                question="Is the tapping/knocking sound present on cold startup, or does it get louder as the engine warms up?",
                options=["Cold startup only (fades as warm)", "Present constantly hot or cold", "Louder when engine is fully warmed up", "Not sure"]
            ),
            ContextQuestion(
                id="q_rpm",
                question="Does the rhythm speed up proportionally when you gently press the accelerator?",
                options=["Yes, speeds up directly with RPM", "No, rhythm stays constant regardless of RPM", "Only occurs during deceleration", "Only at idle"]
            ),
            ContextQuestion(
                id="q_oil",
                question="Has the oil warning lamp or check engine light illuminated on your dashboard?",
                options=["No warning lights", "Check Engine Light is ON", "Oil Pressure Light is ON / flickering", "Maintenance Required lamp"]
            ),
        ]
    },
    SoundCategory.RATTLING: {
        "name": "Rattling Sound Pattern",
        "resembles": "Metallic chatter, rapid vibration rattling, or loose hardware buzzing under vibration.",
        "systems": [
            "Exhaust system heat shields (loose clamps or cracked spot welds)",
            "Catalytic converter internal ceramic matrix breakdown",
            "Timing chain slack, guides, or hydraulic tensioner wear",
            "Accessory drive idler or belt tensioner pulley play",
        ],
        "other_explanations": [
            "Loose plastic engine undertray or splash shield hardware",
            "Hood latch or front grille vibration",
            "A/C compressor clutch hub rattle",
        ],
        "safe_checks": [
            "Visually inspect underside of vehicle when cold for hanging heat shields or plastic skid plates.",
            "Tap the exhaust pipe with a rubber mallet while engine is off to reproduce loose heat shield rattles.",
            "Check timing maintenance interval history for timing belt/chain replacement.",
        ],
        "questions": [
            ContextQuestion(
                id="q_loc",
                question="Does the rattle seem to come from beneath the car body or directly inside the engine bay?",
                options=["Underneath vehicle / exhaust area", "Top or front of engine bay", "Near dashboard or glovebox", "Uncertain"]
            ),
            ContextQuestion(
                id="q_speed",
                question="At what vehicle speed or engine condition is the rattle most noticeable?",
                options=["At specific idle RPM (buzzing)", "During initial acceleration (1500-2500 RPM)", "Over road bumps only", "Constant"]
            ),
        ]
    },
    SoundCategory.SQUEALING: {
        "name": "Squealing or Screeching Sound Pattern",
        "resembles": "High-pitched sharp squeal, screech, or shrill friction whine.",
        "systems": [
            "Serpentine accessory drive belt (slipping due to glazing, contamination, or low tension)",
            "Alternator pulley, A/C compressor pulley, or water pump bearing",
            "Drive belt idler pulley or belt tensioner bearing seizure",
            "Brake wear indicator scraping (if sound occurs while vehicle is rolling)",
        ],
        "other_explanations": [
            "Moisture on belt surface on humid or rainy mornings (temporary slip)",
            "Engine vacuum whistle from a torn intake boot or PCV diaphragm",
        ],
        "safe_checks": [
            "With engine OFF and cool, visually check drive belt for cracking, fraying, or oil contamination.",
            "Observe whether squeal occurs primarily when turning the steering wheel to full lock (power steering pump load).",
            "Observe whether squeal triggers when activating the Air Conditioning compressor.",
        ],
        "questions": [
            ContextQuestion(
                id="q_ac",
                question="Does the squealing sound start or change tone when you turn the A/C on or off?",
                options=["Starts when A/C is turned ON", "Stops when A/C is turned ON", "No change with A/C", "Only on first start in the morning"]
            ),
            ContextQuestion(
                id="q_steer",
                question="Does the sound get louder when turning the steering wheel all the way to one side?",
                options=["Yes, loud screech at full lock", "No relation to steering", "Only when braking", "Constant"]
            ),
        ]
    },
    SoundCategory.GRINDING: {
        "name": "Grinding or Mechanical Friction Sound Pattern",
        "resembles": "Harsh metal-on-metal abrasive grinding or coarse friction roar.",
        "systems": [
            "Accessory bearing failure (alternator, water pump, or A/C compressor internal bearings)",
            "Manual transmission clutch throwout (release) bearing or pilot bearing",
            "Automatic transmission torque converter or planetary gear set",
            "Wheel hub bearing (if recording was taken while driving)",
        ],
        "other_explanations": [
            "Brake pads worn down to metal backing plate (if rolling)",
            "Starter motor bendix gear failing to retract after engine starts",
        ],
        "safe_checks": [
            "If manual transmission: press the clutch pedal fully and listen if the sound vanishes or alters pitch.",
            "Check for coolant leaks near the water pump weep hole (with engine off).",
            "Inspect belt pulleys for visible axial wobble while engine is idling at a safe distance.",
        ],
        "questions": [
            ContextQuestion(
                id="q_clutch",
                question="If your vehicle has a manual gearbox, does pressing the clutch pedal change the grinding sound?",
                options=["Sound disappears when clutch is pressed", "Sound appears only when clutch is pressed", "Automatic vehicle", "No change"]
            ),
            ContextQuestion(
                id="q_drive",
                question="Does the grinding occur while stationary in Park/Neutral, or only when moving in gear?",
                options=["Stationary in Park/Neutral", "Only when moving in gear", "Only when starting the engine", "All the time"]
            ),
        ]
    },
    SoundCategory.HISSING: {
        "name": "Hissing or Air Leak Sound Pattern",
        "resembles": "Continuous escaping pressurized air, vacuum intake suction, or hot steam escaping.",
        "systems": [
            "Engine vacuum hose leak (cracked PCV line, brake booster hose, or intake manifold gasket)",
            "Cooling system pressurized leak (radiator pinhole, radiator cap, heater core hose)",
            "Turbocharger boost charge-pipe breach or intercooler hose clamp slip",
            "A/C refrigerant line or expansion valve hiss",
        ],
        "other_explanations": [
            "Normal air intake induction sound on aftermarket cold-air intake filters",
            "A/C expansion valve pressure equalization right after shutting off the engine (normal)",
        ],
        "safe_checks": [
            "DO NOT open the radiator cap or coolant expansion tank while the engine is hot.",
            "Check engine temperature gauge on the dashboard for signs of overheating.",
            "Inspect the ground beneath the engine for sweet-smelling green, blue, or pink coolant droplets.",
        ],
        "questions": [
            ContextQuestion(
                id="q_idle_err",
                question="Does the engine idle roughly or surge up and down in RPM along with the hiss?",
                options=["Yes, erratic/surging idle RPM", "Engine idles smoothly", "Hiss only heard after engine shutdown", "Hiss only when accelerating"]
            ),
            ContextQuestion(
                id="q_coolant",
                question="Is there any sweet syrup smell or white steam visible from the hood or exhaust?",
                options=["Yes, noticeable sweet smell or steam", "No steam or smell", "Coolant level has been dropping", "Not sure"]
            ),
        ]
    },
    SoundCategory.VIBRATION: {
        "name": "Excessive Vibration or Fan Rhythmic Sound Pattern",
        "resembles": "Low-frequency rhythmic drumming, cabin shudder, or unbalanced rotating hum.",
        "systems": [
            "Engine or transmission motor mount failure (degraded rubber or leaked hydraulic fluid)",
            "Radiator cooling fan blade imbalance or cracked fan shroud",
            "Harmonic balancer (crankshaft pulley) rubber elastomer separation",
            "Exhaust system touching vehicle chassis or crossmember",
        ],
        "other_explanations": [
            "Engine cylinder misfire causing heavy low-RPM shudder",
            "A/C condenser fan running at high speed on hot days (normal thermal control)",
        ],
        "safe_checks": [
            "Observe engine movement: have an assistant gently rev the engine in Neutral while you safely observe if the engine twists excessively.",
            "Check cooling fan blades (with engine OFF) for missing or broken plastic fins.",
            "Note if the vibration transmits heavily through the steering wheel or seat cushions at idle.",
        ],
        "questions": [
            ContextQuestion(
                id="q_gear",
                question="Is the vibration worse when holding the brake in Drive vs in Neutral or Park?",
                options=["Much worse in Drive/Reverse under brake", "Same in Park and Neutral", "Only at highway speeds", "Only when fan turns on"]
            ),
        ]
    },
    SoundCategory.CLICKING_TICKING: {
        "name": "Repetitive Clicking or Ticking Sound Pattern",
        "resembles": "Light, rapid, sewing-machine-like metallic clicking or tapping.",
        "systems": [
            "Hydraulic valve lifter (tappet) bleed-down or gummed oil passages",
            "Exhaust manifold hairline crack (clicking mimics valve tick when cold, expands shut when hot)",
            "Direct fuel injectors (piezoelectric/solenoid injectors click loudly under high pressure)",
            "EVAP purge volume control solenoid valve cycling",
        ],
        "other_explanations": [
            "Normal direct injection pulse: modern GDI engines click noticeably like diesel engines.",
            "A/C compressor magnetic clutch engaging and disengaging periodically.",
        ],
        "safe_checks": [
            "Check engine oil level and viscosity: low or overdue engine oil frequently causes hydraulic lifter tick.",
            "Observe if ticking fades completely after 5–10 minutes of driving as engine oil warms and circulates.",
        ],
        "questions": [
            ContextQuestion(
                id="q_fade",
                question="Does the ticking sound quiet down after the engine has run for several minutes?",
                options=["Yes, goes away after warmup", "No, ticks constantly hot or cold", "Gets louder when accelerating", "Only clicks periodically"]
            ),
        ]
    },
    SoundCategory.ENGINE_IDLE_RUNNING: {
        "name": "Normal / Regular Engine Sound Pattern",
        "resembles": "Smooth, consistent combustion hum, uniform exhaust pulse, and steady auxiliary drive rotation.",
        "systems": [
            "Standard internal combustion reciprocating assembly",
            "Normal auxiliary belt drive and alternator rotation",
            "Standard exhaust muffler resonance",
        ],
        "other_explanations": [
            "Normal engine mechanical acoustics without prominent high-amplitude friction or impact signatures.",
            "Ambient sound with baseline engine idle frequency.",
        ],
        "safe_checks": [
            "Monitor dashboard gauges (oil pressure, coolant temperature, battery voltage).",
            "Maintain scheduled routine oil and filter change intervals.",
        ],
        "questions": [
            ContextQuestion(
                id="q_symptom",
                question="Are you experiencing any physical driving symptoms such as loss of power, stalling, or hesitation?",
                options=["No physical symptoms, just checking sound", "Slight power hesitation", "Poor fuel economy", "Engine stalls at stops"]
            ),
        ]
    },
}

# Mapping of YAMNet class index to SoundCategory
YAMNET_CLASS_TO_CATEGORY: Dict[int, SoundCategory] = {
    # Knocking / Tapping
    344: SoundCategory.KNOCKING_TAPPING,  # Engine knocking
    353: SoundCategory.KNOCKING_TAPPING,  # Knock
    485: SoundCategory.CLICKING_TICKING,   # Clicking
    486: SoundCategory.CLICKING_TICKING,   # Clickety-clack
    # Rattling
    130: SoundCategory.RATTLING,           # Rattle
    170: SoundCategory.RATTLING,           # Rattle (instrument)
    # Squealing
    479: SoundCategory.SQUEALING,          # Squeal
    307: SoundCategory.SQUEALING,          # Tire squeal
    327: SoundCategory.SQUEALING,          # Train wheels squealing
    # Grinding
    403: SoundCategory.GRINDING,           # Gears
    # Hissing
    79: SoundCategory.HISSING,             # Hiss
    # Vibration / Fan
    517: SoundCategory.VIBRATION,          # Vibration
    406: SoundCategory.VIBRATION,          # Mechanical fan
    # Regular Engine / Vehicle
    337: SoundCategory.ENGINE_IDLE_RUNNING,  # Engine
    338: SoundCategory.ENGINE_IDLE_RUNNING,  # Light engine (high frequency)
    342: SoundCategory.ENGINE_IDLE_RUNNING,  # Medium engine (mid frequency)
    343: SoundCategory.ENGINE_IDLE_RUNNING,  # Heavy engine (low frequency)
    345: SoundCategory.ENGINE_IDLE_RUNNING,  # Engine starting
    300: SoundCategory.ENGINE_IDLE_RUNNING,  # Motor vehicle (road)
    301: SoundCategory.ENGINE_IDLE_RUNNING,  # Car
    294: SoundCategory.ENGINE_IDLE_RUNNING,  # Vehicle
}


class SoundAnalyzerService:
    """
    Production-grade AI Engine Sound Analysis Service using YAMNet ONNX inference
    and digital signal processing (DSP) metrics.
    """

    def __init__(self):
        self._session: Optional[ort.InferenceSession] = None
        self._class_map: Dict[int, str] = {}
        self._initialized: bool = False
        self._load_class_map()
        self._init_model()

    def _load_class_map(self):
        if YAMNET_CLASS_MAP_PATH.exists():
            try:
                with open(YAMNET_CLASS_MAP_PATH, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        idx = int(row["index"])
                        self._class_map[idx] = row["display_name"]
            except Exception as e:
                logger.warning("Could not read YAMNet class map: %s", e)

    def _init_model(self):
        if YAMNET_MODEL_PATH.exists():
            try:
                sess_opts = ort.SessionOptions()
                sess_opts.inter_op_num_threads = 2
                sess_opts.intra_op_num_threads = 2
                sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                self._session = ort.InferenceSession(
                    str(YAMNET_MODEL_PATH),
                    sess_opts,
                    providers=["CPUExecutionProvider"]
                )
                self._initialized = True
                logger.info("SoundAnalyzerService: YAMNet ONNX model loaded successfully on CPU.")
            except Exception as e:
                logger.error("SoundAnalyzerService: Failed to load YAMNet ONNX session: %s", e)
                self._initialized = False
        else:
            logger.warning("SoundAnalyzerService: Model file '%s' not found.", YAMNET_MODEL_PATH)
            self._initialized = False

    def is_available(self) -> bool:
        return self._initialized and self._session is not None

    def decode_and_normalize_audio(self, raw_bytes: bytes) -> Tuple[np.ndarray, AudioMetrics]:
        """
        Decodes incoming WAV audio bytes, converts to 16kHz mono float32,
        and computes audio quality and DSP metrics.
        """
        if not raw_bytes or len(raw_bytes) < 44:
            metrics = AudioMetrics(
                duration_seconds=0.0,
                sample_rate=16000,
                channels=1,
                rms_energy=0.0,
                peak_amplitude=0.0,
                zero_crossing_rate=0.0,
                spectral_centroid_hz=0.0,
                clipping_ratio=0.0,
                quality_state=AudioQualityState.CORRUPTED,
                quality_message="The audio file contains insufficient or corrupted header data."
            )
            return np.array([], dtype=np.float32), metrics

        try:
            # 1. Read WAV using Scipy
            bio = io.BytesIO(raw_bytes)
            sr, raw_data = scipy.io.wavfile.read(bio)
        except Exception as e:
            logger.warning("Scipy WAV decode failed (%s). Attempting wave module.", e)
            try:
                bio = io.BytesIO(raw_bytes)
                with wave.open(bio, "rb") as wf:
                    sr = wf.getframerate()
                    n_channels = wf.getnchannels()
                    sampwidth = wf.getsampwidth()
                    n_frames = wf.getnframes()
                    frames = wf.readframes(n_frames)
                    if sampwidth == 2:
                        raw_data = np.frombuffer(frames, dtype=np.int16)
                    elif sampwidth == 4:
                        raw_data = np.frombuffer(frames, dtype=np.int32)
                    elif sampwidth == 1:
                        raw_data = np.frombuffer(frames, dtype=np.uint8)
                    else:
                        raise ValueError(f"Unsupported sample width: {sampwidth}")
                    if n_channels > 1:
                        raw_data = raw_data.reshape(-1, n_channels)
            except Exception as inner_e:
                logger.error("Audio decoding completely failed: %s", inner_e)
                metrics = AudioMetrics(
                    duration_seconds=0.0,
                    sample_rate=16000,
                    channels=1,
                    rms_energy=0.0,
                    peak_amplitude=0.0,
                    zero_crossing_rate=0.0,
                    spectral_centroid_hz=0.0,
                    clipping_ratio=0.0,
                    quality_state=AudioQualityState.CORRUPTED,
                    quality_message="Unable to decode audio stream. Please record again in WAV format."
                )
                return np.array([], dtype=np.float32), metrics

        # 2. Handle channels (convert stereo to mono)
        channels = 1
        if raw_data.ndim == 2:
            channels = raw_data.shape[1]
            samples_mono = np.mean(raw_data, axis=1)
        else:
            samples_mono = raw_data.astype(np.float32)

        # 3. Normalize to [-1.0, 1.0] float32
        if raw_data.dtype == np.int16:
            samples_float = samples_mono / 32768.0
        elif raw_data.dtype == np.int32:
            samples_float = samples_mono / 2147483648.0
        elif raw_data.dtype == np.uint8:
            samples_float = (samples_mono - 128.0) / 128.0
        elif np.issubdtype(raw_data.dtype, np.floating):
            samples_float = samples_mono.astype(np.float32)
            max_val = np.max(np.abs(samples_float)) if len(samples_float) > 0 else 1.0
            if max_val > 1.0:
                samples_float = samples_float / max_val
        else:
            samples_float = samples_mono.astype(np.float32)

        samples_float = np.clip(samples_float, -1.0, 1.0)
        orig_len = len(samples_float)
        duration_sec = round(float(orig_len) / float(sr), 2) if sr > 0 else 0.0

        # 4. Resample to 16,000 Hz if needed
        TARGET_SR = 16000
        if sr != TARGET_SR and len(samples_float) > 0:
            try:
                # Use scipy.signal.resample_poly for high-fidelity anti-aliased resampling
                gcd = np.gcd(sr, TARGET_SR)
                up = TARGET_SR // gcd
                down = sr // gcd
                samples_float = scipy.signal.resample_poly(samples_float, up, down).astype(np.float32)
            except Exception as resample_err:
                logger.warning("resample_poly failed (%s), using linear interpolation.", resample_err)
                target_len = int(round(len(samples_float) * TARGET_SR / sr))
                x_orig = np.linspace(0, 1, len(samples_float))
                x_target = np.linspace(0, 1, target_len)
                samples_float = np.interp(x_target, x_orig, samples_float).astype(np.float32)

        # 5. Compute DSP signal metrics
        if len(samples_float) == 0:
            rms_energy = 0.0
            peak_amp = 0.0
            zcr = 0.0
            spectral_centroid = 0.0
            clipping_ratio = 0.0
            quality_state = AudioQualityState.SILENT
            quality_msg = "The recorded audio contains no samples."
        else:
            rms_energy = float(np.sqrt(np.mean(samples_float ** 2)))
            peak_amp = float(np.max(np.abs(samples_float)))
            # Zero-crossing rate
            signs = np.sign(samples_float)
            signs[signs == 0] = 1
            zcr = float(np.mean(np.abs(np.diff(signs))) / 2.0)
            # Spectral centroid calculation
            window_len = min(len(samples_float), 16000)
            fft_mag = np.abs(np.fft.rfft(samples_float[:window_len]))
            fft_freqs = np.fft.rfftfreq(window_len, d=1.0 / TARGET_SR)
            spectral_centroid = float(np.sum(fft_freqs * fft_mag) / (np.sum(fft_mag) + 1e-9))
            # Clipping ratio
            clipping_count = int(np.sum(np.abs(samples_float) >= 0.985))
            clipping_ratio = float(clipping_count / len(samples_float))

            # Quality validation rules
            if duration_sec < 1.0:
                quality_state = AudioQualityState.TOO_SHORT
                quality_msg = f"Audio clip is too brief ({duration_sec}s). Please record at least 2 to 5 seconds of steady engine sound."
            elif duration_sec > 25.0:
                quality_state = AudioQualityState.TOO_LONG
                quality_msg = f"Audio clip exceeds maximum length ({duration_sec}s). Please keep under 20 seconds."
            elif rms_energy < 0.005:
                quality_state = AudioQualityState.SILENT
                quality_msg = "The recording is extremely quiet or silent. Please bring your microphone closer to the engine bay (maintaining a safe distance from moving parts)."
            elif clipping_ratio > 0.08:
                quality_state = AudioQualityState.CLIPPED
                quality_msg = "Audio distortion detected (microphone clipping). The microphone was too close or the engine noise overwhelmed the input gain. Re-record from a slight step back."
            else:
                quality_state = AudioQualityState.VALID
                quality_msg = None

        metrics = AudioMetrics(
            duration_seconds=duration_sec,
            sample_rate=TARGET_SR,
            channels=channels,
            rms_energy=round(rms_energy, 4),
            peak_amplitude=round(peak_amp, 4),
            zero_crossing_rate=round(zcr, 4),
            spectral_centroid_hz=round(spectral_centroid, 1),
            clipping_ratio=round(clipping_ratio, 4),
            quality_state=quality_state,
            quality_message=quality_msg,
        )

        return samples_float, metrics

    def analyze_audio(self, raw_bytes: bytes) -> SoundAnalysisResponse:
        """
        Executes complete end-to-end audio processing pipeline:
        File validation -> DSP metrics -> YAMNet inference -> Confidence evaluation -> Structured response.
        """
        disclaimer_text = (
            "Experimental AI sound analysis. Engine audio alone cannot determine the exact faulty component "
            "or certified mechanical condition. Always keep hands, clothing, and recording devices away from "
            "rotating belts, fans, and hot exhaust surfaces. Consult a certified technician for physical inspection."
        )

        # 1. Decode & normalize
        samples, metrics = self.decode_and_normalize_audio(raw_bytes)

        # Handle State C (Poor quality, silence, clipping, too short, corrupted)
        if metrics.quality_state != AudioQualityState.VALID:
            return SoundAnalysisResponse(
                state=AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED,
                headline="Recording Quality Unsuitable for Analysis",
                summary=metrics.quality_message or "The audio recording could not be evaluated reliably due to acoustic quality issues.",
                primary_prediction=None,
                top_predictions=[],
                metrics=metrics,
                suggested_questions=[],
                disclaimer=disclaimer_text,
                urgency_note="Please record in a quiet environment, holding your phone safely near the front of the vehicle.",
                can_continue_to_rag=False,
            )

        # 2. Check model availability
        if not self.is_available():
            return SoundAnalysisResponse(
                state=AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED,
                headline="AI Sound Analysis Engine Unavailable",
                summary="The neural audio classification model could not be initialized on the server.",
                primary_prediction=None,
                top_predictions=[],
                metrics=metrics,
                suggested_questions=[],
                disclaimer=disclaimer_text,
                urgency_note="Please consult the technical manuals or describe your vehicle symptoms via text or voice.",
                can_continue_to_rag=False,
            )

        # 3. YAMNet Inference
        try:
            # Input name: 'waveform'
            input_name = self._session.get_inputs()[0].name
            outputs = self._session.run(None, {input_name: samples})
            # outputs[0] has shape (num_frames, 521)
            frame_scores = outputs[0]
            # Mean score across all frames
            mean_scores = np.mean(frame_scores, axis=0)
        except Exception as e:
            logger.error("YAMNet inference execution failed: %s", e)
            return SoundAnalysisResponse(
                state=AnalysisResultState.POOR_QUALITY_OR_UNSUPPORTED,
                headline="Inference Processing Error",
                summary="An unexpected error occurred during neural acoustic classification.",
                primary_prediction=None,
                top_predictions=[],
                metrics=metrics,
                suggested_questions=[],
                disclaimer=disclaimer_text,
                urgency_note="Try submitting the recording again or describe the symptom in the AI Assistant.",
                can_continue_to_rag=False,
            )

        # 4. Map AudioSet outputs to Automotive Sound Categories
        cat_scores: Dict[SoundCategory, Tuple[float, int, str]] = {}
        for class_idx, cat in YAMNET_CLASS_TO_CATEGORY.items():
            if class_idx < len(mean_scores):
                score = float(mean_scores[class_idx])
                raw_name = self._class_map.get(class_idx, f"Class {class_idx}")
                if cat not in cat_scores or score > cat_scores[cat][0]:
                    cat_scores[cat] = (score, class_idx, raw_name)

        # Sort categories by score descending
        sorted_cats = sorted(cat_scores.items(), key=lambda item: item[1][0], reverse=True)

        # 5. Build structured predictions
        predictions: List[SoundPrediction] = []
        for cat, (score, c_idx, raw_name) in sorted_cats:
            if score >= 0.03:  # minimum relevance filter
                meta = CATEGORY_METADATA.get(cat, {})
                conf_pct = min(int(round(score * 120)), 96)  # Calibrated percentage for presentation
                predictions.append(
                    SoundPrediction(
                        category=cat,
                        category_name=meta.get("name", cat.value.replace("_", " ").title()),
                        raw_label=raw_name,
                        confidence=round(score, 4),
                        confidence_percent=conf_pct,
                        resembles=meta.get("resembles", "Acoustic pattern observed."),
                        possible_systems=meta.get("systems", []),
                        other_explanations=meta.get("other_explanations", []),
                        safe_preliminary_checks=meta.get("safe_checks", []),
                    )
                )

        # 6. Confidence and Uncertainty Evaluation (State A vs State B)
        # Check if an abnormal mechanical pattern is detected with confidence
        abnormal_cats = [
            p for p in predictions
            if p.category not in (SoundCategory.ENGINE_IDLE_RUNNING, SoundCategory.AMBIENT_NOISE)
        ]

        top_abnormal = abnormal_cats[0] if abnormal_cats else None
        top_overall = predictions[0] if predictions else None

        # State A: Possible sound pattern detected
        if top_abnormal and top_abnormal.confidence >= 0.16:
            primary = top_abnormal
            state = AnalysisResultState.POSSIBLE_PATTERN_DETECTED
            meta = CATEGORY_METADATA.get(primary.category, {})
            headline = f"Possible {primary.category_name} Detected"
            summary = (
                f"This recording contains an acoustic sound pattern resembling {primary.category_name.lower()}. "
                f"Depending on when and where the sound occurs, possible sources may include "
                f"{', '.join(primary.possible_systems[:2])}. This recording alone cannot determine the exact cause."
            )
            suggested_questions = meta.get("questions", [])
            urgency_note = (
                "Critical mechanical safety notice: If accompanied by an oil pressure warning light, "
                "engine temperature spike, or noticeable loss of power, do not continue driving. "
                "Shut off the engine safely and request certified road assistance."
            )
            can_rag = True

        elif top_overall and top_overall.category == SoundCategory.ENGINE_IDLE_RUNNING and top_overall.confidence >= 0.20:
            primary = top_overall
            state = AnalysisResultState.POSSIBLE_PATTERN_DETECTED
            meta = CATEGORY_METADATA.get(primary.category, {})
            headline = "Normal Engine Operation / Idle Acoustics"
            summary = (
                "The recording demonstrates regular engine combustion and idle acoustics without "
                "predominant high-amplitude knocking, screeching, or hissing signatures."
            )
            suggested_questions = meta.get("questions", [])
            urgency_note = "Regular preventative maintenance and routine oil inspections recommended."
            can_rag = True

        else:
            # State B: Low-confidence analysis
            state = AnalysisResultState.LOW_CONFIDENCE
            primary = top_overall
            headline = "Inconclusive Sound Pattern"
            summary = (
                "Unable to reliably identify a distinctive abnormal mechanical sound pattern from this recording. "
                "The acoustic signature may be obscured by ambient environmental noise, wind, or low microphone sensitivity. "
                "Try recording again in a quieter environment, slightly closer to the engine bay, keeping a safe distance from moving parts."
            )
            suggested_questions = [
                ContextQuestion(
                    id="q_manual_symptom",
                    question="What specific symptom or noise prompted you to record this engine sound?",
                    options=["Knocking / tapping", "Squeaking belt", "Whistling / hissing", "Rough shaking idle", "Other noise"]
                )
            ]
            urgency_note = "If you notice sudden vibration, smoke, or dashboard warning lights, do not drive before professional check."
            can_rag = True

        return SoundAnalysisResponse(
            state=state,
            headline=headline,
            summary=summary,
            primary_prediction=primary,
            top_predictions=predictions[:4],
            metrics=metrics,
            suggested_questions=suggested_questions,
            disclaimer=disclaimer_text,
            urgency_note=urgency_note,
            can_continue_to_rag=can_rag,
        )


_sound_service_instance: Optional[SoundAnalyzerService] = None


def get_sound_analyzer_service() -> SoundAnalyzerService:
    global _sound_service_instance
    if _sound_service_instance is None:
        _sound_service_instance = SoundAnalyzerService()
    return _sound_service_instance
