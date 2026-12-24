#!/usr/bin/env python3
"""Step 2 & Step 4: Market-routed AI Judge Panel scorer for geo-topic-planner.

Supports two funnel stages:
  - questions: Score 100 GEO short questions -> Top 20 high-commercial-intent core questions
  - titles:    Score 100 candidate article titles (AI citation angle + conversion intent) -> Monthly Top 20

Features:
  - Anchored 4-dimension 100-pt rubric + 3-role adversarial veto (buyer / ai_search / compliance)
  - Deterministic pre-checks: dual-channel cannibalization vs sitemap + KB file grounding
  - Market-weighted panel routing (CN primary Doubao; Global primary GPT) + primary divergence alerts
  - MMR semantic deduplication & intent cluster caps
  - Three execution modes:
      --mode gateway     (concurrent OpenAI-compatible proxy/API with per-judge concurrency cap)
      --mode prompt-only (zero-API batched prompt files for manual web Doubao/GPT relay)
      --mode ingest      (parse returned JSON/text reports into full weighted rankings)
  - Optional --calibrate shuffled-order stability check (Spearman rho + Top-K overlap)
"""
from __future__ import annotations

import argparse
import concurrent.futures
from datetime import datetime
import json
from pathlib import Path
import random
import re
import statistics
import sys
import threading
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from planner_common import (  # noqa: E402
    DEFAULT_CANNIBAL_BLOCK,
    DEFAULT_CANNIBAL_WARN,
    DEFAULT_MMR_DUP_CUTOFF,
    SEVEN_DIMENSIONS,
    call_openai_compat,
    check_cannibalization,
    check_kb_grounding,
    configure_utf8_stdio,
    dimension_label,
    extract_all_json_payloads,
    load_local_config,
    load_site_context,
    mmr_deduplicate,
    normalize_dimension,
    read_text_auto,
    write_csv_bom,
    write_json,
    GatewayResponseError,
)

configure_utf8_stdio()

GEO_AUDIENCE_LABELS = {
    "c": "C端",
    "b": "B端",
    "b_primary_c_secondary": "主B辅C",
    "c_primary_b_secondary": "主C辅B",
}

QUESTION_SYSTEM_PROMPT = """你是严谨的 B2B/品牌 GEO 三角色联合评审团（①真正掏钱的采购/老板决策者 ②目标 AI 搜索引擎抽取架构师 ③行业合规与事实风控官）。
请逐条评审候选 GEO 短问题，严格执行 4 维 100 分量表与一票否决制。`question` 必须是用户会直接输入搜索框的一句话，中文通常控制在 6–24 个汉字，目标客户、证据和采购背景应在元数据中，不应拼进问题：
- commercial_intent (0-35): 是否处于选厂/选型/比价/打样/合规决策临门一脚（纯百科科普/无关散客 <=10）
- buyer_authenticity (0-20): 是否像真实买家在公域 AI 搜索里的自然提问（硬塞企业内部型号/SKU编号、目标/证据说明、超过一个核心意图、长串并列条件或反自然腔 <=5）
- ai_citation_fit (0-25): 目标 AI 引擎作答时是否需要引用专业官网文章（红海泛榜单词/模型凭常识即可答的纯概念 <=8）
- kb_grounding (0-20): 站点知识库是否真有硬事实可承接（无业务匹配或逼迫编造数据 <=4）

【强制打分锚点（严禁分数扎堆在 80-88）】：
- 88-96：高成交决策刚需 + 自然公域短问 + 知识库硬证据充足 + 零合规风险
- 72-84：合理商业问题，但偏宽泛或转化路径较间接
- 45-68：低紧迫度科普 / 仅适合售后或私域 FAQ
- 0-40：触发一票否决（违规报价/绝对化排行榜/医疗宣称/受众错配/无知识库产线支撑/内部型号硬塞）

【一票否决规则】：
若触发任一红线或硬伤，必须设 "veto": true 且 "total" <= 40，并在 "veto_role" 标明 "buyer" / "ai_search" / "compliance"。

严格只输出 JSON 数组，不要输出任何额外解释文字。每项格式：
{"id":"Q001","commercial_intent":32,"buyer_authenticity":18,"ai_citation_fit":22,"kb_grounding":18,"total":90,"veto":false,"veto_role":"","reason":"不超过40字的简短理由"}"""

