"""Capture the seeded review queue and verify that the filters and invoice links work."""
import argparse
import os
from pathlib import Path
import re

from playwright.sync_api import expect, sync_playwright


def verify(base_url, output, chromium_path, exercise_decision):
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chromium_path)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base_url)
        expect(page.get_by_role("heading", name="Review queue")).to_be_visible()
        expect(page.get_by_role("link", name="MC-5200")).to_be_visible()
        page.screenshot(path=output / "review-queue.png", full_page=True)
        page.get_by_label("Invoice or supplier").fill("Meridian")
        expect(page.locator("#count")).to_have_text(re.compile(r"^1 of \d+$"))
        expect(page.locator("#rows tr")).to_have_count(1)
        page.get_by_role("link", name="MC-5200").click()
        expect(page.get_by_role("heading", name="Document comparison")).to_be_visible()
        expect(page.get_by_text("Receipt shortfall", exact=True)).to_be_visible()
        expect(page.get_by_text("Unit price mismatch", exact=True)).to_be_visible()
        page.screenshot(path=output / "invoice-evidence.png", full_page=True)
        page.get_by_role("link", name="Import workspace").click()
        expect(page.get_by_role("link", name="Second receipt CSV")).to_be_visible()
        expect(page.get_by_role("link", name="Corrected invoice CSV")).to_be_visible()
        if exercise_decision:
            run_decision(page, base_url, output)
        assert not errors, errors
        browser.close()



def run_decision(page, base_url, output):
    data = Path(__file__).resolve().parent.parent / "data"

    def upload(kind, filename):
        page.get_by_role("link", name="Import workspace").click()
        page.get_by_label("Source document").select_option(kind)
        page.get_by_label("CSV file").set_input_files(data / filename)
        with page.expect_response(lambda r: r.request.method == "POST" and "/api/imports/" in r.url) as response:
            page.get_by_role("button", name="Validate and import").click()
        assert response.value.ok, response.value.text()

    def open_invoice():
        page.get_by_role("link", name="Review queue").first.click()
        page.get_by_label("Invoice or supplier").fill("Meridian")
        page.get_by_role("link", name="MC-5200").first.click()
        expect(page.get_by_role("heading", name="Document comparison")).to_be_visible()

    upload("receipts", "second_receipt.csv")
    open_invoice()
    expect(page.get_by_text("Unit price mismatch", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Approve invoice")).to_be_disabled()
    page.screenshot(path=output / "after-second-receipt.png", full_page=True)

    upload("invoice_lines", "corrected_invoice.csv")
    open_invoice()
    page.get_by_role("button", name="Approve invoice").click()
    page.get_by_label("Decision reason").fill("Delivery complete and unit price agrees with the purchase order.")
    page.get_by_label("Reviewer key").fill(os.environ["REVIEWER_API_KEY"])
    page.get_by_role("button", name="Confirm approve").click()
    expect(page.get_by_text("Decision recorded.")).to_be_visible()
    expect(page.get_by_text("$5,000.00", exact=True).first).to_be_visible()
    page.screenshot(path=output / "approved-invoice.png", full_page=True)
    export = page.request.get(base_url.rstrip("/") + "/api/export")
    assert export.ok and "MC-5200" in export.text(), export.text()

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8792/")
    parser.add_argument("--output", type=Path, default=Path("docs/screenshots"))
    parser.add_argument("--chromium-path")
    parser.add_argument("--exercise-decision", action="store_true", help="Advance a fresh disposable demo to approval")
    args = parser.parse_args()
    verify(args.url, args.output, args.chromium_path, args.exercise_decision)
