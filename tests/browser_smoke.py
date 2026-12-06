"""Browser interaction checks on the real Docker console; no real account login."""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

base = sys.argv[1].rstrip("/")
password = os.environ["SMOKE_WEBPASS"]
artifacts = Path(os.environ.get("UI_ARTIFACT_DIR", "ui-test-artifacts"))
artifacts.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1200, "height": 800})
    # A Docker Web UI should work without any third-party browser requests.
    external = []
    def only_local(route):
        if route.request.url.startswith(base + "/"):
            route.continue_()
        else:
            external.append(route.request.url)
            route.abort()
    page.route("**/*", only_local)
    page.set_default_timeout(30000)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(base + "/login")
    expect(page.locator(".auth-card")).to_be_visible()
    page.locator("#password-toggle").click()
    expect(page.locator("#password")).to_have_attribute("type", "text")
    page.locator("#password-toggle").click()
    expect(page.locator("#password")).to_have_attribute("type", "password")
    page.screenshot(path=str(artifacts / "login-light.png"))
    page.locator("input[type=password]").fill(password)
    page.locator("button[type=submit]").click()
    page.wait_for_url("**/dashboard")
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    expect(page.locator("#module-grid .module-card")).to_have_count(7)
    expect(page.locator("#module-grid .module-group")).to_have_count(4)
    expect(page.locator("nav [aria-current=page]")).to_have_text("概览")
    page.screenshot(path=str(artifacts / "overview-light.png"), full_page=True)
    page.get_by_role("link", name="签到管理", exact=True).first.click()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    expect(page.locator("#total")).to_have_text("0")
    page.locator("#manage").click()
    expect(page.locator("#catalog-dialog")).to_be_visible()
    page.locator("#catalog-search").fill("bibi")
    page.locator('input[data-site="bibi"]').check()
    page.locator("#catalog-search").fill("cc")
    page.locator('input[data-site="cc"]').check()
    expect(page.locator("#catalog-count")).to_contain_text("2 项待保存")
    page.locator("#catalog-save").click()
    expect(page.locator("#total")).to_have_text("2", timeout=60000)
    expect(page.locator("#status-title")).to_have_text("配置已生效")
    page.screenshot(path=str(artifacts / "checkins-light.png"), full_page=True)
    # Edit exactly one enabled site, verify its advanced config and same worker PID.
    state = page.request.get(base + "/checkins/status").json()
    site_pid = state["pid"]
    page.get_by_role("button", name="编辑 bibi", exact=True).click()
    expect(page.locator("#site-editor-dialog")).to_be_visible()
    expect(page.locator("#site-editor-path")).to_contain_text("bibi")
    expect(page.locator("#site-editor-message")).to_contain_text("站点共用设置")
    expect(page.locator("#site-editor-title")).to_contain_text("设置")
    expect(page.locator("#site-field-bot_username")).to_be_visible()
    page.locator("#site-field-bot_username").fill("@NewCheckinBot")
    page.locator("#site-field-time_range").fill("23:59")
    page.locator("#site-field-interval_days").fill("2")
    page.locator("#site-editor-save").click()
    expect(page.locator("#site-editor-dialog")).not_to_be_visible()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    import tomllib
    raw = page.request.get(base + "/config/current").json()
    assert tomllib.loads(raw)["checkiner"]["bibi"] == {"interval_days": 2, "time_range": "23:59", "bot_username": "NewCheckinBot"}
    assert page.request.get(base + "/checkins/status").json()["pid"] == site_pid
    # Reopening the editor sees the same persisted settings; clearing restores inheritance.
    page.get_by_role("button", name="编辑 bibi", exact=True).click()
    expect(page.locator("#site-field-time_range")).to_have_value("23:59")
    expect(page.locator("#site-field-bot_username")).to_have_value("NewCheckinBot")
    page.locator("#site-field-bot_username").fill("")
    page.locator("#site-field-time_range").fill("")
    page.locator("#site-field-interval_days").fill("")
    page.locator("#site-editor-save").click()
    expect(page.locator("#site-editor-dialog")).not_to_be_visible()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    page.locator("#checkin-global").click()
    expect(page.locator("#site-editor-path")).to_have_text("checkiner")
    expect(page.locator("#site-field-retries")).to_be_visible()
    expect(page.locator("#site-editor-title")).to_have_text("签到统一设置")
    expect(page.locator("#site-editor-message")).to_contain_text("单独设置优先")
    expect(page.locator('label.field').filter(has=page.locator('#site-field-retries'))).to_contain_text("0 表示不重试")
    page.locator("#site-field-retries").fill("3")
    page.locator("#site-editor-save").click()
    expect(page.locator("#site-editor-dialog")).not_to_be_visible()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    assert tomllib.loads(page.request.get(base + "/config/current").json())["checkiner"]["retries"] == 3
    assert page.request.get(base + "/checkins/status").json()["pid"] == site_pid
    # Polling must not recreate focused controls.
    page.locator("#search").fill("bibi")
    page.locator("#search").focus()
    page.wait_for_timeout(4500)
    expect(page.locator("#search")).to_be_focused()
    expect(page.locator("#search")).to_have_value("bibi")
    expect(page.locator("#rows .task-row")).to_have_count(1)
    page.locator("#search").fill("")
    page.get_by_role("switch", name="停用 bibi").click()
    expect(page.locator("#total")).to_have_text("1", timeout=60000)
    expect(page.locator("#undo")).to_be_visible()
    page.locator("#undo").click()
    expect(page.locator("#total")).to_have_text("2", timeout=60000)
    # Verify narrow mobile layout and history filter without scrolling horizontally.
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="查看 bibi 的历史").click()
    expect(page.locator("#history-dialog")).to_be_visible()
    page.locator("#history-filter").select_option("failed")
    expect(page.locator("#history")).to_contain_text("暂无符合条件的记录")
    page.locator("#history-close").click()
    # Return to zero sites to avoid contacting Telegram later.
    page.locator("#manage").click()
    page.locator("#catalog-enabled").click()
    page.locator("#catalog-none").click()
    page.locator("#catalog-save").click()
    expect(page.locator("#total")).to_have_text("0", timeout=60000)
    page.get_by_role("link", name="概览", exact=True).click()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    # Add a dummy media account with a future schedule; confirm live application.
    media = page.locator(".module-card").filter(has=page.get_by_role("heading", name="Emby 保活", exact=True))
    media.get_by_role("button", name="设置").click()
    page.locator("#add-media").click()
    page.locator("#media-name").fill("CI dummy")
    page.locator("#media-url").fill("https://example.org")
    page.locator("#media-user").fill("ci-test")
    page.locator("#media-password").fill("ci-only-secret")
    page.locator("#edit-interval").fill("10")
    page.locator("#edit-time").fill("23:59")
    with page.expect_response(lambda r: r.url.endswith("/modules/media") and r.request.method == "POST") as response:
        page.locator("#edit-save").click()
    saved = response.value
    assert saved.ok, f"Add media failed: HTTP {saved.status} {saved.text()}"
    expect(page.locator("#edit-dialog")).not_to_be_visible()
    expect(page.locator("#module-rows")).to_contain_text("CI dummy", timeout=60000)
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    state = page.request.get(base + "/modules/status").json()
    assert state["revision"] == saved.json()["revision"] and state["applied"]
    # Existing media site is editable without exposing its stored password.
    page.locator("#module-rows").get_by_role("button", name="编辑", exact=True).click()
    expect(page.locator("#site-field-name")).to_have_value("CI dummy")
    expect(page.locator("#site-field-password")).to_have_value("")
    page.locator("#site-field-name").fill("CI edited")
    page.locator("#site-field-username").fill("ci-new-user")
    page.locator("#site-field-time").fill("[120, 240]")
    page.locator("#site-editor-save").click()
    expect(page.locator("#site-editor-dialog")).not_to_be_visible()
    expect(page.locator("#module-rows")).to_contain_text("CI edited")
    raw = page.request.get(base + "/config/current").json()
    edited = tomllib.loads(raw)["emby"]["account"][0]
    assert edited["username"] == "ci-new-user" and edited["password"] == "ci-only-secret"
    assert edited["time"] == [120, 240]
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    assert page.request.get(base + "/modules/status").json()["pid"] == site_pid
    # Each Telegram service exposes a separate site catalog, even with the feature disabled.
    monitor = page.locator(".module-card").filter(has=page.get_by_role("heading", name="群组监控", exact=True))
    monitor.get_by_role("button", name="设置").click()
    page.locator("#module-rows").get_by_role("button", name="站点配置").click()
    expect(page.locator("#service-sites-dialog")).to_be_visible()
    page.locator("#service-sites-all").check()
    page.locator("#service-sites-search").fill("pornfans_answer")
    page.locator("#service-sites-list").get_by_role("button", name="编辑 pornfans_answer", exact=True).click()
    expect(page.locator("#site-editor-path")).to_contain_text("pornfans_answer")
    page.locator("#site-field-only_history").select_option("true")
    page.locator("#site-editor-save").click()
    expect(page.locator("#site-editor-dialog")).not_to_be_visible()
    raw = page.request.get(base + "/config/current").json()
    assert tomllib.loads(raw)["monitor"]["pornfans_answer"]["only_history"] is True
    page.locator("#service-sites-close").click()
    media.get_by_role("button", name="设置").click()
    expect(page.locator("#module-rows")).to_contain_text("CI edited")
    # Restore discards only staged monitor changes, preserving applied media edits.
    expect(page.locator("#status-title")).to_have_text("已保存，待重启", timeout=60000)
    expect(page.locator("#status-detail")).to_contain_text("重启服务")
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("#restore").click()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    expect(page.locator("#module-rows")).to_contain_text("CI edited")
    page.locator("#module-rows").get_by_role("button", name="移除", exact=True).click()
    expect(page.locator("#module-rows")).not_to_contain_text("CI edited")
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    # Verify the unified shell and actual CodeMirror editor on the same running worker.
    state = page.request.get(base + "/modules/status").json()
    pid = state["pid"]
    page.get_by_role("link", name="高级配置", exact=True).first.click()
    expect(page.locator("#status-title")).to_have_text("配置已加载")
    expect(page.locator("nav [aria-current=page]")).to_have_text("高级配置")
    expect(page.locator(".CodeMirror")).to_be_visible()
    original = page.evaluate("document.querySelector('.CodeMirror').CodeMirror.getValue()")
    page.evaluate("(text) => document.querySelector('.CodeMirror').CodeMirror.setValue(text)", original + "\n# UI smoke test\n")
    expect(page.locator("#dirty-indicator")).to_be_visible()
    page.locator("#save-btn").click()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    expect(page.locator("#dirty-indicator")).not_to_be_visible()
    page.evaluate("(text) => document.querySelector('.CodeMirror').CodeMirror.setValue(text)", original)
    page.locator("#save-btn").click()
    expect(page.locator("#status-title")).to_have_text("配置已生效", timeout=60000)
    page.evaluate("document.querySelector('.CodeMirror').CodeMirror.setValue('[invalid')")
    page.locator("#save-btn").click()
    expect(page.locator("#status-title")).to_have_text("保存失败")
    expect(page.locator("#dirty-indicator")).to_be_visible()
    page.locator("#reload-btn").click()
    expect(page.locator("#status-title")).to_have_text("配置已加载")
    expect(page.locator("#dirty-indicator")).not_to_be_visible()
    page.set_viewport_size({"width": 1200, "height": 800})
    page.screenshot(path=str(artifacts / "config-light.png"), full_page=True)
    page.get_by_role("link", name="运行日志", exact=True).first.click()
    expect(page.locator("nav [aria-current=page]")).to_have_text("运行日志")
    expect(page.locator(".xterm")).to_be_visible()
    expect(page.locator("#status-title")).to_have_text("终端已连接", timeout=60000)
    page.locator("#log-search").fill("Embykeeper")
    expect(page.locator("#search-next")).to_be_enabled()
    page.locator("#search-next").click()
    page.locator("#log-bottom").click()
    page.screenshot(path=str(artifacts / "logs-light.png"), full_page=True)
    assert page.request.get(base + "/modules/status").json()["pid"] == pid
    # The same four-page navigation, asset isolation and responsive layout in both themes.
    for color in ("light", "dark"):
        page.emulate_media(color_scheme=color)
        for width in (320, 375, 390, 768, 1200, 1440):
            page.set_viewport_size({"width": width, "height": 844})
            for path, label in (("/dashboard", "概览"), ("/checkins", "签到管理"),
                                ("/console", "运行日志"), ("/config", "高级配置")):
                page.goto(base + path)
                expect(page.locator("nav [aria-current=page]")).to_have_text(label)
                expect(page.locator(".topbar")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), (path, width, color)
                if width in (375, 768, 1440):
                    page.screenshot(path=str(artifacts / (path[1:] + "-" + str(width) + "-" + color + ".png")), full_page=True)
                if width >= 1000:
                    header = page.locator(".topbar").bounding_box()
                    content = page.locator("#main-content").bounding_box()
                    assert header["width"] <= 240 and content["x"] >= header["x"] + header["width"] - 1, (path, width)
                else:
                    assert page.locator(".topbar").bounding_box()["width"] >= width - 2, (path, width)
    page.goto(base + "/no-such-ui-page")
    expect(page.get_by_role("heading", name="页面不存在")).to_be_visible()
    assert not external, external
    assert not errors, errors
    browser.close()
print("Browser interaction tests passed: all pages, local assets, config editing, terminal, light/dark and mobile, previous checkin regression coverage")