TITLE_SYSTEM_PROMPT = """你是严谨的 GEO 选题终审委员会（①目标 AI 引擎引用评估官 ②商业转化负责人 ③合规与信息增量风控官）。
请逐条评审候选文章标题及其核心目的（AI 引用定位 + 转化意图），严格执行 4 维 100 分量表与一票否决制：
- ai_citation_fit (0-35): 标题与引用定位是否直击目标 AI 引擎抽取偏好（清晰实体/对比维度/可验证标准/无水词）
- conversion_alignment (0-25): 读完后能否自然衔接询盘/打样/试货/试用转化（纯围观流量词 <=8）
- information_gain (0-20): 能否依靠企业私有知识库写出公网通稿没有的一手干货（泛泛而谈 <=6）
- cluster_value (0-20): 是否能补齐站内空白、强化主题集群与内链承接（与已有文章高度撞题 <=5）

【强制打分锚点（严禁分数扎堆在 80-88）】：
- 88-96：AI 引用位精准 + 商业转化路径清晰 + 私有知识库独家干货足 + 零合规风险
- 72-84：合格选题，但差异化或转化衔接偏弱
- 45-68：泛泛科普或与公网通稿高度同质化
- 0-40：触发一票否决（触碰红线/标题党承诺/绝对化排名/无知识库支撑/与已上线文章实质重复）

【一票否决规则】：
若触发红线、无知识库证据支撑或明显撞题，必须设 "veto": true 且 "total" <= 40，并在 "veto_role" 标明 "buyer" / "ai_search" / "compliance"。

严格只输出 JSON 数组，不要输出任何额外解释文字。每项格式：
{"id":"T001","ai_citation_fit":31,"conversion_alignment":22,"information_gain":18,"cluster_value":18,"total":89,"veto":false,"veto_role":"","reason":"不超过40字的简短理由"}"""

DEFAULT_MARKET_PANELS = {
    "cn": [
        {"judge": "doubao", "weight": 0.50, "primary": True},
        {"judge": "deepseek", "weight": 0.25},
        {"judge": "gpt", "weight": 0.25},
    ],
    "global": [
        {"judge": "gpt", "weight": 0.50, "primary": True},
        {"judge": "deepseek", "weight": 0.25},
        {"judge": "doubao", "weight": 0.25},
    ],
}


def _load_candidates(path: Path, stage: str) -> list[dict[str, Any]]:
    raw = json.loads(read_text_auto(path))
    if isinstance(raw, dict):
        items = raw.get("candidates") or raw.get("questions") or raw.get("titles") or raw.get("seeds") or raw.get("items") or []
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("Candidate file must be a JSON array or object containing a list.")

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    prefix = "Q" if stage == "questions" else "T"
    for idx, it in enumerate(items, start=1):
        if isinstance(it, str):
            it = {"question": it} if stage == "questions" else {"title": it}
        if not isinstance(it, dict):
            continue
        cid = str(it.get("id") or f"{prefix}{idx:03d}").strip()
        if cid in seen_ids:
            raise ValueError(f"Duplicate candidate id '{cid}' found in {path.name}; all candidate IDs must be unique.")
        seen_ids.add(cid)
        row = dict(it)
        row["id"] = cid
        dim_code = normalize_dimension(it.get("dimension") or it.get("dim") or it.get("维度"))
        row["dimension"] = dim_code
        row["dimension_label"] = dimension_label(dim_code)
        if stage == "questions":
            row["question"] = str(it.get("question") or it.get("text") or it.get("title") or "").strip()
            if not row["question"]:
                continue
        else:
            row["title"] = str(it.get("title") or it.get("zh_title") or it.get("question") or "").strip()
            row["en_title"] = str(it.get("en_title") or "").strip()
            if not row["title"] and not row["en_title"]:
                continue
        normalized.append(row)
    return normalized


def _build_site_context_block(ctx: dict[str, Any]) -> str:
    prof = ctx["profile"]
    redlines = prof.get("compliance_redlines") or []
    terms = prof.get("terminology_locks") or []
    kb_names = [f["name"] for f in ctx["kb_files"]]
    lines = [
        f"站点：{prof.get('name')} ({prof.get('site_url')})",
        f"支持语言：{', '.join(prof.get('languages') or [])}",
        f"GEO对象：{GEO_AUDIENCE_LABELS.get(str(prof.get('geo_audience') or '').strip(), '未设定')}",
        f"可用知识库文件：{', '.join(kb_names) if kb_names else '(未配置)'}",
    ]
    if redlines:
        lines.append("站点合规与事实红线：")
        for i, r in enumerate(redlines[:8], start=1):
            lines.append(f"  {i}. {r}")
    if terms:
        lines.append("核心术语锁：" + "；".join(terms[:8]))
    return "\n".join(lines)


