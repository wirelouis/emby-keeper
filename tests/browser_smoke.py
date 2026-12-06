"""Browser interaction checks on the real Docker console; no real account login."""
import os
import sys

from playwright.sync_api import sync_playwright, expect

base = sys.argv[1].rstrip("/")
password = os.environ["SMOKE_WEBPASS"]

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1200, "height": 800})
    page.set_default_timeout(30000)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(base + "/login")
    page.locator("input[type=password]").fill(password)
    page.locator("button[type=submit]").click()
    page.wait_for_url("**/dashboard")
    expect(page.locator("#status-title")).to_have_text("运行进程已确认当前配置", timeout=60000)
    expect(page.locator("#module-grid .module-card")).to_have_count(7)
    page.get_by_role("link", name="签到管理", exact=True).first.click()
    expect(page.locator("#status-title")).to_have_text("当前签到配置已生效", timeout=60000)
    expect(page.locator("#total")).to_have_text("0")
    page.locator("#manage").click()
    expect(page.locator("#catalog-dialog")).to_be_visible()
    page.locator("#catalog-search").fill("bibi")
    page.locator('input[data-site="bibi"]').check()
    page.locator("#catalog-search").fill("cc")
    page.locator('input[data-site="cc"]').check()
    expect(page.locator("#catalog-count")).to_contain_text("2 项修改")
    page.locator("#catalog-save").click()
    expect(page.locator("#total")).to_have_text("2", timeout=60000)
    expect(page.locator("#status-title")).to_have_text("当前签到配置已生效")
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
    expect(page.locator("#history")).to_contain_text("暂无匹配记录")
    page.locator("#history-close").click()
    # Return to zero sites to avoid contacting Telegram later.
    page.locator("#manage").click()
    page.locator("#catalog-enabled").click()
    page.locator("#catalog-none").click()
    page.locator("#catalog-save").click()
    expect(page.locator("#total")).to_have_text("0", timeout=60000)
    page.get_by_role("link", name="概览", exact=True).click()
    expect(page.locator("#status-title")).to_have_text("运行进程已确认当前配置", timeout=60000)
    # Stage a media account (dummy credentials, not active because CLI -c).
    media = page.locator(".module-card").filter(has=page.get_by_role("heading", name="Emby 保活", exact=True))
    media.get_by_role("button", name="管理设置").click()
    page.locator("#add-media").click()
    page.locator("#media-name").fill("CI dummy")
    page.locator("#media-url").fill("https://example.org")
    page.locator("#media-user").fill("ci-test")
    page.locator("#media-password").fill("ci-only-secret")
    page.locator("#edit-save").click()
    expect(page.locator("#status-title")).to_have_text("配置已保存，等待应用", timeout=60000)
    expect(page.locator("#module-rows")).to_contain_text("CI dummy")
    # Restore must keep original process and discard staged non-checkin changes.
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("#restore").click()
    expect(page.locator("#status-title")).to_have_text("运行进程已确认当前配置", timeout=60000)
    expect(page.locator("#module-rows")).not_to_contain_text("CI dummy")
    assert not errors, errors
    browser.close()
print("Browser interaction tests passed: dashboard, bulk selection, focus retention, undo, history, mobile, staged settings and restore")
