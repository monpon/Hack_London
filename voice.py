"""
voice.py
────────
ElevenLabs text-to-speech integration with local caching and async playback.

Goals:
- Pre-generate and cache universal voice lines (e.g. "Correct", "Wrong").
- Pre-generate and cache question + option lines when questions are generated.
- When loading question banks from MongoDB, generate missing lines locally.
- Avoid redundant ElevenLabs API calls by hashing text → audio files on disk.

If ELEVENLABS_API_KEY is not set, all functions become no-ops.
"""

import hashlib
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

import requests

# Ensure .env is loaded (important when running as subprocess)
try:
    from dotenv import load_dotenv
    _env_path = Path(__file__).parent / ".env"
    if _env_path.exists():
        load_dotenv(_env_path)
except ImportError:
    pass

from config import SCRIPT_DIR, ai_config

# Root directory for cached audio files
AUDIO_ROOT = SCRIPT_DIR / "audio"
AUDIO_CACHE_DIR = AUDIO_ROOT / "cache"

# ElevenLabs API constants
ELEVEN_API_BASE = "https://api.elevenlabs.io/v1"
DEFAULT_MODEL_ID = "eleven_multilingual_v2"

# When ElevenLabs returns 401 "unusual activity" / free tier disabled, stop calling API for this process
_elevenlabs_blocked = False
_elevenlabs_blocked_message_shown = False
_invalid_api_key_detected = False
_invalid_key_message_shown = False

UNUSUAL_ACTIVITY_MSG = (
    "[VOICE] ElevenLabs reported unusual activity / free tier disabled (e.g. VPN or rate limit). "
    "Voice is off for this session. Fix: use without VPN, or upgrade/check your ElevenLabs account."
)

INVALID_API_KEY_MSG = (
    "[VOICE] Invalid ElevenLabs API key detected. Voice disabled for this session. "
    "Fix: Update ELEVENLABS_API_KEY in .env with a valid key from https://elevenlabs.io/app/settings/api-keys"
)


def _get_voice_id() -> str:
    """Get the voice ID, checking env and config."""
    return os.getenv("ELEVENLABS_VOICE_ID", "") or getattr(ai_config, "elevenlabs_voice_id", "") or "pNInz6obpgDQGcFmaJgB"


def _ensure_dirs() -> None:
    AUDIO_ROOT.mkdir(exist_ok=True)
    AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def is_tts_configured() -> bool:
    """Return True if ElevenLabs is configured."""
    key = _get_api_key()
    configured = bool(key)
    return configured


def _get_api_key() -> Optional[str]:
    # Check env first (most reliable), then config
    key = os.getenv("ELEVENLABS_API_KEY", "") or getattr(ai_config, "elevenlabs_key", "")
    key = key.strip() if key else ""
    # Basic format validation: ElevenLabs keys typically start with "sk_"
    if key and not key.startswith("sk_"):
        return None
    return key if key else None


def _is_invalid_api_key_response(resp) -> bool:
    """True if response indicates invalid API key (401 but not unusual activity)."""
    if resp.status_code != 401:
        return False
    try:
        body = resp.text.lower()
        # If it's unusual activity, it's not an invalid key issue
        if "detected_unusual_activity" in body or "free tier usage disabled" in body:
            return False
        # Otherwise, 401 usually means invalid key
        return True
    except Exception:
        return resp.status_code == 401


def _is_unusual_activity_response(resp) -> bool:
    """True if response indicates ElevenLabs blocked due to unusual activity / free tier."""
    if resp.status_code != 401:
        return False
    try:
        body = resp.text.lower()
        return "detected_unusual_activity" in body or "free tier usage disabled" in body or "unusual activity" in body
    except Exception:
        return False


def test_elevenlabs_api() -> Tuple[bool, str]:
    """
    Test if the ElevenLabs API is working.
    Returns (success, message).
    """
    api_key = _get_api_key()
    if not api_key:
        return False, "ELEVENLABS_API_KEY not set in environment or .env file"
    
    try:
        # Test with a simple API call to get user info
        headers = {"xi-api-key": api_key}
        resp = requests.get(f"{ELEVEN_API_BASE}/user", headers=headers, timeout=10)
        
        if resp.status_code == 200:
            data = resp.json()
            char_count = data.get("subscription", {}).get("character_count", 0)
            char_limit = data.get("subscription", {}).get("character_limit", 0)
            return True, f"API OK. Characters used: {char_count}/{char_limit}"
        elif resp.status_code == 401:
            if _is_unusual_activity_response(resp):
                return False, "ElevenLabs blocked: unusual activity / free tier disabled (try without VPN or check account)"
            return False, "Invalid API key (401). Get a valid key from https://elevenlabs.io/app/settings/api-keys" + resp.text
        else:
            return False, f"API error {resp.status_code}: {resp.text[:100]}"
    except requests.exceptions.Timeout:
        return False, "API request timed out (check internet connection)"
    except requests.exceptions.ConnectionError:
        return False, "API connection failed (check internet or firewall)"
    except Exception as e:
        return False, f"API test failed: {type(e).__name__}: {e}"


