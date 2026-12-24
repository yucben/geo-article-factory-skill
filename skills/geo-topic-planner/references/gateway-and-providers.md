# OpenAI-Compatible Judge Gateways & Zero-API Fallback

`geo-topic-planner` keeps all private gateway URLs, model routes, and credentials strictly inside your gitignored `<workspace>/.geo-factory-local.json`—never inside the open-source repo or `profile.json`.

## 1. Supported API Wire Formats

Many unified local/team gateways (such as LiteLLM, OneAPI, NewAPI, Magpie, or direct vendor APIs) expose different upstream models under two OpenAI-compatible wire formats. `planner_common.py` natively supports both:
- **`openai-completions`** (`POST <base_url>/chat/completions`) — standard Chat Completions (Doubao, DeepSeek, MiniMax, Qwen, Gemini-compat, Claude-compat).
- **`openai-responses`** (`POST <base_url>/responses`) — OpenAI Responses API (GPT reasoning models; supports `"reasoning_effort": "low"` to keep batch latency fast).

**Automatic Proxy Bypass**: When `base_url` points to `localhost`, `127.0.0.1`, or an RFC1918 private gateway IP (e.g., WSL→Windows host bridge), `call_openai_compat()` automatically bypasses system HTTP/TUN proxies so local gateways remain reachable even when a VPN/Clash proxy is active.

## 2. Example `.geo-factory-local.json` Configuration

```json
{
  "judge_providers": {
    "doubao": {
      "base_url": "http://127.0.0.1:8080/v1",
      "model": "doubao-seed-lite",
      "api": "openai-completions",
      "api_key_env": "JUDGE_GATEWAY_API_KEY",
      "max_concurrency": 1,
      "timeout": 90
    },
    "deepseek": {
      "base_url": "http://127.0.0.1:8080/v1",
      "model": "deepseek-chat",
      "api": "openai-completions",
      "api_key_env": "JUDGE_GATEWAY_API_KEY",
      "max_concurrency": 3,
      "timeout": 60
    },
    "gpt": {
      "base_url": "http://127.0.0.1:8080/v1",
      "model": "gpt-5",
      "api": "openai-responses",
      "reasoning_effort": "low",
      "api_key_env": "JUDGE_GATEWAY_API_KEY",
      "max_concurrency": 3,
      "timeout": 60
    }
  },
  "market_panels": {
    "cn": [
      { "judge": "doubao", "weight": 0.50, "primary": true },
      { "judge": "deepseek", "weight": 0.25 },
      { "judge": "gpt", "weight": 0.25 }
    ],
    "global": [
      { "judge": "gpt", "weight": 0.50, "primary": true },
      { "judge": "deepseek", "weight": 0.25 },
      { "judge": "doubao", "weight": 0.25 }
    ]
  }
}
```

### Credential Resolution Order (Zero Secret Duplication)
1. `api_key_env` — reads `os.environ[api_key_env]` (recommended).
2. `credentials_file` + `credentials_provider` — references an existing local tool config (e.g. `~/.pi/agent/models.json`) at runtime without copying API keys into `.geo-factory-local.json`.
3. `api_key` — direct key stored only inside gitignored `.geo-factory-local.json`.

### Per-Judge Concurrency & Fallback
- Set `"max_concurrency": 1` for rate-limited or slower reasoning upstreams (e.g., Doubao Pro / free tiers) so batches queue cleanly instead of timing out.
- Set optional `"fallback_model": "<faster-model-id>"` on any judge entry to fall back automatically if the primary model times out.

### Gateway response contract

Gateway mode requires each Chat Completions response to contain the judge's JSON
as text in `choices[0].message.content`. If a gateway returns HTTP 200 with
`finish_reason=tool_calls`, an empty `message.content`, and `message.tool_calls`,
the scorer stops with an actionable error and does not write `scored.json`.
Configure the gateway route to disable tool calling for this judge, then retry.
The scorer already omits `tools` from its request, so a separate `--no-tools`
switch is unnecessary. If the route cannot provide plain text, use the
`--mode prompt-only` and `--mode ingest` workflow instead.

## 3. Zero-API Fallback (`--mode prompt-only` + `--mode ingest`)

When a teammate has no API key or gateway and only uses web/desktop Doubao or ChatGPT:
1. Ask the user which AI judges should score the current stage. Keep this choice separate for the 100-question stage and the 100-title stage.
2. Run `score_candidates.py --mode prompt-only --batch-size 20` to generate ready-to-paste batch prompts under `prompts/` for the selected judges. If the user has no preference, present the configured market-panel prompts and explain the target AI for each file.
3. Paste each batch into the target model's chat UI and save its JSON response as `<judge>.txt` (concatenate or pass multiple `--report doubao=b1.txt --report doubao=b2.txt`).
4. Run `score_candidates.py --mode ingest --report doubao=doubao.txt --report gpt=gpt.txt` to compute the exact same weighted ranking, divergence alerts, and MMR deduplication.
