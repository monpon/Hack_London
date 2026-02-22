"""
quiz_game.py
────────────
All-in-one: PDF → AI question generation → Finger counting MCQ game.

Run with:
    python quiz_game.py

Dependencies:
    pip install mediapipe opencv-python pymupdf anthropic google-genai
    
Also needs hand_landmarker.task in the same folder:
    curl -O https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task
"""

import os
import sys
import json
import re
import time
import random
from typing import Optional
import cv2
import mediapipe as mp
import numpy as np

try:
    # Voice-over (optional, safe no-op if ElevenLabs not configured)
    from voice import (
        ensure_universal_voicelines,
        play_question,
        play_options,
        play_result,
        is_tts_configured,
        diagnose_tts,
        get_question_duration_seconds,
        get_options_duration_seconds,
        get_result_duration_seconds,
    )
    _VOICE_MODULE_LOADED = True
except Exception as _voice_err:  # pragma: no cover - voice is optional
    _VOICE_MODULE_LOADED = False
    print(f"[VOICE] Failed to import voice module: {_voice_err}")
    
    def ensure_universal_voicelines():
        return

    def is_tts_configured() -> bool:
        return False

    def play_question(text: str) -> None:
        return

    def play_options(options) -> None:
        return

    def play_result(is_correct: bool, correct_answer_index: int) -> None:
        return
    
    def diagnose_tts() -> dict:
        return {"error": "Voice module not loaded"}

    def get_question_duration_seconds(_: str) -> float:
        return 5.0
    def get_options_duration_seconds(_: list) -> float:
        return 5.0
    def get_result_duration_seconds(_: bool, __: int = 1) -> float:
        return 3.0

try:
    from motor_control import (
        set_camera_angle,
        camera_angle_for_player,
        is_motor_available,
        send_arduino_state,
        turn_off_all_leds,
    )
    _MOTOR_AVAILABLE = True
except Exception as _motor_err:
    _MOTOR_AVAILABLE = False
    print(f"[MOTOR] Failed to import motor_control module: {_motor_err}")
    def set_camera_angle(angle: int) -> bool:
        return False
    def camera_angle_for_player(player_index: int, num_players: int) -> int:
        return 0
    def is_motor_available() -> bool:
        return False
    def send_arduino_state(state: str, motor_angle: Optional[int] = None, is_correct: Optional[bool] = None) -> bool:
        return False
    def turn_off_all_leds() -> bool:
        return False

# ══════════════════════════════════════════════════════════════════
#  SECTION 1 — PDF EXTRACTION
# ══════════════════════════════════════════════════════════════════

def extract_pdf_text(pdf_path: str) -> str:
    try:
        import fitz
    except ImportError:
        print("\n[ERROR] PyMuPDF not installed. Run: pip install pymupdf")
        sys.exit(1)

    pdf_path = pdf_path.strip().strip('"').strip("'")
    if not os.path.exists(pdf_path):
        print(f"\n[ERROR] File not found: {pdf_path}")
        sys.exit(1)

    doc = fitz.open(pdf_path)
    text = "".join(page.get_text() for page in doc)
    doc.close()

    if not text.strip():
        print("[ERROR] No text found — PDF may be scanned/image-based.")
        sys.exit(1)

    if len(text) > 40000:
        print(f"[INFO] PDF is large — truncating to 40,000 of {len(text)} characters.")
        text = text[:40000]

    return text


# ══════════════════════════════════════════════════════════════════
#  SECTION 2 — AI QUESTION GENERATION
# ══════════════════════════════════════════════════════════════════