def diagnose_tts() -> dict:
    """
    Run diagnostics on TTS configuration.
    Returns a dict with diagnostic info.
    """
    api_key = _get_api_key()
    result = {
        "api_key_set": bool(api_key),
        "api_key_source": "env" if os.getenv("ELEVENLABS_API_KEY") else ("config" if getattr(ai_config, "elevenlabs_key", "") else "none"),
        "api_key_preview": f"{api_key[:8]}..." if api_key and len(api_key) > 8 else "not set",
        "voice_id": _get_voice_id(),
        "audio_dir": str(AUDIO_CACHE_DIR),
        "audio_dir_exists": AUDIO_CACHE_DIR.exists(),
        "cached_files": len(list(AUDIO_CACHE_DIR.glob("*.mp3"))) if AUDIO_CACHE_DIR.exists() else 0,
        "blocked": _elevenlabs_blocked,
        "invalid_key": _invalid_api_key_detected,
    }
    
    # Test API
    api_ok, api_msg = test_elevenlabs_api()
    result["api_working"] = api_ok
    result["api_message"] = api_msg
    
    return result


def get_voice_error_summary() -> str:
    """Return a user-friendly summary of voice/TTS errors if any."""
    if not is_tts_configured():
        api_key = _get_api_key()
        if not api_key:
            return "Voice not configured: ELEVENLABS_API_KEY not set in .env or invalid format (should start with 'sk_')"
        return "Voice not configured: ELEVENLABS_API_KEY not set in .env"
    if _invalid_api_key_detected:
        return "Invalid API key detected. Update ELEVENLABS_API_KEY in .env with a valid key from https://elevenlabs.io/app/settings/api-keys"
    if _elevenlabs_blocked:
        return "Voice blocked: ElevenLabs reported unusual activity (try without VPN or check account)"
    api_ok, api_msg = test_elevenlabs_api()
    if not api_ok:
        return f"Voice API error: {api_msg}"
    return "Voice OK"


def _text_hash(text: str) -> str:
    """Stable hash for a text snippet."""
    h = hashlib.sha1()
    h.update(text.strip().encode("utf-8"))
    return h.hexdigest()


def _audio_path_for_text(text: str, prefix: str = "") -> Path:
    """Return the cache path for a given text."""
    key = _text_hash(f"{prefix}:{text}") if prefix else _text_hash(text)
    return AUDIO_CACHE_DIR / f"{key}.mp3"


def get_audio_duration_seconds(path: Path) -> Optional[float]:
    """Return duration in seconds of an audio file, or None if unknown."""
    if not path or not path.exists():
        return None
    try:
        import mutagen
        from mutagen.mp3 import MP3
        audio = MP3(str(path))
        return float(audio.info.length)
    except Exception:
        pass
    try:
        import pygame
        pygame.mixer.init()
        s = pygame.mixer.Sound(str(path))
        return float(s.get_length())
    except Exception:
        pass
    return None


# Approximate TTS speaking rate (seconds per character) for fallback when file duration unknown
SECS_PER_CHAR = 0.045


def estimate_duration_from_text(text: str) -> float:
    """Estimate TTS duration in seconds from text length."""
    if not text:
        return 0.0
    return max(1.0, len(text.strip()) * SECS_PER_CHAR)


def get_question_duration_seconds(question_text: str) -> float:
    """Return duration in seconds for the question line (from file or estimate)."""
    if not question_text:
        return estimate_duration_from_text("")
    path = _audio_path_for_text(question_text, prefix="q")
    if path.exists():
        d = get_audio_duration_seconds(path)
        if d is not None:
            return max(1.0, d)
    return estimate_duration_from_text(question_text)


def get_options_duration_seconds(options: List[str]) -> float:
    """Return total duration in seconds for all options (sequential playback)."""
    total = 0.0
    for opt in options or []:
        path = _audio_path_for_text(opt, prefix="opt")
        if path.exists():
            d = get_audio_duration_seconds(path)
            total += d if d is not None else estimate_duration_from_text(opt)
        else:
            total += estimate_duration_from_text(opt)
    return max(1.0, total)


def get_result_duration_seconds(is_correct: bool, correct_answer_index: int = 1) -> float:
    """Return duration in seconds for the result line."""
    if is_correct:
        text = "Correct!"
        prefix = "result_correct"
    else:
        text = f"Wrong answer. The correct option was {correct_answer_index}."
        prefix = "result_incorrect"
    path = _audio_path_for_text(text, prefix=prefix)
    if path.exists():
        d = get_audio_duration_seconds(path)
        if d is not None:
            return max(1.0, d)
    return estimate_duration_from_text(text)


