#!/usr/bin/env python3
"""Configure machine-local judge_providers and market_panels in <workspace>/.geo-factory-local.json.

Keeps gateway endpoints, model IDs, and API key references strictly in the gitignored
machine-local config—never inside the open-source repository or site profiles.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from planner_common import configure_utf8_stdio, load_local_config, save_local_config  # noqa: E402

configure_utf8_stdio()


def _import_from_pi_models(pi_models_path: Path, provider_name: str) -> dict:
    """Reference an existing local OpenAI-compatible provider config without duplicating API keys."""
    if not pi_models_path.is_file():
        raise FileNotFoundError(f"Models file not found: {pi_models_path}")
    data = json.loads(pi_models_path.read_text(encoding="utf-8"))
    prov = (data.get("providers") or {}).get(provider_name)
    if not isinstance(prov, dict):
        avail = sorted((data.get("providers") or {}).keys())
        raise KeyError(f"Provider '{provider_name}' not found in {pi_models_path}. Available: {avail}")

    default_api = str(prov.get("api") or "openai-completions")
    base_url = str(prov.get("baseUrl") or prov.get("base_url") or "").strip().rstrip("/")
    models = prov.get("models") or []

    def _pick(
        keywords: tuple[str, ...],
        *,
        priority_keywords: tuple[str, ...] = (),
        exclude_keywords: tuple[str, ...] = (),
    ) -> tuple[str, str] | None:
        """Pick a model deterministically, preferring specific routes over aliases.

        ``models.json`` ordering is not a stable signal.  In particular, gateway
        routes such as ``doubao/deepseek-*`` contain ``doubao`` but are not
        Doubao Seed models, so callers can explicitly exclude those routes.
        """
        matches: list[tuple[int, int, str, str]] = []
        for index, m in enumerate(models):
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            mname = str(m.get("name") or "").strip()
            hay = f"{mid} {mname}".lower()
            if any(k.lower() in hay for k in exclude_keywords):
                continue
            if not any(k.lower() in hay for k in keywords):
                continue
            priority = len(priority_keywords)
            for rank, keyword in enumerate(priority_keywords):
                if keyword.lower() in hay:
                    priority = rank
                    break
            matches.append((priority, index, mid, str(m.get("api") or default_api)))
        if not matches:
            return None
        _, _, mid, api_type = min(matches)
        return mid, api_type

    picked = {
        # Seed routes must win regardless of models.json order.  A route such as
        # doubao/deepseek-v3 is deliberately excluded even though it contains
        # the provider name.
        "doubao": _pick(
            ("doubao/seed", "seed-lite", "doubao-seed"),
            priority_keywords=("doubao/seed", "seed-lite", "doubao-seed"),
            exclude_keywords=("deepseek",),
        ),
        "deepseek": _pick(("auto/deepseek", "deepseek-v4", "deepseek")),
        "gpt": _pick(("auto/gpt", "codex/gpt", "gpt-")),
        "minimax": _pick(("minimax",)),
    }

    judge_providers: dict[str, dict] = {}
    for alias, found in picked.items():
        if not found:
            continue
        mid, api_type = found
        cfg: dict = {
            "base_url": base_url,
            "model": mid,
            "api": api_type,
            "credentials_file": str(pi_models_path),
            "credentials_provider": provider_name,
            "max_concurrency": 1 if alias == "doubao" else 3,
            "timeout": 90 if alias == "doubao" else 60,
        }
        if api_type == "openai-responses":
            cfg["reasoning_effort"] = "low"
        judge_providers[alias] = cfg

    market_panels: dict[str, list[dict]] = {}
    cn_panel = []
    if "doubao" in judge_providers:
        cn_panel.append({"judge": "doubao", "weight": 0.50, "primary": True})
    if "deepseek" in judge_providers:
        cn_panel.append({"judge": "deepseek", "weight": 0.25})
    if "gpt" in judge_providers:
        cn_panel.append({"judge": "gpt", "weight": 0.25})
    if cn_panel:
        market_panels["cn"] = cn_panel

    global_panel = []
    if "gpt" in judge_providers:
        global_panel.append({"judge": "gpt", "weight": 0.50, "primary": True})
    if "deepseek" in judge_providers:
        global_panel.append({"judge": "deepseek", "weight": 0.25})
    if "doubao" in judge_providers:
        global_panel.append({"judge": "doubao", "weight": 0.25})
    if global_panel:
        market_panels["global"] = global_panel

    return {"judge_providers": judge_providers, "market_panels": market_panels}


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure local OpenAI-compatible judge panels in .geo-factory-local.json.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--show", action="store_true", help="Print sanitized current judge config")
    parser.add_argument("--add-judge", default="", help="Judge alias to register (e.g. doubao, gpt, deepseek, gemini)")
    parser.add_argument("--base-url", default="", help="OpenAI-compatible base URL (e.g. http://127.0.0.1:8080/v1)")
    parser.add_argument("--model", default="", help="Model ID on the gateway")
    parser.add_argument("--api", default="openai-completions", choices=["openai-completions", "openai-responses"])
    parser.add_argument("--api-key-env", default="", help="Environment variable holding the API key (recommended)")
    parser.add_argument("--reasoning-effort", default="low", help="Reasoning effort for openai-responses models")
    parser.add_argument("--max-concurrency", type=int, default=2, help="Max concurrent requests to this judge")
    parser.add_argument("--timeout", type=int, default=75, help="Per-batch timeout in seconds")
    parser.add_argument("--from-pi-models", default="", help="Optional path to local models.json (e.g. ~/.pi/agent/models.json)")
    parser.add_argument("--pi-provider", default="", help="Provider key inside models.json to reference")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()

    if args.show:
        cfg = load_local_config(ws)
        sanitized = {
            "judge_providers": {
                k: {kk: ("<REDACTED>" if "key" in kk.lower() and kk != "api_key_env" else vv) for kk, vv in v.items()}
                for k, v in (cfg.get("judge_providers") or {}).items()
                if isinstance(v, dict)
            },
            "market_panels": cfg.get("market_panels") or {},
        }
        print(json.dumps(sanitized, ensure_ascii=False, indent=2))
        return 0

    updates: dict = {}
    if args.from_pi_models:
        if not args.pi_provider:
            print("ERROR: --pi-provider is required with --from-pi-models.", file=sys.stderr)
            return 2
        updates = _import_from_pi_models(Path(args.from_pi_models).expanduser().resolve(), args.pi_provider.strip())
    elif args.add_judge:
        if not args.base_url or not args.model:
            print("ERROR: --base-url and --model are required with --add-judge.", file=sys.stderr)
            return 2
        entry = {
            "base_url": args.base_url.strip().rstrip("/"),
            "model": args.model.strip(),
            "api": args.api,
            "max_concurrency": max(1, args.max_concurrency),
            "timeout": max(15, args.timeout),
        }
        if args.api_key_env:
            entry["api_key_env"] = args.api_key_env.strip()
        if args.api == "openai-responses":
            entry["reasoning_effort"] = args.reasoning_effort
        updates = {"judge_providers": {args.add_judge.strip().lower(): entry}}
    else:
        parser.print_help()
        return 2

    try:
        cfg_path = save_local_config(ws, updates)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps({
        "status": "ok",
        "config_path": str(cfg_path),
        "judges_configured": sorted((updates.get("judge_providers") or {}).keys()),
        "judge_models": {
            alias: cfg.get("model")
            for alias, cfg in (updates.get("judge_providers") or {}).items()
            if isinstance(cfg, dict) and cfg.get("model")
        },
        "market_panels": updates.get("market_panels") or {},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
