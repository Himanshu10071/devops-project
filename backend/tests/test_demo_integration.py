"""Optional HTTP and browser tests against the local guest-test Compose project."""
import os
import re

import httpx
import pytest


@pytest.fixture(scope="module")
def base_url():
    url = os.getenv("DEMO_TEST_URL")
    if not url:
        pytest.skip("Set DEMO_TEST_URL to the local Compose frontend URL.")
    return url.rstrip("/")


def test_compose_proxy_applies_staff_auth_and_demo_origin_rules(base_url):
    with httpx.Client(base_url=base_url, timeout=10) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/members").status_code == 401
        assert client.get("/api/members", auth=("staff", "demo-integration-test-only")).status_code == 200
        assert client.get("/api/demo/session").json()["active"] is False
        assert client.get("/api/demo/members").status_code == 401
        assert client.post("/api/demo/session", headers={"Origin": "https://example.org"}).status_code == 403


def test_guest_browser_journey_persists_quota_and_disables_controls(base_url):
    pytest.importorskip("playwright")
    from playwright.sync_api import expect, sync_playwright

    channel = os.getenv("DEMO_TEST_BROWSER_CHANNEL")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**({"channel": channel} if channel else {}))
        try:
            context = browser.new_context()
            page = context.new_page()
            requests = []
            page.on("request", lambda request: requests.append(request.url))
            page.goto(base_url)
            heading = page.get_by_role("heading", name="IronPulse")
            expect(heading).to_be_visible()
            expect(heading).to_have_css("color", "rgb(21, 24, 33)")
            page.set_viewport_size({"width": 375, "height": 667})
            expect(heading).to_be_visible()
            expect(page.get_by_role("button", name="Staff access")).to_be_in_viewport()
            page.set_viewport_size({"width": 1280, "height": 720})
            page.get_by_role("button", name="Try Demo").click()
            expect(page.get_by_text("3 of 3 actions remaining")).to_be_visible()
            cookies = context.cookies()
            cookie = next(c for c in cookies if c["name"] == "__Host-ironpulse-demo")
            assert cookie["httpOnly"] and cookie["secure"] and cookie["sameSite"] == "Strict"
            assert "__Host-ironpulse-demo" not in page.evaluate("document.cookie")
            assert not any(re.search(r"/api/(?!demo/)", url) for url in requests)

            page.get_by_role("link", name="Members").click()
            page.get_by_role("button", name="New member").click()
            page.get_by_label("Fictional name").fill("Browser Test Member")
            page.get_by_role("button", name="Register member").click()
            expect(page.get_by_text("2 of 3 actions remaining")).to_be_visible()

            page.reload()
            expect(page.get_by_text("2 of 3 actions remaining")).to_be_visible()
            row = page.get_by_role("row").filter(has_text="Browser Test Member")
            row.get_by_title("Edit").click()
            page.get_by_label("Fictional name").fill("Browser Test Edited")
            page.get_by_role("button", name="Save changes").click()
            expect(page.get_by_text("1 of 3 actions remaining")).to_be_visible()

            page.get_by_role("link", name="Attendance").click()
            entry = page.get_by_role("listitem").filter(has_text="Browser Test Edited")
            entry.get_by_role("button", name="Check in").click()
            expect(page.get_by_text("0 of 3 actions remaining")).to_be_visible()
            expect(entry.get_by_role("button", name="Check in")).to_be_disabled()

            denied = context.request.post(base_url + "/api/demo/members", headers={"Origin": base_url}, data={
                "full_name": "Over Quota", "plan_id": 1,
            })
            assert denied.status == 429
            page.get_by_role("link", name="Members").click()
            expect(page.get_by_role("button", name="New member")).to_be_disabled()
            expect(page.get_by_title("Edit").first).to_be_disabled()
            expect(page.get_by_title("Renew plan")).to_have_count(0)
            expect(page.get_by_title("Delete")).to_have_count(0)
            page.get_by_role("link", name="Plans").click()
            expect(page.get_by_text("Demo Monthly")).to_be_visible()
            expect(page.get_by_role("button", name="New plan")).to_have_count(0)
            page.get_by_role("link", name="Trainers").click()
            expect(page.get_by_text("Coach Avery")).to_be_visible()
            expect(page.get_by_role("button", name="New trainer")).to_have_count(0)
        finally:
            browser.close()
