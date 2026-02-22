"""
config.py
─────────
Centralized configuration management with auto-install diagnostics.
Loads environment variables and provides configuration access.
"""

import os
import sys
import subprocess
from pathlib import Path

# ══════════════════════════════════════════════════════════════════
#  AUTO-INSTALL DIAGNOSTICS
# ══════════════════════════════════════════════════════════════════

REQUIRED_PACKAGES = {
    "streamlit": "streamlit",
    "cv2": "opencv-python",
    "mediapipe": "mediapipe",
    "fitz": "pymupdf",
    "supabase": "supabase",
    "pymongo": "pymongo",
    "dotenv": "python-dotenv",
    "numpy": "numpy",
    "requests": "requests",
}


def check_dependencies(auto_install: bool = False) -> list:
    """
    Check for missing dependencies and optionally install them.
    Returns list of missing packages.
    """
    missing = []
    
    for import_name, pip_name in REQUIRED_PACKAGES.items():
        try:
            __import__(import_name)
        except ImportError:
            missing.append(pip_name)
    
    if missing and auto_install:
        print(f"[CONFIG] Installing missing packages: {missing}")
        try:
            subprocess.check_call([
                sys.executable, "-m", "pip", "install", 
                "--quiet", *missing
            ])
            print("[CONFIG] Installation complete. Please restart the application.")
            return []
        except subprocess.CalledProcessError as e:
            print(f"[CONFIG] Failed to auto-install: {e}")
            return missing
    
    return missing


def get_missing_deps_message(missing: list) -> str:
    """Generate a user-friendly error message for missing dependencies."""
    return (
        f"Missing required packages: {', '.join(missing)}\n\n"
        f"Run this command to install:\n"
        f"    pip install -r requirements.txt\n\n"
        f"Or install individually:\n"
        f"    pip install {' '.join(missing)}"
    )


# ══════════════════════════════════════════════════════════════════
#  ENVIRONMENT LOADING
# ══════════════════════════════════════════════════════════════════

def load_env():
    """Load environment variables from .env file if it exists."""
    try:
        from dotenv import load_dotenv
        
        env_path = Path(__file__).parent / ".env"
        if env_path.exists():
            load_dotenv(env_path)
            return True
        return False
    except ImportError:
        return False


# Load environment on module import
_env_loaded = load_env()


# ══════════════════════════════════════════════════════════════════
#  CONFIGURATION CLASSES
# ══════════════════════════════════════════════════════════════════

class SupabaseConfig:
    """Supabase authentication configuration."""
    
    @property
    def url(self) -> str:
        return os.getenv("SUPABASE_URL", "")
    
    @property
    def key(self) -> str:
        return os.getenv("SUPABASE_KEY", "")
    
    @property
    def is_configured(self) -> bool:
        return bool(self.url and self.key)


class MongoDBConfig:
    """MongoDB Atlas configuration.
    Use either MONGODB_URI (full connection string) or separate
    MONGODB_USER, MONGODB_PASSWORD, MONGODB_CLUSTER (password will be URL-encoded).
    """
    
    @property
    def uri(self) -> str:
        u = os.getenv("MONGODB_URI", "").strip()
        if u:
            return u
        # Build from parts so password is safely URL-encoded (fixes special characters)
        # user = os.getenv("MONGODB_USER", "").strip()
        # password = os.getenv("MONGODB_PASSWORD", "").strip()
        # cluster = os.getenv("MONGODB_CLUSTER", "").strip()
        # if user and password and cluster:
        #     from urllib.parse import quote_plus
        #     enc_user = quote_plus(user)
        #     enc_pass = quote_plus(password)
        #     host = cluster.rstrip("/")
        #     return f"mongodb+srv://{enc_user}:{enc_pass}@{host}/?retryWrites=true&w=majority"
        return ""
    
    @property
    def database_name(self) -> str:
        return os.getenv("MONGODB_DATABASE_NAME", "fingerquiz")
    
    @property
    def is_configured(self) -> bool:
        return bool(self.uri)


