"""
auth.py
───────
Supabase authentication module for the Finger Counter Quiz Game.
Handles user signup, login, logout, and session management.
"""

import streamlit as st
from typing import Optional, Tuple
from config import supabase_config

# ══════════════════════════════════════════════════════════════════
#  SUPABASE CLIENT
# ══════════════════════════════════════════════════════════════════

_supabase_client = None


def get_supabase_client():
    """Get or create Supabase client instance."""
    global _supabase_client
    
    if _supabase_client is None:
        if not supabase_config.is_configured:
            return None
        
        try:
            from supabase import create_client
            _supabase_client = create_client(
                supabase_config.url,
                supabase_config.key
            )
        except Exception as e:
            print(f"[AUTH] Failed to create Supabase client: {e}")
            return None
    
    return _supabase_client


# ══════════════════════════════════════════════════════════════════
#  SESSION STATE MANAGEMENT
# ══════════════════════════════════════════════════════════════════

def init_session_state():
    """Initialize authentication-related session state."""
    if "user" not in st.session_state:
        st.session_state.user = None
    if "access_token" not in st.session_state:
        st.session_state.access_token = None
    if "auth_error" not in st.session_state:
        st.session_state.auth_error = None


def get_current_user() -> Optional[dict]:
    """Get the currently logged in user from session state."""
    init_session_state()
    return st.session_state.user


def get_user_id() -> Optional[str]:
    """Get the current user's ID."""
    user = get_current_user()
    return user.get("id") if user else None


def get_user_email() -> Optional[str]:
    """Get the current user's email."""
    user = get_current_user()
    return user.get("email") if user else None


def is_authenticated() -> bool:
    """Check if a user is currently logged in."""
    return get_current_user() is not None


def clear_auth_error():
    """Clear any stored authentication error."""
    if "auth_error" in st.session_state:
        st.session_state.auth_error = None


# ══════════════════════════════════════════════════════════════════
#  AUTHENTICATION FUNCTIONS
# ══════════════════════════════════════════════════════════════════

def sign_up(email: str, password: str) -> Tuple[bool, str]:
    """
    Create a new user account.
    
    Returns (success: bool, message: str)
    """
    init_session_state()
    clear_auth_error()
    
    client = get_supabase_client()
    if not client:
        return False, "Supabase not configured. Check your environment variables."
    
    try:
        response = client.auth.sign_up({
            "email": email,
            "password": password
        })
        
        if response.user:
            # Check if email confirmation is required
            if response.user.email_confirmed_at is None:
                return True, "Account created! Please check your email to confirm your account."
            
            # Auto-login after signup
            st.session_state.user = {
                "id": response.user.id,
                "email": response.user.email,
                "created_at": str(response.user.created_at),
            }
            st.session_state.access_token = response.session.access_token if response.session else None
            return True, "Account created and logged in!"
        else:
            return False, "Failed to create account. Please try again."
            
    except Exception as e:
        error_msg = str(e)
        
        # Parse common errors
        if "User already registered" in error_msg:
            return False, "An account with this email already exists."
        elif "Password should be at least" in error_msg:
            return False, "Password must be at least 6 characters long."
        elif "Invalid email" in error_msg:
            return False, "Please enter a valid email address."
        else:
            st.session_state.auth_error = error_msg
            return False, f"Sign up failed: {error_msg}"


def sign_in(email: str, password: str) -> Tuple[bool, str]:
    """
    Sign in an existing user.
    
    Returns (success: bool, message: str)
    """
    init_session_state()
    clear_auth_error()
    
    client = get_supabase_client()
    if not client:
        return False, "Supabase not configured. Check your environment variables."
    
    try:
        response = client.auth.sign_in_with_password({
            "email": email,
            "password": password
        })
        
        if response.user:
            st.session_state.user = {
                "id": response.user.id,
                "email": response.user.email,
                "created_at": str(response.user.created_at),
            }
            st.session_state.access_token = response.session.access_token if response.session else None
            return True, "Logged in successfully!"
        else:
            return False, "Login failed. Please try again."
            
    except Exception as e:
        error_msg = str(e)
        
        # Parse common errors
        if "Invalid login credentials" in error_msg:
            return False, "Invalid email or password."
        elif "Email not confirmed" in error_msg:
            return False, "Please confirm your email before logging in."
        else:
            st.session_state.auth_error = error_msg
            return False, f"Login failed: {error_msg}"


def sign_out() -> Tuple[bool, str]:
    """
    Sign out the current user.
    
    Returns (success: bool, message: str)
    """
    init_session_state()
    
    client = get_supabase_client()
    if client:
        try:
            client.auth.sign_out()
        except Exception:
            pass  # Best effort signout on server
    
    # Clear local session
    st.session_state.user = None
    st.session_state.access_token = None
    st.session_state.auth_error = None
    
    return True, "Logged out successfully!"


