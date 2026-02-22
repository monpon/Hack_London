"""
streamlit_app.py
────────────────
Streamlit web app for the Finger Counter MCQ Quiz Game.

Features:
  - User authentication (Supabase)
  - Question bank browser (MongoDB)
  - Upload and share question banks
  - Leaderboard (MongoDB)
  - Game launcher

Run with:
    streamlit run streamlit_app.py
"""

import os
import sys
import json
import subprocess
import tempfile
import time
import re

# ══════════════════════════════════════════════════════════════════
#  DEPENDENCY CHECK (before importing anything else)
# ══════════════════════════════════════════════════════════════════

def check_dependencies():
    """Check for required dependencies and show install instructions."""
    required = {
        "streamlit": "streamlit",
        "cv2": "opencv-python", 
        "fitz": "pymupdf",
    }
    missing = []
    for import_name, pip_name in required.items():
        try:
            __import__(import_name)
        except ImportError:
            missing.append(pip_name)
    
    if missing:
        print(f"\n[ERROR] Missing required packages: {missing}")
        print(f"Run: pip install -r requirements.txt\n")
        sys.exit(1)

check_dependencies()

import streamlit as st

# Import our modules
from config import (
    supabase_config, mongodb_config, ai_config,
    SCRIPT_DIR, QUESTIONS_PATH, SCORE_PATH, GAME_SCRIPT,
    check_dependencies as config_check_deps, get_missing_deps_message
)
from auth import (
    init_session_state, is_authenticated, get_current_user,
    get_user_id, get_user_email, get_effective_user_id, get_effective_user_name,
    render_auth_form, sign_out
)
from database import (
    is_connected as db_is_connected, get_public_question_banks,
    get_user_question_banks, create_question_bank, get_question_bank,
    delete_question_bank, toggle_public, increment_play_count,
    get_popular_banks, get_recent_banks, get_stats as db_get_stats,
    submit_score, get_leaderboard, get_user_scores, get_user_rank,
    get_global_leaderboard, get_leaderboard_stats
)
from voice import ensure_universal_voicelines, pre_generate_for_questions, is_tts_configured, diagnose_tts, get_voice_error_summary

# ══════════════════════════════════════════════════════════════════
#  PAGE CONFIG
# ══════════════════════════════════════════════════════════════════

st.set_page_config(
    page_title="Finger Quiz",
    page_icon="🖐",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS
st.markdown("""
<style>
    .main-title  { font-size: 2.4rem; font-weight: 800; color: #4f8ef7; margin-bottom: 0.5rem; }
    .subtitle    { font-size: 1rem; color: #888; margin-bottom: 1.5rem; }
    .step-header { font-size: 1.2rem; font-weight: 700; color: #e0e0e0;
                   background: #1e1e2e; padding: 0.5rem 1rem;
                   border-radius: 8px; margin-bottom: 1rem; }
    .q-card      { background: #1e1e2e; border-radius: 10px;
                   padding: 1rem 1.2rem; margin-bottom: 0.6rem;
                   border-left: 4px solid #4f8ef7;
                   word-wrap: break-word; overflow-wrap: break-word; }
    .q-card b    { font-size: 0.85rem; color: #888; }
    .q-question  { font-size: 1rem; font-weight: 600; color: #fff;
                   margin: 0.3rem 0 0.6rem 0; line-height: 1.4;
                   word-wrap: break-word; }
    .q-opt       { font-size: 0.88rem; color: #aaa; padding: 2px 0;
                   word-wrap: break-word; line-height: 1.4; }
    .correct-ans { color: #4caf50; font-weight: 700; font-size: 0.88rem;
                   word-wrap: break-word; line-height: 1.4; }
    .bank-card   { background: #1a1a2e; border-radius: 12px;
                   padding: 1.2rem; margin-bottom: 1rem;
                   border: 1px solid #2a2a4e; }
    .bank-title  { font-size: 1.1rem; font-weight: 600; color: #fff; margin-bottom: 0.3rem; }
    .bank-meta   { font-size: 0.8rem; color: #666; }
    .score-row   { display: flex; justify-content: space-between; 
                   padding: 0.5rem 0; border-bottom: 1px solid #2a2a4e; }
    .score-rank  { color: #4f8ef7; font-weight: 700; width: 40px; }
    .score-user  { flex: 1; color: #ddd; }
    .score-value { color: #4caf50; font-weight: 600; }
    .status-dot  { display: inline-block; width: 8px; height: 8px; 
                   border-radius: 50%; margin-right: 6px; }
    .status-ok   { background: #4caf50; }
    .status-warn { background: #ff9800; }
    .status-err  { background: #f44336; }
</style>
""", unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════
#  SESSION STATE INITIALIZATION
# ══════════════════════════════════════════════════════════════════

init_session_state()

# Pre-generate a small set of universal voice lines (if ElevenLabs is configured)
ensure_universal_voicelines()

if "selected_bank" not in st.session_state:
    st.session_state.selected_bank = None
if "game_running" not in st.session_state:
    st.session_state.game_running = False

# ══════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════

def extract_pdf_text(uploaded_file) -> str:
    """Extract text from uploaded PDF file."""
    try:
        import fitz
    except ImportError:
        st.error("PyMuPDF not installed. Run: `pip install pymupdf`")
        st.stop()

    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(uploaded_file.read())
        tmp_path = tmp.name

    doc = fitz.open(tmp_path)
    text = "".join(page.get_text() for page in doc)
    doc.close()
    os.unlink(tmp_path)

    if not text.strip():
        st.error("No extractable text found — the PDF may be scanned/image-based.")
        st.stop()

    if len(text) > 40000:
        st.warning(f"PDF is large — using first 40,000 of {len(text)} characters.")
        text = text[:40000]

    return text


def build_prompt(pdf_text: str, num_questions: int) -> str:
    """Build the AI prompt for question generation."""
    return f"""
You are a quiz generator creating questions for a FINGER-COUNTING game shown on a webcam overlay.

Generate exactly {num_questions} multiple-choice questions from the study material below.

STRICT RULES:
1. TEXT-ONLY QUESTIONS: Every question must be fully understandable without seeing any figures,
   diagrams, graphs, tables, or images.
2. NO MATHS SYMBOLS: Do NOT use LaTeX, Greek letters, fractions, subscripts, superscripts.
   Write everything in plain English words and standard ASCII only.
3. PLAIN LANGUAGE OPTIONS: All 4 answer options must be short, plain-text phrases.
4. CONCISE: Questions under 12 words. Each option under 8 words.
5. QUICK THINKING: Answerable mentally in seconds — factual recall or simple reasoning only.
6. LABEL OPTIONS: Each option must start with its number: "1) ...", "2) ...", "3) ...", "4) ..."
7. CORRECT ANSWER: "answer" must be the integer 1, 2, 3, or 4 matching the correct option.

Return ONLY a valid JSON array. No markdown, no explanation, no code fences.
Schema: [{{"question": string, "options": [4 strings], "answer": int 1-4}}]

STUDY MATERIAL:
\"\"\"
{pdf_text}
\"\"\"
""".strip()


def parse_and_validate(raw: str) -> list:
    """Parse and validate AI-generated questions."""
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    raw = re.sub(r"\s*```$", "", raw)
    questions = json.loads(raw)
    validated = []
    for q in questions:
        if (all(k in q for k in ("question", "options", "answer"))
                and len(q["options"]) == 4
                and q["answer"] in [1, 2, 3, 4]):
            validated.append(q)
    return validated


def generate_with_gemini(api_key: str, pdf_text: str, num_q: int) -> list:
    """Generate questions using Google Gemini."""
    from google import genai
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model="gemini-2.0-flash-lite",
        contents=build_prompt(pdf_text, num_q),
    )
    return parse_and_validate(response.text)


def generate_with_claude(api_key: str, pdf_text: str, num_q: int) -> list:
    """Generate questions using Anthropic Claude."""
    import anthropic
    client = anthropic.Anthropic(api_key=api_key)
    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=4096,
        messages=[{"role": "user", "content": build_prompt(pdf_text, num_q)}]
    )
    return parse_and_validate(message.content[0].text)


