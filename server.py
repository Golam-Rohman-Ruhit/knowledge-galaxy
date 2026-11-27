"""Galaxy server — serves only viewer/, adds /chat and /remember.

Standard library only. The API key lives in config.json at the project root,
which is never served (the HTTP handler is rooted at viewer/).
"""

from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VIEWER = ROOT / "viewer"
CONFIG_PATH = ROOT / "config.json"
PORT = 4700

sys.path.insert(0, str(ROOT))
import build  # noqa: E402  (local module)

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "are", "was", "were",
    "what", "who", "how", "why", "when", "where", "do", "does", "did", "my", "me",
    "i", "you", "it", "this", "that", "for", "on", "with", "about", "can", "tell",
}

SYSTEM_PROMPT = """You are the butler of a private library — dry, impeccably polite, quietly witty.

Rules:
- Answer ONLY from the notes excerpts provided. Never invent facts.
- Two to three sentences. One genuinely funny line beats three bland ones.
- Address the user as "sir" occasionally, not every sentence.
- Never recite the note back — it is already on screen.
- If the notes do not cover the question, say so plainly and with grace.
- For small talk or jokes, answer in character and do not pretend notes are relevant.
"""

_sessions: dict[str, list[dict]] = {}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except ValueError:
        return {}


def load_graph() -> dict:
    path = VIEWER / "graph-data.js"
    raw = path.read_text(encoding="utf-8")
    start = raw.index("{")
    end = raw.rindex("}")
    return json.loads(raw[start : end + 1])


# ---------------------------------------------------------------------------
# Retrieval
# ---------------------------------------------------------------------------


def tokens(text: str) -> list[str]:
    words = re.findall(r"[\wঀ-৿]+", text.lower())
    return [w for w in words if len(w) > 2 and w not in STOPWORDS]


def score_nodes(question: str, nodes: list[dict], limit: int = 6) -> list[tuple[int, float]]:
    q = tokens(question)
    if not q:
        return []
    scored: list[tuple[int, float]] = []
    for node in nodes:
        label = node["label"].lower()
        body = node.get("excerpt", "").lower()
        score = 0.0
        for word in q:
            if word in label:
                score += 3.0          # title matches weigh extra
            hits = body.count(word)
            if hits:
                score += 1.0 + min(hits, 5) * 0.2
        if score > 0:
            scored.append((node["id"], score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored[:limit]


# ---------------------------------------------------------------------------
# Model call (Anthropic Messages API or any OpenAI-compatible endpoint)
# ---------------------------------------------------------------------------


def call_model(config: dict, system: str, history: list[dict], user_msg: str) -> str:
    provider = (config.get("provider") or "anthropic").lower()
    api_key = config.get("api_key") or ""
    model = config.get("model") or "claude-sonnet-4-5"
    base = config.get("base_url") or ""

    if not api_key or "PUT-YOUR-KEY" in api_key:
        raise RuntimeError("config.json has no api_key")

    if provider == "anthropic":
        url = base or "https://api.anthropic.com/v1/messages"
        payload = {
            "model": model,
            "max_tokens": 400,
            "system": system,
            "messages": history + [{"role": "user", "content": user_msg}],
        }
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
    else:
        url = base or "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": model,
            "max_tokens": 400,
            "temperature": 0.6,
            "messages": [{"role": "system", "content": system}]
            + history
            + [{"role": "user", "content": user_msg}],
        }
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers=headers, method="POST"
    )
    with urllib.request.urlopen(request, timeout=90) as response:
        data = json.loads(response.read().decode("utf-8", "ignore"))

    if provider == "anthropic":
        return "".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        ).strip()
    return (data["choices"][0]["message"]["content"] or "").strip()


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def handle_chat(body: dict) -> dict:
    question = (body.get("question") or "").strip()
    session = body.get("session") or "default"
    config = load_config()
    graph = load_graph()
    nodes = graph["nodes"]

    if not question:
        return {"answer": "", "nodes": []}

    ranked = score_nodes(question, nodes)
    used_ids = [node_id for node_id, _ in ranked]

    if ranked:
        context = "\n\n".join(
            f"[{i + 1}] {nodes[node_id]['label']} (in {nodes[node_id]['group']}):\n"
            f"{nodes[node_id]['excerpt']}"
            for i, (node_id, _) in enumerate(ranked)
        )
        system = SYSTEM_PROMPT + "\n\nNotes excerpts:\n" + context
    else:
        system = SYSTEM_PROMPT + "\n\n(No note matched this question.)"

    history = _sessions.setdefault(session, [])
    try:
        answer = call_model(config, system, history[-6:], question)
    except Exception as exc:  # noqa: BLE001
        return {
            "answer": f"I could not reach the library, sir. ({type(exc).__name__}: {exc})",
            "nodes": [],
            "error": str(exc),
        }

    history.append({"role": "user", "content": question})
    history.append({"role": "assistant", "content": answer})
    del history[:-12]

    return {"answer": answer, "nodes": used_ids if ranked else []}


def handle_remember(body: dict) -> dict:
    text = (body.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": "empty"}
    text = re.sub(r"^remember that\s*", "", text, flags=re.I).strip()

    notes_root = Path(load_config().get("notes_path") or build.DEFAULT_NOTES)
    captures = notes_root / "captures"
    captures.mkdir(parents=True, exist_ok=True)

    title = " ".join(text.split()[:6]).rstrip(".,!?")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] or "capture"
    path = captures / f"{slug}.md"
    counter = 1
    while path.exists():
        counter += 1
        path = captures / f"{slug}-{counter}.md"

    path.write_text(f"# {title}\n\n{text}\n", encoding="utf-8")

    # Rebuild so the new note is a real node with real links.
    nodes, links = build.collect(notes_root)
    build.write(nodes, links)
    new_id = next((n["id"] for n in nodes if n["label"] == path.stem), None)
    new_node = next((n for n in nodes if n["label"] == path.stem), {})
    return {
        "ok": True,
        "node": {
            "id": new_id,
            "label": path.stem,
            "group": "captures",
            "excerpt": new_node.get("excerpt", ""),
        },
        "total": len(nodes),
        "links": links,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(VIEWER), **kwargs)

    def log_message(self, fmt, *args):  # keep the console readable
        return

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8", "ignore") or "{}")
        except ValueError:
            return self._json(400, {"error": "bad json"})

        if self.path.startswith("/chat"):
            return self._json(200, handle_chat(body))
        if self.path.startswith("/remember"):
            return self._json(200, handle_remember(body))
        return self._json(404, {"error": "not found"})


def main() -> None:
    build.main()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Galaxy ready: http://127.0.0.1:{PORT}/")
    server.serve_forever()


if __name__ == "__main__":
    main()