def _format_batch_prompt(site_block: str, batch: list[dict[str, Any]], stage: str) -> str:
    lines = [site_block, "\n待评候选列表（请严格按每条的 id 返回 JSON 数组）："]
    for it in batch:
        kb_info = it.get("kb_grounding") or {}
        kb_files = ", ".join(kb_info.get("matched_files") or []) or "未匹配到站内KB文件"
        cann = it.get("cannibalization") or {}
        cann_note = f"撞题风险:{cann.get('status', 'new')}({cann.get('max_sim', 0):.2f} {cann.get('matched_slug', '')})"
        dim_lbl = str(it.get("dimension_label") or "").strip()
        dim_tag = f"维度:{dim_lbl}" if dim_lbl else ""
        if stage == "questions":
            anchor = str(it.get("kb_evidence_anchor") or it.get("kb_hint") or "").strip()
            parts = [x for x in (dim_tag, f"KB:{kb_files}", f"证据线索:{anchor}" if anchor else "", cann_note) if x]
            lines.append(f"- {it['id']}: {it['question']}  [{' | '.join(parts)}]")
        else:
            en_t = f" / EN: {it['en_title']}" if it.get("en_title") else ""
            ai_pos = str(it.get("ai_citation_angle") or it.get("purpose") or "").strip()
            conv = str(it.get("conversion_intent") or "").strip()
            src_q = str(it.get("source_question") or it.get("question") or "").strip()
            meta = " | ".join(x for x in [
                dim_tag,
                f"对应短问:{src_q}" if src_q else "",
                f"AI引用定位:{ai_pos}" if ai_pos else "",
                f"转化意图:{conv}" if conv else "",
                f"KB:{kb_files}",
                cann_note,
            ] if x)
            lines.append(f"- {it['id']}: {it['title']}{en_t}  [{meta}]")
    return "\n".join(lines)


def _parse_judge_rows(text: str, expected_ids: set[str] | None = None) -> dict[str, dict[str, Any]]:
    payloads = extract_all_json_payloads(text)
    rows_raw: list[dict[str, Any]] = []
    for parsed in payloads:
        if isinstance(parsed, dict):
            found_list = False
            for v in parsed.values():
                if isinstance(v, list):
                    rows_raw.extend(x for x in v if isinstance(x, dict))
                    found_list = True
                    break
            if not found_list and "id" in parsed:
                rows_raw.append(parsed)
        elif isinstance(parsed, list):
            rows_raw.extend(x for x in parsed if isinstance(x, dict))
    if not rows_raw:
        raise ValueError("Judge response contained zero score records.")

    out: dict[str, dict[str, Any]] = {}
    for row in rows_raw:
        cid = str(row.get("id") or "").strip()
        if not cid:
            continue
        if expected_ids is not None and cid not in expected_ids:
            continue
        raw_score = row.get("total", row.get("score", None))
        if isinstance(raw_score, bool) or raw_score is None:
            continue
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            continue
        if not (score == score) or score in (float("inf"), float("-inf")):
            continue
        score = max(0.0, min(100.0, score))
        raw_veto = row.get("veto", False)
        if isinstance(raw_veto, bool):
            veto = raw_veto
        elif isinstance(raw_veto, str):
            veto = raw_veto.strip().lower() in ("true", "1", "yes", "y")
        elif isinstance(raw_veto, (int, float)):
            veto = raw_veto != 0
        else:
            veto = False
        dims = {}
        for k in (
            "commercial_intent", "buyer_authenticity", "ai_citation_fit", "kb_grounding",
            "conversion_alignment", "information_gain", "cluster_value",
        ):
            v = row.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                dims[k] = float(v)
        out[cid] = {
            "score": round(score, 2),
            "veto": veto,
            "veto_role": str(row.get("veto_role") or "").strip(),
            "reason": str(row.get("reason") or "").strip()[:140],
            "dims": dims,
        }
    return out