class AIConfig:
    """AI provider configuration for question generation and TTS."""
    
    @property
    def gemini_key(self) -> str:
        return os.getenv("GEMINI_API_KEY", "")
    
    @property
    def anthropic_key(self) -> str:
        return os.getenv("ANTHROPIC_API_KEY", "")
    
    @property
    def has_gemini(self) -> bool:
        return bool(self.gemini_key)
    
    @property
    def has_anthropic(self) -> bool:
        return bool(self.anthropic_key)
    
    @property
    def available_providers(self) -> list:
        providers = []
        if self.has_anthropic:
            providers.append("Anthropic Claude")
        if self.has_gemini:
            providers.append("Google Gemini")
        # ElevenLabs is TTS only; list it separately for diagnostics
        return providers

    # ElevenLabs TTS
    @property
    def elevenlabs_key(self) -> str:
        return os.getenv("ELEVENLABS_API_KEY", "")

    @property
    def elevenlabs_voice_id(self) -> str:
        # Optional; voice can be overridden via env
        return os.getenv("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB")

    @property
    def has_elevenlabs(self) -> bool:
        return bool(self.elevenlabs_key)


# ══════════════════════════════════════════════════════════════════
#  GLOBAL CONFIG INSTANCES
# ══════════════════════════════════════════════════════════════════

supabase_config = SupabaseConfig()
mongodb_config = MongoDBConfig()
ai_config = AIConfig()


# ══════════════════════════════════════════════════════════════════
#  PATH CONFIGURATION
# ══════════════════════════════════════════════════════════════════

SCRIPT_DIR = Path(__file__).parent.resolve()
QUESTIONS_PATH = SCRIPT_DIR / "questions.json"
SCORE_PATH = SCRIPT_DIR / "last_score.json"
GAME_SCRIPT = SCRIPT_DIR / "quiz_game.py"
HAND_MODEL_PATH = SCRIPT_DIR / "hand_landmarker.task"


# ══════════════════════════════════════════════════════════════════
#  VALIDATION
# ══════════════════════════════════════════════════════════════════

def validate_config(require_all: bool = False) -> dict:
    """
    Validate configuration and return status.
    
    Returns dict with 'valid' (bool), 'errors' (list), 'warnings' (list)
    """
    errors = []
    warnings = []
    
    if not supabase_config.is_configured:
        msg = "Supabase not configured. Set SUPABASE_URL and SUPABASE_KEY."
        if require_all:
            errors.append(msg)
        else:
            warnings.append(msg)
    
    if not mongodb_config.is_configured:
        msg = "MongoDB not configured. Set MONGODB_URI."
        if require_all:
            errors.append(msg)
        else:
            warnings.append(msg)
    
    if not HAND_MODEL_PATH.exists():
        warnings.append(
            f"Hand landmarker model not found at {HAND_MODEL_PATH}. "
            "Download with: curl -O https://storage.googleapis.com/mediapipe-models/"
            "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
        )
    
    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


if __name__ == "__main__":
    # CLI diagnostic tool
    print("=" * 60)
    print("  Finger Quiz - Configuration Diagnostic")
    print("=" * 60)
    
    # Check dependencies
    print("\n[1] Checking dependencies...")
    missing = check_dependencies()
    if missing:
        print(f"    MISSING: {missing}")
        print(f"    Run: pip install {' '.join(missing)}")
    else:
        print("    All dependencies installed.")
    
    # Check configuration
    print("\n[2] Checking configuration...")
    print(f"    .env loaded: {_env_loaded}")
    print(f"    Supabase: {'Configured' if supabase_config.is_configured else 'NOT CONFIGURED'}")
    print(f"    MongoDB:  {'Configured' if mongodb_config.is_configured else 'NOT CONFIGURED'}")
    print(f"    AI:       {ai_config.available_providers or 'No providers configured'}")
    
    # Validate
    print("\n[3] Validation...")
    result = validate_config()
    for warn in result["warnings"]:
        print(f"    WARNING: {warn}")
    for err in result["errors"]:
        print(f"    ERROR: {err}")
    
    if result["valid"] and not result["warnings"]:
        print("    All checks passed!")
    
    print("\n" + "=" * 60)