def _synthesize_to_file(text: str, out_path: Path) -> bool:
    """Call ElevenLabs API to synthesize text to an MP3 file."""
    global _elevenlabs_blocked, _elevenlabs_blocked_message_shown, _invalid_api_key_detected, _invalid_key_message_shown

    if _elevenlabs_blocked or _invalid_api_key_detected:
        return False

    api_key = _get_api_key()
    if not api_key:
        if not _invalid_key_message_shown:
            _invalid_key_message_shown = True
            print("[VOICE] No API key found or invalid format (should start with 'sk_'). Cannot synthesize.")
        return False

    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        voice_id = _get_voice_id()

        headers = {
            "xi-api-key": api_key,
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
        }
        payload = {
            "text": text,
            "model_id": DEFAULT_MODEL_ID,
            "voice_settings": {
                "stability": 0.4,
                "similarity_boost": 0.8,
                "style": 0.3,
                "use_speaker_boost": True,
            },
        }
        url = f"{ELEVEN_API_BASE}/text-to-speech/{voice_id}"

        print(f"[VOICE] Synthesizing: '{text[:50]}...'")
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        if resp.status_code != 200:
            if resp.status_code == 401:
                if _is_unusual_activity_response(resp):
                    _elevenlabs_blocked = True
                    if not _elevenlabs_blocked_message_shown:
                        _elevenlabs_blocked_message_shown = True
                        print(UNUSUAL_ACTIVITY_MSG)
                    return False
                elif _is_invalid_api_key_response(resp):
                    # Invalid API key - stop trying for this session
                    _invalid_api_key_detected = True
                    if not _invalid_key_message_shown:
                        _invalid_key_message_shown = True
                        print(INVALID_API_KEY_MSG)
                        print(resp.text)
                    return False
                # Other 401 - show once
                if not _invalid_key_message_shown:
                    _invalid_key_message_shown = True
                    print(f"[VOICE] API error: Invalid API key (401). Check ELEVENLABS_API_KEY in .env")
                return False
            
            # Provide clearer error messages for common cases (only show once per error type)
            try:
                error_data = resp.json()
                error_msg = error_data.get("detail", {}).get("message", resp.text[:100])
            except Exception:
                error_msg = resp.text[:100]
            
            if resp.status_code == 429:
                print(f"[VOICE] API error: Rate limit exceeded (429). Wait a moment or upgrade your ElevenLabs plan.")
            elif resp.status_code == 400:
                print(f"[VOICE] API error: Bad request (400). {error_msg}")
            elif resp.status_code == 404:
                print(f"[VOICE] API error: Voice not found (404). Check ELEVENLABS_VOICE_ID in .env")
            else:
                print(f"[VOICE] API error {resp.status_code}: {error_msg}")
            return False

        with open(out_path, "wb") as f:
            f.write(resp.content)
        print(f"[VOICE] Saved audio to: {out_path}")
        return True
    except requests.exceptions.Timeout:
        print(f"[VOICE] Synthesis timeout for '{text[:40]}...' (network issue)")
        return False
    except requests.exceptions.ConnectionError:
        print(f"[VOICE] Connection error for '{text[:40]}...' (check internet)")
        return False
    except Exception as e:
        print(f"[VOICE] Synthesis failed for '{text[:40]}...': {type(e).__name__}: {e}")
        return False


def ensure_voice_line(text: str, prefix: str = "") -> Optional[Path]:
    """
    Ensure an audio file exists for the given text.
    Returns the Path if available, or None if synthesis is disabled/failed.
    """
    if not text or not is_tts_configured():
        return None

    _ensure_dirs()
    path = _audio_path_for_text(text, prefix=prefix)
    if path.exists():
        return path

    ok = _synthesize_to_file(text, path)
    return path if ok else None


def _play_with_pygame(path: Path) -> bool:
    """Try to play audio using pygame."""
    try:
        import pygame
        pygame.mixer.init()
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            pygame.time.wait(100)
        return True
    except ImportError:
        return False
    except Exception as e:
        print(f"[VOICE] pygame playback failed: {e}")
        return False


def _play_with_playsound(path: Path) -> bool:
    """Try to play audio using playsound."""
    try:
        from playsound import playsound
        playsound(str(path))
        return True
    except ImportError:
        return False
    except Exception as e:
        print(f"[VOICE] playsound playback failed: {e}")
        return False