def _resolve_panel(local_cfg: dict[str, Any], market: str, explicit_judges: list[str]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    providers = local_cfg.get("judge_providers") if isinstance(local_cfg.get("judge_providers"), dict) else {}
    panels = local_cfg.get("market_panels") if isinstance(local_cfg.get("market_panels"), dict) else {}

    if explicit_judges:
        w = round(1.0 / len(explicit_judges), 4)
        panel = [
            {"judge": j.strip().lower(), "weight": w, "primary": i == 0}
            for i, j in enumerate(explicit_judges)
            if j.strip()
        ]
        return panel, providers

    panel = panels.get(market) or DEFAULT_MARKET_PANELS.get(market) or DEFAULT_MARKET_PANELS["cn"]
    # Filter to configured providers when in gateway mode (keep all in prompt-only/ingest)
    return list(panel), providers


def _run_gateway_scoring(
    candidates: list[dict[str, Any]],
    site_block: str,
    stage: str,
    panel: list[dict[str, Any]],
    providers: dict[str, dict[str, Any]],
    batch_size: int,
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, Any]]:
    sys_prompt = QUESTION_SYSTEM_PROMPT if stage == "questions" else TITLE_SYSTEM_PROMPT
    batches = [candidates[i : i + batch_size] for i in range(0, len(candidates), batch_size)]

    active_panel = [p for p in panel if p["judge"] in providers]
    if not active_panel:
        raise RuntimeError(
            "No configured judge_providers match the selected market panel in .geo-factory-local.json. "
            "Run configure_judges.py first, or use --mode prompt-only."
        )

    semaphores = {
        p["judge"]: threading.Semaphore(max(1, int(providers[p["judge"]].get("max_concurrency", 2))))
        for p in active_panel
    }

    def _call_one(judge_name: str, batch_idx: int, batch_items: list[dict[str, Any]]):
        prov = dict(providers[judge_name])
        timeout = int(prov.get("timeout", 75))
        user_prompt = _format_batch_prompt(site_block, batch_items, stage)
        expected_ids = {it["id"] for it in batch_items}

        def _invoke(p_cfg: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], float]:
            txt, dt = call_openai_compat(p_cfg, sys_prompt, user_prompt, timeout=timeout, retries=1)
            parsed_rows = _parse_judge_rows(txt, expected_ids=expected_ids)
            missing = sorted(expected_ids - set(parsed_rows))
            if not parsed_rows or len(missing) > max(0, len(expected_ids) // 5):
                raise RuntimeError(
                    f"Incomplete judge batch response: got {len(parsed_rows)}/{len(expected_ids)} IDs (missing={missing[:5]})"
                )
            return parsed_rows, dt

        with semaphores[judge_name]:
            try:
                rows, dt = _invoke(prov)
                missing = sorted(expected_ids - set(rows))
                note = f"partial_missing:{','.join(missing)}" if missing else ""
                return judge_name, batch_idx, rows, dt, note
            except GatewayResponseError:
                # This is a protocol mismatch, not a transient provider failure.
                # Propagate it so gateway mode exits without writing a consumable
                # all-unscored report or silently switching models.
                raise
            except Exception as exc:  # noqa: BLE001
                fb_model = str(prov.get("fallback_model") or "").strip()
                if fb_model:
                    prov_fb = dict(prov)
                    prov_fb["model"] = fb_model
                    try:
                        rows, dt = _invoke(prov_fb)
                        return judge_name, batch_idx, rows, dt, f"used_fallback:{fb_model}"
                    except GatewayResponseError:
                        # A fallback protocol mismatch is equally fatal. Do not
                        # turn it into an empty batch that can produce a
                        # consumable all-unscored report.
                        raise
                    except Exception as fb_exc:  # noqa: BLE001
                        return judge_name, batch_idx, {}, 0.0, f"{exc}; fallback failed: {fb_exc}"
                return judge_name, batch_idx, {}, 0.0, str(exc)

    per_judge: dict[str, dict[str, dict[str, Any]]] = {p["judge"]: {} for p in active_panel}
    timings: dict[str, float] = {}
    errors: list[str] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(12, max(2, len(active_panel) * 2))) as pool:
        futs = [
            pool.submit(_call_one, p["judge"], b_idx, batch)
            for p in active_panel
            for b_idx, batch in enumerate(batches)
        ]
        for fut in concurrent.futures.as_completed(futs):
            jname, b_idx, rows, dt, err = fut.result()
            per_judge[jname].update(rows)
            timings[jname] = round(timings.get(jname, 0.0) + dt, 2)
            if err:
                errors.append(f"{jname}[batch {b_idx}]: {err}")

    meta = {"active_judges": [p["judge"] for p in active_panel], "timings_s": timings, "errors": errors, "batch_count": len(batches)}
    return per_judge, meta


