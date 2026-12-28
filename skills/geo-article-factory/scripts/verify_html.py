#!/usr/bin/env python3
"""Profile-driven objective verification gate for self-contained Base64 GEO HTML outputs.

Validates:
- Static HTML/CSS/Asset/Anchor/Verified-URL/Size contracts from the active Site Profile.
- Optional external local CMS validator hooks (--cms-python-dir or --cms-ts-sanitizer).
"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))
from audit_helpers import (  # noqa: E402
    article_link_base,
    audit_links,
    audit_meta_description,
    audit_zh_title_length,
    compute_review_fingerprints,
    is_forbidden_local_doc_href,
    resolve_article_href,
    resolve_referenced_assets,
    review_title,
    reviewed_context,
    scoring_policy_matches,
    publish_url_key,
    review_round_sets,
    sha256_file,
)
from pre_review_lint import audit_copy  # noqa: E402
from profile_loader import load_profile, resolve_site_local_hooks  # noqa: E402
from runtime_env import configure_utf8_stdio, parse_node_version, run_utf8  # noqa: E402

configure_utf8_stdio()

PASSING_DECISIONS = {"pass_target_85", "pass_fallback_80"}

CSS_FORBIDDEN = re.compile(
    r"@import|https?://|expression\s*\(|-moz-binding|(?<![-\w])behavior\s*:|(?:-webkit-)?image-set\s*\(|(?:paint|element|attr)\s*\(",
    re.I,
)
RASTER_DATA_URI = re.compile(r"^data:image/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=\s]+$", re.I)


class StaticAuditor(HTMLParser):
    def __init__(self, expected_wrapper: str, site_url: str = "") -> None:
        super().__init__()
        self.expected_wrapper = expected_wrapper
        self.site_url = site_url.strip()
        self.h1_count = 0
        self.h1_texts: list[str] = []
        self._in_h1 = False
        self._cur_h1_parts: list[str] = []
        self.meta_description = ""
        self.time_values: list[str] = []
        self.ids: set[str] = set()
        self.anchors: list[str] = []
        self.external_links: list[str] = []
        self.local_doc_links: list[str] = []
        self.imgs: list[dict] = []
        self.forbidden_tags: list[str] = []
        self.forbidden_attrs: list[str] = []
        self.external_resources: list[str] = []
        self.tables = 0
        self.table_wraps = 0
        self.styles: list[str] = []
        self.has_expected_wrapper = False
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        for k in a:
            if k.startswith("on") or k in ("srcset", "srcdoc", "http-equiv"):
                self.forbidden_attrs.append(f"{t}[{k}]")
        if "id" in a and a["id"]:
            self.ids.add(a["id"])
        if t in ("article", "div") and a.get("class"):
            if self.expected_wrapper in a["class"].split():
                self.has_expected_wrapper = True
        if t == "h1":
            self.h1_count += 1
            self._in_h1 = True
            self._cur_h1_parts = []
        elif t == "time" and a.get("datetime"):
            self.time_values.append(a["datetime"])
        elif t in ("script", "iframe", "form", "svg", "object", "embed", "source", "input", "button", "noscript", "template"):
            self.forbidden_tags.append(t)
        elif t == "img":
            src = a.get("src", "")
            self.imgs.append({
                "src_prefix": src[:40],
                "alt": a.get("alt", ""),
                "is_webp_b64": src.startswith("data:image/webp;base64,"),
                "is_raster_b64": bool(RASTER_DATA_URI.fullmatch(src)),
            })
            if re.match(r"^(?:https?:)?//", src, re.I):
                self.external_resources.append(src)
        elif t == "meta":
            if a.get("name", "").strip().lower() == "description" and a.get("content", "").strip() and not self.meta_description:
                self.meta_description = a["content"].strip()
        elif t == "link":
            href = a.get("href", "")
            if href:
                self.external_resources.append(href)
        elif t == "a":
            href = a.get("href", "").strip()
            if is_forbidden_local_doc_href(href):
                self.local_doc_links.append(href)
            if href.startswith("#") and len(href) > 1:
                self.anchors.append(href[1:])
            elif resolved := resolve_article_href(href, self.site_url):
                self.external_links.append(resolved)
        elif t == "table":
            self.tables += 1
        elif t == "div" and "gf-table-wrap" in a.get("class", "").split():
            self.table_wraps += 1
        elif t == "style":
            self._in_style = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "style":
            self._in_style = False
        elif t == "h1" and self._in_h1:
            self._in_h1 = False
            txt = " ".join("".join(self._cur_h1_parts).split()).strip()
            if txt:
                self.h1_texts.append(txt)
            self._cur_h1_parts = []

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.styles.append(data)
        if self._in_h1:
            self._cur_h1_parts.append(data)


def run_python_cms_hook(html_text: str, cms_dir: Path) -> dict:
    sys.path.insert(0, str(cms_dir))
    import content_document as cd  # type: ignore

    inspect_res = cd.inspect_document(html_text)
    render_err = None
    try:
        cd.render_document(html_text)
    except Exception as exc:  # noqa: BLE001
        render_err = str(exc)
    return {
        "cms": "external-python-content_document",
        "valid": inspect_res.get("valid") is True and render_err is None,
        "errors": inspect_res.get("errors", []),
        "warnings": inspect_res.get("warnings", []),
        "render_error": render_err,
    }


def run_ts_cms_hook(html_path: Path, sanitizer_ts: Path) -> dict:
    node_bin = shutil.which("node")
    if not node_bin:
        return {
            "cms": "external-ts-sanitizer",
            "valid": False,
            "error": "Node.js not found on PATH; --cms-ts-sanitizer requires Node.js 22.6+.",
        }
    node_ver, raw_ver = parse_node_version(node_bin)
    if node_ver is not None and node_ver < (22, 6, 0):
        return {
            "cms": "external-ts-sanitizer",
            "valid": False,
            "error": (
                f"Detected Node.js v{raw_ver}; --cms-ts-sanitizer uses --experimental-strip-types "
                "which requires Node.js 22.6+ (standard HTML compilation only requires Node.js 18+)."
            ),
        }
    sanitizer_uri = sanitizer_ts.resolve().as_uri()
    script = (
        "import fs from 'node:fs';\n"
        f"const {{ sanitizeArticleHtml }} = await import({json.dumps(sanitizer_uri)});\n"
        "let html = fs.readFileSync(process.argv[1], 'utf8');\n"
        "let idx = 0, dataImgCount = 0;\n"
        "html = html.replace(/src=\"(data:image\\/(?:webp|png|jpeg|gif);base64,[A-Za-z0-9+/=\\s]+)\"/gi, () => { dataImgCount += 1; return `src=\"/media/sim-upload-${++idx}.webp\"`; });\n"
        "const res = sanitizeArticleHtml(html);\n"
        "console.log(JSON.stringify({ cms: 'external-ts-sanitizer', valid: res.warnings.length === 0 && res.mediaKeys.length === dataImgCount, dataImgCount, mediaKeysCount: res.mediaKeys.length, warnings: res.warnings }));\n"
    )
    proc = run_utf8([node_bin, "--input-type=module", "--experimental-strip-types", "-e", script, str(html_path)])
    if proc.returncode != 0:
        return {"cms": "external-ts-sanitizer", "valid": False, "error": proc.stderr.strip() or proc.stdout.strip()}
    return json.loads(proc.stdout.strip())


def _legacy_review_context(round_dir: Path, lang: str, digest: str) -> dict | None:
    """Read a pre-upgrade prompt only when its digest matches the accepted round."""
    paths = [round_dir / "blind-prompt.md", *(round_dir / "attempts").glob("attempt-*/blind-prompt.md")]
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
            continue
        title = re.search(rf"\n- Language: {lang}\n- Article Title: ([^\n]*)\n- Publish Date: ", text)
        start = "\n## Locked Fact Sheet (Source of Truth)\n"
        end = f"\n\n## Draft Under Review (draft.{lang}.md)\n"
        visuals = "\n\n## Referenced Visual Captions & SVG Diagram Text (Audit Against Fact Sheet Too)\n"
        # Ambiguous or unfamiliar layouts cannot prove what the reviewers saw.
        if not title or text.count(start) != 1 or text.count(end) != 1:
            return None
        section, marker, _ = text.partition(start)[2].partition(end)
        if not marker or section.count(visuals) > 1:
            return None
        return reviewed_context(title.group(1), section.partition(visuals)[0])
    return None


def audit_review_gate(
    article_dir: Path,
    lang: str,
    require_review_gate: bool = False,
    skip_review_gate: bool = False,
) -> tuple[list[str], list[str], dict]:
    """Verify blind review passed with 0 P0s and no stale edits to draft/SVG since last pass."""
    if skip_review_gate:
        return [], ["Review gate skipped (--skip-review-gate)."], {"status": "skipped"}

    history_path = article_dir / "reviews" / "score-history.json"
    if not history_path.is_file():
        if require_review_gate:
            return [f"Missing blind review history for '{lang}' (reviews/score-history.json not found)."], [], {"status": "missing"}
        return (
            [],
            ["No reviews/score-history.json found; pass --require-review-gate to enforce blind review before dist."],
            {"status": "not_present"},
        )

    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
        if not isinstance(history, list) or any(not isinstance(row, dict) for row in history):
            raise ValueError("Expected a list of review records.")
        lang_rows = [r for r in history if r.get("lang", "zh") == lang]
        for row in lang_rows:
            number = row.get("round")
            if isinstance(number, str) and number.strip().isdecimal():
                number = int(number)
            if type(number) is not int or number < 1:
                raise ValueError(f"Invalid review round for '{lang}'. Expected a positive integer.")
            row["round"] = number
    except (OSError, ValueError) as exc:
        return [f"Corrupted reviews/score-history.json: {exc}"], [], {"status": "error"}

    if not lang_rows:
        return [f"No blind review record found for language '{lang}' in reviews/score-history.json."], [], {"status": "missing_lang"}

    latest = max(
        enumerate(lang_rows),
        key=lambda pair: (pair[1]["round"], str(pair[1].get("timestamp") or ""), pair[0]),
    )[1]
    round_num = latest.get("round")
    decision = str(latest.get("decision") or "")
    review_mode = str(latest.get("review_mode") or "multi_vendor")
    errors: list[str] = []
    warnings: list[str] = []

    # Cross-check round summary.json if present for P0 count and hashes
    summary_path = article_dir / "reviews" / f"{lang}-round-{round_num}" / "summary.json"
    summary_data = {}
    accepted_summary = {}
    if summary_path.is_file():
        try:
            text = summary_path.read_text(encoding="utf-8")
            saved = json.loads(text)
            summary_data = saved if isinstance(saved, dict) else {}
            # Another attempt in the same folder may have replaced the original summary.
            if latest.get("summary_sha256") == hashlib.sha256(text.encode("utf-8")).hexdigest():
                accepted_summary = summary_data
        except (OSError, UnicodeError, json.JSONDecodeError):
            summary_data = {}

    if decision not in PASSING_DECISIONS:
        errors.append(
            f"Blind review gate failed for '{lang}': latest round R{round_num} decision is '{decision}' "
            f"(score={latest.get('mean_score')}, fact={latest.get('min_factual_fidelity')}). Fix P0s and re-run review."
        )

    p0_count = latest.get("p0_count")
    if p0_count is None and summary_data:
        p0_count = len(summary_data.get("p0_blockers") or [])
    if isinstance(p0_count, int) and p0_count > 0:
        errors.append(f"Blind review gate failed for '{lang}': latest round R{round_num} still has {p0_count} P0 blocker(s).")

    draft_path = article_dir / f"draft.{lang}.md"
    current_fp = compute_review_fingerprints(article_dir, lang, draft_path)
    policy_hash = latest.get("scoring_policy_sha256") or accepted_summary.get("scoring_policy_sha256")
    context = latest.get("reviewed_context", accepted_summary.get("reviewed_context"))
    prompt_hash = latest.get("prompt_sha256") or accepted_summary.get("prompt_sha256")
    if context is None and prompt_hash:
        context = _legacy_review_context(summary_path.parent, lang, prompt_hash)
    if context is None and decision in PASSING_DECISIONS:
        errors.append(f"STALE_REVIEW_CONTEXT ({lang}): cannot verify the original title and fact-sheet.md. "
                      "Restore the original review records and blind prompt or re-run blind review.")
    if policy_hash or decision == "pass_fallback_80" or context is not None:
        state = json.loads((article_dir / "state.json").read_text(encoding="utf-8"))
        if policy_hash and not scoring_policy_matches(state, policy_hash):
            errors.append(f"STALE_SCORING_POLICY ({lang}): scoring rules changed. Re-run blind review.")
        if context is not None:
            draft = draft_path.read_text(encoding="utf-8") if draft_path.is_file() else ""
            facts_path = article_dir / "fact-sheet.md"
            try:
                facts = facts_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                facts = None
            current = reviewed_context(review_title(state, lang, draft), facts)
            if not isinstance(context, dict) or context.get("title") != current["title"]:
                errors.append(f"STALE_TITLE_AFTER_REVIEW ({lang}): the published title changed. Re-run blind review.")
            if not isinstance(context, dict) or facts is None or context.get("fact_sheet_sha256") != current["fact_sheet_sha256"]:
                errors.append(f"STALE_FACT_SHEET_AFTER_REVIEW ({lang}): fact-sheet.md changed or is missing. "
                              "Restore the reviewed facts or re-run blind review for each affected language.")
        if decision == "pass_fallback_80":
            attempts, complete = review_round_sets(lang_rows)
            minimum = max(3, int((state.get("scoring_policy") or {}).get("max_rounds", 3)))
            if round_num not in complete or len(complete) < minimum or len(attempts) != round_num:
                errors.append(f"INCOMPLETE_REVIEW_PANELS ({lang}): fallback requires {minimum} complete panels.")
    recorded_draft_sha = latest.get("draft_sha256") or summary_data.get("draft_sha256")
    if not current_fp["draft_sha256"]:
        errors.append(f"MISSING_DRAFT_FOR_REVIEW_GATE ({lang}): draft.{lang}.md not found.")
    elif recorded_draft_sha and recorded_draft_sha != current_fp["draft_sha256"]:
        errors.append(
            f"STALE_DRAFT_AFTER_REVIEW ({lang}): draft.{lang}.md was modified after passing R{round_num} "
            f"(reviewed={recorded_draft_sha[:10]}, current={current_fp['draft_sha256'][:10]}). Re-run blind review."
        )

    has_svg_record = ("svg_hashes" in latest) or ("svg_hashes" in summary_data)
    recorded_svgs = latest.get("svg_hashes") if "svg_hashes" in latest else summary_data.get("svg_hashes")
    if has_svg_record and isinstance(recorded_svgs, dict):
        current_svgs = current_fp.get("svg_hashes") or {}
        if current_svgs != recorded_svgs:
            errors.append(
                f"STALE_SVG_AFTER_REVIEW ({lang}): referenced SVG diagram(s) changed after passing R{round_num}. Re-run blind review."
            )

    # Prefer review-scoped manifest fingerprint when recorded; legacy records fall back to raw manifest hash.
    recorded_review_manifest_sha = latest.get("review_manifest_sha256") or summary_data.get("review_manifest_sha256")
    if recorded_review_manifest_sha:
        if recorded_review_manifest_sha != current_fp.get("review_manifest_sha256"):
            errors.append(
                f"STALE_MANIFEST_AFTER_REVIEW ({lang}): referenced captions/alt changed after passing R{round_num}. Re-run blind review."
            )
    else:
        has_manifest_record = ("manifest_sha256" in latest) or ("manifest_sha256" in summary_data)
        recorded_manifest_sha = latest.get("manifest_sha256") if "manifest_sha256" in latest else summary_data.get("manifest_sha256")
        if has_manifest_record and recorded_manifest_sha != current_fp.get("manifest_sha256"):
            errors.append(
                f"STALE_MANIFEST_AFTER_REVIEW ({lang}): assets/manifest.json captions/alt changed after passing R{round_num}. Re-run blind review."
            )

    if review_mode == "single_cross_vendor_degraded":
        warnings.append(
            f"Review for '{lang}' (R{round_num}) passed in degraded single-cross-vendor mode (only 1 valid reviewer responded)."
        )

    gate_info = {
        "status": "passed" if not errors else "failed",
        "round": round_num,
        "decision": decision,
        "mean_score": latest.get("mean_score"),
        "min_factual_fidelity": latest.get("min_factual_fidelity"),
        "review_mode": review_mode,
        "draft_sha256_checked": bool(recorded_draft_sha),
    }
    return errors, warnings, gate_info


def review_status(article_dir: Path, lang: str) -> dict:
    """Read-only status for an editor. This never writes a verification report."""
    try:
        errors, warnings, gate = audit_review_gate(article_dir, lang, require_review_gate=True)
        draft = article_dir / f"draft.{lang}.md"
        text = draft.read_text(encoding="utf-8") if draft.is_file() else ""
        slots = resolve_referenced_assets(article_dir, lang, text)
        missing = [s["rel_path"] for s in slots if not s["full_path"].is_file()]
        status = "stale" if any(e.startswith("STALE_") for e in errors) else gate["status"]
        return {"status": status, "round": gate.get("round"), "missing_assets": missing,
                "errors": errors, "warnings": warnings}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        return {"status": "error", "errors": [str(exc)], "warnings": [], "missing_assets": []}


def audit_build_provenance(
    article_dir: Path,
    html_path: Path,
    lang: str,
    state: dict | None = None,
) -> list[str]:
    """Ensure dist HTML matches the current draft, SVGs, manifest, and state metadata it was built from."""
    bm_path = article_dir / "dist" / "build-manifest.json"
    if not bm_path.is_file():
        return [f"BUILD_PROVENANCE_MISSING ({lang}): dist/build-manifest.json not found. Re-run build_html.mjs."]
    try:
        bm = json.loads(bm_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [f"BUILD_PROVENANCE_UNREADABLE ({lang}): dist/build-manifest.json is corrupted."]

    outputs = bm.get("outputs") if isinstance(bm, dict) else None
    if not isinstance(outputs, list):
        return [f"BUILD_PROVENANCE_INCOMPLETE ({lang}): dist/build-manifest.json missing outputs list."]
    matched = next(
        (
            o for o in outputs
            if isinstance(o, dict)
            and (o.get("lang") == lang or Path(str(o.get("file") or "")).name == html_path.name)
        ),
        None,
    )
    if not matched:
        return [f"BUILD_PROVENANCE_MISSING ({lang}): {html_path.name} not found in dist/build-manifest.json."]

    errors: list[str] = []
    rec_html_sha = matched.get("html_sha256")
    cur_html_sha = sha256_file(html_path)
    if not rec_html_sha:
        errors.append(f"BUILD_PROVENANCE_INCOMPLETE ({lang}): missing html_sha256 in dist/build-manifest.json. Re-run build_html.mjs.")
    elif cur_html_sha and rec_html_sha != cur_html_sha:
        errors.append(f"STALE_HTML_ARTIFACT ({lang}): {html_path.name} modified after build_html.mjs.")

    inputs = matched.get("inputs")
    required_keys_ok = (
        isinstance(inputs, dict)
        and bool(inputs.get("draft_sha256"))
        and ("manifest_sha256" in inputs)
        and isinstance(inputs.get("svg_hashes"), dict)
        and ("title" in inputs)
        and ("publish_date" in inputs)
    )
    if not required_keys_ok:
        errors.append(f"BUILD_PROVENANCE_INCOMPLETE ({lang}): missing complete build input fingerprints in dist/build-manifest.json. Re-run build_html.mjs.")
    else:
        draft_path = article_dir / f"draft.{lang}.md"
        cur_fp = compute_review_fingerprints(article_dir, lang, draft_path, include_manifest_svgs=False)
        if cur_fp.get("draft_sha256") != inputs.get("draft_sha256"):
            errors.append(
                f"STALE_HTML_BUILD_INPUTS ({lang}): draft.{lang}.md changed since dist HTML was compiled. Re-run build_html.mjs."
            )
        if cur_fp.get("manifest_sha256") != inputs.get("manifest_sha256"):
            errors.append(
                f"STALE_HTML_BUILD_MANIFEST ({lang}): assets/manifest.json changed since dist HTML was compiled. Re-run build_html.mjs."
            )
        if (cur_fp.get("svg_hashes") or {}) != inputs.get("svg_hashes"):
            errors.append(
                f"STALE_HTML_BUILD_SVG ({lang}): referenced SVG diagram(s) changed since dist HTML was compiled. Re-run build_html.mjs."
            )
        current_raster_hashes = cur_fp.get("raster_hashes") or {}
        if "raster_hashes" in inputs:
            if not isinstance(inputs.get("raster_hashes"), dict):
                errors.append(
                    f"BUILD_PROVENANCE_INCOMPLETE ({lang}): invalid raster_hashes in dist/build-manifest.json. Re-run build_html.mjs."
                )
            else:
                # MarkdownIt can resolve reference-style images and escaped captions that the
                # lightweight draft scanner misses. Recheck every file actually encoded.
                assets = matched.get("assets")
                if isinstance(assets, list):
                    root = article_dir.resolve()
                    current_raster_hashes = {}
                    for asset in assets:
                        name = str(asset.get("file", "")).replace("\\", "/")
                        if name.lower().endswith(".svg"):
                            continue
                        path = (root / name).resolve()
                        if not path.is_relative_to(root) or not path.is_file():
                            current_raster_hashes[name] = None
                        else:
                            current_raster_hashes[name] = sha256_file(path)
                if current_raster_hashes != inputs["raster_hashes"]:
                    errors.append(
                        f"STALE_HTML_BUILD_RASTER ({lang}): referenced raster image(s) changed since dist HTML was compiled. Re-run build_html.mjs."
                    )
        else:
            # Legacy build manifests (pre-raster_hashes) stay valid for SVG-only articles, but fail closed
            # when referenced raster images exist because their provenance cannot be verified.
            draft_text = draft_path.read_text(encoding="utf-8", errors="replace") if draft_path.is_file() else ""
            legacy_slots = resolve_referenced_assets(article_dir, lang, draft_text)
            compiled_photos = any(not str(asset.get("file", "")).lower().endswith(".svg")
                                  for asset in matched.get("assets", []) if isinstance(asset, dict))
            if compiled_photos or any(not slot.get("is_svg") for slot in legacy_slots):
                errors.append(
                    f"BUILD_PROVENANCE_INCOMPLETE ({lang}): legacy dist/build-manifest.json lacks raster_hashes for referenced raster images. Re-run build_html.mjs."
                )
        if isinstance(state, dict):
            draft_text = draft_path.read_text(encoding="utf-8") if draft_path.is_file() else ""
            cur_title = review_title(state, lang, draft_text)
            if cur_title != str(inputs.get("title")):
                errors.append(
                    f"STALE_HTML_BUILD_META ({lang}): state.json title changed since dist HTML was compiled. Re-run build_html.mjs."
                )
            cur_date = str(state.get("publish_date") or "")
            if cur_date != str(inputs.get("publish_date")):
                errors.append(
                    f"STALE_HTML_BUILD_META ({lang}): state.json publish_date changed since dist HTML was compiled. Re-run build_html.mjs."
                )
            st_metas = state.get("meta_descriptions") if isinstance(state.get("meta_descriptions"), dict) else {}
            cur_explicit_meta = str(st_metas.get(lang) or "").strip()
            rec_explicit_meta = str(inputs.get("explicit_meta_description") or "").strip()
            if cur_explicit_meta != rec_explicit_meta:
                errors.append(
                    f"STALE_HTML_BUILD_META ({lang}): state.json meta_descriptions changed since dist HTML was compiled. Re-run build_html.mjs."
                )
    return errors


def _atomic_write_json(path: Path, data: dict) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def apply_verification_state(state: dict, completed: bool) -> None:
    """Update only verification-owned state. The caller holds the article lock."""
    if completed:
        state["phase"] = "completed"
        state["verified_at"] = datetime.now().isoformat(timespec="seconds")
    elif state.get("phase") == "completed":
        state["phase"] = "initialized"
        state.pop("verified_at", None)


def _save_verification(state_path: Path, report_path: Path, result: dict) -> None:
    with (state_path.parent / ".article.lock").open("a+b") as fh:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415
            if fh.seek(0, os.SEEK_END) == 0:
                fh.write(b"0")
                fh.flush()
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl  # noqa: PLC0415
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            latest_state = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(latest_state, dict):
                raise ValueError("Invalid state.json")
            updated_state_written = False
            try:
                # Invalidate any old pass before committing state. Interrupted writes
                # must never let an incomplete verification authorize an export.
                if result["completed"]:
                    _atomic_write_json(report_path, {"all_passed": False, "completed": False, "reports": []})
                updated = latest_state.copy()
                apply_verification_state(updated, result["completed"])
                if updated != latest_state:
                    _atomic_write_json(state_path, updated)
                    updated_state_written = True
                _atomic_write_json(report_path, result)
            except OSError:
                # If the final report could not be published, undo the promotion.
                old_report = report_path.is_file()
                if latest_state.get("phase") == "completed" or updated_state_written or old_report:
                    apply_verification_state(latest_state, False)
                    if old_report:
                        latest_state["phase"] = "pending_verification"
                    _atomic_write_json(state_path, latest_state)
                raise
        finally:
            if os.name == "nt":
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _load_batch_link_rules(state: dict, slug: str, lang: str) -> tuple[set[str], set[str]]:
    cp_str = str(state.get("cluster_links_path") or "").strip()
    if not cp_str or not Path(cp_str).is_file():
        return set(), set()
    try:
        data = json.loads(Path(cp_str).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set(), set()
    allowed_out: set[str] = set()
    forbidden_out: set[str] = set()
    if isinstance(data, dict):
        if isinstance(data.get("allowed"), list):
            allowed_out.update(str(u).strip() for u in data["allowed"] if str(u).strip())
        if isinstance(data.get("allowed_by_lang"), dict) and isinstance(data["allowed_by_lang"].get(lang), list):
            allowed_out.update(str(u).strip() for u in data["allowed_by_lang"][lang] if str(u).strip())
        abs_map = data.get("allowed_by_slug")
        if isinstance(abs_map, dict):
            entry = abs_map.get(slug)
            if isinstance(entry, dict) and isinstance(entry.get(lang), list):
                allowed_out.update(str(u).strip() for u in entry[lang] if str(u).strip())
        forb_map = data.get("forbidden_by_slug")
        if isinstance(forb_map, dict):
            entry = forb_map.get(slug)
            if isinstance(entry, dict) and isinstance(entry.get(lang), list):
                forbidden_out.update(str(u).strip() for u in entry[lang] if str(u).strip())
    return allowed_out, forbidden_out


def audit_file(
    html_path: Path,
    profile: dict,
    lang: str = "zh",
    article_dir: Path | None = None,
    extra_allowed_links: set[str] | None = None,
    forbidden_links: set[str] | None = None,
    allow_any_links: bool = False,
    allow_unverified_first_party: bool = False,
    cms_python_dir: Path | None = None,
    cms_ts_sanitizer: Path | None = None,
    require_review_gate: bool = False,
    skip_review_gate: bool = False,
) -> dict:
    raw = html_path.read_text(encoding="utf-8")
    byte_len = len(raw.encode("utf-8"))
    html_sha256 = sha256_file(html_path)
    wrapper = profile["theme"]["container_class"]
    cms_cfg = profile["cms_constraints"]
    max_bytes = int(cms_cfg.get("max_html_bytes", 2 * 1024 * 1024))

    state_obj = None
    base = profile.get("site_url", "")
    if article_dir is not None:
        sp = article_dir / "state.json"
        if sp.is_file():
            state_obj = json.loads(sp.read_text(encoding="utf-8"))
        slug = (state_obj or {}).get("slug") or article_dir.name
        base = article_link_base(profile, slug, lang, ((state_obj or {}).get("expected_urls") or {}).get(lang))
    auditor = StaticAuditor(wrapper, site_url=base)
    auditor.feed(raw)
    auditor.close()

    errors: list[str] = []
    if not auditor.has_expected_wrapper:
        errors.append(f"Missing scoped outer container class '{wrapper}'")
    if auditor.h1_count != 1:
        errors.append(f"Expected exactly 1 <h1>, found {auditor.h1_count}")
    if not auditor.time_values:
        errors.append("Missing publish date <time datetime=...>")
    if auditor.forbidden_tags:
        errors.append(f"Forbidden tags found: {sorted(set(auditor.forbidden_tags))}")
    if auditor.forbidden_attrs:
        errors.append(f"Forbidden attributes found: {sorted(set(auditor.forbidden_attrs))}")
    if auditor.external_resources:
        errors.append(f"External resources loaded: {auditor.external_resources}")
    if cms_cfg.get("require_cover_image", True) and len(auditor.imgs) < 1:
        errors.append("At least 1 real <img> is required")
    for idx, img in enumerate(auditor.imgs):
        if not img["is_webp_b64"]:
            errors.append(f"Image #{idx+1} is not Base64 WebP ({img['src_prefix']})")
        if not img["alt"].strip():
            errors.append(f"Image #{idx+1} is missing non-empty alt text")
    broken_anchors = [a for a in auditor.anchors if a not in auditor.ids]
    if broken_anchors:
        errors.append(f"Broken in-page anchors: {broken_anchors}")

    if auditor.local_doc_links:
        errors.append(
            f"FORBIDDEN_LOCAL_DOC_LINKS: local/Markdown links must never ship to web HTML: {sorted(set(auditor.local_doc_links))}"
        )

    warnings: list[str] = []
    if auditor.h1_texts:
        zh_warn = int(cms_cfg.get("zh_title_warn_chars", 30))
        zh_max = int(cms_cfg.get("zh_title_max_chars", 36))
        title_suffix = str(cms_cfg.get("title_suffix") or "")
        title_suffix_chars = int(cms_cfg.get("title_suffix_chars", 0))
        t_errs, t_warns = audit_zh_title_length(
            auditor.h1_texts[0],
            lang,
            warn_chars=zh_warn,
            max_chars=zh_max,
            title_suffix=title_suffix,
            title_suffix_chars=title_suffix_chars,
        )
        errors.extend(t_errs)
        warnings.extend(t_warns)

    meta_desc = auditor.meta_description
    if not meta_desc and article_dir is not None:
        bm_path = article_dir / "dist" / "build-manifest.json"
        if bm_path.is_file():
            try:
                bm = json.loads(bm_path.read_text(encoding="utf-8"))
                for item in bm.get("outputs") or []:
                    if isinstance(item, dict) and item.get("lang") == lang and str(item.get("meta_description") or "").strip():
                        meta_desc = str(item["meta_description"]).strip()
                        break
            except (OSError, json.JSONDecodeError):
                pass
    warnings.extend(audit_meta_description(meta_desc, auditor.h1_texts[0] if auditor.h1_texts else "", lang=lang))

    if forbidden_links:
        forbidden_keys = {publish_url_key(u) for u in forbidden_links}
        hit_forbidden = sorted({u for u in auditor.external_links if publish_url_key(u) in forbidden_keys})
        if hit_forbidden:
            errors.append(f"Forbidden future-dated sibling URL(s) (staggered_dag): {hit_forbidden}")

    link_errors, link_warnings, _ = audit_links(
        auditor.external_links,
        profile,
        extra_allowed_links=extra_allowed_links,
        allow_any_links=allow_any_links,
        allow_unverified_first_party=allow_unverified_first_party,
        rendered_links=auditor.external_links,
    )
    errors.extend(link_errors)
    warnings.extend(link_warnings)

    if auditor.tables > auditor.table_wraps:
        errors.append(f"Unwrapped tables detected ({auditor.tables} tables vs {auditor.table_wraps} wrappers)")

    # Bilingual URL routing isolation check if configured in profile
    lang_rule = (profile.get("lang_url_rules") or {}).get(lang)
    primary_host = (urlparse(profile.get("site_url") or "").hostname or "").lower()
    if lang_rule:
        req_prefix = lang_rule.get("require_path_prefix") or ""
        forbid_prefix = lang_rule.get("forbid_path_prefix") or ""
        exempt = set(lang_rule.get("exempt_hosts") or [])
        for u in sorted(set(auditor.external_links)):
            parsed = urlparse(u)
            host = (parsed.hostname or "").lower()
            if not host or host in exempt:
                continue
            if primary_host and host != primary_host and not host.endswith("." + primary_host):
                continue
            path = parsed.path or "/"
            if req_prefix and not path.startswith(req_prefix):
                errors.append(f"Bilingual URL isolation ({lang}): '{u}' must start with '{req_prefix}'")
            if forbid_prefix and path.startswith(forbid_prefix):
                errors.append(f"Bilingual URL isolation ({lang}): '{u}' must NOT start with '{forbid_prefix}'")

    defensive_status = "skipped"
    copy_checker_sha256 = None
    review_gate: dict = {"status": "skipped"}
    if article_dir is not None:
        if not skip_review_gate:
            errors.extend(audit_build_provenance(article_dir, html_path, lang, state=state_obj))
        rg_errors, rg_warnings, review_gate = audit_review_gate(
            article_dir,
            lang,
            require_review_gate=require_review_gate,
            skip_review_gate=skip_review_gate,
        )
        errors.extend(rg_errors)
        warnings.extend(rg_warnings)
        if require_review_gate or review_gate["status"] == "passed":
            copy_errors, copy_warnings, result = audit_copy(
                article_dir / f"draft.{lang}.md", article_dir.parent.parent
            )
            defensive_status = result["status"]
            if result["passed"]:
                try:
                    copy_checker_sha256 = sha256_file(Path(result["source"]))
                except OSError:
                    copy_checker_sha256 = None
                if not copy_checker_sha256:
                    errors.append("Could not verify the copy checker file. Re-run verification.")
            errors.extend(copy_errors)
            warnings.extend(copy_warnings)

    css_blob = "\n".join(auditor.styles)
    if CSS_FORBIDDEN.search(css_blob):
        errors.append("CSS contains forbidden directive (@import, http(s)://, expression, attr(), image-set(), etc.)")
    if byte_len > max_bytes:
        errors.append(f"HTML exceeds {max_bytes} byte limit ({byte_len} bytes)")

    cms_result: dict = {"cms": f"profile-contract:{profile['id']}", "valid": len(errors) == 0}
    if cms_python_dir and (cms_python_dir / "content_document.py").is_file():
        cms_result = run_python_cms_hook(raw, cms_python_dir)
        if cms_result.get("valid") is not True:
            errors.append(f"External Python CMS check failed: {cms_result}")
    elif cms_ts_sanitizer and cms_ts_sanitizer.is_file():
        cms_result = run_ts_cms_hook(html_path, cms_ts_sanitizer)
        if cms_result.get("valid") is not True:
            errors.append(f"External TS sanitizer check failed: {cms_result}")

    return {
        "file": str(html_path),
        "lang": lang,
        "html_sha256": html_sha256,
        "output_format": profile.get("output_format", "self_contained_html"),
        "bytes": byte_len,
        "max_bytes": max_bytes,
        "mib": round(byte_len / (1024 * 1024), 3),
        "image_count": len(auditor.imgs),
        "table_count": auditor.tables,
        "anchor_count": len(auditor.anchors),
        "external_link_count": len(auditor.external_links),
        "meta_description": meta_desc,
        "review_gate": review_gate,
        "defensive_copy": defensive_status,
        "copy_checker_sha256": copy_checker_sha256,
        "cms_check": cms_result,
        "passed": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify compiled GEO outputs against active Site Profile contracts.")
    parser.add_argument("--article-dir", required=True)
    parser.add_argument("--profile-path", default="", help="Optional explicit profile.json path")
    parser.add_argument("--allow-any-links", action="store_true", help="Allow third-party external URLs outside profile.verified_links (same-domain links still enforced unless --allow-unverified-first-party)")
    parser.add_argument("--allow-unverified-first-party", action="store_true", help="Explicitly allow unverified same-domain URLs when allow_any_links is active")
    parser.add_argument("--cms-python-dir", default="", help="Optional local CMS directory containing content_document.py")
    parser.add_argument("--cms-ts-sanitizer", default="", help="Optional local TS sanitizer exporting sanitizeArticleHtml")
    review = parser.add_mutually_exclusive_group()
    review.add_argument("--review-status", action="store_true",
                        help="Read current review and missing image status per language, without building or updating files")
    review.add_argument("--require-review-gate", action="store_true", help="Fail if reviews/score-history.json is absent")
    review.add_argument("--skip-review-gate", action="store_true", help="Preview HTML without review. Cannot complete verification.")
    parser.add_argument("--no-update-state", action="store_true", help="Leave state.json unchanged")
    args = parser.parse_args()

    article_dir = Path(args.article_dir).expanduser().resolve()
    workspace = article_dir.parent.parent
    state_path = article_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    pid = state.get("profile_id") or state.get("site")
    explicit_pp = Path(args.profile_path) if args.profile_path else (
        Path(state["profile_path"]) if state.get("profile_path") and Path(state["profile_path"]).is_file() else None
    )
    profile = load_profile(pid, workspace=workspace, profile_path=explicit_pp)
    slug = state["slug"]
    langs = state.get("languages") or profile["languages"]

    if args.review_status:
        statuses = {lang: review_status(article_dir, lang) for lang in langs}
        print(json.dumps({"slug": slug, "reviews": statuses}, ensure_ascii=False, indent=2))
        return 0 if statuses and all(s["status"] == "passed" for s in statuses.values()) else 1

    local_hooks = resolve_site_local_hooks(workspace, profile["id"])
    py_dir_str = args.cms_python_dir.strip() or local_hooks.get("cms_python_dir", "")
    ts_san_str = args.cms_ts_sanitizer.strip() or local_hooks.get("cms_ts_sanitizer", "")
    py_dir = Path(py_dir_str).expanduser().resolve() if py_dir_str else None
    ts_san = Path(ts_san_str).expanduser().resolve() if ts_san_str else None

    reports = []
    all_ok = True
    for lang in langs:
        html_path = article_dir / "dist" / f"{slug}-{lang}.html"
        if not html_path.is_file():
            reports.append({"file": str(html_path), "lang": lang, "passed": False,
                            "copy_checker_sha256": None, "errors": ["Output HTML file missing"]})
            all_ok = False
            continue
        batch_allowed, batch_forbidden = _load_batch_link_rules(state, slug, lang)
        rep = audit_file(
            html_path,
            profile,
            lang=lang,
            article_dir=article_dir,
            extra_allowed_links=batch_allowed,
            forbidden_links=batch_forbidden,
            allow_any_links=args.allow_any_links,
            allow_unverified_first_party=args.allow_unverified_first_party,
            cms_python_dir=py_dir,
            cms_ts_sanitizer=ts_san,
            require_review_gate=args.require_review_gate,
            skip_review_gate=args.skip_review_gate,
        )
        reports.append(rep)
        if not rep["passed"]:
            all_ok = False

    completed = all_ok and bool(reports) and all(
        r["review_gate"]["status"] == "passed" and r["defensive_copy"] == "passed" for r in reports
    )
    out = {"site": profile["id"], "output_format": profile["output_format"], "slug": slug,
           "all_passed": all_ok, "completed": completed, "reports": reports}
    report_path = article_dir / "dist" / "verify-report.json"
    try:
        report_path.parent.mkdir(exist_ok=True)
        # A previous --no-update-state pass can authorize export even while the
        # article is initialized. Lock its replacement so a failed write can revoke it.
        if not args.no_update_state and (completed or state.get("phase") == "completed" or report_path.is_file()):
            _save_verification(state_path, report_path, out)
        else:
            _atomic_write_json(report_path, out)
    except (OSError, ValueError) as exc:
        detail = getattr(exc, "strerror", None) or str(exc)
        error = (f"Could not save verify-report.json or lock and update state.json ({detail}). "
                 "Check write access and run verification on the workspace's local filesystem.")
        print(f"ERROR: {error}", file=sys.stderr)
        out.update(all_passed=False, completed=False, error=error)
        for report in reports:
            report["passed"] = False
            report["errors"].append(error)
        try:
            _atomic_write_json(report_path, out)
        except OSError:
            print("ERROR: Could not save the failed verification to verify-report.json.", file=sys.stderr)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