def _play_with_system(path: Path) -> bool:
    """Try to play audio using system default player (Windows)."""
    try:
        if sys.platform == "win32":
            # Use Windows Media Player silently
            subprocess.run(
                ["powershell", "-c", f'(New-Object Media.SoundPlayer "{path}").PlaySync()'],
                capture_output=True,
                timeout=30
            )
            return True
        elif sys.platform == "darwin":
            subprocess.run(["afplay", str(path)], capture_output=True, timeout=30)
            return True
        else:
            # Linux - try aplay or paplay
            subprocess.run(["aplay", str(path)], capture_output=True, timeout=30)
            return True
    except Exception as e:
        print(f"[VOICE] System playback failed: {e}")
        return False


def play_audio_async(path: Path) -> None:
    """Play an audio file asynchronously, trying multiple backends."""
    if not path or not path.exists():
        print(f"[VOICE] Cannot play - file not found: {path}")
        return

    def _play():
        print(f"[VOICE] Playing: {path}")
        # Try pygame first (most reliable on Windows)
        if _play_with_pygame(path):
            return
        # Then playsound
        if _play_with_playsound(path):
            return
        # Fall back to system player
        if _play_with_system(path):
            return
        print("[VOICE] No audio playback backend available. Install pygame: pip install pygame")

    threading.Thread(target=_play, daemon=True).start()


def ensure_universal_voicelines() -> None:
    """Pre-generate a small set of universal voice lines."""
    if not is_tts_configured():
        return

    universal_lines = [
        "Correct!",
        "That is correct!",
        "Wrong answer.",
        "Incorrect. Better luck next time.",
        "Get ready for the next question.",
        "Hold up your fingers to choose an option.",
    ]
    for text in universal_lines:
        ensure_voice_line(text, prefix="universal")


def pre_generate_for_questions(questions: Iterable[dict]) -> None:
    """
    Pre-generate voice lines for a list of questions.
    Each item is expected to have 'question' and 'options' (list of 4 strings).
    """
    if not is_tts_configured():
        return

    _ensure_dirs()
    for q in questions:
        q_text = q.get("question", "")
        if q_text:
            ensure_voice_line(q_text, prefix="q")
        for opt in q.get("options", []):
            ensure_voice_line(opt, prefix="opt")


def play_question(question_text: str) -> None:
    """Play the question text, if cached or synthesizable."""
    path = ensure_voice_line(question_text, prefix="q")
    if path:
        play_audio_async(path)


def play_options(options: List[str]) -> None:
    """Play all options sequentially in one thread so each line is heard in order (non-blocking)."""
    if not options:
        return

    def _play_sequence():
        for opt in options:
            path = ensure_voice_line(opt, prefix="opt")
            if path and path.exists():
                if _play_with_pygame(path):
                    continue
                if _play_with_playsound(path):
                    continue
                _play_with_system(path)

    threading.Thread(target=_play_sequence, daemon=True).start()


def play_result(is_correct: bool, correct_answer_index: int) -> None:
    """Play a result line (correct / incorrect)."""
    if is_correct:
        text = "Correct!"
        prefix = "result_correct"
    else:
        text = f"Wrong answer. The correct option was {correct_answer_index}."
        prefix = "result_incorrect"
    path = ensure_voice_line(text, prefix=prefix)
    if path:
        play_audio_async(path)


# ══════════════════════════════════════════════════════════════════
#  DIAGNOSTICS - Run this file directly to test ElevenLabs
# ══════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("=" * 60)
    print("ElevenLabs TTS Diagnostics")
    print("=" * 60)
    
    diag = diagnose_tts()
    
    print(f"\n[Config]")
    print(f"  API Key Set: {diag['api_key_set']}")
    print(f"  API Key Source: {diag['api_key_source']}")
    print(f"  Voice ID: {diag['voice_id']}")
    print(f"  Audio Cache Dir: {diag['audio_dir']}")
    print(f"  Cache Dir Exists: {diag['audio_dir_exists']}")
    print(f"  Cached Audio Files: {diag['cached_files']}")
    
    print(f"\n[API Test]")
    print(f"  Working: {diag['api_working']}")
    print(f"  Message: {diag['api_message']}")
    
    if diag['api_working']:
        print(f"\n[Playback Test]")
        print("  Generating test audio...")
        test_path = ensure_voice_line("This is a test of the ElevenLabs text to speech system.", prefix="test")
        if test_path and test_path.exists():
            print(f"  Audio file created: {test_path}")
            print("  Playing test audio...")
            # Play synchronously for test
            if _play_with_pygame(test_path):
                print("  Playback: SUCCESS (pygame)")
            elif _play_with_playsound(test_path):
                print("  Playback: SUCCESS (playsound)")
            elif _play_with_system(test_path):
                print("  Playback: SUCCESS (system)")
            else:
                print("  Playback: FAILED - No backend available")
                print("  Install pygame: pip install pygame")
        else:
            print("  Failed to generate test audio")
    else:
        print("\n[Skipping playback test - API not working]")
    
    print("\n" + "=" * 60)