def build_prompt(pdf_text: str, num_questions: int) -> str:
    return f"""
You are a quiz generator creating questions for a FINGER-COUNTING game shown on a webcam overlay.

Generate exactly {num_questions} multiple-choice questions from the study material below.

STRICT RULES:
1. TEXT-ONLY QUESTIONS: Every question must be fully understandable without seeing any figures,
   diagrams, graphs, tables, or images. If a concept is only explained through a visual in the
   source material, skip it entirely and pick something else.
2. NO MATHS SYMBOLS: Do NOT use LaTeX, Greek letters (alpha, beta, sigma etc.), fractions,
   subscripts, superscripts, or special characters (e.g. no x^2, no mu, no integral signs).
   Write everything in plain English words and standard ASCII only.
3. PLAIN LANGUAGE OPTIONS: All 4 answer options must be short, plain-text phrases. No formulae.
   Good: "1) It increases"   Bad: "1) f(x) = dx/dt"
4. CONCISE: Questions under 12 words. Each option under 6 words. They appear on a small screen.
5. QUICK THINKING: Answerable mentally in seconds — factual recall or simple reasoning only.
6. LABEL OPTIONS: Each option must start with its number: "1) ...", "2) ...", "3) ...", "4) ..."
7. CORRECT ANSWER: "answer" must be the integer 1, 2, 3, or 4 matching the correct option.

Return ONLY a valid JSON array. No markdown, no explanation, no code fences.
Schema: [{{"question": string, "options": [4 strings], "answer": int 1-4}}]

Example of a GOOD question:
{{"question": "What does RAM stand for?",
  "options": ["1) Random Access Memory", "2) Read Active Mode", "3) Runtime Array Map", "4) Remote Allocated Memory"],
  "answer": 1}}

Example of a BAD question (references a figure — SKIP these):
{{"question": "What does Figure 3 show?", ...}}

Example of a BAD option (uses symbols — NEVER do this):
"options": ["1) O(n^2)", "2) f(x)=mx+b", ...]

STUDY MATERIAL:
\"\"\"
{pdf_text}
\"\"\"
""".strip()


def parse_and_validate(raw: str) -> list:
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    raw = re.sub(r"\s*```$", "", raw)
    try:
        questions = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"\n[ERROR] Model returned invalid JSON: {e}")
        print("Raw preview:\n" + raw[:400])
        sys.exit(1)

    validated = []
    for i, q in enumerate(questions):
        if not all(k in q for k in ("question", "options", "answer")):
            print(f"[WARNING] Skipping Q{i+1} — missing fields"); continue
        if len(q["options"]) != 4:
            print(f"[WARNING] Skipping Q{i+1} — must have 4 options"); continue
        if q["answer"] not in [1, 2, 3, 4]:
            print(f"[WARNING] Skipping Q{i+1} — answer must be 1-4"); continue
        validated.append(q)

    if not validated:
        print("[ERROR] No valid questions generated."); sys.exit(1)
    return validated


def generate_with_gemini(api_key: str, pdf_text: str, num_questions: int) -> list:
    try:
        from google import genai
    except ImportError:
        print("\n[ERROR] google-genai not installed. Run: pip install google-genai"); sys.exit(1)

    client = genai.Client(api_key=api_key)
    print(f"[INFO] Sending to Gemini (gemini-2.0-flash-lite)...")
    response = client.models.generate_content(
        model="gemini-2.0-flash-lite",
        contents=build_prompt(pdf_text, num_questions),
    )
    return parse_and_validate(response.text)


def generate_with_claude(api_key: str, pdf_text: str, num_questions: int) -> list:
    try:
        import anthropic
    except ImportError:
        print("\n[ERROR] anthropic not installed. Run: pip install anthropic"); sys.exit(1)

    client = anthropic.Anthropic(api_key=api_key)
    print(f"[INFO] Sending to Claude (claude-haiku-4-5-20251001)...")
    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=4096,
        messages=[{"role": "user", "content": build_prompt(pdf_text, num_questions)}]
    )
    return parse_and_validate(message.content[0].text)


