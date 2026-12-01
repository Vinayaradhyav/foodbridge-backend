import os
import importlib
import importlib.util
import io
import time
import uuid
import logging
import httpx
from typing import Optional, Dict, Any
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, status
from pydantic import BaseModel

logger = logging.getLogger("food_bridge.stt")

router = APIRouter(prefix="/stt", tags=["Speech-to-Text (STT)"])

# Standard regional locale mappings
LOCALE_MAP = {
    "en": "en-IN",
    "en-in": "en-IN",
    "en_in": "en-IN",
    "kn": "kn-IN",
    "kn-in": "kn-IN",
    "kn_in": "kn-IN",
    "hi": "hi-IN",
    "hi-in": "hi-IN",
    "hi_in": "hi-IN",
    "ta": "ta-IN",
    "ta-in": "ta-IN",
    "ta_in": "ta-IN",
    "te": "te-IN",
    "te-in": "te-IN",
    "te_in": "te-IN",
}

class STTResponse(BaseModel):
    transcript: str
    language: str
    confidence: float
    provider: str
    duration_seconds: Optional[float] = None
    audio_format: Optional[str] = None
    words_count: int = 0

def normalize_locale(lang: Optional[str]) -> str:
    if not lang:
        return "en-IN"
    clean = lang.strip().lower()
    return LOCALE_MAP.get(clean, clean if "-" in clean or "_" in clean else f"{clean}-IN")

def get_base_lang(locale: str) -> str:
    return locale.split("-")[0].split("_")[0].lower()

async def transcribe_with_groq(audio_bytes: bytes, filename: str, language: str, api_key: str) -> Dict[str, Any]:
    url = "https://api.groq.com/openai/v1/audio/transcriptions"
    base_lang = get_base_lang(language)
    headers = {"Authorization": f"Bearer {api_key}"}
    files = {"file": (filename or "audio.m4a", audio_bytes, "audio/m4a")}
    data = {
        "model": os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo"),
        "language": base_lang if base_lang in ("en", "hi", "ta", "te", "kn") else "en",
        "response_format": "verbose_json",
        "temperature": 0.0,
    }
    async with httpx.AsyncClient(timeout=35.0) as client:
        resp = await client.post(url, headers=headers, files=files, data=data)
        if resp.status_code != 200:
            logger.warning(f"Groq STT failed with status {resp.status_code}: {resp.text}")
            raise RuntimeError(f"Groq STT error: {resp.text}")
        result = resp.json()
        transcript = result.get("text", "").strip()
        duration = result.get("duration", None)
        return {
            "transcript": transcript,
            "language": normalize_locale(language),
            "confidence": 0.95,
            "provider": "groq_whisper",
            "duration_seconds": float(duration) if duration else None,
        }

async def transcribe_with_sarvam(audio_bytes: bytes, filename: str, language: str, api_key: str) -> Dict[str, Any]:
    url = "https://api.sarvam.ai/speech-to-text"
    headers = {"api-subscription-key": api_key}
    files = {"file": (filename or "audio.wav", audio_bytes, "audio/wav")}
    base_lang = get_base_lang(language)
    lang_code = f"{base_lang}-IN" if base_lang in ("kn", "hi", "ta", "te") else "en-IN"
    data = {
        "model": os.getenv("SARVAM_STT_MODEL", "saaras:v1"),
        "language_code": lang_code,
        "with_diarization": "false"
    }
    async with httpx.AsyncClient(timeout=35.0) as client:
        resp = await client.post(url, headers=headers, files=files, data=data)
        if resp.status_code != 200:
            logger.warning(f"Sarvam STT failed with status {resp.status_code}: {resp.text}")
            raise RuntimeError(f"Sarvam STT error: {resp.text}")
        result = resp.json()
        transcript = result.get("transcript", "").strip()
        return {
            "transcript": transcript,
            "language": lang_code,
            "confidence": 0.96,
            "provider": "sarvam_ai",
            "duration_seconds": None,
        }

