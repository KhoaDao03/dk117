"""Run one daily ingestion pass. Scrape-only is explicit and never calls OpenAI."""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from openai import APIError, OpenAI

from indexer import chunks, get_store, local_delta, sync
from scrape import scrape

DATA = Path("data")


def run(offline=False):
    load_dotenv()
    key = os.getenv("API_KEY") or os.getenv("OPENAI_API_KEY")
    if not offline and not key:
        raise SystemExit("Set API_KEY in .env or use --scrape-only.")
    with httpx.Client(timeout=40, headers={"User-Agent": "dk117/1.0 (help center sync)"}) as client:
        articles = scrape(client)
    if len(articles) < 30:
        raise RuntimeError(f"Incomplete scrape ({len(articles)} articles). Index unchanged.")
    for article in articles:
        article.save(DATA / "articles")
    report = dict(utc=datetime.now(timezone.utc).isoformat(), articles=len(articles),
                  chunks_prepared=sum(1 for a in articles for _ in chunks(a)))
    if offline:
        report.update(mode="scrape-only", files_embedded=0, chunks_embedded=0,
                      **local_delta(articles, DATA / "local-hashes.json"))
    else:
        with OpenAI(api_key=key, timeout=60, max_retries=4) as client:
            store = get_store(client, os.getenv("VECTOR_STORE_ID"), create=True)
            if not os.getenv("VECTOR_STORE_ID"):
                print(f"VECTOR_STORE_ID={store}", flush=True)
            report.update(mode="openai", **sync(client, store, articles))
    output = json.dumps(report, indent=2)
    (DATA / "last-run.json").write_text(output + "\n")
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scrape-only", action="store_true")
    try:
        run(parser.parse_args().scrape_only)
    except APIError as exc:
        # Avoid echoing any part of an invalid key in terminal or CI logs.
        print(f"OpenAI {type(exc).__name__}, HTTP {getattr(exc, 'status_code', None)}", file=sys.stderr)
        sys.exit(1)