def run_question_generation() -> list:
    """Full CLI flow: pick provider → enter key → enter PDF → pick count → return questions."""
    print("\n" + "═" * 55)
    print("  STEP 1 — Generate Questions from PDF")
    print("═" * 55)

    # ── Provider ──
    print("\nWhich AI provider?")
    print("  1) Google Gemini  (https://aistudio.google.com/app/apikey)")
    print("  2) Anthropic Claude (https://console.anthropic.com/)")
    while True:
        c = input("Choice (1 or 2): ").strip()
        if c in ("1", "2"): break
        print("[ERROR] Enter 1 or 2.")
    provider = "gemini" if c == "1" else "claude"

    # ── API Key ──
    env_var = "GEMINI_API_KEY" if provider == "gemini" else "ANTHROPIC_API_KEY"
    api_key = os.environ.get(env_var, "").strip()
    if not api_key:
        label = "Gemini" if provider == "gemini" else "Claude"
        print(f"\nEnter your {label} API key:")
        api_key = input("API Key: ").strip()
        if not api_key:
            print("[ERROR] No API key provided."); sys.exit(1)

    # ── PDF path ──
    print("\nEnter the path to your PDF file:")
    pdf_path = input("PDF path: ").strip()

    # ── Number of questions ──
    while True:
        try:
            raw = input("\nHow many questions? (1-20, default 5): ").strip()
            num_q = int(raw) if raw else 5
            if 1 <= num_q <= 20: break
            print("[ERROR] Enter 1-20.")
        except ValueError:
            print("[ERROR] Enter a valid number.")

    # ── Extract + generate ──
    print(f"\n[INFO] Extracting text from PDF...")
    pdf_text = extract_pdf_text(pdf_path)
    print(f"[INFO] Extracted {len(pdf_text)} characters.")

    try:
        if provider == "gemini":
            questions = generate_with_gemini(api_key, pdf_text, num_q)
        else:
            questions = generate_with_claude(api_key, pdf_text, num_q)
    except Exception as e:
        err = str(e)
        if "429" in err or "quota" in err.lower() or "RESOURCE_EXHAUSTED" in err:
            print("\n[ERROR] Quota exceeded.")
            print("  → For Gemini: create a new project at https://aistudio.google.com/app/apikey")
            print("  → Or rerun and pick Claude instead.")
        elif "401" in err or "invalid" in err.lower() or "authentication" in err.lower():
            print("\n[ERROR] Invalid API key.")
        else:
            print(f"\n[ERROR] {e}")
        sys.exit(1)

    # ── Cache to disk ──
    cache_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "questions.json")
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(questions, f, indent=2, ensure_ascii=False)
    print(f"\n[SUCCESS] {len(questions)} questions generated and saved to questions.json")

    return questions


# ══════════════════════════════════════════════════════════════════
#  SECTION 3 — GAME SETUP CLI
# ══════════════════════════════════════════════════════════════════

DEFAULT_QUESTIONS = [
    {"question": "What is 2 + 2?",         "options": ["1) 3","2) 4","3) 5","4) 6"],   "answer": 2},
    {"question": "Sides on a triangle?",    "options": ["1) 2","2) 4","3) 3","4) 5"],   "answer": 3},
    {"question": "What is 10 / 2?",        "options": ["1) 4","2) 6","3) 3","4) 5"],   "answer": 4},
    {"question": "How many continents?",    "options": ["1) 5","2) 6","3) 7","4) 8"],   "answer": 3},
    {"question": "What is 3 x 3?",         "options": ["1) 6","2) 8","3) 9","4) 12"],  "answer": 3},
]


def detect_cameras(max_test: int = 5) -> list:
    """Return list of indices for all working cameras."""
    available = []
    for i in range(max_test):
        cap = cv2.VideoCapture(i)
        cap.set(cv2.CAP_PROP_EXPOSURE, -5)
        if cap.isOpened():
            ret, _ = cap.read()
            if ret:
                available.append(i)
        cap.release()
    return available


def run_game_setup(all_questions: list) -> tuple:
    """Returns (selected_questions, camera_index)."""
    print("\n" + "═" * 55)
    print("  STEP 2 — Game Setup")
    print("═" * 55)
    print(f"\n  Questions available : {len(all_questions)}")
    print(f"  Controls            : Hold up 1-4 fingers to answer")
    print(f"  Quit anytime        : Press Q")

    # ── Question count ──
    while True:
        try:
            default = min(5, len(all_questions))
            raw = input(f"\nHow many questions to play? (1-{len(all_questions)}, default {default}): ").strip()
            count = int(raw) if raw else default
            if 1 <= count <= len(all_questions): break
            print(f"[ERROR] Enter 1-{len(all_questions)}.")
        except ValueError:
            print("[ERROR] Enter a valid number.")

    # ── Camera selection ──
    print("\n[INFO] Scanning for available cameras...")
    cameras = detect_cameras()

    if not cameras:
        print("[ERROR] No cameras detected.")
        sys.exit(1)

    if len(cameras) == 1:
        camera_index = cameras[0]
        print(f"[INFO] Using camera index {camera_index} (only one found).")
    else:
        print(f"\nAvailable cameras: {', '.join(f'[{i}]' for i in cameras)}")
        while True:
            try:
                raw = input(f"Select camera index (default {cameras[0]}): ").strip()
                camera_index = int(raw) if raw else cameras[0]
                if camera_index in cameras: break
                print(f"[ERROR] Choose from: {cameras}")
            except ValueError:
                print("[ERROR] Enter a valid number.")
        print(f"[INFO] Using camera index {camera_index}.")

    selected = all_questions.copy()
    random.shuffle(selected)
    selected = selected[:count]
    print(f"\n[INFO] Starting with {count} question(s). Good luck!\n")
    return selected, camera_index


