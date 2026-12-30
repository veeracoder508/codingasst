import os
import json
import requests
from flask import Flask, render_template, request, Response, stream_with_context, jsonify

app = Flask(__name__)

API_KEY = os.environ.get("OPENROUTER_API_KEY", "your-actual-api-key-here")
URL = "https://openrouter.ai/api/v1/chat/completions"
HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

# Simple in-memory conversation store (shared across requests)
conversation_history = []


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/chat", methods=["POST"])
def chat():
    user_message = request.json.get("message", "").strip()
    if not user_message:
        return jsonify({"error": "Empty message"}), 400

    # Append the new user message
    conversation_history.append({"role": "user", "content": user_message})

    def generate():
        full_content = []
        reasoning_details = None

        res = requests.post(
            url=URL,
            headers=HEADERS,
            json={
                "model": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
                "messages": conversation_history,
                "reasoning": {"enabled": True},
                "stream": True,
            },
            stream=True,
        )
        res.raise_for_status()

        for line in res.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data: "):
                continue

            data_str = line[6:]
            if data_str == "[DONE]":
                break

            chunk = json.loads(data_str)
            delta = chunk["choices"][0].get("delta", {})

            # Capture reasoning_details if present
            if delta.get("reasoning_details"):
                reasoning_details = delta["reasoning_details"]

            # Forward visible text tokens to the browser
            text = delta.get("content")
            if text:
                full_content.append(text)
                yield f"data: {json.dumps({'text': text})}\n\n"

        # Save the assistant's complete reply + reasoning_details for the next turn
        assistant_msg = {
            "role": "assistant",
            "content": "".join(full_content),
        }
        if reasoning_details is not None:
            assistant_msg["reasoning_details"] = reasoning_details

        conversation_history.append(assistant_msg)
        yield "data: [DONE]\n\n"

    return Response(stream_with_context(generate()), content_type="text/event-stream")


@app.route("/reset", methods=["POST"])
def reset():
    conversation_history.clear()
    return jsonify({"status": "cleared"})


if __name__ == "__main__":
    app.run(debug=True)


