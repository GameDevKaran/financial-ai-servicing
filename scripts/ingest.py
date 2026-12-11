"""Prepare an immutable policy collection before serving traffic."""
import argparse
import json
import time
import httpx
from app.core.config import ROOT, Settings
from app.retrieval.knowledge import PolicyIndex
from app.ai.model_provider import Provider
from app.retrieval.release import validate_release


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--validate-only', action='store_true', help='Validate reviewed PDFs and catalog without indexing')
    args = parser.parse_args()
    validation = validate_release(ROOT / 'knowledge')
    print(json.dumps({'validated': validation}), flush=True)
    if args.validate_only:
        return
    settings = Settings.from_env()
    if not settings.qdrant_url or not settings.ai_api_key:
        raise SystemExit('Qdrant URL and model credential are required')
    provider = Provider(settings)
    index = PolicyIndex(ROOT/'knowledge', provider, settings.qdrant_url)
    try:
        for attempt in range(30):
            try:
                index.remote.call('GET', '/collections')
                break
            except (httpx.NetworkError, httpx.TimeoutException, httpx.HTTPStatusError):
                if attempt == 29: raise RuntimeError('Qdrant did not become ready') from None
                time.sleep(2)
        print(json.dumps(index.remote.ingest()), flush=True)
    finally:
        index.remote.client.close()

if __name__ == '__main__': main()