# ══════════════════════════════════════════════════════════════════
#  SECTION 4 — MEDIAPIPE GAME
# ══════════════════════════════════════════════════════════════════

MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hand_landmarker.task")

HAND_CONNECTIONS = [
    (0,1),(1,2),(2,3),(3,4),(0,5),(5,6),(6,7),(7,8),
    (5,9),(9,10),(10,11),(11,12),(9,13),(13,14),(14,15),(15,16),
    (13,17),(17,18),(18,19),(19,20),(0,17)
]

STATE_QUESTION = "question"
STATE_OPTIONS  = "options"
STATE_LOCK_IN  = "lock_in"
STATE_RESULT   = "result"
STATE_FINISHED = "finished"

# Default/minimum phase lengths (seconds) when TTS durations unavailable
DURATIONS = {
    STATE_QUESTION: 5,
    STATE_OPTIONS:  5,
    STATE_LOCK_IN:  10,
    STATE_RESULT:   3,
}
# Extra time after speech ends (seconds)
PHASE_BUFFER = {"question": 1.0, "options": 1.0, "result": 0.5}
MIN_PHASE_SEC = {"question": 3.0, "options": 4.0, "result": 2.0}


def draw_landmarks(image, hand_landmarks, img_w, img_h):
    points = {}
    for i, lm in enumerate(hand_landmarks):
        cx, cy = int(lm.x * img_w), int(lm.y * img_h)
        points[i] = (cx, cy)
        cv2.circle(image, (cx, cy), 4, (0, 255, 0), -1)
    for a, b in HAND_CONNECTIONS:
        cv2.line(image, points[a], points[b], (255, 255, 255), 1)


def count_fingers(hand_landmarks) -> int:
    tip_ids = [4, 8, 12, 16, 20]
    states = []
    for tip_id in tip_ids:
        tip = hand_landmarks[tip_id]
        pip = hand_landmarks[tip_id - 1]
        states.append(tip.x < pip.x if tip_id == 4 else tip.y < pip.y)
    return states.count(True)


def wrap_text(text: str, max_chars: int = 38) -> list:
    """Wrap text to max_chars. Continuation lines indent to align after prefix e.g. '1) '."""
    if len(text) <= max_chars:
        return [text]
    # Detect option prefix like "1) " so wrapped lines align under text
    import re as _re
    prefix_match = _re.match(r"^([1-4][)] )", text)
    indent = "   " if prefix_match else ""
    words, lines, current = text.split(), [], ""
    for word in words:
        candidate = (current + " " + word).strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = indent + word
    if current:
        lines.append(current)
    return lines


# Target canvas height — frame will be padded vertically if content overflows
CANVAS_MIN_H = 480