def reset_password(email: str) -> Tuple[bool, str]:
    """
    Send a password reset email.
    
    Returns (success: bool, message: str)
    """
    client = get_supabase_client()
    if not client:
        return False, "Supabase not configured. Check your environment variables."
    
    try:
        client.auth.reset_password_email(email)
        return True, "Password reset email sent! Check your inbox."
    except Exception as e:
        return False, f"Failed to send reset email: {e}"


# ══════════════════════════════════════════════════════════════════
#  UI COMPONENTS
# ══════════════════════════════════════════════════════════════════

def render_auth_form():
    """Render the login/signup form in Streamlit."""
    init_session_state()
    
    if is_authenticated():
        return render_user_info()
    
    # Check if Supabase is configured
    if not supabase_config.is_configured:
        st.warning("Authentication is not configured. Set SUPABASE_URL and SUPABASE_KEY in your .env file.")
        st.info("You can still use the app without logging in, but you won't be able to save question banks or submit scores to the leaderboard.")
        return
    
    # Auth mode toggle
    if "auth_mode" not in st.session_state:
        st.session_state.auth_mode = "login"
    
    col1, col2 = st.columns(2)
    with col1:
        if st.button("Sign In", use_container_width=True, 
                     type="primary" if st.session_state.auth_mode == "login" else "secondary"):
            st.session_state.auth_mode = "login"
            st.rerun()
    with col2:
        if st.button("Sign Up", use_container_width=True,
                     type="primary" if st.session_state.auth_mode == "signup" else "secondary"):
            st.session_state.auth_mode = "signup"
            st.rerun()
    
    st.markdown("---")
    
    # Form
    with st.form(key="auth_form"):
        email = st.text_input("Email", placeholder="you@example.com")
        password = st.text_input("Password", type="password", placeholder="••••••••")
        
        if st.session_state.auth_mode == "login":
            submit = st.form_submit_button("Sign In", use_container_width=True, type="primary")
            
            if submit:
                if not email or not password:
                    st.error("Please enter both email and password.")
                else:
                    with st.spinner("Signing in..."):
                        success, message = sign_in(email, password)
                    if success:
                        st.success(message)
                        st.rerun()
                    else:
                        st.error(message)
        else:
            submit = st.form_submit_button("Create Account", use_container_width=True, type="primary")
            
            if submit:
                if not email or not password:
                    st.error("Please enter both email and password.")
                elif len(password) < 6:
                    st.error("Password must be at least 6 characters long.")
                else:
                    with st.spinner("Creating account..."):
                        success, message = sign_up(email, password)
                    if success:
                        st.success(message)
                        if is_authenticated():
                            st.rerun()
                    else:
                        st.error(message)
    
    # Forgot password link
    if st.session_state.auth_mode == "login":
        with st.expander("Forgot password?"):
            reset_email = st.text_input("Enter your email", key="reset_email")
            if st.button("Send Reset Link"):
                if reset_email:
                    success, message = reset_password(reset_email)
                    if success:
                        st.success(message)
                    else:
                        st.error(message)
                else:
                    st.error("Please enter your email.")


def render_user_info():
    """Render the logged-in user info and logout button."""
    user = get_current_user()
    if not user:
        return
    
    st.markdown(f"**Logged in as:** {user.get('email', 'Unknown')}")
    
    if st.button("Sign Out", use_container_width=True):
        success, message = sign_out()
        st.success(message)
        st.rerun()


def require_auth(func):
    """
    Decorator to require authentication for a page/function.
    If not authenticated, shows the auth form instead.
    """
    def wrapper(*args, **kwargs):
        if not is_authenticated():
            st.warning("Please sign in to access this feature.")
            render_auth_form()
            return None
        return func(*args, **kwargs)
    return wrapper


# ══════════════════════════════════════════════════════════════════
#  GUEST MODE (for users without accounts)
# ══════════════════════════════════════════════════════════════════

def get_guest_id() -> str:
    """
    Get or generate a persistent guest ID for users who don't sign up.
    Stored in session state and persists across page refreshes.
    """
    if "guest_id" not in st.session_state:
        import uuid
        st.session_state.guest_id = f"guest_{uuid.uuid4().hex[:8]}"
    return st.session_state.guest_id


def get_effective_user_id() -> str:
    """
    Get user ID for the current session.
    Returns the Supabase user ID if logged in, otherwise a guest ID.
    """
    if is_authenticated():
        return get_user_id()
    return get_guest_id()


def get_effective_user_name() -> str:
    """
    Get display name for the current session.
    Returns email if logged in, otherwise "Guest".
    """
    if is_authenticated():
        return get_user_email()
    return f"Guest ({get_guest_id()[-8:]})"
