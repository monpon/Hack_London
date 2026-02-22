"""
motor_control.py
────────────────
MQTT-based control for Arduino Uno:
- Rotating camera servo (angles 0, 60, 120, 180)
- LED pin states (stable/blinking/off)

Use set_camera_angle(angle) to move the camera.
Use camera_angle_for_player(player_index, num_players) to get angle for round-robin play.
Use send_arduino_state(state, motor_angle, is_correct=None) to send complete state.
"""

import json
import threading
from typing import Any, Optional

# MQTT config
BROKER = "broker.hivemq.com"
TOPIC_SERVO = "servo/angle"
TOPIC_ARDUINO = "arduino/state"  # Combined motor + LED state

# LED pin mappings
LED_YELLOW = (6, 7)   # Blinking in STATE_LOCK_IN
LED_RED = (13, 12)    # Stable if wrong in STATE_RESULT
LED_GREEN = (10, 11)  # Stable if right in STATE_RESULT, blinking in STATE_FINISHED
LED_WHITE = (8, 9)    # Stable in STATE_QUESTION, blinking in STATE_OPTIONS

# Canonical positions: 4 positions for 4 people. For 2/3 players we use a subset.
ANGLES_4 = (0, 60, 120, 180)
ANGLES_3 = (0, 60, 120)
ANGLES_2 = (0, 180)
ANGLES_1 = (0,)

_client: Optional[Any] = None
_client_lock = threading.Lock()


def _get_client():
    """Lazy-init MQTT client and connect."""
    global _client
    with _client_lock:
        if _client is None:
            try:
                import paho.mqtt.client as mqtt
                _client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
                _client.connect(BROKER, 1883)
                _client.loop_start()
            except Exception as e:
                print(f"[MOTOR] MQTT not available: {e}")
                return None
        return _client


def set_camera_angle(angle: int) -> bool:
    """
    Set the camera/servo angle. Valid positions: 0, 60, 120, 180.
    Returns True if the command was sent, False if motor control is unavailable.
    """
    angle = max(0, min(180, int(angle)))
    client = _get_client()
    if client is None:
        return False
    try:
        client.publish(TOPIC_SERVO, str(angle))
        return True
    except Exception as e:
        print(f"[MOTOR] Publish failed: {e}")
        return False


def send_arduino_state(
    state: str,
    motor_angle: Optional[int] = None,
    is_correct: Optional[bool] = None
) -> bool:
    """
    Send complete Arduino state (motor angle + LED pin states) via MQTT.
    
    Publishes JSON to topic "arduino/state" with format:
    {
        "servo_angle": 0-180,
        "leds": {
            "6": "blinking|stable|off",   # Yellow LED pair
            "7": "blinking|stable|off",
            "8": "blinking|stable|off",   # White LED pair
            "9": "blinking|stable|off",
            "10": "blinking|stable|off",  # Green LED pair
            "11": "blinking|stable|off",
            "12": "blinking|stable|off",  # Red LED pair
            "13": "blinking|stable|off"
        },
        "state": "question|options|lock_in|result|finished"
    }
    
    LED behavior:
    - Yellow (6,7): blinking in lock_in, off otherwise
    - Red (13,12): stable if wrong in result, off otherwise
    - Green (10,11): stable if correct in result, blinking in finished, off otherwise
    - White (8,9): stable in question, blinking in options, off otherwise
    
    Args:
        state: Game state ("question", "options", "lock_in", "result", "finished")
        motor_angle: Servo angle (0-180). If None, defaults to 0.
        is_correct: For "result" state, True = correct answer, False = wrong.
    
    Returns:
        True if message sent, False if MQTT unavailable.
    """
    client = _get_client()
    if client is None:
        return False
    
    # Determine LED states based on game state
    yellow_state = "blinking" if state == "lock_in" else "off"
    red_state = "stable" if (state == "result" and is_correct is False) else "off"
    green_state = (
        "stable" if (state == "result" and is_correct is True)
        else "blinking" if state == "finished"
        else "off"
    )
    white_state = "stable" if state == "question" else ("blinking" if state == "options" else "off")
    
    # Build pin state map
    pin_states = {}
    for pin in LED_YELLOW:
        pin_states[str(pin)] = yellow_state
    for pin in LED_RED:
        pin_states[str(pin)] = red_state
    for pin in LED_GREEN:
        pin_states[str(pin)] = green_state
    for pin in LED_WHITE:
        pin_states[str(pin)] = white_state
    
    # Build complete message
    message = {
        "servo_angle": int(motor_angle) if motor_angle is not None else 0,
        "leds": pin_states,
        "state": state,
    }
    
    try:
        payload = json.dumps(message)
        client.publish(TOPIC_ARDUINO, payload)
        angle_display = motor_angle if motor_angle is not None else 0
        print(f"[ARDUINO] State: {state}, Motor: {angle_display}°, LEDs: Y={yellow_state}, R={red_state}, G={green_state}, W={white_state}")
        return True
    except Exception as e:
        print(f"[ARDUINO] Publish failed: {e}")
        return False


def camera_angle_for_player(player_index: int, num_players: int) -> int:
    """
    Map player index (0..num_players-1) to camera angle for 1–4 players.
    - 1 player: 0
    - 2 players: 0, 180
    - 3 players: 0, 60, 120
    - 4 players: 0, 60, 120, 180
    """
    if num_players <= 0:
        return ANGLES_1[0]
    n = min(num_players, 4)
    angles = (ANGLES_1, ANGLES_2, ANGLES_3, ANGLES_4)[n - 1]
    idx = player_index % n
    return angles[idx]


def turn_off_all_leds() -> bool:
    """
    Turn off all LEDs and reset servo to 0. Call this when game ends.
    Returns True if message sent, False if MQTT unavailable.
    """
    client = _get_client()
    if client is None:
        return False
    
    # Set all LEDs to "off"
    pin_states = {}
    all_pins = list(LED_YELLOW) + list(LED_RED) + list(LED_GREEN) + list(LED_WHITE)
    for pin in all_pins:
        pin_states[str(pin)] = "off"
    
    message = {
        "servo_angle": 0,
        "leds": pin_states,
        "state": "off",
    }
    
    try:
        payload = json.dumps(message)
        client.publish(TOPIC_ARDUINO, payload)
        print("[ARDUINO] All LEDs turned off, servo reset to 0°")
        return True
    except Exception as e:
        print(f"[ARDUINO] Failed to turn off LEDs: {e}")
        return False


def is_motor_available() -> bool:
    """Return True if MQTT motor control is available."""
    return _get_client() is not None


if __name__ == "__main__":
    print("Motor control: angles 0, 60, 120, 180")
    print("Enter angle or player count (e.g. 4) then round-robin 0,1,2,3")
    while True:
        inp = input("> ").strip()
        if inp.lower() in ("q", "quit"):
            break
        try:
            a = int(inp)
            if 0 <= a <= 180:
                set_camera_angle(a)
                print(f"Sent: {a}")
            else:
                n = min(a, 4)
                for i in range(n):
                    ang = camera_angle_for_player(i, n)
                    print(f"  Player {i} -> {ang}°")
        except ValueError:
            print("Invalid input")
