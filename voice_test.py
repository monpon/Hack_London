import requests
import os

ELEVEN_API_KEY = "sk_c5d86cb670ee58314e3ed590b048a35e2e61499f5be0c358"
VOICE_ID = "3VkFsBHdRPqWKsitgYhJ"

def speak(text):
    url = f"https://api.elevenlabs.io/v1/text-to-speech/%7BVOICE_ID%7D"

    headers = {
        "xi-api-key": ELEVEN_API_KEY,
        "Content-Type": "application/json"
    }

    body = {
        "text": text,
        "model_id": "eleven_monolingual_v1",
        "voice_settings": {
            "stability": 0.4,
            "similarity_boost": 0.8
        }
    }

    response = requests.post(url, headers=headers, json=body)

    with open("speech.mp3", "wb") as f:
        f.write(response.content)

    os.system("afplay speech.mp3")

speak("The Oracle has chosen you. Prepare yourself.")