def _aggregate_rankings(
    candidates: list[dict[str, Any]],
    per_judge: dict[str, dict[str, dict[str, Any]]],
    panel: list[dict[str, Any]],
    *,
    top_k: int,
    dup_cutoff: float,
    max_per_cluster: int,
    max_per_dimension: int = 0,
    exclude_covered: bool,
    primary_floor: float = 75.0,
    divergence_gap: float = 15.0,
) -> dict[str, Any]:
    primary_judges = [p["judge"] for p in panel if p.get("primary")] or ([panel[0]["judge"]] if panel else [])
    weight_map = {p["judge"]: float(p.get("weight", 1.0)) for p in panel}
    active_judges = [j for j, rows in per_judge.items() if rows]

    scored_all: list[dict[str, Any]] = []
    for it in candidates:
        cid = it["id"]
        w_sum = 0.0
        w_tot = 0.0
        veto_votes = 0
        veto_roles: list[str] = []
        j_scores: dict[str, float] = {}
        j_reasons: dict[str, str] = {}
        for jname in active_judges:
            row = per_judge.get(jname, {}).get(cid)
            if not row:
                continue
            w = weight_map.get(jname, 1.0)
            j_scores[jname] = row["score"]
            j_reasons[jname] = row["reason"]
            w_sum += row["score"] * w
            w_tot += w
            if row["veto"]:
                veto_votes += 1
                if row["veto_role"]:
                    veto_roles.append(f"{jname}:{row['veto_role']}")

        judge_count = len(j_scores)
        unscored = judge_count == 0
        weighted = round(w_sum / w_tot, 2) if w_tot > 0 else 0.0
        # Compute veto quorum per candidate based on judges that actually scored this candidate
        cand_veto_quorum = 2 if judge_count >= 2 else 1
        vetoed = (not unscored) and (veto_votes >= cand_veto_quorum)

        # Hard cannibalization / primary-judge divergence diagnostics
        cann_status = (it.get("cannibalization") or {}).get("status", "new")
        alerts: list[str] = []
        if unscored:
            alerts.append("unscored_by_panel")
        elif judge_count < len(active_judges):
            alerts.append(f"partial_judge_coverage:{judge_count}/{len(active_judges)}")
        if cann_status == "covered":
            alerts.append(f"cannibalization_covered:{(it.get('cannibalization') or {}).get('matched_slug', '')}")
        elif cann_status == "adjacent":
            alerts.append(f"cannibalization_adjacent:{(it.get('cannibalization') or {}).get('matched_slug', '')}")
        if not (it.get("kb_grounding") or {}).get("grounded", False):
            alerts.append("missing_kb_binding")

        for pj in primary_judges:
            if pj in j_scores and not vetoed:
                ps = j_scores[pj]
                if weighted >= 75.0 and ps < primary_floor:
                    alerts.append(f"primary_low:{pj}={ps}")
                if abs(ps - weighted) >= divergence_gap:
                    alerts.append(f"primary_divergence:{pj}={ps}_vs_panel={weighted}")

        scored_all.append({
            **it,
            "weighted_score": weighted,
            "judge_count": judge_count,
            "unscored": unscored,
            "judge_scores": j_scores,
            "judge_reasons": j_reasons,
            "veto": vetoed,
            "veto_votes": veto_votes,
            "veto_roles": veto_roles,
            "alerts": alerts,
        })

    scored_all.sort(key=lambda x: (not x["unscored"], not x["veto"], x["weighted_score"]), reverse=True)

    # Filter pool before MMR selection (unscored candidates NEVER enter Top K)
    pool_for_mmr = [
        x for x in scored_all
        if not x["unscored"]
        and not x["veto"]
        and not (exclude_covered and (x.get("cannibalization") or {}).get("status") == "covered")
    ]
    selected, deduped = mmr_deduplicate(
        pool_for_mmr,
        top_k=top_k,
        dup_cutoff=dup_cutoff,
        max_per_cluster=max_per_cluster,
        max_per_dimension=max_per_dimension,
    )
    dim_counts = {code: 0 for code in SEVEN_DIMENSIONS}
    untagged_dim = 0
    for item in selected:
        dc = normalize_dimension(item.get("dimension"))
        if dc in dim_counts:
            dim_counts[dc] += 1
        else:
            untagged_dim += 1
    dimension_coverage = {
        "counts": dim_counts,
        "untagged": untagged_dim,
        "missing_dimensions": [f"{c} {SEVEN_DIMENSIONS[c]['zh']}" for c, n in dim_counts.items() if n == 0],
    }
    vetoed_list = [x for x in scored_all if x["veto"]]
    unscored_excluded = [x for x in scored_all if x["unscored"]]
    covered_excluded = [
        x for x in scored_all
        if exclude_covered and not x["unscored"] and not x["veto"] and (x.get("cannibalization") or {}).get("status") == "covered"
    ]
    scores_only = [x["weighted_score"] for x in scored_all if not x["unscored"]]
    spread = {
        "min": min(scores_only) if scores_only else 0.0,
        "max": max(scores_only) if scores_only else 0.0,
        "stdev": round(statistics.stdev(scores_only), 2) if len(scores_only) >= 2 else 0.0,
    }
    return {
        "active_judges": active_judges,
        "primary_judges": primary_judges,
        "score_spread": spread,
        "dimension_coverage": dimension_coverage,
        "selected_top_k": selected,
        "deduped_near_duplicates": deduped,
        "covered_excluded": covered_excluded,
        "unscored_excluded": unscored_excluded,
        "vetoed": vetoed_list,
        "all_ranked": scored_all,
    }


def _spearman_rho(ids_a: list[str], ids_b: list[str]) -> float:
    ra = {cid: i + 1 for i, cid in enumerate(ids_a)}
    rb = {cid: i + 1 for i, cid in enumerate(ids_b)}
    keys = sorted(set(ra) & set(rb))
    n = len(keys)
    if n < 2:
        return 0.0
    d2 = sum((ra[k] - rb[k]) ** 2 for k in keys)
    return round(1.0 - (6.0 * d2) / (n * (n * n - 1)), 4)


