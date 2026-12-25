#!/usr/bin/env python3
"""Focused tests for export_publish_bundle completeness, dependency ordering, and manifest groups."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "geo-article-factory" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from pre_review_lint import lint_language  # noqa: E402
import export_publish_bundle as epb  # noqa: E402
from audit_helpers import sha256_file  # noqa: E402


class BundlePlanTest(unittest.TestCase):
    site = "bundleco"

    def _make_profile(self, ws: Path, languages: list[str], site: str | None = None) -> str:
        site = site or self.site
        pdir = ws / "profiles" / site
        pdir.mkdir(parents=True, exist_ok=True)
        templates = {
            "zh": f"https://{site}.example/zh/guides/{{slug}}/",
            "en": f"https://{site}.example/guides/{{slug}}/",
        }
        (pdir / "profile.json").write_text(
            json.dumps({
                "id": site,
                "name": site,
                "site_url": f"https://{site}.example/",
                "languages": languages,
                "article_url_template": {lang: templates[lang] for lang in languages},
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return site

    def _make_article(
        self,
        ws: Path,
        slug: str,
        date: str,
        languages: list[str] | None = None,
        *,
        site: str | None = None,
        html_by_lang: dict[str, str] | None = None,
        build_langs: list[str] | None = None,
        dir_name: str | None = None,
        state_extra: dict | None = None,
    ) -> Path:
        site = site or self.site
        languages = languages or ["zh"]
        build_langs = languages if build_langs is None else build_langs
        adir = ws / "articles" / (dir_name or slug)
        (adir / "dist").mkdir(parents=True, exist_ok=True)
        state = {
            "schema_version": 2,
            "slug": slug,
            "site": site,
            "profile_id": site,
            "languages": languages,
            "publish_date": date,
            "titles": {lang: f"Title {slug} {lang}" for lang in languages},
        }
        if state_extra:
            state.update(state_extra)
        (adir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for lang in build_langs:
            (adir / f"draft.{lang}.md").write_text(f"# {slug}\n", encoding="utf-8")
            html = (html_by_lang or {}).get(
                lang,
                f"<!doctype html><html><head><title>{slug}-{lang}</title></head><body><h1>{slug}</h1></body></html>",
            )
            (adir / "dist" / f"{slug}-{lang}.html").write_text(html, encoding="utf-8")
        return adir

    def test_missing_declared_language_and_missing_dist_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh", "en"])
            self._make_article(ws, "bilingual", "2026-12-01", ["zh", "en"], build_langs=["zh"])
            with self.assertRaises(ValueError) as ctx:
                epb.export_bundle(ws, ws / "out", allow_unverified=True)
            msg = str(ctx.exception)
            self.assertIn("INCOMPLETE_DIST", msg)
            self.assertIn("en", msg)

            # Explicitly selected slug with no dist at all must also fail closed.
            self._make_article(ws, "unbuilt", "2026-12-02", ["zh"], build_langs=[])
            with self.assertRaises(ValueError) as ctx2:
                epb.export_bundle(ws, ws / "out2", slug_filter={"unbuilt"}, allow_unverified=True)
            self.assertIn("MISSING_DIST", str(ctx2.exception))

    def test_missing_requested_slug_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            self._make_article(ws, "present", "2026-12-01")
            with self.assertRaises(ValueError) as ctx:
                epb.export_bundle(ws, ws / "out", slug_filter={"present", "ghost"}, allow_unverified=True)
            msg = str(ctx.exception)
            self.assertIn("MISSING_REQUESTED_SLUG", msg)
            self.assertIn("ghost", msg)

    def test_successful_order_manifest_groups_and_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh", "en"])
            self._make_article(ws, "b-other", "2026-12-01", ["zh"])
            z_parent = "https://bundleco.example/zh/guides/z-parent/"
            self._make_article(ws, "z-parent", "2026-12-02", ["zh", "en"])
            self._make_article(
                ws, "a-child", "2026-12-02", ["zh"],
                html_by_lang={"zh": f'<html><body><a href="{z_parent}">parent</a></body></html>'},
            )
            dest = ws / "bundle-out"
            result = epb.export_bundle(ws, dest, allow_unverified=True)
            manifest = json.loads((dest / "publish-manifest.json").read_text(encoding="utf-8"))

            # Date ascending, same-date dependency z-parent precedes dependents even though slug sorts later.
            self.assertEqual(
                [(a["slug"], a["lang"]) for a in manifest["articles"]],
                [("b-other", "zh"), ("z-parent", "zh"), ("z-parent", "en"), ("a-child", "zh")],
            )
            self.assertEqual(
                manifest["publish_groups"],
                [
                    {"site_id": self.site, "slug": "b-other", "publish_date": "2026-12-01", "languages": ["zh"]},
                    {"site_id": self.site, "slug": "z-parent", "publish_date": "2026-12-02", "languages": ["zh", "en"]},
                    {"site_id": self.site, "slug": "a-child", "publish_date": "2026-12-02", "languages": ["zh"]},
                ],
            )
            self.assertEqual(result["count"], 4)
            self.assertEqual(manifest["article_count"], 4)
            for article in manifest["articles"]:
                copied = dest / article["html_file"]
                self.assertTrue(copied.is_file())
                self.assertEqual(article["html_sha256"], sha256_file(copied))

    def test_dependency_date_conflict_and_cycle_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            dep_url = "https://bundleco.example/zh/guides/later-dep/"
            self._make_article(ws, "later-dep", "2026-12-03", ["zh"])
            self._make_article(
                ws, "early-source", "2026-12-01", ["zh"],
                html_by_lang={"zh": f'<html><body><a href="{dep_url}">later</a></body></html>'},
            )
            with self.assertRaises(ValueError) as ctx:
                epb.export_bundle(ws, ws / "out", allow_unverified=True)
            msg = str(ctx.exception)
            self.assertIn("DEPENDENCY_DATE_CONFLICT", msg)
            self.assertIn("early-source", msg)
            self.assertIn("later-dep", msg)

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            a_url = "https://bundleco.example/zh/guides/cycle-a/"
            b_url = "https://bundleco.example/zh/guides/cycle-b/"
            self._make_article(
                ws, "cycle-a", "2026-12-02", ["zh"],
                html_by_lang={"zh": f'<html><body><a href="{b_url}">b</a></body></html>'},
            )
            self._make_article(
                ws, "cycle-b", "2026-12-02", ["zh"],
                html_by_lang={"zh": f'<html><body><a href="{a_url}">a</a></body></html>'},
            )
            with self.assertRaises(ValueError) as ctx:
                epb.export_bundle(ws, ws / "out", allow_unverified=True)
            msg = str(ctx.exception)
            self.assertIn("DEPENDENCY_CYCLE", msg)
            self.assertIn("cycle-a", msg)
            self.assertIn("cycle-b", msg)

    def test_same_batch_link_outside_selection_requires_live_target_or_inclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            target_url = "https://bundleco.example/zh/guides/sibling/"
            cluster = ws / "cluster-links.json"
            cluster.write_text(json.dumps({
                "batch_id": "batch-1",
                "site_id": self.site,
                "articles": [
                    {"slug": "source", "date": "2026-12-01", "urls": {"zh": "https://bundleco.example/zh/guides/source/"}},
                    {"slug": "sibling", "date": "2026-12-01", "urls": {"zh": target_url}},
                    {"slug": "recommended-only", "date": "2026-12-01", "urls": {"zh": "https://bundleco.example/zh/guides/recommended-only/"}},
                ],
                "recommended_by_slug": {
                    "source": {"zh": [target_url, "https://bundleco.example/zh/guides/recommended-only/"]},
                },
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            self._make_article(
                ws, "source", "2026-12-01", ["zh"],
                html_by_lang={"zh": f'<html><body><a href="{target_url}">sibling</a></body></html>'},
                state_extra={"cluster_links_path": str(cluster)},
            )
            self._make_article(ws, "sibling", "2026-12-01", ["zh"], build_langs=[])

            with self.assertRaises(ValueError) as ctx:
                epb.export_bundle(ws, ws / "out", slug_filter={"source"}, allow_unverified=True)
            self.assertIn("UNCONFIRMED_LIVE_TARGET", str(ctx.exception))
            self.assertIn("sibling", str(ctx.exception))

            # Confirm local publication state + matching live URL -> target outside selection is allowed.
            sibling_state = ws / "articles" / "sibling" / "state.json"
            st = json.loads(sibling_state.read_text(encoding="utf-8"))
            st["publish"] = {"status": "published", "live_urls": {"zh": target_url}}
            sibling_state.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
            result = epb.export_bundle(ws, ws / "out-ok", slug_filter={"source"}, allow_unverified=True)
            manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
            self.assertEqual([a["slug"] for a in manifest["articles"]], ["source"])

            # Recommendations alone are not required dependencies: remove the actual link and it works
            # even though sibling is unpublished again.
            st.pop("publish", None)
            sibling_state.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
            source_html = ws / "articles" / "source" / "dist" / "source-zh.html"
            source_html.write_text("<html><body>plain mention only</body></html>", encoding="utf-8")
            result2 = epb.export_bundle(ws, ws / "out-rec", slug_filter={"source"}, allow_unverified=True)
            self.assertEqual(result2["count"], 1)

    def test_weekly_cluster_mutual_links_share_same_day_publish_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            cluster_path = ws / "weekly-cluster.json"
            slugs = ["weekly-pillar", "weekly-child-1", "weekly-child-2", "weekly-child-3", "weekly-child-4"]
            urls = {slug: f"https://bundleco.example/zh/guides/{slug}/" for slug in slugs}
            required = {
                "weekly-pillar": {"zh": [urls[slug] for slug in slugs[1:]]},
                **{slug: {"zh": [urls["weekly-pillar"]]} for slug in slugs[1:]},
            }
            cluster_path.write_text(json.dumps({
                "batch_id": "weekly-2026-12-22",
                "site_id": self.site,
                "cluster_type": "weekly-5",
                "cluster_link_strategy": "hub_and_spoke",
                "link_mode": "same_day_mesh",
                "required_by_slug": required,
                "articles": [{"slug": slug, "date": "2026-12-22", "urls": {"zh": urls[slug]}} for slug in slugs],
            }, ensure_ascii=False), encoding="utf-8")
            for index, slug in enumerate(slugs):
                role = "pillar" if index == 0 else "child"
                targets = slugs[1:] if role == "pillar" else ["weekly-pillar"]
                links = " ".join(f'<a href="{urls[target]}">{target}</a>' for target in targets)
                self._make_article(
                    ws, slug, "2026-12-22", ["zh"],
                    html_by_lang={"zh": f"<html><body><h1>{slug}</h1>{links}</body></html>"},
                    state_extra={
                        "cluster_links_path": str(cluster_path),
                        "cluster_type": "weekly-5",
                        "cluster_id": "weekly-2026-12-22",
                        "cluster_role": role,
                    },
                )
            result = epb.export_bundle(ws, ws / "out", slug_filter=set(slugs), allow_unverified=True)
            self.assertEqual(result["count"], 5)
            self.assertEqual([group["slug"] for group in result["publish_groups"]], slugs)

    def test_cross_batch_target_and_stale_cluster_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh", "en"])
            url = "https://bundleco.example/zh/guides/parent/"
            source = self._make_article(ws, "child", "2026-12-02", ["zh"],
                                        html_by_lang={"zh": f'<a href="{url}">parent</a>'})
            parent = self._make_article(ws, "parent", "2026-12-01", ["zh"])
            with self.assertRaisesRegex(ValueError, "UNCONFIRMED_LIVE_TARGET"):
                epb.export_bundle(ws, ws / "out", slug_filter={"child"}, allow_unverified=True)
            cluster = ws / "cluster.json"
            cluster.write_text(json.dumps({"articles": [{"slug": "parent", "urls": {"zh": url}}]}), encoding="utf-8")
            for folder, changes in [(source, {"cluster_links_path": str(cluster)}),
                                    (parent, {"expected_urls": {"zh": url + "new/"}})]:
                path = folder / "state.json"
                path.write_text(json.dumps({**json.loads(path.read_bytes()), **changes}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "MISSING_LINK_TARGET"):
                epb.export_bundle(ws, ws / "out", allow_unverified=True)
            parent.rename(parent.with_name("other-directory"))
            with self.assertRaisesRegex(ValueError, "directory does not match"):
                epb.export_bundle(ws, ws / "out", allow_unverified=True)

    def test_required_links_need_real_anchors_in_draft_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            base = "https://bundleco.example/view?slug="
            cluster = ws / "links.json"
            cluster.write_text(json.dumps({"required_by_slug": {"second": {"zh": [base + "first"]}}}), encoding="utf-8")
            profile = epb.load_profile(self.site, workspace=ws)
            article = self._make_article(ws, "second", "2026-12-02", ["zh"],
                                         state_extra={"cluster_links_path": str(cluster)})
            draft = article / "draft.zh.md"
            def check(text):
                draft.write_text(text, encoding="utf-8")
                return lint_language(article, profile, "second", "zh", str(cluster), skip_defensive_copy=True,
                                     expected_url=base + "second")["errors"]
            self.assertIn("Missing required", str(check(base + "first")))
            self.assertEqual(check("[First](?slug=first)"), [])
            from verify_html import audit_file
            probe = ws / "probe.html"
            probe.write_text('<a href="?slug=first">first</a>', encoding="utf-8")
            profile["article_url_template"] = {"zh": base + "{slug}"}
            rep = audit_file(probe, profile, article_dir=article, forbidden_links={base + "first"},
                             skip_review_gate=True)
            self.assertIn("Forbidden future-dated", str(rep["errors"]))
            with self.assertRaisesRegex(ValueError, "MISSING_REQUIRED_LINK"):
                epb.export_bundle(ws, ws / "out", allow_unverified=True)

    def test_query_string_is_part_of_target_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            for slug in ("first", "second"):
                self._make_article(ws, slug, "2026-12-01", ["zh"],
                                   state_extra={"expected_urls": {"zh": f"https://bundleco.example/view?slug={slug}"}})
            html = ws / "articles/first/dist/first-zh.html"
            html.write_text('<a href="/view?utm_source=x&amp;slug=second">second</a>', encoding="utf-8")
            result = epb.export_bundle(ws, ws / "out", allow_unverified=True)
            self.assertEqual([g["slug"] for g in result["publish_groups"]], ["second", "first"])

    def test_single_language_workspace_draft_ignored_and_duplicates_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            self._make_article(ws, "single-zh", "2026-12-04", ["zh"])
            # Workspace-wide unrelated draft with no dist HTML is ignored.
            self._make_article(ws, "unrelated-draft", "2026-12-05", ["zh"], build_langs=[])
            result = epb.export_bundle(ws, ws / "out", allow_unverified=True)
            manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
            self.assertEqual([(a["slug"], a["lang"]) for a in manifest["articles"]], [("single-zh", "zh")])
            self.assertEqual(manifest["publish_groups"][0]["languages"], ["zh"])

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh"])
            self._make_article(ws, "dup-slug", "2026-12-04", ["zh"], dir_name="dup-a")
            self._make_article(ws, "dup-slug", "2026-12-04", ["zh"], dir_name="dup-b")
            with self.assertRaises(ValueError) as ctx:
                epb.export_bundle(ws, ws / "out", allow_unverified=True)
            msg = str(ctx.exception)
            self.assertIn("DUPLICATE", msg)
            self.assertTrue("DUPLICATE_ARTICLE_LANG_PAIR" in msg or "DUPLICATE_OUTPUT_NAME" in msg)

    def test_only_actual_same_site_same_lang_anchor_links_create_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            self._make_profile(ws, ["zh", "en"])
            target_zh = "https://bundleco.example/zh/guides/target/"
            target_en = "https://bundleco.example/guides/target/"
            # Target is dated later; if raw-text/cross-language links falsely counted, export would conflict.
            self._make_article(ws, "target", "2026-12-05", ["zh", "en"])
            self._make_article(
                ws, "early", "2026-12-01", ["zh"],
                html_by_lang={"zh": (
                    f'<html><body><!-- <a href="{target_zh}">comment</a> -->'
                    f'<p>{target_zh}</p>'
                    f'<a href="{target_en}">wrong language</a></body></html>'
                )},
            )
            result = epb.export_bundle(ws, ws / "out", allow_unverified=True)
            manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
            self.assertEqual(
                [g["slug"] for g in manifest["publish_groups"]],
                ["early", "target"],
            )


if __name__ == "__main__":
    unittest.main()
