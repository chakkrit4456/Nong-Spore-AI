"""Local UI demo without device access or database routes."""
from pathlib import Path
from flask import Flask, g, request, abort
from app import chat, speech

preview = Flask(__name__, static_folder="static", static_url_path="")
preview.config["MAX_CONTENT_LENGTH"] = 65536

@preview.before_request
def guard():
    if request.host != "127.0.0.1:8766" or request.method == "POST" and not request.is_json:
        abort(403)
    g.user = {"id": 1}

@preview.get("/")
def home():
    page = Path(preview.static_folder, "index.html").read_text(encoding="utf-8")
    return page.replace('let demo=store.get("ns_demo","0")==="1"', 'let demo=true')

preview.add_url_rule("/api/chat", view_func=chat, methods=["POST"])
preview.add_url_rule("/api/speech", view_func=speech, methods=["POST"])
preview.add_url_rule("/api/me", "me", lambda: {"username": "Demo"})
preview.add_url_rule("/api/users", "users", lambda: [])

if __name__ == "__main__":
    preview.run(host="127.0.0.1", port=8766)
