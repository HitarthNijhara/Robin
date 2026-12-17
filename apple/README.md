# apple/: Robin's Apple on-device helper

A tiny Swift program (Apple frameworks only, no third-party code) that lets Robin use **Apple's on-device
Foundation Model**. It listens on **127.0.0.1 only** and refuses to start on any other address.

- On-device only: every session uses `SystemLanguageModel.default`. On OS 27 that is Apple's newer on-device
  model: **"AFM 3 Core Advanced"** on this Mac (`variant == .coreAdvanced3`; the system picks Core or Core Advanced,
  an app can't). OS 27 also added `PrivateCloudComputeLanguageModel` (Apple's servers): the helper never uses it,
  and Robin refuses it three ways (`core/privacy.py`): the `ROBIN_APPLE_MODEL` setting (only `on-device`), the
  helper's `/health` (`on_device: true`, `pcc: false`), and a scan of this source. `robin doctor` shows the result.
- Streaming replies, plus tool calling (via guided generation: the model fills a "reply or tool calls"
  schema built from Robin's tool list; Robin runs the tools through its own safety gate).
- Context: **8,192 tokens** on OS 27 (measured 17 Dec 2026, macOS 27.3; it was 4,096 on macOS 26). Robin's full
  prompt with every tool is ~7,900 tokens, so with this brain the agent offers only the **top 5 tools** for each
  message and a **compact history** (last 3 turns, earlier tool results cut to 600 characters). The fast lanes run
  first, as with every brain.
- Loads: yes (first answer in 1.3 s cold, measured the same day).

## Hybrid (off by default)

`ROBIN_HYBRID=1` in `.env`: Apple's on-device model does the short jobs (awareness judging, chat summaries, drafts),
the Ollama model keeps tool routing. If the helper isn't available, the short jobs fall back to the Ollama model.
The default brain doesn't change.

## Needs

- macOS 26+ on Apple Silicon (OS 27 for the newer model and the 8,192-token context), Apple Intelligence turned on (System Settings → Apple Intelligence & Siri)
- Xcode Command Line Tools (`xcode-select --install`)

## Build

```bash
mkdir -p apple/build
swiftc -O -swift-version 5 apple/RobinAppleHelper.swift -o apple/build/robin-apple-helper
```

## Use

Robin starts the helper by itself when `ROBIN_BRAIN=apple` is in `.env`. To run it by hand:

```bash
apple/build/robin-apple-helper --host 127.0.0.1 --port 11535
curl -s 127.0.0.1:11535/health
```

`--host 0.0.0.0` (or any non-local address) is refused. `uv run robin doctor` checks it's on 127.0.0.1.

`/health` now answers e.g. `{"available":true,"variant":"AFM 3 Core Advanced","core_advanced":true,
"context_size":8192,"on_device":true,"pcc":false,"os":"27.3.0"}`.

## Comparing it with qwen (your run, when your usage resets)

```bash
swiftc -O -swift-version 5 apple/RobinAppleHelper.swift -o apple/build/robin-apple-helper   # rebuild once
uv run python bench/toolcall.py qwen3-vl:8b-instruct apple        # tool routing (Apple: top-5 tools)
uv run python bench/awareness_judge.py qwen3-vl:8b-instruct apple # short jobs: the hybrid question
# RAM, in a second terminal while each brain is running:
ollama ps                                                         # qwen3-vl
top -l 1 -o mem -n 12 -stats pid,command,mem                      # Apple: the helper + the system model service
```

## RobinNotifier (Robin.app)

Shows Robin's notifications as "Robin" (UNUserNotificationCenter) and tells `robin doctor` whether they're
allowed. Build + install: `uv run robin setup notifications` (runs `apple/RobinNotifier/build.sh`, installs to
~/Applications/Robin.app, ad-hoc signed). It only reads the one 0600 file Robin hands it, then quits.
