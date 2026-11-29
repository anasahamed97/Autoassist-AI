/**
 * AutoAssist AI - Engine Sound Analyzer (Experimental) Client Module
 *
 * Capabilities:
 *   1. Microphone recording with live audio level meter and 20s auto-stop timer.
 *   2. File upload (.wav, .mp3, .ogg, .m4a, .webm) with 15MB size validation.
 *   3. Client-side audio preview before analysis, with discard/re-record workflow.
 *   4. Client-side audio decoding via AudioContext to normalize all files to 16kHz 16-bit PCM WAV.
 *   5. Communication with /api/sound-analyzer/analyze and /api/sound-analyzer/bridge-to-rag.
 *   6. Seamless RAG integration passing audio findings directly into the factory manual assistant.
 */

(function () {
  const SoundState = {
    mode: "mic", // 'mic' | 'upload'
    isRecording: false,
    audioContext: null,
    mediaStream: null,
    analyser: null,
    processor: null,
    pcmChunks: [],
    sampleRate: 16000,
    timerInterval: null,
    animFrame: null,
    durationSeconds: 0,
    recordedBlob: null,
    currentFileName: "recording.wav",
    lastAnalysis: null,
    contextAnswers: {},
  };

  function escapeHtml(str) {
    if (str == null) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  document.addEventListener("DOMContentLoaded", () => {
    initSoundAnalyzer();
  });

  function initSoundAnalyzer() {
    const recordBtn = document.getElementById("sound-mic-record-btn");
    const stopBtn = document.getElementById("sound-mic-stop-btn");
    const discardBtn = document.getElementById("sound-discard-btn");
    const analyzeBtn = document.getElementById("sound-analyze-btn");
    const dropzone = document.getElementById("sound-upload-dropzone");
    const fileInput = document.getElementById("sound-file-input");
    const bridgeBtn = document.getElementById("sound-bridge-rag-btn");

    if (recordBtn) recordBtn.addEventListener("click", startRecording);
    if (stopBtn) stopBtn.addEventListener("click", stopRecording);
    if (discardBtn) discardBtn.addEventListener("click", discardRecording);
    if (analyzeBtn) analyzeBtn.addEventListener("click", runSoundAnalysis);
    if (bridgeBtn) bridgeBtn.addEventListener("click", continueToAiDiagnosis);

    if (dropzone && fileInput) {
      dropzone.addEventListener("click", () => fileInput.click());
      dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.classList.add("dragover");
      });
      dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
      dropzone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("dragover");
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
          handleSelectedFile(e.dataTransfer.files[0]);
        }
      });
      fileInput.addEventListener("change", (e) => {
        if (e.target.files && e.target.files.length > 0) {
          handleSelectedFile(e.target.files[0]);
        }
      });
    }
  }

  // Switch between Mic and Upload tabs
  window.switchSoundMode = function (mode) {
    SoundState.mode = mode;
    const micZone = document.getElementById("sound-mic-zone");
    const uploadZone = document.getElementById("sound-upload-zone");
    const tabMic = document.getElementById("sound-tab-mic");
    const tabUpload = document.getElementById("sound-tab-upload");

    if (mode === "mic") {
      if (micZone) micZone.style.display = "flex";
      if (uploadZone) uploadZone.style.display = "none";
      if (tabMic) {
        tabMic.classList.add("btn-primary");
        tabMic.classList.remove("btn-icon");
      }
      if (tabUpload) {
        tabUpload.classList.remove("btn-primary");
        tabUpload.classList.add("btn-icon");
      }
    } else {
      if (micZone) micZone.style.display = "none";
      if (uploadZone) uploadZone.style.display = "block";
      if (tabMic) {
        tabMic.classList.remove("btn-primary");
        tabMic.classList.add("btn-icon");
      }
      if (tabUpload) {
        tabUpload.classList.add("btn-primary");
        tabUpload.classList.remove("btn-icon");
      }
    }
  };

  async function startRecording() {
    if (SoundState.isRecording) return;
    discardRecording();

    try {
      SoundState.mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 16000,
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
      });

      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      SoundState.audioContext = new AudioContextClass({ sampleRate: 16000 });
      SoundState.sampleRate = SoundState.audioContext.sampleRate || 16000;

      const source = SoundState.audioContext.createMediaStreamSource(SoundState.mediaStream);
      SoundState.analyser = SoundState.audioContext.createAnalyser();
      SoundState.analyser.fftSize = 256;

      // 4096 buffer size
      SoundState.processor = SoundState.audioContext.createScriptProcessor(4096, 1, 1);
      SoundState.pcmChunks = [];

      SoundState.processor.onaudioprocess = (e) => {
        if (!SoundState.isRecording) return;
        const channelData = e.inputBuffer.getChannelData(0);
        SoundState.pcmChunks.push(new Float32Array(channelData));
      };

      source.connect(SoundState.analyser);
      SoundState.analyser.connect(SoundState.processor);
      SoundState.processor.connect(SoundState.audioContext.destination);

      SoundState.isRecording = true;
      SoundState.durationSeconds = 0;

      // UI updates
      const micBtn = document.getElementById("sound-mic-record-btn");
      const stopBtn = document.getElementById("sound-mic-stop-btn");
      if (micBtn) micBtn.classList.add("recording");
      if (stopBtn) stopBtn.style.display = "inline-flex";

      // Start timer
      updateTimerDisplay(0);
      SoundState.timerInterval = setInterval(() => {
        SoundState.durationSeconds += 0.5;
        updateTimerDisplay(SoundState.durationSeconds);

        // Auto-stop at 20 seconds limit
        if (SoundState.durationSeconds >= 20.0) {
          stopRecording();
        }
      }, 500);

      // Start visualizer
      startLevelMeter();
    } catch (err) {
      console.error("Microphone access error:", err);
      alert("Microphone Access Denied: Please enable microphone permissions in your browser to record engine sounds.");
    }
  }

  function startLevelMeter() {
    const meterFill = document.getElementById("sound-meter-fill");
    const dataArray = new Uint8Array(SoundState.analyser.frequencyBinCount);

    function draw() {
      if (!SoundState.isRecording) {
        if (meterFill) meterFill.style.width = "0%";
        return;
      }
      SoundState.analyser.getByteFrequencyData(dataArray);
      let sum = 0;
      for (let i = 0; i < dataArray.length; i++) {
        sum += dataArray[i];
      }
      const avg = sum / dataArray.length;
      const pct = Math.min(Math.round((avg / 128) * 100), 100);
      if (meterFill) meterFill.style.width = pct + "%";
      SoundState.animFrame = requestAnimationFrame(draw);
    }
    draw();
  }

  async function stopRecording() {
    if (!SoundState.isRecording) return;
    SoundState.isRecording = false;

    clearInterval(SoundState.timerInterval);
    if (SoundState.animFrame) cancelAnimationFrame(SoundState.animFrame);

    const micBtn = document.getElementById("sound-mic-record-btn");
    const stopBtn = document.getElementById("sound-mic-stop-btn");
    if (micBtn) micBtn.classList.remove("recording");
    if (stopBtn) stopBtn.style.display = "none";

    const meterFill = document.getElementById("sound-meter-fill");
    if (meterFill) meterFill.style.width = "0%";

    if (SoundState.processor) {
      try {
        SoundState.processor.disconnect();
      } catch (e) {}
    }
    if (SoundState.mediaStream) {
      SoundState.mediaStream.getTracks().forEach((t) => t.stop());
    }
    if (SoundState.audioContext && SoundState.audioContext.state !== "closed") {
      try {
        await SoundState.audioContext.close();
      } catch (e) {}
    }

    // Merge PCM chunks
    let totalLength = 0;
    for (const chunk of SoundState.pcmChunks) {
      totalLength += chunk.length;
    }
    const merged = new Float32Array(totalLength);
    let offset = 0;
    for (const chunk of SoundState.pcmChunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }

    if (merged.length < 8000) {
      alert("Recording was too short (under 1 second). Please record at least 2–5 seconds.");
      discardRecording();
      return;
    }

    // Encode to standard 16-bit PCM WAV
    SoundState.recordedBlob = encodeWAV(merged, SoundState.sampleRate);
    SoundState.currentFileName = `engine_recording_${Date.now()}.wav`;

    showPreviewPanel(SoundState.recordedBlob);
  }

  async function handleSelectedFile(file) {
    if (!file) return;

    // Validate size (15 MB max)
    const MAX_MB = 15;
    if (file.size > MAX_MB * 1024 * 1024) {
      alert(`File exceeds maximum size of ${MAX_MB} MB. Please upload a smaller audio clip.`);
      return;
    }

    // Validate format
    const validExts = [".wav", ".mp3", ".ogg", ".m4a", ".webm", ".aac", ".flac"];
    const ext = file.name.substring(file.name.lastIndexOf(".")).toLowerCase();
    if (!validExts.includes(ext) && !file.type.startsWith("audio/")) {
      alert("Unsupported audio file format. Please upload a .wav, .mp3, .ogg, or .webm audio clip.");
      return;
    }

    const dropzoneText = document.getElementById("sound-dropzone-filename");
    if (dropzoneText) dropzoneText.innerText = `${file.name} (${(file.size / (1024 * 1024)).toFixed(2)} MB)`;

    // Decode in client memory to normalize to 16kHz WAV
    try {
      const arrayBuf = await file.arrayBuffer();
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioContextClass();
      const audioBuffer = await ctx.decodeAudioData(arrayBuf);
      ctx.close();

      // Check duration
      if (audioBuffer.duration > 22.0) {
        alert(`Audio duration is ${audioBuffer.duration.toFixed(1)}s, exceeding the 20s limit. Please upload a shorter clip.`);
        return;
      }
      if (audioBuffer.duration < 1.0) {
        alert("Audio clip is under 1 second. Please upload a clip between 2 and 20 seconds.");
        return;
      }

      // Extract mono samples & downsample to 16kHz if needed
      const monoData = audioBuffer.getChannelData(0);
      const resampled = resampleAudioData(monoData, audioBuffer.sampleRate, 16000);
      SoundState.recordedBlob = encodeWAV(resampled, 16000);
      SoundState.currentFileName = file.name;

      showPreviewPanel(SoundState.recordedBlob);
    } catch (err) {
      console.warn("Could not decode via AudioContext, falling back to raw file upload:", err);
      SoundState.recordedBlob = file;
      SoundState.currentFileName = file.name;
      showPreviewPanel(file);
    }
  }

  function resampleAudioData(samples, origSr, targetSr) {
    if (origSr === targetSr) return samples;
    const ratio = targetSr / origSr;
    const newLen = Math.round(samples.length * ratio);
    const result = new Float32Array(newLen);
    for (let i = 0; i < newLen; i++) {
      const origIdx = i / ratio;
      const low = Math.floor(origIdx);
      const high = Math.min(low + 1, samples.length - 1);
      const frac = origIdx - low;
      result[i] = samples[low] * (1 - frac) + samples[high] * frac;
    }
    return result;
  }

  function encodeWAV(samples, sampleRate) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);

    const writeString = (v, offset, str) => {
      for (let i = 0; i < str.length; i++) {
        v.setUint8(offset + i, str.charCodeAt(i));
      }
    };

    writeString(view, 0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeString(view, 8, "WAVE");
    writeString(view, 12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true); // PCM
    view.setUint16(22, 1, true); // Mono
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(view, 36, "data");
    view.setUint32(40, samples.length * 2, true);

    let offset = 44;
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      offset += 2;
    }

    return new Blob([view], { type: "audio/wav" });
  }

  function showPreviewPanel(blob) {
    const panel = document.getElementById("sound-preview-panel");
    const audioEl = document.getElementById("sound-audio-preview");
    if (!panel || !audioEl) return;

    const url = URL.createObjectURL(blob);
    audioEl.src = url;
    panel.style.display = "flex";

    // Scroll to preview smoothly
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function discardRecording() {
    SoundState.recordedBlob = null;
    SoundState.durationSeconds = 0;
    SoundState.contextAnswers = {};
    updateTimerDisplay(0);

    const panel = document.getElementById("sound-preview-panel");
    const audioEl = document.getElementById("sound-audio-preview");
    const resultsContainer = document.getElementById("sound-results-container");
    const dropzoneText = document.getElementById("sound-dropzone-filename");
    const fileInput = document.getElementById("sound-file-input");

    if (panel) panel.style.display = "none";
    if (audioEl) {
      audioEl.pause();
      audioEl.src = "";
    }
    if (resultsContainer) resultsContainer.style.display = "none";
    if (dropzoneText) dropzoneText.innerText = "Drag & drop engine sound clip here, or click to browse (.wav, .mp3, .ogg, .webm)";
    if (fileInput) fileInput.value = "";
  }

  function updateTimerDisplay(sec) {
    const timerEl = document.getElementById("sound-timer-val");
    if (!timerEl) return;
    const s = Math.floor(sec);
    const ms = Math.floor((sec % 1) * 10);
    const pad = (n) => (n < 10 ? "0" + n : n);
    timerEl.innerText = `00:${pad(s)}.${ms} / 00:20`;
  }

  async function runSoundAnalysis() {
    if (!SoundState.recordedBlob) {
      alert("Please record or upload an engine audio clip first.");
      return;
    }

    const progressBox = document.getElementById("sound-progress-box");
    const progressStatus = document.getElementById("sound-progress-status");
    const resultsContainer = document.getElementById("sound-results-container");

    if (progressBox) progressBox.style.display = "block";
    if (resultsContainer) resultsContainer.style.display = "none";
    if (progressStatus) progressStatus.innerText = "Processing audio signal & extracting spectrogram...";

    const formData = new FormData();
    formData.append("audio_file", SoundState.recordedBlob, SoundState.currentFileName);

    try {
      if (progressStatus) progressStatus.innerText = "Running YAMNet neural sound classifier...";

      const resp = await fetch("/api/sound-analyzer/analyze", {
        method: "POST",
        body: formData,
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `Server error (${resp.status})`);
      }

      const data = await resp.json();
      SoundState.lastAnalysis = data;
      renderAnalysisResults(data);
    } catch (err) {
      console.error("Sound analysis error:", err);
      alert("Audio Analysis Error: " + err.message);
    } finally {
      if (progressBox) progressBox.style.display = "none";
    }
  }

  function renderAnalysisResults(data) {
    const container = document.getElementById("sound-results-container");
    if (!container) return;

    // 1. Status Banner styling
    const banner = document.getElementById("sound-result-banner");
    const bannerIcon = document.getElementById("sound-banner-icon");
    const bannerHeadline = document.getElementById("sound-banner-headline");
    const bannerSummary = document.getElementById("sound-banner-summary");

    if (banner) {
      banner.className = "sound-result-banner";
      if (data.state === "possible_pattern_detected") {
        banner.classList.add("success");
        if (bannerIcon) bannerIcon.innerText = "🔍";
      } else if (data.state === "low_confidence") {
        banner.classList.add("warning");
        if (bannerIcon) bannerIcon.innerText = "⚠️";
      } else {
        banner.classList.add("error");
        if (bannerIcon) bannerIcon.innerText = "🛑";
      }
    }

    if (bannerHeadline) bannerHeadline.innerText = data.headline;
    if (bannerSummary) bannerSummary.innerText = data.summary;

    // 2. Primary Prediction Card
    const predCard = document.getElementById("sound-primary-pred-card");
    if (predCard) {
      if (data.primary_prediction) {
        predCard.style.display = "block";
        const p = data.primary_prediction;
        document.getElementById("sound-pred-title").innerText = p.category_name;
        document.getElementById("sound-pred-confidence").innerText = `Confidence: ${p.confidence_percent}%`;
        document.getElementById("sound-pred-resembles").innerText = p.resembles;

        // Possible Systems
        const sysList = document.getElementById("sound-pred-systems");
        if (sysList) {
          sysList.innerHTML = p.possible_systems.map((s) => `<li>${s}</li>`).join("");
        }

        // Other Explanations
        const otherList = document.getElementById("sound-pred-other");
        if (otherList) {
          otherList.innerHTML = p.other_explanations.map((o) => `<li>${o}</li>`).join("");
        }

        // Safe Checks
        const checksList = document.getElementById("sound-pred-checks");
        if (checksList) {
          checksList.innerHTML = p.safe_preliminary_checks.map((c) => `<li>${c}</li>`).join("");
        }
      } else {
        predCard.style.display = "none";
      }
    }

    // 3. Audio Signal Metrics
    if (data.metrics) {
      const m = data.metrics;
      document.getElementById("metric-sound-duration").innerText = `${m.duration_seconds}s`;
      document.getElementById("metric-sound-sr").innerText = `${m.sample_rate} Hz`;
      document.getElementById("metric-sound-rms").innerText = `${m.rms_energy}`;
      document.getElementById("metric-sound-peak").innerText = `${m.peak_amplitude}`;
      document.getElementById("metric-sound-centroid").innerText = `${m.spectral_centroid_hz} Hz`;
      document.getElementById("metric-sound-clipping").innerText = `${(m.clipping_ratio * 100).toFixed(1)}%`;
    }

    // 4. Suggested Context Questions
    const questionsContainer = document.getElementById("sound-context-questions-container");
    if (questionsContainer) {
      if (data.suggested_questions && data.suggested_questions.length > 0) {
        questionsContainer.style.display = "block";
        const qListEl = document.getElementById("sound-context-questions-list");
        if (qListEl) {
          qListEl.innerHTML = data.suggested_questions
            .map(
              (q) => `
            <div style="margin-bottom: 1rem;">
              <div style="font-size: 0.88rem; font-weight: 700; color: var(--text-main); margin-bottom: 0.35rem;">
                ${escapeHtml(q.question)}
              </div>
              <div class="quick-chips sound-context-chip-group" data-question-id="${escapeHtml(q.id)}">
                ${q.options
                  .map(
                    (opt) => `
                  <button type="button" class="chip sound-context-chip" data-qid="${escapeHtml(q.id)}" data-option="${escapeHtml(opt)}">
                    ${escapeHtml(opt)}
                  </button>
                `
                  )
                  .join("")}
              </div>
            </div>
          `
            )
            .join("");

          // Attach click listeners directly to each chip
          qListEl.querySelectorAll(".sound-context-chip").forEach((chip) => {
            chip.addEventListener("click", (e) => {
              e.preventDefault();
              e.stopPropagation();
              const qId = chip.getAttribute("data-qid");
              const optionVal = chip.getAttribute("data-option");
              const group = chip.closest(".sound-context-chip-group");
              const wasSelected = chip.classList.contains("selected");

              if (group) {
                group.querySelectorAll(".sound-context-chip").forEach((c) => c.classList.remove("selected"));
              }

              if (wasSelected) {
                delete SoundState.contextAnswers[qId];
              } else {
                chip.classList.add("selected");
                SoundState.contextAnswers[qId] = optionVal;
              }
            });
          });
        }
      } else {
        questionsContainer.style.display = "none";
      }
    }

    // 5. Disclaimer & Urgency Note
    const disclaimerEl = document.getElementById("sound-result-disclaimer");
    if (disclaimerEl) disclaimerEl.innerText = data.disclaimer;
    const urgencyEl = document.getElementById("sound-result-urgency");
    if (urgencyEl) urgencyEl.innerText = data.urgency_note;

    // 6. Bridge Button
    const bridgeSection = document.getElementById("sound-bridge-action-section");
    if (bridgeSection) {
      bridgeSection.style.display = data.can_continue_to_rag ? "block" : "none";
    }

    container.style.display = "block";
    container.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  window.selectContextChip = function (qId, optionVal, chipEl) {
    const group = chipEl.parentElement;
    group.querySelectorAll(".sound-context-chip").forEach((c) => c.classList.remove("selected"));
    chipEl.classList.add("selected");
    SoundState.contextAnswers[qId] = optionVal;
  };

  async function continueToAiDiagnosis() {
    if (!SoundState.lastAnalysis) return;

    const analysis = SoundState.lastAnalysis;
    const veh = window.state && window.state.activeVehicle ? window.state.activeVehicle : {};
    const currentLang = (window.i18n && window.i18n.currentLang) || "en";

    const payload = {
      sound_category: analysis.primary_prediction ? analysis.primary_prediction.category : "inconclusive",
      confidence: analysis.primary_prediction ? analysis.primary_prediction.confidence : 0.0,
      headline: analysis.headline,
      vehicle_make: veh.make || "Generic",
      vehicle_model: veh.model || "Generic",
      vehicle_year: veh.year || 2022,
      fuel_type: veh.fuel_type || "Petrol",
      mileage_km: veh.odometer || veh.mileage_km || 45000,
      user_symptoms: document.getElementById("sound-user-extra-symptoms") ? document.getElementById("sound-user-extra-symptoms").value.trim() : "",
      context_answers: SoundState.contextAnswers,
      language: currentLang,
    };

    const bridgeBtn = document.getElementById("sound-bridge-rag-btn");
    const origText = bridgeBtn ? bridgeBtn.innerHTML : "";
    if (bridgeBtn) {
      bridgeBtn.disabled = true;
      bridgeBtn.innerHTML = "Consulting Technical Service Manuals...";
    }

    try {
      const resp = await fetch("/api/sound-analyzer/bridge-to-rag", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `Server error (${resp.status})`);
      }

      const bridgeData = await resp.json();
      renderBridgeModal(bridgeData);
    } catch (err) {
      console.error("RAG Bridge error:", err);
      alert("Error generating RAG diagnosis: " + err.message);
    } finally {
      if (bridgeBtn) {
        bridgeBtn.disabled = false;
        bridgeBtn.innerHTML = origText;
      }
    }
  }

  function renderBridgeModal(data) {
    const modal = document.getElementById("sound-rag-modal");
    if (!modal) return;

    const summaryEl = document.getElementById("sound-rag-summary");
    const queryEl = document.getElementById("sound-rag-query");
    const alignmentEl = document.getElementById("sound-rag-alignment");
    const advisoryEl = document.getElementById("sound-rag-advisory");

    if (summaryEl) summaryEl.innerText = data.sound_analysis_summary;
    if (queryEl) queryEl.innerText = data.integrated_query;
    if (alignmentEl) alignmentEl.innerText = data.audio_rag_alignment;
    if (advisoryEl) advisoryEl.innerText = data.safety_advisory;

    // RAG simple explanation
    const rag = data.rag_result;
    if (rag && rag.simple_explanation) {
      const exp = rag.simple_explanation;
      document.getElementById("sound-rag-meaning").innerText = exp.what_does_it_mean || "";
      document.getElementById("sound-rag-causes").innerText = exp.why_does_it_happen || "";
      document.getElementById("sound-rag-symptoms").innerText = exp.symptoms_you_might_notice || "";
      document.getElementById("sound-rag-steps").innerText = exp.what_should_you_do || "";
      document.getElementById("sound-rag-mechanic").innerText = exp.when_to_visit_mechanic || "";
      document.getElementById("sound-rag-warnings").innerText = exp.safety_warnings || "";

      // Questions to ask mechanic
      const qList = document.getElementById("sound-rag-questions-list");
      if (qList && exp.suggested_mechanic_questions) {
        qList.innerHTML = exp.suggested_mechanic_questions.map((q) => `<li>${q}</li>`).join("");
      }
    }

    // Technical manual citations
    const chunksList = document.getElementById("sound-rag-chunks-list");
    if (chunksList && rag && rag.technical_passages) {
      chunksList.innerHTML = rag.technical_passages
        .map(
          (p) => `
        <div class="rag-chunk-card" style="margin-bottom: 0.75rem;">
          <div style="display: flex; justify-content: space-between; font-size: 0.75rem; color: var(--accent-cyan); margin-bottom: 0.25rem;">
            <span><strong>Manual Source:</strong> ${p.metadata && p.metadata.manual_title ? p.metadata.manual_title : "OEM Factory Manual"}</span>
            <span>Similarity: ${(p.similarity * 100).toFixed(1)}%</span>
          </div>
          <div style="font-size: 0.82rem; color: var(--text-muted); line-height: 1.5;">${p.content}</div>
        </div>
      `
        )
        .join("");
    }

    modal.classList.add("open");
  }

  // Close modal helper
  window.closeSoundRagModal = function () {
    const modal = document.getElementById("sound-rag-modal");
    if (modal) modal.classList.remove("open");
  };
})();