def compute_layout(frame_h: int, lines: list, y_start: int, preferred_lh: int):
    """
    Returns (line_height, font_scale_factor) scaled so all lines fit within frame_h.
    Shrinks font first; if still too tall, reduces line_height too.
    """
    n = len(lines)
    needed = y_start + n * preferred_lh + 50   # 50px bottom margin for timer
    if needed <= frame_h:
        return preferred_lh, 1.0

    # Try shrinking font scale first (down to 60% of original)
    for scale_factor in [0.9, 0.80, 0.70, 0.60]:
        lh = int(preferred_lh * scale_factor)
        needed = y_start + n * lh + 50
        if needed <= frame_h:
            return lh, scale_factor

    # Still overflows — use minimum sizes
    lh = max(22, int((frame_h - y_start - 50) // max(n, 1)))
    return lh, 0.58


def draw_panel(frame, lines, y_start=60, line_height=48):
    h, w = frame.shape[:2]
    lh, sf = compute_layout(h, lines, y_start, line_height)
    box_h = lh * len(lines) + 40
    overlay = frame.copy()
    cv2.rectangle(overlay, (15, y_start - 45), (w - 15, y_start + box_h - 15), (10, 10, 10), -1)
    cv2.addWeighted(overlay, 0.62, frame, 0.38, 0, frame)
    for i, (text, color, scale, thickness) in enumerate(lines):
        y = y_start + i * lh
        adj_scale = max(0.42, scale * sf)
        adj_thick = max(1, int(thickness * sf + 0.5))
        cv2.putText(frame, text, (35, y), cv2.FONT_HERSHEY_SIMPLEX,
                    adj_scale, color, adj_thick, cv2.LINE_AA)


def draw_timer_bar(frame, elapsed, total, color=(0, 200, 255)):
    h, w = frame.shape[:2]
    ratio = max(0.0, 1.0 - elapsed / total)
    bar_w = int((w - 40) * ratio)
    cv2.rectangle(frame, (20, h - 32), (w - 20, h - 10), (40, 40, 40), -1)
    if bar_w > 0:
        cv2.rectangle(frame, (20, h - 32), (20 + bar_w, h - 10), color, -1)
    secs_left = max(0, int(total - elapsed) + 1)
    cv2.putText(frame, f"{secs_left}s", (w // 2 - 14, h - 13),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2, cv2.LINE_AA)


def draw_big_finger_count(frame, count):
    h, w = frame.shape[:2]
    cv2.putText(frame, str(count), (w - 90, 75), cv2.FONT_HERSHEY_SIMPLEX, 2.8, (0, 60, 255), 5, cv2.LINE_AA)
    cv2.putText(frame, str(count), (w - 90, 75), cv2.FONT_HERSHEY_SIMPLEX, 2.8, (0, 100, 255), 2, cv2.LINE_AA)


def wrap_option_lines(option: str, color, scale, thickness) -> list:
    """Wrap a single option string into multiple line tuples, indented on continuation."""
    return [(l, color, scale, thickness) for l in wrap_text(option)]

def build_lines(q_num, total, question_text, extra=None):
    header  = [(f"Q{q_num} of {total}", (160, 160, 160), 0.62, 2)]
    q_lines = [(l, (255, 255, 255), 0.82, 2) for l in wrap_text(question_text, max_chars=42)]
    spacer  = [("", (0, 0, 0), 0.1, 1)]
    return header + q_lines + spacer + (extra or [])

def expand_options(options: list, color, scale, thickness) -> list:
    """Convert options list to wrapped line tuples."""
    lines = []
    for opt in options:
        lines.extend(wrap_option_lines(opt, color, scale, thickness))
    return lines


def run_game(
    questions: list,
    camera_index: int = 0,
    bank_id: str = "local",
    bank_name: str = "Local Questions",
    user_id: str = "anonymous",
    user_name: str = "Anonymous",
    num_players: int = 1,
    team_name: str = "",
    participant_names: Optional[list] = None,
    participant_ids: Optional[list] = None,
):
    """
    Run the finger counting quiz game.
    
    Args:
        questions: List of question dictionaries
        camera_index: Index of camera to use (0 = default)
        bank_id: ID of the question bank (for leaderboard)
        bank_name: Name of the question bank
        user_id: Session creator / first participant user ID
        user_name: Session creator / first participant display name
        num_players: 1 = solo, 2–4 = collaborative (camera rotates per turn)
        team_name: Name of the team/session (for leaderboard)
        participant_names: Display names for each player (default "Player 1", ...)
        participant_ids: User IDs for each player (optional; for leaderboard)
    """
    num_players = max(1, min(4, int(num_players)))
    if participant_names is None or len(participant_names) < num_players:
        base = list(participant_names) if participant_names else []
        base.extend([f"Player {i+1}" for i in range(len(base), num_players)])
        participant_names = base[:num_players]
    else:
        participant_names = list(participant_names)[:num_players]
    participant_ids = list(participant_ids)[:num_players] if participant_ids else []
    while len(participant_ids) < num_players:
        participant_ids.append(user_id if len(participant_ids) == 0 else "guest")
    # Ensure universal voice lines are ready (no-op if TTS disabled)
    ensure_universal_voicelines()
    
    # TTS diagnostic at game start
    if num_players > 1:
        print(f"\n[TEAM] {team_name or 'Unnamed'} — {num_players} players: {', '.join(participant_names)}")
        print(f"  Camera rotation: {'MQTT motor enabled' if _MOTOR_AVAILABLE else 'Not available (single camera)'}")
    print("\n[TTS STATUS]")
    if is_tts_configured():
        diag = diagnose_tts()
        print(f"  Voice Module: Loaded={_VOICE_MODULE_LOADED}")
        print(f"  API Key: {'Set' if diag.get('api_key_set') else 'NOT SET'} (source: {diag.get('api_key_source', 'unknown')})")
        print(f"  API Working: {diag.get('api_working', False)}")
        print(f"  API Message: {diag.get('api_message', 'N/A')}")
        print(f"  Voice ID: {diag.get('voice_id', 'N/A')}")
        print(f"  Cached Files: {diag.get('cached_files', 0)}")
    else:
        print("  TTS not configured (ELEVENLABS_API_KEY not set)")
    print()

    if not os.path.exists(MODEL_PATH):
        print(f"\n[ERROR] hand_landmarker.task not found at: {MODEL_PATH}")
        print("Download it with:")
        print("  curl -O https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task")
        sys.exit(1)

    BaseOptions    = mp.tasks.BaseOptions
    HandLandmarker = mp.tasks.vision.HandLandmarker
    HandLandmarkerOptions = mp.tasks.vision.HandLandmarkerOptions
    VisionRunningMode     = mp.tasks.vision.RunningMode

    mp_options = HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=MODEL_PATH),
        running_mode=VisionRunningMode.IMAGE,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        min_tracking_confidence=0.5,
    )

    cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        print(f"[ERROR] Could not open camera {camera_index}."); sys.exit(1)
    cap.set(cv2.CAP_PROP_EXPOSURE, 0)
    cv2.namedWindow("MCQ Finger Counter Quiz", cv2.WINDOW_NORMAL)

    q_index, state, state_start = 0, STATE_QUESTION, time.time()
    finger_count, locked_answer, score = 0, None, 0
    prev_state = None
    # Adaptive phase duration (seconds); set when entering each phase from TTS length or fallback
    current_phase_duration = float(DURATIONS[STATE_QUESTION])

    print("\n" + "═" * 55)
    print("  STEP 3 — Game Running  (press Q to quit)")
    print("═" * 55 + "\n")

    try:
        with HandLandmarker.create_from_options(mp_options) as landmarker:
            while True:
                ret, frame = cap.read()
                if not ret: break

                frame = cv2.flip(frame, 1)
                img_h, img_w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

                result = landmarker.detect(mp_img)
                finger_count = 0
                if result.hand_landmarks:
                    lm = result.hand_landmarks[0]
                    draw_landmarks(frame, lm, img_w, img_h)
                    finger_count = count_fingers(lm)

                now, elapsed = time.time(), time.time() - state_start
                q = questions[q_index] if q_index < len(questions) else None

                state_changed = (state != prev_state)
                prev_state = state

                # ── Question only ──────────────────────────────────────────────
                if state == STATE_QUESTION:
                    if state_changed:
                        current_player = q_index % num_players
                        motor_angle = 0
                        if num_players > 1 and _MOTOR_AVAILABLE:
                            motor_angle = camera_angle_for_player(current_player, num_players)
                        # Send Arduino state: motor + LED (white stable)
                        if _MOTOR_AVAILABLE:
                            send_arduino_state(STATE_QUESTION, motor_angle=motor_angle)
                        if is_tts_configured() and q:
                            play_question(q["question"])
                        # Adaptive duration from TTS length so question is fully heard
                        current_phase_duration = max(
                            MIN_PHASE_SEC["question"],
                            get_question_duration_seconds(q["question"]) + PHASE_BUFFER["question"]
                        )
                    current_player = q_index % num_players
                    header_extra = []
                    if num_players > 1:
                        header_extra.append((f"Now playing: {participant_names[current_player]}", (255, 200, 100), 0.58, 2))
                    lines = build_lines(q_index+1, len(questions), q["question"],
                        extra=header_extra + [("Options coming soon...", (100, 210, 255), 0.62, 2)])
                    draw_panel(frame, lines, y_start=75, line_height=48)
                    draw_timer_bar(frame, elapsed, current_phase_duration, (80, 180, 255))
                    if elapsed >= current_phase_duration:
                        state, state_start = STATE_OPTIONS, now

                # ── Show options ───────────────────────────────────────────────
                elif state == STATE_OPTIONS:
                    if state_changed:
                        current_player = q_index % num_players
                        motor_angle = 0
                        if num_players > 1 and _MOTOR_AVAILABLE:
                            motor_angle = camera_angle_for_player(current_player, num_players)
                        # Send Arduino state: motor + LED (white blinking)
                        if _MOTOR_AVAILABLE:
                            send_arduino_state(STATE_OPTIONS, motor_angle=motor_angle)
                        if is_tts_configured() and q:
                            play_options(q["options"])
                        # Adaptive duration: sum of option TTS lengths so each line is heard
                        current_phase_duration = max(
                            MIN_PHASE_SEC["options"],
                            get_options_duration_seconds(q["options"]) + PHASE_BUFFER["options"]
                        )
                    current_player = q_index % num_players
                    player_line = [(f"Now playing: {participant_names[current_player]}", (255, 200, 100), 0.58, 2)] if num_players > 1 else []
                    opts = expand_options(q["options"], (50, 240, 180), 0.72, 2)
                    lines = build_lines(q_index+1, len(questions), q["question"],
                        extra=player_line + opts + [("", (0,0,0), 0.1, 1),
                                      ("Get ready to hold up your fingers!", (255, 215, 40), 0.62, 2)])
                    draw_panel(frame, lines, y_start=65, line_height=46)
                    draw_timer_bar(frame, elapsed, current_phase_duration, (50, 220, 100))
                    if elapsed >= current_phase_duration:
                        state, state_start, locked_answer = STATE_LOCK_IN, now, None

                # ── Lock in answer ─────────────────────────────────────────────
                elif state == STATE_LOCK_IN:
                    if state_changed:
                        current_player = q_index % num_players
                        motor_angle = 0
                        if num_players > 1 and _MOTOR_AVAILABLE:
                            motor_angle = camera_angle_for_player(current_player, num_players)
                        # Send Arduino state: motor + LED (yellow blinking)
                        if _MOTOR_AVAILABLE:
                            send_arduino_state(STATE_LOCK_IN, motor_angle=motor_angle)
                        current_phase_duration = float(DURATIONS[STATE_LOCK_IN])
                    locked_answer = finger_count
                    current_player = q_index % num_players
                    player_line = [(f"Now playing: {participant_names[current_player]}", (255, 200, 100), 0.58, 2)] if num_players > 1 else []
                    opts = expand_options(q["options"], (50, 240, 180), 0.68, 2)
                    lines = build_lines(q_index+1, len(questions), q["question"],
                        extra=player_line + opts + [("", (0,0,0), 0.1, 1),
                                      ("Hold up fingers for your answer!", (255, 215, 40), 0.62, 2),
                                      (f"Your answer: Option {finger_count}", (0, 210, 255), 0.75, 2)])
                    draw_panel(frame, lines, y_start=55, line_height=44)
                    draw_big_finger_count(frame, finger_count)
                    draw_timer_bar(frame, elapsed, current_phase_duration, (0, 140, 255))
                    if elapsed >= current_phase_duration:
                        if locked_answer == q["answer"]:
                            score += 1
                        state, state_start = STATE_RESULT, now

                # ── Result ─────────────────────────────────────────────────────
                elif state == STATE_RESULT:
                    is_correct = (locked_answer == q["answer"])
                    if state_changed:
                        current_player = q_index % num_players
                        motor_angle = 0
                        if num_players > 1 and _MOTOR_AVAILABLE:
                            motor_angle = camera_angle_for_player(current_player, num_players)
                        # Send Arduino state: motor + LED (green stable if correct, red stable if wrong)
                        if _MOTOR_AVAILABLE:
                            send_arduino_state(STATE_RESULT, motor_angle=motor_angle, is_correct=is_correct)
                        if is_tts_configured():
                            play_result(is_correct, q["answer"])
                        # Adaptive duration from result TTS
                        current_phase_duration = max(
                            MIN_PHASE_SEC["result"],
                            get_result_duration_seconds(is_correct, q["answer"]) + PHASE_BUFFER["result"]
                        )
                    r_text  = "CORRECT!" if is_correct else f"WRONG!  Correct: Option {q['answer']}"
                    r_color = (0, 230, 100) if is_correct else (30, 60, 255)
                    lines = [
                        (f"You showed: {locked_answer} finger(s)", (200, 200, 200), 0.72, 2),
                        ("", (0,0,0), 0.1, 1),
                        (r_text, r_color, 1.1, 3),
                        ("", (0,0,0), 0.1, 1),
                        (f"Score so far: {score} / {q_index+1}", (180, 180, 180), 0.68, 2),
                    ]
                    draw_panel(frame, lines, y_start=110, line_height=58)
                    draw_timer_bar(frame, elapsed, current_phase_duration, (0, 200, 100) if is_correct else (30, 60, 255))
                    if elapsed >= current_phase_duration:
                        q_index += 1
                        state = STATE_FINISHED if q_index >= len(questions) else STATE_QUESTION
                        state_start = now

                # ── Finished ───────────────────────────────────────────────────
                elif state == STATE_FINISHED:
                    if state_changed:
                        # Send Arduino state: LED (green blinking)
                        if _MOTOR_AVAILABLE:
                            send_arduino_state(STATE_FINISHED, motor_angle=0)
                    pct = int(score / len(questions) * 100)
                    verdict, v_col = (
                        ("Perfect score! Incredible!", (0, 255, 150)) if pct == 100 else
                        ("Good job! Keep it up!",      (0, 220, 255)) if pct >= 60 else
                        ("Better luck next time!",      (30, 80, 255))
                    )
                    lines = [
                        ("Quiz Complete!", (255, 255, 255), 1.05, 3),
                        ("", (0,0,0), 0.1, 1),
                        (f"Final Score: {score} / {len(questions)}  ({pct}%)", (255, 210, 40), 0.88, 2),
                        (verdict, v_col, 0.78, 2),
                        ("", (0,0,0), 0.1, 1),
                        ("Press Q to quit", (140, 140, 140), 0.60, 2),
                    ]
                    draw_panel(frame, lines, y_start=100, line_height=60)

                # Pad frame height if content would overflow at minimum font size
                needed_h = 55 + len(lines) * 22 + 60  # worst-case min line height
                if needed_h > frame.shape[0]:
                    pad = needed_h - frame.shape[0]
                    frame = cv2.copyMakeBorder(frame, 0, pad, 0, 0,
                                               cv2.BORDER_CONSTANT, value=(20, 20, 20))

                cv2.imshow("MCQ Finger Counter Quiz", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    finally:
        # Always turn off all LEDs and reset servo when game ends (normal exit or exception)
        if _MOTOR_AVAILABLE:
            turn_off_all_leds()
    
    cap.release()
    cv2.destroyAllWindows()
    
    # Save score for leaderboard submission (team + participants for collaborative play)
    score_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_score.json")
    score_data = {
        "bank_id": bank_id,
        "bank_name": bank_name,
        "user_id": user_id,
        "user_name": user_name,
        "score": score,
        "total": len(questions),
        "percentage": int(score / len(questions) * 100) if questions else 0,
        "timestamp": time.time(),
        "num_players": num_players,
        "team_name": team_name or (user_name if num_players == 1 else ""),
        "participant_names": participant_names,
        "participant_ids": participant_ids,
    }
    try:
        with open(score_path, "w", encoding="utf-8") as f:
            json.dump(score_data, f, indent=2)
        print(f"[INFO] Score saved to {score_path}")
    except Exception as e:
        print(f"[WARNING] Could not save score: {e}")
    
    print(f"\n{'═'*45}")
    print(f"  Game Over!  Final Score: {score} / {len(questions)}")
    print(f"{'═'*45}\n")


# ══════════════════════════════════════════════════════════════════
#  MAIN ENTRY POINT
# ══════════════════════════════════════════════════════════════════

def main():
    print("\n" + "═" * 55)
    print("   🖐  Finger Counter MCQ Quiz Game")
    print("═" * 55)

    cache_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "questions.json")

    # ── Ask whether to generate new questions or reuse cached ──
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached:
                print(f"\nFound {len(cached)} cached questions from a previous run.")
                choice = input("Use them? (Y) or generate new from a PDF? (N) [Y]: ").strip().lower()
                if choice in ("", "y", "yes"):
                    all_questions = cached
                else:
                    all_questions = run_question_generation()
            else:
                all_questions = run_question_generation()
        except Exception:
            all_questions = run_question_generation()
    else:
        print("\nNo cached questions found.")
        choice = input("Generate questions from a PDF? (Y) or use built-in defaults? (N) [Y]: ").strip().lower()
        if choice in ("", "y", "yes"):
            all_questions = run_question_generation()
        else:
            all_questions = DEFAULT_QUESTIONS
            print("[INFO] Using built-in default questions.")

    # ── Game setup ──
    selected, camera_index = run_game_setup(all_questions)

    # ── Run game ──
    run_game(selected, camera_index)


if __name__ == "__main__":
    main()