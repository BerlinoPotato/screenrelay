"""Check the offline release guide without using a camera, speakers or the user's desktop."""
from pathlib import Path
import unittest

from playwright.sync_api import sync_playwright


class NativeGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = sync_playwright().start()
        cls.browser = cls.runtime.chromium.launch(
            channel="msedge", headless=True, args=["--mute-audio", "--disable-background-networking"])
        cls.url = (Path(__file__).resolve().parents[1] / "docs/native-setup.html").as_uri()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.runtime.stop()

    def test_observe_resume_export_and_reset_one_device(self):
        context = self.browser.new_context(offline=True, viewport={"width": 320, "height": 750})
        self.addCleanup(context.close)
        page = context.new_page()
        errors, network = [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: network.append(r.url) if r.url.startswith(("http:", "https:")) else None)
        page.goto(self.url)
        self.assertTrue(page.locator("#next").is_disabled())
        page.locator("#help summary").click()
        self.assertIn("provisioning", page.locator("#fix").inner_text())
        page.locator("#seen").check()
        page.locator("#next").click()
        page.get_by_label("iPad", exact=True).check()
        self.assertIn("Step 1", page.locator("#count").inner_text())
        page.get_by_label("iPhone", exact=True).check()
        page.reload()
        self.assertIn("Step 2", page.locator("#count").inner_text())
        for _ in range(5):
            page.locator("#seen").check()
            page.locator("#next").click()
        self.assertIn("complete", page.locator("#title").inner_text())
        with page.expect_download() as download:
            page.locator("#download").click()
        notes = Path(download.value.path()).read_text("utf8")
        self.assertEqual(notes.count("Checked: "), 6)
        self.assertNotIn("http", notes)
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth === innerWidth"))
        page.get_by_text("Progress and privacy", exact=True).click()
        page.locator("#reset").click()
        page.locator("#cancel").click()
        self.assertTrue(page.locator("#download").is_visible())
        page.locator("#reset").click()
        page.locator("#confirm").click()
        page.reload()
        self.assertFalse(page.locator("#seen").is_checked())
        self.assertFalse(errors)
        self.assertFalse(network)

    def test_storage_denied_keeps_guide_usable(self):
        context = self.browser.new_context(offline=True)
        self.addCleanup(context.close)
        page = context.new_page()
        page.add_init_script("Object.defineProperty(window,'localStorage',{get(){throw Error('Unavailable')}})")
        page.goto(self.url)
        self.assertIn("only while", page.locator("#saved").inner_text())
        page.locator("#seen").check()
        page.locator("#next").click()
        self.assertIn("Step 2", page.locator("#count").inner_text())
