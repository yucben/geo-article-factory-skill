#!/usr/bin/env python3
"""Isolate a real GEO workbench and collect browser and file evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[4]
FACTORY = ROOT / "skills/geo-article-factory"
SERVER = ROOT / "skills/geo-workbench/scripts/workbench.py"
UI = SERVER.with_name("workbench_ui").resolve()
SITE = "river-studio"
SLUG = "window-light"
ARTICLE = Path("articles") / SLUG
API = f"/api/articles/{SLUG}"
TITLE = {"zh": "窗边静物怎么布光？", "en": "How to light a still life by a window"}
BRIEF = "从桌面斜上方拍摄，保留左侧窗框和杯子右侧的投影。"
OWNER = ".geo-verify-owner"
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def encode(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def seed(ws, log):
    kb = ws / "studio.md"
    kb.write_text("# 溪岸摄影室\n静物练习用侧窗光、白瓷杯和白色反光板。\n", encoding="utf-8")
    scripts = FACTORY / "scripts"

    def run(*cmd):
        subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=60)

    run(sys.executable, scripts / "init_profile.py", "--workspace", ws,
        "--id", SITE, "--name", "溪岸摄影室", "--site-url", "https://studio.example/",
        "--languages", "zh,en", "--geo-audience", "c", "--kb", kb)
    run(sys.executable, scripts / "init_article.py", "--workspace", ws,
        "--site", SITE, "--slug", SLUG, "--title", TITLE["zh"], "--en-title", TITLE["en"],
        "--date", "today", "--purpose", "演示侧窗光的方向和反光板的摆位。", "--kb", kb)
    article = ws / ARTICLE
    images = [
        {"id": "window", "file": "window.webp", "role": "cover", "source": "real_photo",
         "placement": "开篇", "shooting_brief": BRIEF, "alt_zh": "窗边的白瓷杯",
         "caption_zh": "光从左侧窗户照进来。", "alt_en": "White cup near the window",
         "caption_en": "Light enters from the left."},
        {"id": "bounce", "file": "bounce.webp", "role": "body", "source": "real_photo",
         "placement": "补光步骤", "alt_zh": "白色反光板立在杯子右侧",
         "caption_zh": "让白板靠近杯子，观察杯把的阴影。",
         "alt_en": "White reflector to the right of the cup",
         "caption_en": "Move the card closer and watch the shadow on the handle."},
    ]
    (article / "assets/manifest.json").write_text(encode({"images": images}), encoding="utf-8")
    drafts = {
        "zh": ("把白瓷杯放在窗边，让窗户位于杯子左侧。转动杯子，直到杯把的影子落在桌面上。",
               "用白板补光", "在右侧竖起一块白板。固定相机，前后移动白板，对比杯把内侧的亮度。"),
        "en": ("Place the cup with the window on its left. Turn the handle until its shadow falls on the table.",
               "Fill the shadows", "Stand a white card on the right. Keep the camera still and move the card closer to brighten the handle."),
    }
    for lang, (lead, heading, body) in drafts.items():
        md = "\n\n".join(["# " + TITLE[lang], lead, "![](assets/window.webp)",
                          "## " + heading, body, "![](assets/bounce.webp)"])
        (article / f"draft.{lang}.md").write_text(md + "\n", encoding="utf-8")
    # Give the viewer a real frame on first load, before any edit-mode journey.
    run("node", scripts / "build_html.mjs", "--article-dir", article, "--mode", "preview")


def alive(pid):
    check(type(pid) is int and pid > 1, "Invalid server PID")
    try:
        os.kill(pid, 0)
        stat = Path(f"/proc/{pid}/stat")
        return not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (ProcessLookupError, FileNotFoundError):
        return False


def get(state, route):
    url = state["url"] + route
    with HTTP.open(url, timeout=4) as response:
        check(response.status == 200 and response.url == url, f"Unexpected response for {route}")
        return response.read()


def identity(state):
    health = json.loads(get(state, "/api/health?quick=1"))
    check(health.get("ok") is True, "Quick health is not OK")
    for key in ("pid", "instance_id", "workspace", "workbench_ui_dir"):
        check(health.get(key) == state[key], f"Quick health mismatch for {key}")
    return health


def doctor(state):
    check(alive(state["pid"]), "Workbench PID is no longer running")
    summary = identity(state)
    get(state, "/")
    return {**summary, "url": state["url"], "root_status": 200}


def validate_paths(ws, proof, state_file):
    check(ws != proof and ws not in proof.parents and proof not in ws.parents,
          "Workspace and evidence must be separate directories")
    check(state_file != ws and ws not in state_file.parents and
          state_file != proof and proof not in state_file.parents,
          "Keep the state file outside workspace and evidence")


def load_state(path):
    state = read_json(path)
    check(state["repo_root"] == str(ROOT) and state["workbench_ui_dir"] == str(UI),
          "State belongs to another checkout")
    check(state["instance_id"] and state["url"] == f"http://127.0.0.1:{int(state['port'])}",
          "Invalid instance or loopback URL")
    ws = Path(state["workspace"])
    proof = Path(state["evidence_dir"])
    check(ws == ws.resolve() and proof == proof.resolve(), "Workspace or evidence path changed")
    validate_paths(ws, proof, path.resolve())
    return state


def wait_for_ready(state, proc):
    lock = Path(state["workspace"]) / ".geo-workbench.json"
    deadline = time.monotonic() + 30
    last = "No workbench port record"
    while time.monotonic() < deadline:
        check(proc.poll() is None, f"Workbench exited with {proc.returncode}")
        if lock.is_file():
            info = read_json(lock)
            for key in ("pid", "instance_id", "workspace"):
                check(info[key] == state[key], f"Wrong workbench record for {key}")
            port = int(info["port"])
            state.update(port=port, url=f"http://127.0.0.1:{port}")
            try:
                doctor(state)
                detail = json.loads(get(state, API))
                check(detail["slug"] == SLUG and len(detail["slots"]) == 2 and
                      all(detail["preview"]["ready"].get(lang) for lang in TITLE),
                      "Seeded article or bilingual preview unavailable")
                return
            except OSError as exc:
                last = str(exc)
        time.sleep(0.15)
    raise RuntimeError(f"Workbench startup timed out. {last}")


def launch(args):
    token = secrets.token_hex(8)
    ws = (args.workspace or Path(f"/tmp/geo-workbench-{token}")).resolve()
    proof = (args.evidence_dir or Path(f"/tmp/geo-workbench-proof-{token}")).resolve()
    path = (args.state or Path(f"/tmp/geo-workbench-state-{token}.json")).resolve()
    validate_paths(ws, proof, path)
    check(not proof.exists() or not any(proof.iterdir()), "Use a new or empty evidence directory")
    path.parent.mkdir(parents=True, exist_ok=True)
    log_path = proof / "server.log"
    proc = None
    owned = False
    # Reserve the state path before touching the workspace or spawning a child.
    with path.open("x", encoding="utf-8") as output:
        try:
            proof.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not ws.exists():
                ws.mkdir(mode=0o700, parents=True)
                owned = True
                (ws / OWNER).write_text(token, encoding="utf-8")
            else:
                check(not any(ws.iterdir()), "Use a new or empty workspace")
            with log_path.open("x", encoding="utf-8") as log:
                seed(ws, log)
                env = dict(os.environ, GEO_FACTORY_SKILL_DIR=str(FACTORY), GEO_FACTORY_NO_UPDATE_CHECK="1")
                proc = subprocess.Popen(
                    [sys.executable, SERVER, "--workspace", ws, "--port", "0",
                     "--export-dir", ws / "exports", "--instance-id", token],
                    env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
                    stderr=subprocess.STDOUT, start_new_session=True)
            state = dict(pid=proc.pid, instance_id=token, workspace=str(ws), owned=owned,
                         evidence_dir=str(proof), repo_root=str(ROOT), workbench_ui_dir=str(UI),
                         log_path=str(log_path), state=str(path))
            wait_for_ready(state, proc)
            output.write(encode(state))
            output.flush()
            return {"ok": True, **state}
        except BaseException as exc:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if owned:
                remove_owned_workspace(ws, token)
            path.unlink(missing_ok=True)
            raise RuntimeError(f"Launch failed. See {log_path}. {exc}") from exc


def remove_owned_workspace(ws, expected_token):
    if not ws.exists() and not ws.is_symlink():
        return
    check(not ws.is_symlink() and ws.is_dir(), "Refusing to remove non-directory or symlink workspace")
    marker = ws / OWNER
    check(not marker.is_symlink() and marker.is_file(), "Missing workspace ownership marker before removal")
    check(marker.read_text(encoding="utf-8") == expected_token, "Workspace ownership marker mismatch")
    shutil.rmtree(ws)


def write_proof_text(proof, filename, content):
    check(not proof.is_symlink() and proof.is_dir(), "Evidence directory must be a real directory")
    target = proof / filename
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(proof))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def capture_proof_png(page, proof, filename):
    check(not proof.is_symlink() and proof.is_dir(), "Evidence directory must be a real directory")
    target = proof / filename
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".png", dir=str(proof))
    os.close(fd)
    try:
        page.screenshot(path=tmp_name, full_page=True)
        os.replace(tmp_name, target)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def verify_target(state):
    try:
        identity(state)
    except OSError:
        # Only fall back when HTTP is unavailable. Never override an identity mismatch.
        try:
            argv = Path("/proc", str(state["pid"]), "cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            if not alive(state["pid"]):
                return False
            raise
        expected = [SERVER, "--workspace", state["workspace"], "--port", "0",
                    "--export-dir", Path(state["workspace"]) / "exports",
                    "--instance-id", state["instance_id"]]
        check(argv[1:-1] == [os.fsencode(arg) for arg in expected],
              "Cannot confirm the recorded process. Refusing to signal it")
    return True


def cleanup(state, path):
    ws = Path(state["workspace"])
    proof = Path(state["evidence_dir"])
    pid = state["pid"]
    if state["owned"] and ws.exists():
        marker = ws / OWNER
        check(not ws.is_symlink() and not marker.is_symlink() and marker.is_file(),
              "Workspace ownership marker missing or unsafe")
        check(marker.read_text(encoding="utf-8") == state["instance_id"],
              "Workspace ownership marker mismatch")
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not alive(pid):
            break
        if not verify_target(state):
            break
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            break
        deadline = time.monotonic() + 5
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
    check(not alive(pid), "Workbench is still running")
    files = sorted(p.name for p in proof.iterdir() if p.is_file())
    if state["owned"]:
        remove_owned_workspace(ws, state["instance_id"])
    path.unlink()
    check(proof.is_dir() and all((proof / name).is_file() for name in files),
          "Evidence missing after cleanup")
    return {"ok": True, "pid": pid, "workspace_removed": not ws.exists(),
            "evidence_dir": str(proof), "surviving_files": files}


def chromium(p):
    from playwright.sync_api import Error

    override = os.environ.get("PLAYWRIGHT_CHROMIUM_PATH")
    if override:
        return p.chromium.launch(headless=True, executable_path=str(Path(override).expanduser()))
    try:
        return p.chromium.launch(headless=True)
    except Error as exc:
        message = str(exc).lower()
        if "executable" not in message or not any(
            word in message for word in ("doesn't exist", "not found", "missing", "no such file")
        ):
            raise
        cache = Path.home() / ".cache/ms-playwright"
        candidates = [*cache.glob("chromium-*/chrome-linux*/chrome"),
                      *cache.glob("chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell")]
        candidates = [path for path in candidates if path.is_file() and os.access(path, os.X_OK)
                      and path.parents[1].name.split("-")[-1].isdigit()]
        if candidates:
            latest = max(candidates, key=lambda path: int(path.parents[1].name.split("-")[-1]))
            return p.chromium.launch(headless=True, executable_path=str(latest))
        system = shutil.which("chromium") or shutil.which("google-chrome")
        if system:
            return p.chromium.launch(headless=True, executable_path=system)
        raise


def disk_state(article):
    files = ["state.json", "assets/manifest.json", "draft.zh.md", "draft.en.md",
             "preview/build-manifest.json", "preview/preview-zh.html", "preview/preview-en.html"]
    result = {}
    for name in files:
        path = article / name
        if path.is_file():
            result[name] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            "bytes": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns}
    return result


ITEM = f'#articleList [data-slug="{SLUG}"]'
WINDOW = '.slot-card[data-slot-id="window"]'
BOUNCE = '.slot-card[data-slot-id="bounce"]'
ALT = BOUNCE + " .inp-alt-zh"


class Journey:
    def __init__(self, state, page, report):
        self.page = page
        self.url = state["url"]
        self.proof = Path(state["evidence_dir"])
        self.article = Path(state["workspace"]) / ARTICLE
        self.report = report
        self.actions = report["actions"]
        errors = report["errors"]
        self.closing = False
        page.set_default_timeout(15000)
        page.on("console", lambda m: errors.append({"console.error": m.text}) if m.type == "error" else None)
        page.on("pageerror", lambda err: errors.append({"pageerror": str(err)}))
        page.on("response", lambda r: errors.append({"http": r.status, "url": r.url})
                if r.status >= 400 else None)
        page.on("requestfailed", lambda r: None if self.closing else errors.append({"requestfailed": r.failure, "url": r.url}))

    def visible(self, selector):
        loc = self.page.locator(selector)
        loc.wait_for(state="visible")
        return loc

    def click(self, selector):
        self.actions.append({"click": selector})
        self.page.locator(selector).click()

    def submit(self, selector, method, route):
        with self.page.expect_response(
            lambda r: r.request.method == method and r.url.split("?")[0] == self.url + route,
            timeout=60000,
        ) as pending:
            self.click(selector)
        res = pending.value
        self.actions.append({"method": method, "url": res.url, "status": res.status})
        if res.status != 200:
            raise RuntimeError(f"{method} {route} returned {res.status}: {res.text()[:500]}")
        data = res.json()
        if method != "GET":
            check(data.get("ok") is True, f"{route} did not confirm success")
        return data

    def capture(self, label, **observed):
        filename = f"{self.report['feature']}-{label}.png"
        dom = self.page.evaluate("""() => {
          const el = s => document.querySelector(s)
          return {
            viewing: document.documentElement.hasAttribute('data-viewing'),
            visibleEditControls: [...document.querySelectorAll('[data-edit-only]')]
                .filter(n => n.getClientRects().length).length,
            mode: el('.mode-btn.active')?.dataset.mode,
            slug: el('#articleList .active')?.dataset.slug,
            step: el('.step-tab.active')?.dataset.step,
            draftLanguage: el('#draftLangToggle .active')?.dataset.lang,
            draftReadOnly: el('#draftTextarea')?.readOnly,
            viewport: el('#viewportToggle .active')?.dataset.vp,
            frameWidth: el('#deviceFrame')?.getBoundingClientRect().width,
            frameSrc: el('#previewFrame')?.getAttribute('src')
          }
        }""")
        self.report["dom"][label] = {**dom, **observed}
        capture_proof_png(self.page, self.proof, filename)
        self.actions.append({"capture": label, "png": filename})

    def viewer(self):
        self.visible("html[data-viewing]")
        self.visible("#btnToggleViewer [data-view-only]")
        check(self.page.locator("[data-edit-only]:visible").count() == 0,
              "Edit controls visible in viewer")
        check(self.page.locator("#draftTextarea[readonly]").count() == 1, "Draft is writable in viewer")

    def open_article(self, reload=False):
        if reload:
            self.actions.append({"reload": self.url})
            self.page.reload()
        else:
            self.actions.append({"open": self.url})
            self.page.goto(self.url + "/")
        self.visible("#workspaceView")
        self.viewer()
        self.click("#sitePickerBtn")
        self.click(f'[data-site-val="{SITE}"]')
        check(self.page.locator(f'[data-site-val="{SITE}"][aria-selected="true"]').count() == 1,
              "Site filter did not select the seeded profile")
        detail = self.submit(ITEM, "GET", API)
        check(detail["slug"] == SLUG, "Wrong article response")
        self.visible(ITEM + ".active")
        self.visible("#workspaceView")
        self.viewer()

    def edit(self):
        self.click("#btnToggleViewer")
        self.visible("html:not([data-viewing])")
        self.visible("#btnToggleViewer [data-edit-only]")

    def step(self, name):
        self.click(f'[data-step="{name}"]')
        self.visible(f"#panel-{name}")

    def rendered(self):
        frame = self.visible("#previewFrame")
        src = frame.get_attribute("src") or ""
        check(src.startswith(f"{API}/html?kind=preview&lang=zh&"), f"Wrong preview URL {src}")
        # Toggling the device navigates the same iframe again. Wait for this URL.
        self.page.wait_for_function("""() => {
            const frame = document.querySelector('#previewFrame')
            return frame.contentDocument?.URL === frame.src && frame.contentDocument.readyState === 'complete'
        }""")
        heading = self.page.frame_locator("#previewFrame").locator("h1.gf-title")
        heading.wait_for(state="visible")
        title = heading.inner_text()
        check(title == TITLE["zh"], "Rendered preview title mismatch")
        return title

    def readonly_preview(self):
        self.step("preview")
        desktop = self.visible("#deviceFrame.desktop")
        self.visible('[data-vp="desktop"].active')
        width = desktop.bounding_box()["width"]
        self.capture("before", heading=self.rendered())
        self.click('[data-vp="mobile"]')
        self.visible('[data-vp="mobile"].active')
        mobile = self.visible("#deviceFrame.mobile").bounding_box()["width"]
        check(mobile == 375 and width > mobile, f"Unexpected widths {width}, {mobile}")
        self.capture("mobile", heading=self.rendered())
        self.click('[data-vp="desktop"]')
        self.visible('[data-vp="desktop"].active')
        check(desktop.bounding_box()["width"] == width, "Desktop width was not restored")
        self.viewer()
        self.capture("after", heading=self.rendered())

    def asset_fields(self):
        self.step("assets")
        self.visible(WINDOW + " .slot-empty-msg")
        note = self.visible(WINDOW + " .slot-brief-text").inner_text()
        check(note == BRIEF, "Missing shooting_brief in viewer")
        details = BOUNCE + " .slot-meta-details"
        if self.page.locator(details).get_attribute("open") is None:
            self.click(details + " summary")
        field = self.visible(ALT)
        check(not field.is_editable(), "Viewer Alt field is editable")
        return field, note

    def assets_edit(self):
        def disk_alt():
            images = read_json(self.article / "assets/manifest.json")["images"]
            return next(s["alt_zh"] for s in images if s["id"] == "bounce")

        field, note = self.asset_fields()
        old = disk_alt()
        check(field.input_value() == old and old, "Initial Alt differs from manifest")
        self.capture("before", shooting_brief=note, alt=field.input_value(), disk_alt=old)
        self.edit()
        check(field.is_editable(), "Alt field still locked")
        new = "白板靠近白瓷杯的右侧" if old != "白板靠近白瓷杯的右侧" else "白色反光板立在杯子右侧"
        self.actions.append({"fill": ALT, "value": new})
        field.fill(new)
        self.capture("editing", alt=field.input_value())
        self.submit("#btnSaveManifest", "PUT", API + "/manifest")
        self.page.get_by_text("已保存配图 Alt 与图注", exact=True).wait_for()
        check(disk_alt() == new, "Saved Alt missing on disk")
        self.open_article(reload=True)
        field, note = self.asset_fields()
        self.capture("after", shooting_brief=note, alt=field.input_value(), disk_alt=disk_alt())
        check(field.input_value() == disk_alt() == new, "Alt did not survive reload")

    def draft_and_compile(self):
        self.edit()
        self.step("draft")
        field = self.visible("#draftTextarea")
        check(field.is_editable(), "Draft is locked")
        self.capture("before", draft=field.input_value())
        for lang in ("en", "zh"):
            self.click(f'#draftLangToggle [data-lang="{lang}"]')
            self.visible(f'#draftLangToggle [data-lang="{lang}"].active')
            draft = self.article / f"draft.{lang}.md"
            check(field.input_value() == draft.read_text(encoding="utf-8") and
                  TITLE[lang] in field.input_value(), f"Wrong {lang} draft")
            if lang == "en":
                self.capture("english", draft=field.input_value())

        # A distinct line proves that neither an old HTML file nor a cached frame can pass.
        line = f"补光练习记录 {secrets.token_hex(4)}"
        text = field.input_value().rstrip() + "\n\n" + line + "\n"
        self.actions.append({"fill": "#draftTextarea", "append": line})
        field.fill(text)
        self.submit("#btnTopPrimary", "PUT", API + "/draft")
        self.page.get_by_text("已保存 draft.zh.md", exact=True).wait_for()
        check((self.article / "draft.zh.md").read_text(encoding="utf-8") == text,
              "Saved draft missing on disk")
        self.step("preview")
        result = self.submit("#btnBuildPreview", "POST", API + "/build")
        check(result["mode"] == "preview", "Wrong build mode")
        ready = ((result.get("detail") or {}).get("preview") or {}).get("ready") or {}
        outputs = {o.get("lang"): o for o in (result.get("build") or {}).get("outputs") or [] if isinstance(o, dict)}
        for lang, title in TITLE.items():
            check(ready.get(lang) is True, f"Build detail did not mark {lang} preview ready")
            out = outputs.get(lang)
            check(isinstance(out, dict) and out.get("html_sha256"), f"Build response missing {lang} output")
            path = self.article / "preview" / f"preview-{lang}.html"
            raw = path.read_bytes()
            check(hashlib.sha256(raw).hexdigest() == out["html_sha256"], f"Preview hash mismatch for {path}")
            html = raw.decode("utf-8")
            check(title in html and (lang != "zh" or line in html), f"Stale preview file {path}")
        heading = self.rendered()
        rendered_line = self.page.frame_locator("#previewFrame").get_by_text(line, exact=True)
        rendered_line.wait_for(state="visible")
        rendered_line.scroll_into_view_if_needed()
        self.capture("after", heading=heading, rendered_line=line, saved_draft=text)

    def mode_navigation(self):
        self.capture("before")
        for mode in ("planner", "publish", "articles"):
            selector = f'[data-mode="{mode}"]'
            if mode == "articles":
                self.click(selector)
            else:
                self.submit(selector, "GET", f"/api/{mode}/overview")
            self.visible(selector + ".active")
            self.visible(f"#{mode}View")
            check(self.page.locator(".stage-view:visible").count() == 1, "Overlapping views")
            if mode == "planner":
                self.visible('#plannerDimGrid [data-dim="all"]')
                site = self.visible("#plannerSiteBadge").text_content()
                check(site == SITE, "Planner shows another site")
                self.capture(mode, planner_site=site)
            elif mode == "publish":
                self.visible(f'#publishArticlesBody .btn-open-art[data-slug="{SLUG}"]')
                self.capture(mode, ledger=self.visible("#publishArticlesBody").inner_text())
            else:
                self.visible("#workspaceView")
                self.visible(ITEM + ".active")
                self.viewer()
                self.capture("after")


FEATURES = {"readonly-preview": Journey.readonly_preview, "assets-edit": Journey.assets_edit,
            "draft-and-compile": Journey.draft_and_compile, "mode-navigation": Journey.mode_navigation}


def run_feature(browser, state, feature):
    proof = Path(state["evidence_dir"])
    article = Path(state["workspace"]) / ARTICLE
    report = dict(feature=feature, instance_id=state["instance_id"], url=state["url"],
                  actions=[], dom={}, errors=[], disk_before=disk_state(article))
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    ui = Journey(state, page, report)
    try:
        ui.open_article()
        FEATURES[feature](ui)
    except Exception as exc:
        report["errors"].append({"failure": str(exc)})
        if not page.is_closed():
            try:
                ui.capture("failure")
            except Exception as capture_error:
                report["errors"].append({"capture": str(capture_error)})
    finally:
        ui.closing = True
        page.close()
        report["disk_after"] = disk_state(article)
        if feature in ("readonly-preview", "mode-navigation") and report["disk_before"] != report["disk_after"]:
            report["errors"].append({"failure": "Read-only navigation changed article files"})
        report["ok"] = not report["errors"]
        filename = f"proof-{feature}.json"
        write_proof_text(proof, filename, encode(report))
    return {"ok": report["ok"], "report": filename, "errors": report["errors"]}


def drive(state, feature):
    health = doctor(state)
    from playwright.sync_api import sync_playwright

    selected = FEATURES if feature == "all" else [feature]
    with sync_playwright() as p:
        browser = chromium(p)
        try:
            results = {name: run_feature(browser, state, name) for name in selected}
        finally:
            browser.close()
    summary = {"ok": all(r["ok"] for r in results.values()), "doctor": health,
               "evidence_dir": state["evidence_dir"], "results": results}
    if feature == "all":
        write_proof_text(Path(state["evidence_dir"]), "proof-all.json", encode(summary))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("launch", help="Seed an isolated bilingual workbench on a free port")
    start.add_argument("--state", type=Path, help="New run state JSON path")
    start.add_argument("--workspace", type=Path, help="New or empty directory")
    start.add_argument("--evidence-dir", type=Path, help="Separate new or empty proof directory")
    probe = commands.add_parser("doctor", help="Check the recorded instance without writing")
    run = commands.add_parser("drive", help="Run browser checks and save JSON and PNG evidence")
    stop = commands.add_parser("cleanup", help="Stop the recorded instance and retain evidence")
    for sub in (probe, run, stop):
        sub.add_argument("--state", type=Path, required=True, help="Run state JSON path")
    run.add_argument("--feature", required=True, choices=[*FEATURES, "all"])
    args = parser.parse_args()
    for key in ("no_proxy", "NO_PROXY"):
        os.environ[key] = ",".join(filter(None, (os.environ.get(key), "127.0.0.1,localhost")))
    try:
        if args.command == "launch":
            result = launch(args)
        else:
            state = load_state(args.state)
            if args.command == "doctor":
                result = doctor(state)
            elif args.command == "drive":
                result = drive(state, args.feature)
            else:
                result = cleanup(state, args.state)
    except Exception as exc:
        result = {"ok": False, "error": str(exc)}
    print(encode(result), end="")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