def save_questions_locally(questions: list):
    """Save questions to local JSON file."""
    with open(QUESTIONS_PATH, "w", encoding="utf-8") as f:
        json.dump(questions, f, indent=2, ensure_ascii=False)


def load_cached_questions() -> list:
    """Load questions from local cache."""
    if os.path.exists(QUESTIONS_PATH):
        try:
            with open(QUESTIONS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def load_last_score() -> dict:
    """Load the last game score."""
    if os.path.exists(SCORE_PATH):
        try:
            with open(SCORE_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def render_question_preview(questions: list, max_show: int = 4):
    """Render a preview of questions."""
    for i, q in enumerate(questions[:max_show]):
        correct_opt = q["options"][q["answer"] - 1]
        opts_html = "".join(
            f'<div class="correct-ans">✓ {o}</div>' if o == correct_opt
            else f'<div class="q-opt">{o}</div>'
            for o in q["options"]
        )
        st.markdown(f"""
        <div class="q-card">
            <b>Q{i+1} of {len(questions)}</b>
            <div class="q-question">{q['question']}</div>
            {opts_html}
        </div>
        """, unsafe_allow_html=True)
    if len(questions) > max_show:
        st.caption(f"... and {len(questions) - max_show} more questions.")


# ══════════════════════════════════════════════════════════════════
#  SIDEBAR
# ══════════════════════════════════════════════════════════════════

with st.sidebar:
    st.markdown("## 🖐 Finger Quiz")
    
    # User info
    if is_authenticated():
        st.markdown(f"**{get_user_email()}**")
        if st.button("Sign Out", use_container_width=True, key="sidebar_signout"):
            sign_out()
            st.rerun()
    else:
        st.caption("Not signed in")
    
    st.markdown("---")
    
    # Navigation
    pages = [
        "🏠 Home",
        "📚 Browse Question Banks",
        "📤 Upload Questions",
        "👤 My Question Banks",
        "🏆 Leaderboard",
        "🎮 Play Game",
        "⚙️ Settings"
    ]
    page = st.radio("Navigate", pages, label_visibility="collapsed")
    
    st.markdown("---")
    
    # Status indicators
    st.markdown("**System Status**")
    
    # Supabase status
    if supabase_config.is_configured:
        st.markdown('<span class="status-dot status-ok"></span> Auth: Connected', unsafe_allow_html=True)
    else:
        st.markdown('<span class="status-dot status-warn"></span> Auth: Not configured', unsafe_allow_html=True)
    
    # MongoDB status
    if db_is_connected():
        st.markdown('<span class="status-dot status-ok"></span> Database: Connected', unsafe_allow_html=True)
        st.markdown('<span class="status-dot status-ok"></span> Leaderboard: Ready', unsafe_allow_html=True)
    elif mongodb_config.is_configured:
        st.markdown('<span class="status-dot status-err"></span> Database: Error', unsafe_allow_html=True)
    else:
        st.markdown('<span class="status-dot status-warn"></span> Database: Not configured', unsafe_allow_html=True)
    
    # TTS status
    if is_tts_configured():
        tts_diag = diagnose_tts()
        if tts_diag.get("api_working"):
            st.markdown('<span class="status-dot status-ok"></span> Voice: Ready', unsafe_allow_html=True)
        else:
            error_msg = tts_diag.get("api_message", "API Error")
            # Shorten long messages for sidebar
            if len(error_msg) > 40:
                error_msg = error_msg[:37] + "..."
            st.markdown(f'<span class="status-dot status-err"></span> Voice: {error_msg}', unsafe_allow_html=True)
            # Show full error in tooltip/expandable
            with st.expander("Voice error details", expanded=False):
                st.caption(get_voice_error_summary())
    else:
        st.markdown('<span class="status-dot status-warn"></span> Voice: Not configured', unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════
#  PAGE: HOME
# ══════════════════════════════════════════════════════════════════

if page == "🏠 Home":
    st.markdown('<div class="main-title">🖐 Finger Counter Quiz Game</div>', unsafe_allow_html=True)
    st.markdown('<div class="subtitle">Answer questions by holding up fingers in front of your webcam!</div>', unsafe_allow_html=True)
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("### How It Works")
        st.markdown("""
        1. **Upload a PDF** or browse shared question banks
        2. **AI generates quiz questions** from your study material
        3. **Play the game** using finger counting:
           - ☝️ 1 finger = Option 1
           - ✌️ 2 fingers = Option 2
           - 🤟 3 fingers = Option 3
           - 🖖 4 fingers = Option 4
        4. **Submit your score** to the leaderboard!
        """)
        
        st.markdown("### Quick Start")
        if st.button("🎮 Play Now", use_container_width=True, type="primary"):
            st.session_state.selected_bank = None
            st.switch_page = "🎮 Play Game"  # Note: this won't work directly, need to use radio
    
    with col2:
        st.markdown("### Popular Question Banks")
        popular = get_popular_banks(5)
        if popular:
            for bank in popular:
                st.markdown(f"""
                <div class="bank-card">
                    <div class="bank-title">{bank['name']}</div>
                    <div class="bank-meta">
                        {len(bank.get('questions', []))} questions • 
                        {bank.get('play_count', 0)} plays •
                        by {bank.get('author_name', 'Unknown')[:20]}
                    </div>
                </div>
                """, unsafe_allow_html=True)
        else:
            st.info("No question banks yet. Be the first to upload one!")
        
        # Stats
        if db_is_connected():
            stats = db_get_stats()
            st.markdown("### Community Stats")
            c1, c2, c3 = st.columns(3)
            c1.metric("Question Banks", stats.get("public", 0))
            c2.metric("Total Plays", stats.get("total_plays", 0))
            c3.metric("Active Users", "∞")
    
    # Auth prompt if not logged in
    if not is_authenticated():
        st.markdown("---")
        st.info("**Sign in** to save your question banks and submit scores to the leaderboard!")
        with st.expander("Sign In / Sign Up"):
            render_auth_form()

# ══════════════════════════════════════════════════════════════════
#  PAGE: BROWSE QUESTION BANKS
# ══════════════════════════════════════════════════════════════════

elif page == "📚 Browse Question Banks":
    st.markdown('<div class="main-title">📚 Browse Question Banks</div>', unsafe_allow_html=True)
    st.markdown('<div class="subtitle">Find and play community-created question banks</div>', unsafe_allow_html=True)
    
    if not db_is_connected():
        st.warning("Database not connected. Configure MongoDB to browse shared question banks.")
        st.info("You can still use locally cached questions or upload a PDF to generate new ones.")
    else:
        # Search and filters
        col1, col2, col3 = st.columns([2, 1, 1])
        with col1:
            search = st.text_input("🔍 Search", placeholder="Search by name or topic...")
        with col2:
            sort_by = st.selectbox("Sort by", ["Most Recent", "Most Popular", "Name"])
        with col3:
            st.write("")  # Spacer
            st.write("")
            refresh = st.button("🔄 Refresh")
        
        sort_map = {
            "Most Recent": ("created_at", -1),
            "Most Popular": ("play_count", -1),
            "Name": ("name", 1)
        }
        sort_field, sort_order = sort_map[sort_by]
        
        # Fetch banks
        banks = get_public_question_banks(
            limit=50,
            sort_by=sort_field,
            sort_order=sort_order,
            search=search if search else None
        )
        
        if banks:
            st.markdown(f"**{len(banks)} question banks found**")
            
            # Display in grid
            cols = st.columns(2)
            for i, bank in enumerate(banks):
                with cols[i % 2]:
                    with st.container():
                        st.markdown(f"### {bank['name']}")
                        st.caption(f"by {bank.get('author_name', 'Unknown')[:30]} • {len(bank.get('questions', []))} questions • {bank.get('play_count', 0)} plays")
                        
                        if bank.get('description'):
                            st.markdown(bank['description'][:200])
                        
                        c1, c2 = st.columns(2)
                        with c1:
                            if st.button("👁️ Preview", key=f"preview_{bank['_id']}", use_container_width=True):
                                st.session_state.preview_bank = bank
                        with c2:
                            if st.button("🎮 Play", key=f"play_{bank['_id']}", use_container_width=True, type="primary"):
                                st.session_state.selected_bank = bank
                                # Save questions locally for game
                                save_questions_locally(bank['questions'])
                                st.success(f"Selected: {bank['name']}")
                        
                        st.markdown("---")
            
            # Preview modal
            if "preview_bank" in st.session_state and st.session_state.preview_bank:
                bank = st.session_state.preview_bank
                with st.expander(f"Preview: {bank['name']}", expanded=True):
                    render_question_preview(bank.get('questions', []), max_show=5)
                    if st.button("Close Preview"):
                        st.session_state.preview_bank = None
                        st.rerun()
        else:
            st.info("No question banks found. Be the first to upload one!")

# ══════════════════════════════════════════════════════════════════
#  PAGE: UPLOAD QUESTIONS
# ══════════════════════════════════════════════════════════════════

elif page == "📤 Upload Questions":
    st.markdown('<div class="main-title">📤 Upload Question Bank</div>', unsafe_allow_html=True)
    st.markdown('<div class="subtitle">Generate questions from a PDF or create them manually</div>', unsafe_allow_html=True)
    
    tab1, tab2 = st.tabs(["📄 Generate from PDF", "✏️ Manual Entry"])
    
    with tab1:
        col1, col2 = st.columns([1.2, 1])
        
        with col1:
            st.markdown('<div class="step-header">Step 1 — Upload PDF</div>', unsafe_allow_html=True)
            uploaded = st.file_uploader("Choose a PDF file", type="pdf")
            if uploaded:
                st.success(f"✅ Uploaded: **{uploaded.name}**")
            
            st.markdown('<div class="step-header" style="margin-top:1.5rem">Step 2 — AI Provider</div>', unsafe_allow_html=True)
            
            # Check for pre-configured API keys
            providers = []
            if ai_config.has_anthropic:
                providers.append("Anthropic Claude (configured)")
            if ai_config.has_gemini:
                providers.append("Google Gemini (configured)")
            providers.extend(["Anthropic Claude", "Google Gemini"])
            
            provider = st.selectbox("Provider", providers)
            
            # Only ask for API key if not pre-configured
            if "(configured)" in provider:
                api_key = ai_config.anthropic_key if "Claude" in provider else ai_config.gemini_key
                st.success("Using pre-configured API key")
            else:
                api_key = st.text_input(
                    "API Key",
                    type="password",
                    placeholder="Paste your API key here",
                    help="Claude: console.anthropic.com | Gemini: aistudio.google.com/app/apikey"
                )
            
            num_q = st.slider("Number of questions", min_value=1, max_value=20, value=5)
            
            st.markdown('<div class="step-header" style="margin-top:1.5rem">Step 3 — Save Options</div>', unsafe_allow_html=True)
            
            bank_name = st.text_input("Question Bank Name", placeholder="e.g., 'Biology Chapter 5 Quiz'")
            bank_desc = st.text_area("Description (optional)", placeholder="What is this quiz about?")
            
            if db_is_connected():
                is_public = st.checkbox("Share publicly", value=True, help="Others can find and play this question bank")
            else:
                is_public = False
                st.info("Connect to MongoDB to share question banks publicly")
            
            generate_btn = st.button("⚡ Generate Questions", use_container_width=True, type="primary")
        
        with col2:
            st.markdown('<div class="step-header">Preview</div>', unsafe_allow_html=True)
            cached = load_cached_questions()
            if cached:
                render_question_preview(cached, max_show=4)
            else:
                st.info("Generated questions will appear here.")
        
        if generate_btn:
            if not uploaded:
                st.error("Please upload a PDF first.")
            elif not api_key:
                st.error("Please enter an API key.")
            elif not bank_name:
                st.error("Please enter a name for your question bank.")
            else:
                with st.spinner("Extracting PDF text..."):
                    pdf_text = extract_pdf_text(uploaded)
                st.info(f"Extracted {len(pdf_text):,} characters from PDF.")
                
                with st.spinner(f"Generating {num_q} questions..."):
                    try:
                        if "Claude" in provider:
                            questions = generate_with_claude(api_key, pdf_text, num_q)
                        else:
                            questions = generate_with_gemini(api_key, pdf_text, num_q)
                        
                        # Save locally
                        save_questions_locally(questions)

                        # Pre-generate voice lines for these questions (local cache)
                        pre_generate_for_questions(questions)
                        
                        # Save to MongoDB if connected
                        if db_is_connected():
                            bank_id = create_question_bank(
                                name=bank_name,
                                questions=questions,
                                author_id=get_effective_user_id(),
                                author_name=get_effective_user_name(),
                                description=bank_desc,
                                is_public=is_public
                            )
                            if bank_id:
                                st.success(f"✅ {len(questions)} questions generated and saved to database!")
                            else:
                                st.warning(f"Generated {len(questions)} questions but failed to save to database.")
                        else:
                            st.success(f"✅ {len(questions)} questions generated and saved locally!")
                        
                        st.rerun()
                        
                    except Exception as e:
                        err = str(e)
                        if "429" in err or "quota" in err.lower():
                            st.error("❌ Quota exceeded. Try a different provider or API key.")
                        elif "401" in err or "invalid" in err.lower():
                            st.error("❌ Invalid API key. Please check and try again.")
                        else:
                            st.error(f"❌ Error: {e}")
    
    with tab2:
        st.markdown("### Create Questions Manually")
        
        # Initialize manual questions in session state
        if "manual_questions" not in st.session_state:
            st.session_state.manual_questions = []
        
        # Add new question form
        with st.form("add_question"):
            q_text = st.text_input("Question")
            c1, c2 = st.columns(2)
            with c1:
                opt1 = st.text_input("Option 1")
                opt2 = st.text_input("Option 2")
            with c2:
                opt3 = st.text_input("Option 3")
                opt4 = st.text_input("Option 4")
            correct = st.selectbox("Correct Answer", [1, 2, 3, 4])
            
            if st.form_submit_button("Add Question"):
                if q_text and opt1 and opt2 and opt3 and opt4:
                    st.session_state.manual_questions.append({
                        "question": q_text,
                        "options": [f"1) {opt1}", f"2) {opt2}", f"3) {opt3}", f"4) {opt4}"],
                        "answer": correct
                    })
                    st.success("Question added!")
                    st.rerun()
                else:
                    st.error("Please fill in all fields.")
        
        # Show current questions
        if st.session_state.manual_questions:
            st.markdown(f"**{len(st.session_state.manual_questions)} questions added**")
            render_question_preview(st.session_state.manual_questions)
            
            # Save options
            manual_name = st.text_input("Question Bank Name", key="manual_bank_name")
            manual_public = st.checkbox("Share publicly", value=True, key="manual_public") if db_is_connected() else False
            
            c1, c2 = st.columns(2)
            with c1:
                if st.button("💾 Save Question Bank", use_container_width=True, type="primary"):
                    if manual_name:
                        save_questions_locally(st.session_state.manual_questions)
                        # Pre-generate voice lines for these questions
                        pre_generate_for_questions(st.session_state.manual_questions)
                        if db_is_connected():
                            create_question_bank(
                                name=manual_name,
                                questions=st.session_state.manual_questions,
                                author_id=get_effective_user_id(),
                                author_name=get_effective_user_name(),
                                is_public=manual_public
                            )
                        st.success("Question bank saved!")
                        st.session_state.manual_questions = []
                        st.rerun()
                    else:
                        st.error("Please enter a name for your question bank.")
            with c2:
                if st.button("🗑️ Clear All", use_container_width=True):
                    st.session_state.manual_questions = []
                    st.rerun()

# ══════════════════════════════════════════════════════════════════
#  PAGE: MY QUESTION BANKS
# ══════════════════════════════════════════════════════════════════

elif page == "👤 My Question Banks":
    st.markdown('<div class="main-title">👤 My Question Banks</div>', unsafe_allow_html=True)
    
    if not is_authenticated():
        st.warning("Sign in to see your saved question banks.")
        render_auth_form()
    elif not db_is_connected():
        st.warning("Database not connected. Configure MongoDB to manage your question banks.")
    else:
        user_banks = get_user_question_banks(get_user_id())
        
        if user_banks:
            st.markdown(f"**{len(user_banks)} question banks**")
            
            for bank in user_banks:
                with st.container():
                    col1, col2, col3, col4 = st.columns([3, 1, 1, 1])
                    
                    with col1:
                        visibility = "🌐 Public" if bank.get('is_public') else "🔒 Private"
                        st.markdown(f"### {bank['name']}")
                        st.caption(f"{visibility} • {len(bank.get('questions', []))} questions • {bank.get('play_count', 0)} plays")
                    
                    with col2:
                        if st.button("🎮 Play", key=f"my_play_{bank['_id']}", use_container_width=True):
                            st.session_state.selected_bank = bank
                            save_questions_locally(bank['questions'])
                            st.success(f"Selected: {bank['name']}")
                    
                    with col3:
                        new_state = "🔒" if bank.get('is_public') else "🌐"
                        if st.button(f"{new_state} Toggle", key=f"toggle_{bank['_id']}", use_container_width=True):
                            result = toggle_public(bank['_id'], get_user_id())
                            if result is not None:
                                st.rerun()
                    
                    with col4:
                        if st.button("🗑️ Delete", key=f"del_{bank['_id']}", use_container_width=True):
                            if delete_question_bank(bank['_id'], get_user_id()):
                                st.success("Deleted!")
                                st.rerun()
                    
                    # Expandable preview
                    with st.expander("Preview Questions"):
                        render_question_preview(bank.get('questions', []), max_show=10)
                    
                    st.markdown("---")
        else:
            st.info("You haven't created any question banks yet. Go to **Upload Questions** to create one!")

# ══════════════════════════════════════════════════════════════════
#  PAGE: LEADERBOARD
# ══════════════════════════════════════════════════════════════════

elif page == "🏆 Leaderboard":
    st.markdown('<div class="main-title">🏆 Leaderboard</div>', unsafe_allow_html=True)
    st.markdown('<div class="subtitle">Top scores for each question bank</div>', unsafe_allow_html=True)
    
    if not db_is_connected():
        st.warning("Database not connected. Configure MongoDB to view leaderboards.")
        st.stop()
    
    # Tabs for different views
    lb_tab1, lb_tab2, lb_tab3 = st.tabs(["📊 By Question Bank", "🌍 Global", "👤 My Scores"])
    
    with lb_tab1:
        # Select question bank
        banks = get_public_question_banks(limit=100, sort_by="play_count", sort_order=-1)
        if banks:
            bank_options = {f"{b['name']} ({b.get('play_count', 0)} plays)": b for b in banks}
            selected_name = st.selectbox("Select Question Bank", list(bank_options.keys()))
            selected_bank = bank_options[selected_name]
            
            st.markdown(f"### {selected_bank['name']}")
            st.caption(f"by {selected_bank.get('author_name', 'Unknown')} • {len(selected_bank.get('questions', []))} questions")
            
            # Stats
            lb_stats = get_leaderboard_stats(selected_bank['_id'])
            col1, col2, col3 = st.columns(3)
            col1.metric("Total Plays", lb_stats.get("total_plays", 0))
            col2.metric("Unique Players", lb_stats.get("unique_players", 0))
            col3.metric("Average Score", f"{lb_stats.get('avg_score', 0)}%")
            
            st.markdown("---")
            
            # Get leaderboard
            leaderboard = get_leaderboard(selected_bank['_id'], limit=20)
            
            if leaderboard:
                st.markdown("### Top Scores")
                
                # Header
                cols = st.columns([1, 3, 2, 2])
                cols[0].markdown("**Rank**")
                cols[1].markdown("**Player / Team**")
                cols[2].markdown("**Score**")
                cols[3].markdown("**Date**")
                
                st.markdown("---")
                
                current_user_id = get_effective_user_id()
                
                for i, entry in enumerate(leaderboard):
                    cols = st.columns([1, 3, 2, 2])
                    
                    # Rank with medal for top 3
                    rank_display = ["🥇", "🥈", "🥉"][i] if i < 3 else f"#{i+1}"
                    cols[0].markdown(f"**{rank_display}**")
                    
                    # Player/team (highlight if current user participated)
                    team_name = entry.get('team_name', '').strip()
                    participants = entry.get('participants', [])
                    if team_name:
                        names = ", ".join(p.get("user_name", "") for p in participants if p.get("user_name"))
                        display = f"**{team_name}**" + (f" ({names})" if names else "")
                    else:
                        display = entry.get('user_name', 'Unknown')
                    is_mine = entry.get('user_id') == current_user_id or any(
                        p.get('user_id') == current_user_id for p in participants
                    )
                    if is_mine:
                        cols[1].markdown(f"**{display}** ⭐")
                    else:
                        cols[1].markdown(display)
                    
                    # Score
                    score = entry.get('score', 0)
                    total = entry.get('total', 0)
                    pct = entry.get('percentage', 0)
                    cols[2].markdown(f"**{score}/{total}** ({pct}%)")
                    
                    # Date
                    created = entry.get('created_at')
                    if created:
                        date_str = created.strftime('%Y-%m-%d') if hasattr(created, 'strftime') else str(created)[:10]
                        cols[3].markdown(date_str)
                
                # Show user's rank if not in top 20
                user_rank = get_user_rank(current_user_id, selected_bank['_id'])
                if user_rank and user_rank > 20:
                    st.markdown("---")
                    st.info(f"Your best rank: **#{user_rank}**")
            else:
                st.info("No scores yet for this question bank. Be the first to play!")
        else:
            st.info("No question banks available yet.")
    
    with lb_tab2:
        st.markdown("### Global Leaderboard")
        st.caption("Best scores across all question banks")
        
        global_lb = get_global_leaderboard(limit=20)
        
        if global_lb:
            cols = st.columns([1, 2, 2, 2, 2])
            cols[0].markdown("**Rank**")
            cols[1].markdown("**Player / Team**")
            cols[2].markdown("**Question Bank**")
            cols[3].markdown("**Score**")
            cols[4].markdown("**Date**")
            
            st.markdown("---")
            
            for i, entry in enumerate(global_lb):
                cols = st.columns([1, 2, 2, 2, 2])
                
                rank_display = ["🥇", "🥈", "🥉"][i] if i < 3 else f"#{i+1}"
                cols[0].markdown(f"**{rank_display}**")
                team_name = entry.get('team_name', '').strip()
                participants = entry.get('participants', [])
                if team_name:
                    names = ", ".join(p.get("user_name", "") for p in participants[:3] if p.get("user_name"))
                    display = (team_name + (f" ({names})" if names else ""))[:25]
                else:
                    display = (entry.get('user_name', 'Unknown') or '')[:25]
                cols[1].markdown(display)
                cols[2].markdown(entry.get('bank_name', 'Unknown')[:20])
                cols[3].markdown(f"**{entry.get('percentage', 0)}%**")
                
                created = entry.get('created_at')
                if created:
                    date_str = created.strftime('%Y-%m-%d') if hasattr(created, 'strftime') else str(created)[:10]
                    cols[4].markdown(date_str)
        else:
            st.info("No scores recorded yet. Start playing to get on the leaderboard!")
    
    with lb_tab3:
        st.markdown("### My Score History")
        
        user_scores = get_user_scores(get_effective_user_id(), limit=20)
        
        if user_scores:
            for entry in user_scores:
                with st.container():
                    col1, col2, col3 = st.columns([2, 1, 1])
                    title = entry.get('bank_name', 'Unknown')
                    if entry.get('team_name'):
                        title += f" — {entry.get('team_name')}"
                    col1.markdown(f"**{title}**")
                    col2.markdown(f"{entry.get('score', 0)}/{entry.get('total', 0)} ({entry.get('percentage', 0)}%)")
                    
                    created = entry.get('created_at')
                    if created:
                        date_str = created.strftime('%Y-%m-%d %H:%M') if hasattr(created, 'strftime') else str(created)[:16]
                        col3.markdown(date_str)
                    if entry.get('participants'):
                        names = ", ".join(p.get("user_name", "") for p in entry['participants'] if p.get("user_name"))
                        if names:
                            st.caption(f"Participants: {names}")
                    st.markdown("---")
        else:
            st.info("You haven't played any games yet. Go to **Play Game** to get started!")
    
    # Check for recent game score to submit
    last_score = load_last_score()
    if last_score and last_score.get('score') is not None:
        st.markdown("---")
        st.markdown("### Submit Your Latest Score")
        
        pct = int(last_score.get('score', 0) / last_score.get('total', 1) * 100)
        st.info(f"Your last game: **{last_score.get('score', 0)}/{last_score.get('total', 0)}** ({pct}%) on **{last_score.get('bank_name', 'Unknown')}**")
        
        if st.button("📤 Submit to Leaderboard", type="primary"):
            with st.spinner("Submitting score..."):
                result = submit_score(
                    bank_id=last_score.get('bank_id', ''),
                    bank_name=last_score.get('bank_name', 'Unknown'),
                    user_id=get_effective_user_id(),
                    user_name=get_effective_user_name(),
                    score=last_score.get('score', 0),
                    total=last_score.get('total', 0),
                    team_name=last_score.get('team_name') or None,
                    num_players=last_score.get('num_players'),
                    participant_ids=last_score.get('participant_ids'),
                    participant_names=last_score.get('participant_names'),
                )
                
                if result:
                    st.success("Score submitted to leaderboard!")
                    # Clear last score
                    os.remove(SCORE_PATH)
                    st.rerun()
                else:
                    st.error("Failed to submit score. Please try again.")

# ══════════════════════════════════════════════════════════════════
#  PAGE: PLAY GAME
# ══════════════════════════════════════════════════════════════════

elif page == "🎮 Play Game":
    st.markdown('<div class="main-title">🎮 Play the Quiz Game</div>', unsafe_allow_html=True)
    
    # Check for selected bank or cached questions
    cached = load_cached_questions()
    selected_bank = st.session_state.get('selected_bank')
    
    if selected_bank:
        st.success(f"Selected: **{selected_bank['name']}** ({len(selected_bank.get('questions', []))} questions)")
        questions = selected_bank.get('questions', [])
        bank_id = selected_bank.get('_id', '')
        bank_name = selected_bank.get('name', 'Unknown')
        # Pre-generate any missing voice lines for this bank locally
        pre_generate_for_questions(questions)
    elif cached:
        st.info(f"Using {len(cached)} cached questions")
        questions = cached
        bank_id = "local"
        bank_name = "Local Questions"
        pre_generate_for_questions(questions)
    else:
        st.warning("No questions available. Go to **Browse Question Banks** or **Upload Questions** first.")
        st.stop()
    
    col1, col2, col3 = st.columns(3)
    
    with col1:
        num_play = st.slider("Questions to play", 1, len(questions), min(5, len(questions)))
    
    with col2:
        camera_index = st.number_input(
            "Camera index",
            min_value=0, max_value=10, value=0, step=1,
            help="0 = built-in webcam, 1 = first external camera, etc."
        )
        if st.button("🔍 Detect cameras", use_container_width=True):
            with st.spinner("Scanning..."):
                import cv2
                found = []
                for i in range(6):
                    cap = cv2.VideoCapture(i)
                    if cap.isOpened():
                        ret, _ = cap.read()
                        if ret:
                            found.append(i)
                    cap.release()
            if found:
                st.success(f"Found cameras at index: {found}")
            else:
                st.error("No cameras detected.")
    
    with col3:
        st.markdown("**Game timings**")
        st.caption("Question: 5s → Options: 5s → Lock-in: 10s → Result: 3s")
    
    st.markdown("---")
    st.markdown("### Session (solo or team)")
    num_players = st.selectbox(
        "Number of players",
        [1, 2, 3, 4],
        index=0,
        help="With 2–4 players, the camera rotates (0°, 60°, 120°, 180°) so each person answers in turn."
    )
    team_name = st.text_input(
        "Team name",
        value="",
        placeholder="e.g. Team Alpha (optional for solo)",
        help="Required for 2+ players; used on the leaderboard."
    )
    if num_players >= 2 and not team_name.strip():
        st.caption("⚠️ Enter a team name for team play.")
    participant_names = [get_effective_user_name() or "Player 1"]
    for i in range(1, num_players):
        pname = st.text_input(f"Player {i+1} name", value=f"Player {i+1}", key=f"play_game_p{i}")
        participant_names.append(pname.strip() or f"Player {i+1}")
    participant_names = participant_names[:num_players]
    participant_ids = [get_effective_user_id()] + ["guest"] * max(0, num_players - 1)
    participant_ids = participant_ids[:num_players]
    
    st.markdown("---")
    
    st.markdown("### How to play")
    st.markdown("""
    | Fingers | Meaning |
    |---------|---------|
    | ☝️ 1 finger | Option 1 |
    | ✌️ 2 fingers | Option 2 |
    | 🤟 3 fingers | Option 3 |
    | 🖖 4 fingers | Option 4 |
    
    Hold your hand clearly in front of the camera during the **Lock-in** phase.
    Press **Q** in the game window to quit at any time.
    """)
    
    st.markdown("---")
    
    # Check game script exists
    if not os.path.exists(GAME_SCRIPT):
        st.error(f"`quiz_game.py` not found at: {GAME_SCRIPT}")
        st.stop()
    
    if st.button("🚀 Launch Game Window", use_container_width=True, type="primary"):
        if num_players >= 2 and not team_name.strip():
            st.warning("Please enter a team name for team play.")
        else:
            # Increment play count if from database
            if selected_bank and selected_bank.get('_id'):
                increment_play_count(selected_bank['_id'])
            
            # Write launcher script
            launcher = os.path.join(SCRIPT_DIR, "_launcher.py")
            with open(launcher, "w", encoding="utf-8") as f:
                f.write(f"""
import sys, json, random
sys.path.insert(0, {repr(str(SCRIPT_DIR))})
from quiz_game import run_game

with open({repr(str(QUESTIONS_PATH))}, encoding="utf-8") as fp:
    qs = json.load(fp)
random.shuffle(qs)
qs = qs[:{num_play}]

run_game(
    qs,
    camera_index={int(camera_index)},
    bank_id={repr(bank_id)},
    bank_name={repr(bank_name)},
    user_id={repr(get_effective_user_id())},
    user_name={repr(get_effective_user_name())},
    num_players={int(num_players)},
    team_name={repr(team_name.strip())},
    participant_names={repr(participant_names)},
    participant_ids={repr(participant_ids)}
)
""")
        
            st.info("🎮 Game window launching... Switch to it to play. Come back here when done.")
            subprocess.Popen([sys.executable, launcher])
    
    # Check for score after game
    last_score = load_last_score()
    if last_score and last_score.get('score') is not None:
        st.markdown("---")
        st.markdown("### 🎉 Last Game Result")
        
        score = last_score.get('score', 0)
        total = last_score.get('total', 0)
        pct = int(score / total * 100) if total > 0 else 0
        
        col1, col2, col3 = st.columns(3)
        col1.metric("Score", f"{score}/{total}")
        col2.metric("Percentage", f"{pct}%")
        col3.metric("Question Bank", last_score.get('bank_name', 'Unknown')[:20])
        if last_score.get('team_name') or last_score.get('num_players', 1) > 1:
            st.caption(f"Team: {last_score.get('team_name') or '—'} · Players: {', '.join(last_score.get('participant_names', []))}")
        
        if db_is_connected():
            if st.button("📤 Submit to Leaderboard", use_container_width=True, type="primary"):
                with st.spinner("Submitting score..."):
                    result = submit_score(
                        bank_id=last_score.get('bank_id', ''),
                        bank_name=last_score.get('bank_name', 'Unknown'),
                        user_id=get_effective_user_id(),
                        user_name=get_effective_user_name(),
                        score=score,
                        total=total,
                        team_name=last_score.get('team_name') or None,
                        num_players=last_score.get('num_players'),
                        participant_ids=last_score.get('participant_ids'),
                        participant_names=last_score.get('participant_names'),
                    )
                    
                    if result:
                        st.success("Score submitted to leaderboard!")
                        os.remove(SCORE_PATH)
                        st.rerun()
                    else:
                        st.error("Failed to submit score. Please try again.")
        else:
            st.info("Connect to MongoDB to submit scores to the leaderboard.")
    
    st.markdown("---")
    st.caption("💡 The game runs in a separate OpenCV window. This page stays open in your browser.")

# ══════════════════════════════════════════════════════════════════
#  PAGE: SETTINGS
# ══════════════════════════════════════════════════════════════════

elif page == "⚙️ Settings":
    st.markdown('<div class="main-title">⚙️ Settings</div>', unsafe_allow_html=True)
    
    # Authentication
    st.markdown("### Authentication")
    if is_authenticated():
        st.success(f"Signed in as: {get_user_email()}")
        if st.button("Sign Out"):
            sign_out()
            st.rerun()
    else:
        with st.expander("Sign In / Sign Up", expanded=True):
            render_auth_form()
    
    st.markdown("---")
    
    # Configuration Status
    st.markdown("### Configuration Status")
    
    col1, col2 = st.columns(2)
    
    with col1:
        st.markdown("**Supabase (Authentication)**")
        if supabase_config.is_configured:
            st.success(f"✅ Connected")
            st.caption(f"URL: {supabase_config.url[:40]}...")
        else:
            st.error("❌ Not configured")
            st.caption("Set SUPABASE_URL and SUPABASE_KEY in .env")
        
        st.markdown("**MongoDB (Database)**")
        if mongodb_config.is_configured:
            if db_is_connected():
                st.success("✅ Connected")
                stats = db_get_stats()
                st.caption(f"{stats.get('total', 0)} question banks, {stats.get('total_plays', 0)} total plays")
            else:
                st.error("❌ Connection failed")
                st.caption("Check your MONGODB_URI")
        else:
            st.error("❌ Not configured")
            st.caption("Set MONGODB_URI in .env")
    
    with col2:
        st.markdown("**Leaderboard**")
        if db_is_connected():
            st.success("✅ Ready (MongoDB)")
            stats = db_get_stats()
            st.caption(f"Tracking scores for {stats.get('public', 0)} question banks")
        else:
            st.warning("⚠️ Requires MongoDB connection")
            st.caption("Leaderboards stored in MongoDB")
        
        st.markdown("**AI Providers**")
        if ai_config.available_providers:
            for provider in ai_config.available_providers:
                st.success(f"✅ {provider}")
        else:
            st.warning("⚠️ No AI providers configured")
            st.caption("Set GEMINI_API_KEY or ANTHROPIC_API_KEY in .env")
    
    st.markdown("---")
    
    # Dependency check
    st.markdown("### Dependencies")
    missing = config_check_deps()
    if missing:
        st.error(f"Missing packages: {missing}")
        st.code(f"pip install {' '.join(missing)}", language="bash")
    else:
        st.success("✅ All dependencies installed")
    
    st.markdown("---")
    
    # Environment file helper
    st.markdown("### Environment Setup")
    st.markdown("Copy `.env.example` to `.env` and fill in your credentials:")
    
    if st.button("Show .env.example"):
        env_example = SCRIPT_DIR / ".env.example"
        if env_example.exists():
            with open(env_example) as f:
                st.code(f.read(), language="bash")
        else:
            st.warning(".env.example not found")
