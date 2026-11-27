# Knowledge Galaxy

An interactive 3D galaxy built from a folder of markdown notes, with a
butler-voiced assistant that answers only from those notes.

- **Viewer**: http://127.0.0.1:4700
- **Notes source**: `C:/Users/Asus/Documents/Obsidian Vault` (34 notes, 52 links)
- Pure Python standard library on the server; no npm, no build tools.

## Run

```bat
cd C:\Users\Asus\Desktop\deepseek\galaxy
python server.py
:: then open http://127.0.0.1:4700 in Chrome
```

`server.py` rebuilds `viewer/graph-data.js` on start, then serves **only** the
`viewer/` folder on port 4700.

Rebuild the graph alone (e.g. after editing notes):

```bat
python build.py "C:\Users\Asus\Documents\Obsidian Vault"
```

## How it works

| File | Role |
|---|---|
| `build.py` | walks `*.md`, writes `viewer/graph-data.js` as `const GRAPH = {nodes, links}`. Node: `id` (= array index), `label` (filename), `group` (top folder), `excerpt` (~700 chars). Links: `[[wikilinks]]` plus plain mentions of another note's title. |
| `viewer/index.html` | single page, 3d-force-graph from CDN (vendored copy as fallback), starfield, glowing nodes colour-coded by group, slow idle drift, click → camera fly + neighbours highlighted + side panel. |
| `server.py` | stdlib HTTP server on **4700**, rooted at `viewer/`; adds `POST /chat` and `POST /remember`. |
| `config.json` | provider, key, model, notes path. **Never served** — the handler is rooted at `viewer/`, so `/config.json` and `/../config.json` both 404. |

### Brain (`POST /chat`)

1. Scores every note against the question by keyword overlap (title matches ×3).
2. Takes the top 6 and sends them with the butler system prompt.
3. Returns `{"answer": "...", "nodes": [ids]}` — the ids drive the camera.
4. Keeps the last 12 messages per session server-side.

Provider config supports the Anthropic Messages API (`provider: "anthropic"`) or
any OpenAI-compatible endpoint (`provider: "gemini"` / `"openai"` + `base_url`).

### Memory by voice (`POST /remember`)

Saying or typing `remember that …` writes a real markdown note into
`<notes>/captures/`, rebuilds the graph, returns the new node plus links, and the
viewer adds it live — born beside its most related note, with a glow pulse and a
camera fly.

## Voice

- **Out**: `speechSynthesis`, preferring a British English voice.
- **In**: 🎙 button → `webkitSpeechRecognition` (Chrome) → same `/chat` flow.
- Audio unlocks on the first click (browser autoplay rule).
- Status line shows `● listening…` / `● thinking…`.

## Test plan

| Step | Expected |
|---|---|
| Open http://127.0.0.1:4700 in Chrome | Dark starfield, ~34 glowing nodes drifting slowly |
| Wait for load greeting | Hears "Good evening, sir. 34 notes indexed, all present and accounted for." (or morning/afternoon) |
| Click any node | Camera flies to it, it and its neighbours brighten, side panel opens with the excerpt |
| Type "What do my notes say about DeepSeek routing?" | Butler answers in 2–3 sentences; the source cluster lights up; status shows ● thinking… then clears |
| Say (🎙) "What do I know about the Obsidian vault?" | Transcript appears in the input, answer spoken back |
| Ask something off-topic ("tell me a joke") | Witty reply, **no** camera movement, no notes claimed |
| Type "remember that the landlord fixed the kitchen tap on Friday" | Confirmation line, a new node appears and pulses, camera flies to it, count becomes 35, note saved in `captures/` |
| Check `http://127.0.0.1:4700/config.json` in the browser | 404 — the key is never exposed |

### Three questions to try (based on the real notes)

1. "What did I record about tiered model routing?"
2. "Summarise what my notes say about the Obsidian vault and memory."
3. "What do my session logs say about hooks?"

## Notes on the CDN

`viewer/index.html` loads `3d-force-graph@1.79.0` from jsDelivr. If the CDN is
blocked (corporate proxy, offline), it falls back to
`viewer/vendor/3d-force-graph.min.js`, which is a full copy of the same build.
Beware: npm `3d-force-graph@1.9.0` is a *different, stub* package — pin 1.79.0.