async def transcribe_with_openai(audio_bytes: bytes, filename: str, language: str, api_key: str) -> Dict[str, Any]:
    url = "https://api.openai.com/v1/audio/transcriptions"
    base_lang = get_base_lang(language)
    headers = {"Authorization": f"Bearer {api_key}"}
    files = {"file": (filename or "audio.m4a", audio_bytes, "audio/m4a")}
    data = {
        "model": "whisper-1",
        "language": base_lang if base_lang in ("en", "hi", "ta", "te", "kn") else "en",
        "response_format": "json"
    }
    async with httpx.AsyncClient(timeout=40.0) as client:
        resp = await client.post(url, headers=headers, files=files, data=data)
        if resp.status_code != 200:
            logger.warning(f"OpenAI Whisper failed with status {resp.status_code}: {resp.text}")
            raise RuntimeError(f"OpenAI Whisper error: {resp.text}")
        result = resp.json()
        transcript = result.get("text", "").strip()
        return {
            "transcript": transcript,
            "language": normalize_locale(language),
            "confidence": 0.93,
            "provider": "openai_whisper",
            "duration_seconds": None,
        }

def _prepare_clean_pcm_wav(audio_bytes: bytes) -> bytes:
    """Normalizes WAV PCM (mono 16kHz int16, DC-centered, trimmed silence, boosted quiet mic gain) for accurate STT."""
    try:
        import io as _io
        import wave as _wave
        import numpy as _np

        with _wave.open(_io.BytesIO(audio_bytes), "rb") as wf:
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())

        if not raw or sw not in (1, 2, 4):
            return audio_bytes

        dtype = {1: _np.uint8, 2: _np.int16, 4: _np.int32}[sw]
        arr = _np.frombuffer(raw, dtype=dtype).astype(_np.float64)
        if sw == 1:
            arr = (arr - 128.0) / 128.0
        elif sw == 2:
            arr = arr / 32768.0
        else:
            arr = arr / 2147483648.0

        if n_ch > 1:
            arr = arr.reshape(-1, n_ch).mean(axis=1)

        if arr.size == 0:
            return audio_bytes

        # Remove DC offset
        arr = arr - _np.mean(arr)

        # Trim dead leading/trailing silence while keeping 250ms padding
        peak_raw = float(_np.max(_np.abs(arr)))
        if peak_raw > 0.002:
            thresh = max(0.006, peak_raw * 0.04)
            active = _np.where(_np.abs(arr) >= thresh)[0]
            if active.size > 0:
                pad = int(sr * 0.25)
                s_idx = max(0, int(active[0]) - pad)
                e_idx = min(arr.size, int(active[-1]) + pad)
                arr = arr[s_idx:e_idx]

        # Resample to 16000 Hz if captured at higher sample rate (e.g., 22050/44100/48000 Hz)
        target_sr = 16000
        if sr != target_sr and arr.size > 16:
            new_len = max(1, int(round(arr.size * (target_sr / float(sr)))))
            old_x = _np.linspace(0.0, 1.0, arr.size, endpoint=False)
            new_x = _np.linspace(0.0, 1.0, new_len, endpoint=False)
            arr = _np.interp(new_x, old_x, arr)
            sr = target_sr

        # Normalize quiet mobile mic gain smoothly to 80% full scale
        peak = float(_np.max(_np.abs(arr)))
        if peak > 0.001:
            gain = min(18.0, 0.80 / peak)
            arr = _np.clip(arr * gain, -0.98, 0.98)

        # Pad 0.6s clean silence at start & end so speech engines don't clip initial/final words
        pad_zero = _np.zeros(int(sr * 0.6), dtype=_np.float64)
        arr = _np.concatenate([pad_zero, arr, pad_zero])

        pcm16 = (arr * 32767.0).astype(_np.int16)
        out_buf = _io.BytesIO()
        with _wave.open(out_buf, "wb") as out_wf:
            out_wf.setnchannels(1)
            out_wf.setsampwidth(2)
            out_wf.setframerate(sr)
            out_wf.writeframes(pcm16.tobytes())
        return out_buf.getvalue()
    except Exception as norm_err:
        logger.debug(f"WAV normalization skipped: {norm_err}")
        return audio_bytes


