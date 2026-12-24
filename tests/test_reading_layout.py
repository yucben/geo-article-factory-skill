"""Exercise the profile and standalone Markdown converters through their CLI."""
import base64
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "geo-article-factory" / "scripts"
GUIDE = """# Lamp guide

> [!SUMMARY]
> Compare lamps by brightness.

> [!HERO-CTA]
> Check stock.
> - [Find a store](https://lamp.example/stores)

![Desk lamp](lamp.svg "A bedside lamp.")

## Measure

Check the desk.

![Bulb diagram](lamp.svg "The socket size.")

Read the label.

## Compare

| Model | Lumens |
| --- | ---: |
| Amber | 480 |

## Choose

Match the bulb.

> [!CTA]
> - [View lamps](https://lamp.example/catalog)
"""


class Article(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.classes = set()
        self.text = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        self.classes.update(attrs.get("class", "").split())

    def handle_data(self, data):
        if data.strip():
            self.text.append(data.strip())

    def values(self, tag, key):
        return [attrs.get(key) for name, attrs in self.tags if name == tag]


class ReadingLayoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        (self.workspace / "lamp.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="40">'
            '<circle cx="40" cy="20" r="12"/></svg>', encoding="utf-8",
        )

    def run_cli(self, script, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / script), *args], cwd=self.workspace,
            capture_output=True, text=True, encoding="utf-8",
        )

    def cli(self, script, *args):
        result = self.run_cli(script, *args)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def convert(self, markdown, *args):
        (self.workspace / "guide.md").write_text(markdown, encoding="utf-8")
        report = self.cli("convert_md_to_html.py", "--md", "guide.md", *args)
        self.assertTrue(report["passed"], report)
        return Article(Path(report["output_html"]).read_text(encoding="utf-8"))

    def init_profile(self, *args):
        info = self.cli(
            "init_profile.py", "--id", "lamp", "--name", "Lamp", "--languages", "en", "--geo-audience", "b",
            "--theme-preset", "warm-editorial", *args,
        )
        return Path(info["profile_path"])

    def assert_layout(self, article, layout, width):
        self.assertIn(f"gf-{layout}", article.classes)
        self.assertEqual("gf-sidebar" in article.classes, layout == "sidebar-toc")
        widths = re.findall(r"\.gf-inner\s*\{[^}]*max-width:\s*(\d+)px", " ".join(article.text))
        self.assertEqual(widths, [str(width)])

    def test_new_profile_and_direct_conversion_default_to_sidebar(self):
        theme = json.loads(self.init_profile().read_text(encoding="utf-8"))["theme"]
        self.assertEqual((theme["layout"], theme["max_width_px"]), ("sidebar-toc", 1120))
        self.assert_layout(self.convert(GUIDE, "--theme", "warm-editorial"), "sidebar-toc", 1120)

    def test_sidebar_override_preserves_existing_single_column_profile(self):
        path = self.init_profile("--layout", "single-column")
        profile = json.loads(path.read_text(encoding="utf-8"))
        profile["theme"]["max_width_px"] = 820
        path.write_text(json.dumps(profile), encoding="utf-8")
        original = path.read_bytes()
        self.assert_layout(self.convert(GUIDE, "--site", "lamp"), "single-column", 820)
        override = self.convert(GUIDE, "--site", "lamp", "--layout", "sidebar-toc")
        self.assert_layout(override, "sidebar-toc", 1120)
        self.assertEqual(path.read_bytes(), original)

    def test_adaptive_profile_survives_conversion(self):
        path = self.init_profile("--layout", "adaptive")
        theme = json.loads(path.read_text(encoding="utf-8"))["theme"]
        self.assertEqual(theme["layout"], "adaptive")
        self.assertGreaterEqual(theme["max_width_px"], 1120)
        article = self.convert(GUIDE, "--site", "lamp")
        self.assertIn("gf-adaptive", article.classes)
        self.assertEqual(article.text.count("View lamps"), 1)
        self.assertIn("https://lamp.example/catalog", article.values("a", "href"))

    def test_adaptive_reading_order_and_semantics(self):
        # Exercise both sides of the transition from the photo to the wider diagram.
        (self.workspace / "lamp.png").write_bytes(base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        ))
        guide = GUIDE.replace("lamp.svg", "lamp.png", 1) + "> Send a photo.\n"
        guide = guide.replace("> [!CTA]", "> [!CTA]\n> ### Get advice")
        article = self.convert(guide, "--layout", "adaptive")
        self.assertIn("gf-adaptive", article.classes)
        self.assertIn("gf-sidebar", article.classes)
        tags = [name for name, _ in article.tags]
        self.assertNotIn("script", tags)
        self.assertLess(tags.index("nav"), tags.index("h2"))
        headings = article.values("h2", "id")
        self.assertEqual(len(headings), 3)
        self.assertEqual(len(set(headings)), 3)
        links = article.values("a", "href")
        self.assertIn("https://lamp.example/stores", links)
        self.assertIn("https://lamp.example/catalog", links)
        self.assertEqual([s for s in links if s.startswith("#")], [f"#{h}" for h in headings])
        self.assertEqual(article.values("th", "scope"), ["col", "col"])
        self.assertEqual(article.values("img", "alt"), ["Desk lamp", "Bulb diagram"])
        self.assertTrue(all(src.startswith("data:image/webp;base64,") for src in article.values("img", "src")))
        self.assertEqual(tags.count("figcaption"), 2)
        expected = [
            "Compare lamps by brightness.", "Check stock.", "Find a store", "A bedside lamp.",
            "Check the desk.", "The socket size.", "Read the label.", "Model", "Lumens", "Amber", "480",
            "Match the bulb.", "Get advice", "View lamps", "Send a photo.",
        ]
        self.assertEqual([s for s in article.text if s in expected], expected)

    def test_cta_keeps_references_and_fenced_examples_across_buttons(self):
        article = self.convert("""# Lamp options

> [!CTA]
> [sheet]: https://example.com/specs
>
> - [Buy](https://example.com/buy)
>
> Read [specs][sheet].
>
> ```md
> [Demo](https://example.com/demo)
> ```
""", "--layout", "adaptive")
        self.assertEqual(article.values("a", "href"), ["https://example.com/buy", "https://example.com/specs"])
        self.assertIn("gf-cta-btn", (article.values("a", "class")[0] or "").split())
        self.assertIn("code", [name for name, _ in article.tags])
        self.assertEqual(article.text[-5:], ["Buy", "Read", "specs", ".", "[Demo](https://example.com/demo)"])

    def test_hero_cta_rejects_external_images_before_writing_html(self):
        # Include a real body image so the cover requirement cannot mask the CTA error.
        guide = GUIDE.replace("> Check stock.", "> ![test](https://example.com/demo.jpg)")
        (self.workspace / "guide.md").write_text(guide, encoding="utf-8")
        result = self.run_cli("convert_md_to_html.py", "--md", "guide.md", "--layout", "adaptive")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.workspace / "guide.html").exists())
        self.assertIn("CTA", result.stderr)
        self.assertIn("image", result.stderr.lower())

    def test_legacy_layout_choices(self):
        for layout in ("single-column", "sidebar-toc"):
            with self.subTest(layout=layout):
                article = self.convert(GUIDE, "--layout", layout)
                self.assertEqual("gf-sidebar" in article.classes, layout == "sidebar-toc")
                self.assertNotIn("gf-adaptive", article.classes)
                self.assertEqual(article.text.count("View lamps"), 1)
