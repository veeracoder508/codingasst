import json
import os
import secrets
import uuid

import requests
from flask import Flask, Response, jsonify, render_template, request, session, stream_with_context

try:
    from .models import KIMI, NVIDIA_MODELS, OPTIONS
except ImportError:  # run as a script: python app.py
    from models import KIMI, NVIDIA_MODELS, OPTIONS

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

NEMOTRON = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
PROVIDERS = {
    "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY"),
}
# The choices in the page's model picker
MODELS = {
    "openrouter": {"label": "Nemotron (OpenRouter)", "provider": "openrouter",
                   "model": NEMOTRON + ":free", "options": {"reasoning": {"enabled": True}}},
    "nvidia": {"label": "Nemotron (NVIDIA)", "provider": "nvidia", "model": NEMOTRON,
               "options": {"max_tokens": 65536, "reasoning_budget": 16384, "temperature": 0.6,
                           "top_p": 0.95, "chat_template_kwargs": {"enable_thinking": True}}},
    **{name: {"label": f"{label} (NVIDIA)", "provider": "nvidia", "model": model,
              "options": OPTIONS[model]}
       for name, (label, model, _) in NVIDIA_MODELS.items()},
}


def api_key(choice):
    return os.environ.get(PROVIDERS[MODELS[choice]["provider"]][1])


def default_choice():
    wanted = "kimi" if os.environ.get("CHAT_MODEL") == "kimi" else os.environ.get("CHAT_PROVIDER")
    if wanted in MODELS:
        return wanted
    return next((c for c in MODELS if api_key(c)), "openrouter")


# One in-memory history per browser. It is lost when the server restarts.
histories = {}


def get_history():
    sid = session.setdefault("sid", uuid.uuid4().hex)
    return histories.setdefault(sid, [])


def clean_history(history, choice):
    """Drop fields that only another model's API understands."""
    drop = set()
    if MODELS[choice]["provider"] != "openrouter":
        drop.add("reasoning_details")
    if choice != "kimi":
        drop.add("reasoning_content")
    return [{k: v for k, v in m.items() if k not in drop} for m in history]


def event(payload):
    return f"data: {json.dumps(payload)}\n\n"


def merge_details(details, new_items):
    """reasoning_details arrive in pieces; join them instead of keeping only the last."""
    for item in new_items:
        last = details[-1] if details else None
        if last and (last.get("type"), last.get("index")) == (item.get("type"), item.get("index")):
            for key, value in item.items():
                if key in ("text", "summary", "data") and value:
                    last[key] = (last.get(key) or "") + value
                elif value is not None:
                    last[key] = value
        else:
            details.append(dict(item))


@app.route("/")
def index():
    get_history()
    return render_template("index.html")


@app.route("/models")
def models():
    default = default_choice()
    return jsonify([{"id": c, "label": m["label"], "ready": bool(api_key(c)), "default": c == default}
                    for c, m in MODELS.items()])


@app.route("/history")
def history_route():
    return jsonify([{"role": m["role"], "content": m["content"]} for m in get_history()])


@app.route("/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True)
    message = data.get("message") if isinstance(data, dict) else None
    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Empty message"}), 400
    choice = data.get("model") or default_choice()
    if not isinstance(choice, str) or choice not in MODELS:
        return jsonify({"error": "Unknown model"}), 400
    config = MODELS[choice]
    url, key_name = PROVIDERS[config["provider"]]
    key, model = os.environ.get(key_name), config["model"]
    if not key:
        return jsonify({"error": f"{key_name} is not set on the server"}), 500

    history = get_history()
    user_msg = {"role": "user", "content": message.strip()}

    def generate():
        content, details, thoughts, complete = [], [], [], False
        try:
            with requests.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "messages": clean_history(history, choice) + [user_msg],
                      "stream": True, **config["options"]},
                stream=True,
                timeout=(10, 120),
            ) as res:
                if not res.ok:
                    app.logger.error("OpenRouter %s: %s", res.status_code, res.text[:500])
                    yield event({"error": f"The model service returned error {res.status_code}."})
                    return

                for raw in res.iter_lines():
                    line = raw.decode("utf-8", "replace")  # avoids garbled non-English text
                    if not line.startswith("data: "):
                        continue
                    if line == "data: [DONE]":
                        complete = True
                        break
                    chunk = json.loads(line[6:])
                    if chunk.get("error"):
                        yield event({"error": chunk["error"].get("message", "Model error")})
                        return
                    if not chunk.get("choices"):
                        continue
                    delta = chunk["choices"][0].get("delta") or {}
                    merge_details(details, delta.get("reasoning_details") or [])
                    reasoning = delta.get("reasoning") or delta.get("reasoning_content")
                    if reasoning:
                        thoughts.append(reasoning)
                        yield event({"reasoning": reasoning})
                    if delta.get("content"):
                        content.append(delta["content"])
                        yield event({"text": delta["content"]})
            yield "data: [DONE]\n\n"
        except (requests.RequestException, ValueError):
            app.logger.exception("Chat request failed")
            yield event({"error": "The connection to the model failed. Try again."})
        finally:
            # Save both sides together, including a partial reply after Stop.
            if content:
                reply = {"role": "assistant", "content": "".join(content)}
                if complete and details:
                    reply["reasoning_details"] = details
                if complete and thoughts and model == KIMI:
                    reply["reasoning_content"] = "".join(thoughts)
                history.extend([user_msg, reply])

    return Response(stream_with_context(generate()), content_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/reset", methods=["POST"])
def reset():
    histories.pop(session.get("sid"), None)
    return jsonify({"status": "cleared"})


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", threaded=True)