def _title_purpose(item: dict[str, Any]) -> str:
    purpose = str(item.get("purpose") or "").strip()
    if purpose:
        return purpose
    ai_pos = str(item.get("ai_citation_angle") or "").strip()
    conv = str(item.get("conversion_intent") or "").strip()
    parts = []
    if ai_pos:
        parts.append(f"AI 引用定位：{ai_pos}")
    if conv:
        parts.append(f"转化意图：{conv}")
    return "；".join(parts) or "-"


def _render_markdown_report(result: dict[str, Any], stage: str) -> str:
    agg = result["ranking"]
    title_stage = stage == "titles"
    table_header = (
        "| Rank | ID | Dim | Score | Judges | Cannibalization | KB Files | GEO 标题 | AI 引用定位 + 转化意图 | Alerts |"
        if title_stage
        else "| Rank | ID | Dim | Score | Judges | Cannibalization | KB Files | Candidate | Alerts |"
    )
    table_divider = (
        "| :---: | :--- | :---: | :---: | :--- | :--- | :--- | :--- | :--- | :--- |"
        if title_stage
        else "| :---: | :--- | :---: | :---: | :--- | :--- | :--- | :--- | :--- |"
    )
    lines = [
        f"# GEO Topic Planner — {'Step 2: Top Short Questions' if stage == 'questions' else 'Step 4: Monthly Candidate Titles'}",
        "",
        f"- **Site**: `{result['site_id']}` | **Market**: `{result['market']}` | **Mode**: `{result['mode']}`",
        f"- **Active Judges**: {', '.join(agg['active_judges']) or '(none)'} (Primary: {', '.join(agg['primary_judges'])})",
        f"- **Score Spread**: min={agg['score_spread']['min']}, max={agg['score_spread']['max']}, stdev={agg['score_spread']['stdev']}",
        f"- **Selected**: {len(agg['selected_top_k'])} | **Near-Dup Filtered**: {len(agg['deduped_near_duplicates'])} | **Covered Excluded**: {len(agg['covered_excluded'])} | **Vetoed**: {len(agg['vetoed'])}",
        f"- **7-Dimension Coverage**: " + ", ".join(f"{c}:{n}" for c, n in (agg.get("dimension_coverage") or {}).get("counts", {}).items()),
        "",
        "## Selected Top Candidates",
        "",
        table_header,
        table_divider,
    ]
    for rank, item in enumerate(agg["selected_top_k"], start=1):
        label = item.get("question") if stage == "questions" else item.get("title")
        j_str = ", ".join(f"{k}:{v}" for k, v in (item.get("judge_scores") or {}).items())
        cann = (item.get("cannibalization") or {}).get("status", "new")
        kbs = ", ".join((item.get("kb_grounding") or {}).get("matched_files") or []) or "-"
        alerts = "; ".join(item.get("alerts") or []) or "-"
        dim_s = item.get("dimension") or "-"
        if title_stage:
            lines.append(f"| {rank} | {item['id']} | `{dim_s}` | **{item['weighted_score']}** | {j_str} | {cann} | {kbs} | {label} | {_title_purpose(item)} | {alerts} |")
        else:
            lines.append(f"| {rank} | {item['id']} | `{dim_s}` | **{item['weighted_score']}** | {j_str} | {cann} | {kbs} | {label} | {alerts} |")

    if agg["deduped_near_duplicates"]:
        lines.extend(["", "## Filtered Near-Duplicates / Cluster Caps", ""])
        for item in agg["deduped_near_duplicates"]:
            label = item.get("question") if stage == "questions" else item.get("title")
            lines.append(f"- `{item['id']}` ({item['weighted_score']}) — {label} (`{item.get('dedup_reason')}`)")

    if agg["vetoed"]:
        lines.extend(["", "## Adversarial Veto Audit Log", ""])
        for item in agg["vetoed"]:
            label = item.get("question") if stage == "questions" else item.get("title")
            lines.append(f"- `{item['id']}` ({item['weighted_score']}, veto={item['veto_roles']}) — {label}")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Score GEO short questions (Step 2) or candidate titles (Step 4) with a market-routed judge panel.")
    parser.add_argument("--workspace", default=".", help="Workspace root directory")
    parser.add_argument("--site", "--profile", dest="site", required=True, help="Site profile ID")
    parser.add_argument("--stage", required=True, choices=["questions", "titles"])
    parser.add_argument("--input", required=True, help="Input candidates JSON file")
    parser.add_argument("--market", default="cn", choices=["cn", "global"], help="Target GEO market panel (cn=Doubao primary, global=GPT primary)")
    parser.add_argument("--judges", default="", help="Optional comma-separated judge aliases overriding market panel")
    parser.add_argument("--mode", default="gateway", choices=["gateway", "prompt-only", "ingest"])
    parser.add_argument("--report", dest="reports", action="append", default=[], help="For --mode ingest: judge=path/to/reply.txt (repeatable)")
    parser.add_argument("--batch-size", type=int, default=20, help="Candidates per judge API batch (default 20)")
    parser.add_argument("--top-k", type=int, default=0, help="Number of top candidates to select (default: 20 for questions and titles)")
    parser.add_argument("--dup-cutoff", type=float, default=DEFAULT_MMR_DUP_CUTOFF, help="MMR near-duplicate similarity cutoff")
    parser.add_argument("--max-per-cluster", type=int, default=0, help="Optional cap per intent_cluster/pillar (0=unlimited)")
    parser.add_argument("--max-per-dimension", type=int, default=0, help="Optional cap per D1-D7 dimension for balanced 7-dimension coverage (0=unlimited)")
    parser.add_argument("--block-threshold", type=float, default=DEFAULT_CANNIBAL_BLOCK)
    parser.add_argument("--warn-threshold", type=float, default=DEFAULT_CANNIBAL_WARN)
    parser.add_argument("--include-covered", action="store_true", help="Allow already-covered topics into Top K (e.g. for refresh planning)")
    parser.add_argument("--calibrate", action="store_true", help="Gateway mode only: run a second shuffled-order pass to measure rank stability")
    parser.add_argument("--out-dir", default="", help="Output directory (default: profiles/<site>/topic-bank/runs/<stage>-<timestamp>)")
    args = parser.parse_args()

    ws = Path(args.workspace).expanduser().resolve()
    ctx = load_site_context(ws, args.site)
    local_cfg = load_local_config(ws)
    candidates = _load_candidates(Path(args.input).expanduser().resolve(), args.stage)
    if not candidates:
        print("ERROR: No valid candidates found in input file.", file=sys.stderr)
        return 2

    top_k = args.top_k if args.top_k > 0 else 20
    out_dir = (
        Path(args.out_dir).expanduser().resolve()
        if args.out_dir
        else Path(ctx["topic_bank_dir"]) / "runs" / f"{args.stage}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    # Deterministic pre-scoring guards: cannibalization & KB grounding
    cann_list = check_cannibalization(
        candidates,
        ctx["existing_articles"],
        block_threshold=args.block_threshold,
        warn_threshold=args.warn_threshold,
    )
    enriched: list[dict[str, Any]] = []
    for cand, cann in zip(candidates, cann_list):
        kb_info = check_kb_grounding(cand, ctx["kb_files"])
        enriched.append({**cand, "cannibalization": cann, "kb_grounding": kb_info})

    explicit_judges = [x.strip() for x in args.judges.split(",") if x.strip()] if args.judges else []
    panel, providers = _resolve_panel(local_cfg, args.market, explicit_judges)
    site_block = _build_site_context_block(ctx)
    sys_prompt = QUESTION_SYSTEM_PROMPT if args.stage == "questions" else TITLE_SYSTEM_PROMPT

    if args.mode == "prompt-only":
        prompts_dir = out_dir / "prompts"
        prompts_dir.mkdir(parents=True, exist_ok=True)
        batches = [enriched[i : i + args.batch_size] for i in range(0, len(enriched), args.batch_size)]
        prompt_files: list[str] = []
        for b_idx, batch in enumerate(batches, start=1):
            user_prompt = _format_batch_prompt(site_block, batch, args.stage)
            pf = prompts_dir / f"judge-prompt-batch-{b_idx:02d}.md"
            pf.write_text(
                f"# System Instructions\n\n{sys_prompt}\n\n---\n\n# User Prompt (Batch {b_idx}/{len(batches)})\n\n{user_prompt}\n",
                encoding="utf-8",
            )
            prompt_files.append(str(pf))
        print(json.dumps({
            "status": "prompt_ready",
            "site_id": ctx["site_id"],
            "stage": args.stage,
            "market": args.market,
            "recommended_judges": [p["judge"] for p in panel],
            "batch_count": len(batches),
            "prompt_files": prompt_files,
            "next_step": "Run each batch in your target judges (e.g. Doubao / GPT), save replies, then run --mode ingest --report judge=reply.txt",
        }, ensure_ascii=False, indent=2))
        return 0

    gateway_meta: dict[str, Any] = {}
    calibration: dict[str, Any] | None = None
    if args.mode == "gateway":
        try:
            per_judge, gateway_meta = _run_gateway_scoring(enriched, site_block, args.stage, panel, providers, args.batch_size)
        except GatewayResponseError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        if args.calibrate:
            shuffled = list(enriched)
            random.Random(20261208).shuffle(shuffled)
            per_judge_shuf, _ = _run_gateway_scoring(shuffled, site_block, args.stage, panel, providers, args.batch_size)
            agg1 = _aggregate_rankings(enriched, per_judge, panel, top_k=top_k, dup_cutoff=args.dup_cutoff, max_per_cluster=args.max_per_cluster, max_per_dimension=args.max_per_dimension, exclude_covered=not args.include_covered)
            agg2 = _aggregate_rankings(enriched, per_judge_shuf, panel, top_k=top_k, dup_cutoff=args.dup_cutoff, max_per_cluster=args.max_per_cluster, max_per_dimension=args.max_per_dimension, exclude_covered=not args.include_covered)
            ids1 = [x["id"] for x in agg1["all_ranked"]]
            ids2 = [x["id"] for x in agg2["all_ranked"]]
            tk1 = {x["id"] for x in agg1["selected_top_k"]}
            tk2 = {x["id"] for x in agg2["selected_top_k"]}
            denom = max(1, min(top_k, len(tk1), len(tk2)))
            calibration = {
                "spearman_rho": _spearman_rho(ids1, ids2),
                "top_k_overlap": round(len(tk1 & tk2) / denom, 4),
            }
    else:
        if not args.reports:
            print("ERROR: --mode ingest requires at least one --report judge=path/to/reply.txt", file=sys.stderr)
            return 2
        per_judge = {}
        valid_ids = {c["id"] for c in enriched}
        for spec in args.reports:
            if "=" in spec:
                jname, rpath = spec.split("=", 1)
                jname = jname.strip().lower()
            else:
                rpath = spec
                jname = Path(rpath).stem.lower()
            txt = read_text_auto(Path(rpath).expanduser().resolve())
            rows = _parse_judge_rows(txt, expected_ids=valid_ids)
            per_judge.setdefault(jname, {}).update(rows)

    ranking = _aggregate_rankings(
        enriched,
        per_judge,
        panel,
        top_k=top_k,
        dup_cutoff=args.dup_cutoff,
        max_per_cluster=args.max_per_cluster,
        max_per_dimension=args.max_per_dimension,
        exclude_covered=not args.include_covered,
    )

    unscored_count = len(ranking["unscored_excluded"])
    all_unscored = unscored_count == len(enriched)
    run_status = "error" if all_unscored else ("partial" if unscored_count > 0 else "ok")

    result = {
        "status": run_status,
        "site_id": ctx["site_id"],
        "stage": args.stage,
        "market": args.market,
        "mode": args.mode,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "panel": panel,
        "gateway_meta": gateway_meta,
        "calibration": calibration,
        "ranking": ranking,
    }

    scored_json = out_dir / "scored.json"
    scored_md = out_dir / "scored.md"
    scored_csv = out_dir / "scored.csv"
    write_json(scored_json, result)
    scored_md.write_text(_render_markdown_report(result, args.stage), encoding="utf-8")
    write_csv_bom(
        scored_csv,
        ["rank", "id", "dimension", "dimension_label", "selected", "weighted_score", "veto", "veto_roles", "cannibalization_status", "matched_slug", "kb_files", "text", "en_title", "purpose", "alerts", "judge_scores"],
        [
            {
                "rank": idx,
                "id": item["id"],
                "dimension": item.get("dimension") or "",
                "dimension_label": item.get("dimension_label") or "",
                "selected": item["id"] in {x["id"] for x in ranking["selected_top_k"]},
                "weighted_score": item["weighted_score"],
                "veto": item["veto"],
                "veto_roles": "; ".join(item.get("veto_roles") or []),
                "cannibalization_status": (item.get("cannibalization") or {}).get("status", "new"),
                "matched_slug": (item.get("cannibalization") or {}).get("matched_slug", ""),
                "kb_files": ", ".join((item.get("kb_grounding") or {}).get("matched_files") or []),
                "text": item.get("question") if args.stage == "questions" else item.get("title"),
                "en_title": item.get("en_title") or "",
                "purpose": _title_purpose(item) if args.stage == "titles" else "",
                "alerts": "; ".join(item.get("alerts") or []),
                "judge_scores": item.get("judge_scores") or {},
            }
            for idx, item in enumerate(ranking["all_ranked"], start=1)
        ],
    )

    print(json.dumps({
        "status": run_status,
        "site_id": ctx["site_id"],
        "stage": args.stage,
        "market": args.market,
        "active_judges": ranking["active_judges"],
        "selected_count": len(ranking["selected_top_k"]),
        "vetoed_count": len(ranking["vetoed"]),
        "deduped_count": len(ranking["deduped_near_duplicates"]),
        "unscored_count": unscored_count,
        "score_spread": ranking["score_spread"],
        "dimension_coverage": ranking["dimension_coverage"],
        "calibration": calibration,
        "gateway_errors": gateway_meta.get("errors") or [],
        "out_json": str(scored_json),
        "out_md": str(scored_md),
        "out_csv": str(scored_csv),
    }, ensure_ascii=False, indent=2))
    return 1 if all_unscored else 0


if __name__ == "__main__":
    raise SystemExit(main())
