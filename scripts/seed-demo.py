"""Load the base demonstration CSVs into a running ProcureMatch instance."""
import argparse
import os
from pathlib import Path
from urllib.request import Request, urlopen


def seed(base_url):
    files = Path(__file__).resolve().parent.parent / "data"
    headers = {"Content-Type": "text/csv"}
    reviewer_key = os.environ.get("REVIEWER_API_KEY")
    if reviewer_key:
        headers["X-Reviewer-Key"] = reviewer_key
    for source in ("purchase_orders", "receipts", "invoice_lines"):
        request = Request(
            base_url.rstrip("/") + "/api/imports/" + source,
            data=(files / (source + ".csv")).read_bytes(),
            headers=headers,
        )
        with urlopen(request, timeout=30) as response:
            print(source, response.status, response.read().decode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8792")
    seed(parser.parse_args().url)