def _split_wav_chunks(wav_bytes: bytes, chunk_sec: float = 6.5, overlap_sec: float = 0.8):
    """Splits long WAV clips into overlapping segments so Google Web Speech captures full sentences."""
    import io as _io
    import wave as _wave
    with _wave.open(_io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        n_ch = wf.getnchannels()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    duration = n_frames / float(sr or 16000)
    if duration <= chunk_sec + 1.0:
        return [wav_bytes]
    step = max(1, int((chunk_sec - overlap_sec) * sr))
    win = int(chunk_sec * sr)
    bps = n_ch * sw
    chunks = []
    pos = 0
    while pos < n_frames:
        seg = raw[pos * bps : min(n_frames, pos + win) * bps]
        if len(seg) > bps * int(sr * 0.4):
            buf = _io.BytesIO()
            with _wave.open(buf, "wb") as cwf:
                cwf.setnchannels(n_ch)
                cwf.setsampwidth(sw)
                cwf.setframerate(sr)
                cwf.writeframes(seg)
            chunks.append(buf.getvalue())
        pos += step
    return chunks or [wav_bytes]


def transcribe_local_fallback(audio_bytes: bytes, filename: str, language: str) -> Dict[str, Any]:
    # 1. Try SpeechRecognition (Google Web Speech API) on normalized/amplified WAV clips
    if importlib.util.find_spec("speech_recognition") is not None:
        try:
            sr = importlib.import_module("speech_recognition")
            import tempfile
            ext = os.path.splitext(filename or "audio.wav")[1].lower() or ".wav"
            if ext == ".wav":
                clean_wav = _prepare_clean_pcm_wav(audio_bytes)
                norm = normalize_locale(language)
                base = get_base_lang(norm)
                candidate_locales = []
                preferred_seq = ("en-IN", "en-US", "en-GB") if base == "en" else (norm, f"{base}-IN", "en-IN", "en-US")
                for loc in preferred_seq:
                    if loc not in candidate_locales:
                        candidate_locales.append(loc)

                recognizer = sr.Recognizer()
                chunks = _split_wav_chunks(clean_wav)

                def _recognize_single(wav_seg: bytes, lang_code: str) -> str:
                    tmp_path = None
                    try:
                        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                            tmp.write(wav_seg)
                            tmp_path = tmp.name
                        with sr.AudioFile(tmp_path) as source:
                            audio_data = recognizer.record(source)
                        for attempt in range(2):
                            try:
                                out = str(recognizer.recognize_google(audio_data, language=lang_code)).strip()
                                if out:
                                    return out
                            except sr.UnknownValueError:
                                break
                            except sr.RequestError as req_err:
                                logger.info(f"Google STT transient error ({lang_code}, attempt {attempt+1}): {req_err}")
                                time.sleep(0.25)
                    finally:
                        if tmp_path and os.path.exists(tmp_path):
                            os.remove(tmp_path)
                    return ""

                for cand_loc in candidate_locales:
                    parts = []
                    for ch in chunks:
                        seg_txt = _recognize_single(ch, cand_loc)
                        if seg_txt:
                            parts.append(seg_txt)
                    merged_txt = " ".join(parts).strip()
                    if merged_txt:
                        return {
                            "transcript": merged_txt,
                            "language": cand_loc,
                            "confidence": 0.91,
                            "provider": "google_web_speech_normalized",
                            "duration_seconds": round(max(1.0, len(clean_wav) / 32000.0), 1),
                        }
        except Exception as e:
            logger.warning(f"SpeechRecognition init notice: {e}")

    # 2. Check if faster-whisper or whisper is installed dynamically
    if importlib.util.find_spec("faster_whisper") is not None:
        try:
            fw_mod = importlib.import_module("faster_whisper")
            WhisperModel = getattr(fw_mod, "WhisperModel")
            import tempfile
            ext = os.path.splitext(filename or "temp.m4a")[1] or ".m4a"
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp.write(audio_bytes)
                tmp_path = tmp.name
            try:
                model = WhisperModel("base", device="cpu", compute_type="int8")
                segments, info = model.transcribe(tmp_path, language=get_base_lang(language))
                text = " ".join([s.text for s in segments]).strip()
                return {
                    "transcript": text,
                    "language": normalize_locale(language),
                    "confidence": 0.88,
                    "provider": "faster_whisper_local",
                    "duration_seconds": float(info.duration) if hasattr(info, "duration") else None,
                }
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
        except Exception:
            pass

    if importlib.util.find_spec("whisper") is not None:
        try:
            whisper_mod = importlib.import_module("whisper")
            import tempfile
            ext = os.path.splitext(filename or "temp.m4a")[1] or ".m4a"
            with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
                tmp.write(audio_bytes)
                tmp_path = tmp.name
            try:
                model = whisper_mod.load_model("base")
                res = model.transcribe(tmp_path, language=get_base_lang(language))
                text = res.get("text", "").strip()
                return {
                    "transcript": text,
                    "language": normalize_locale(language),
                    "confidence": 0.85,
                    "provider": "openai_whisper_local",
                    "duration_seconds": None,
                }
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
        except Exception:
            pass

    # No recognized speech available (return empty transcript instead of fabricated text)
    file_size = len(audio_bytes)
    return {
        "transcript": "",
        "language": normalize_locale(language),
        "confidence": 0.0,
        "provider": "no_speech_detected",
        "duration_seconds": round(max(1.0, file_size / 32000.0), 1),
    }

@router.post("/transcribe", response_model=STTResponse)
async def transcribe_audio(
    audio: UploadFile = File(..., description="Recorded audio clip (.m4a, .wav, .mp3, .webm)"),
    language: Optional[str] = Form("en", description="Target recognition language code (e.g., en, kn, hi, ta, te)"),
):
    """
    Multilingual Audio Speech-to-Text (STT) transcription endpoint.
    Accepts multipart/form-data audio file and returns clean transcript with confidence and provider info.
    Pluggable providers:
    1. Sarvam AI (Indic speech) if SARVAM_API_KEY is configured
    2. Groq Whisper (Ultra-low-latency) if GROQ_API_KEY is configured
    3. OpenAI Whisper if OPENAI_API_KEY is configured
    4. Local faster-whisper / fallback engine for offline execution
    """
    if not audio:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No audio file uploaded.")

    audio_bytes = await audio.read()
    if not audio_bytes or len(audio_bytes) < 8:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded audio file is empty or corrupted.")

    filename = audio.filename or "audio.m4a"
    ext = os.path.splitext(filename)[1].lower() or ".m4a"
    norm_lang = normalize_locale(language)
    base_lang = get_base_lang(norm_lang)

    preferred_provider = os.getenv("STT_PROVIDER", "auto").lower()
    sarvam_key = os.getenv("SARVAM_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()

    result = None
    last_error = None

    # 1. Try Sarvam for Indic languages if key available
    if preferred_provider in ("sarvam", "auto") and sarvam_key and base_lang in ("kn", "hi", "ta", "te"):
        try:
            result = await transcribe_with_sarvam(audio_bytes, filename, norm_lang, sarvam_key)
        except Exception as e:
            last_error = e

    # 2. Try Groq Whisper (ultra-fast cloud)
    if not result and preferred_provider in ("groq", "auto") and groq_key:
        try:
            result = await transcribe_with_groq(audio_bytes, filename, norm_lang, groq_key)
        except Exception as e:
            last_error = e

    # 3. Try OpenAI Whisper
    if not result and preferred_provider in ("openai", "auto") and openai_key:
        try:
            result = await transcribe_with_openai(audio_bytes, filename, norm_lang, openai_key)
        except Exception as e:
            last_error = e

    # 4. Fallback to local / offline pipeline
    if not result:
        result = transcribe_local_fallback(audio_bytes, filename, norm_lang)

    transcript = result.get("transcript", "").strip()
    words = [w for w in transcript.split() if w]

    return STTResponse(
        transcript=transcript,
        language=result.get("language", norm_lang),
        confidence=float(result.get("confidence", 0.90)),
        provider=result.get("provider", "fallback"),
        duration_seconds=result.get("duration_seconds"),
        audio_format=ext.replace(".", ""),
        words_count=len(words),
    )

@router.get("/providers")
async def list_stt_providers():
    """Lists available and active STT providers based on environment configuration."""
    sarvam_configured = bool(os.getenv("SARVAM_API_KEY", "").strip())
    groq_configured = bool(os.getenv("GROQ_API_KEY", "").strip())
    openai_configured = bool(os.getenv("OPENAI_API_KEY", "").strip())
    
    local_faster_whisper = importlib.util.find_spec("faster_whisper") is not None

    return {
        "active_preference": os.getenv("STT_PROVIDER", "auto"),
        "providers": {
            "sarvam_ai": {"configured": sarvam_configured, "indic_optimized": True},
            "groq_whisper": {"configured": groq_configured, "low_latency": True},
            "openai_whisper": {"configured": openai_configured, "cloud": True},
            "faster_whisper_local": {"available": local_faster_whisper},
            "indic_fallback_engine": {"available": True, "offline_ready": True},
        },
        "supported_languages": ["en-IN", "kn-IN", "hi-IN", "ta-IN", "te-IN"],
    }
