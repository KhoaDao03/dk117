"""Synchronize immutable, citable Markdown chunks with a dedicated OpenAI store."""
import hashlib
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from openai import OpenAI

OWNER = "cairn-47-v1"
# UTF-8 byte bound keeps each chunk below the server's token ceiling.
STRATEGY = {"type": "static", "static": {"max_chunk_size_tokens": 4096, "chunk_overlap_tokens": 0}}


def chunks(article):
    header = article.header.encode()
    budget = 4000 - len(header)
    if budget < 128:
        raise ValueError(f"Excessive header on article {article.id}")
    remaining = article.body.encode()
    while remaining:
        end = min(len(remaining), budget)
        if end < len(remaining):
            for sep in (b"\n\n", b"\n", b" "):
                split = remaining.rfind(sep, budget // 2, end)
                if split >= 0:
                    end = split + len(sep)
                    break
            else:
                while remaining[end] & 0xC0 == 0x80:
                    end -= 1
        yield header + remaining[:end]
        remaining = remaining[end:]


def local_delta(articles, path: Path):
    old = json.loads(path.read_text()) if path.exists() else {}
    latest = {a.id: a.digest for a in articles}
    result = dict(added=0, updated=0, skipped=0)
    for key, value in latest.items():
        action = "added" if key not in old else "skipped" if old[key] == value else "updated"
        result[action] += 1
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(latest, sort_keys=True))
    tmp.replace(path)
    return result


def get_store(client: OpenAI, store_id="", create=False):
    if store_id:
        return client.vector_stores.retrieve(store_id).id
    matches = [s.id for s in client.vector_stores.list(limit=100)
               if (s.metadata or {}).get("owner") == OWNER]
    if len(matches) > 1:
        raise ValueError("Multiple matching stores. Set VECTOR_STORE_ID.")
    if matches:
        return matches[0]
    if not create:
        raise ValueError("Run main.py first or set VECTOR_STORE_ID.")
    return client.vector_stores.create(name="Cairn 47", metadata={"owner": OWNER}).id


def sync(client: OpenAI, store_id, articles, workers=4):
    files = client.vector_stores.files
    remote = defaultdict(list)
    for entry in files.list(vector_store_id=store_id, limit=100):
        attrs = entry.attributes or {}
        if attrs.get("owner") == OWNER:
            remote[attrs["article"]].append(entry)

    def reconcile(article):
        existing = remote[article.id]
        kept = set()
        uploaded = 0
        for part, body in enumerate(chunks(article)):
            digest = hashlib.sha256(body).hexdigest()
            match = next((e for e in existing if e.status == "completed"
                          and e.attributes.get("digest") == digest
                          and e.attributes.get("part") == part), None)
            if match:
                kept.add(match.id)
                continue
            name = f"{article.id}-{part:03d}-{digest[:12]}.md"
            upload = client.files.create(file=(name, body, "text/markdown"), purpose="assistants")
            attrs = dict(owner=OWNER, article=article.id, digest=digest, part=part)
            entry = files.create_and_poll(
                upload.id, vector_store_id=store_id, attributes=attrs,
                chunking_strategy=STRATEGY, max_wait_seconds=180)
            if entry.status != "completed":
                raise RuntimeError(f"Indexing {name} ended with {entry.status}")
            uploaded += 1
        # Do not retire any previous version until ALL replacements are ready.
        stale = [e for e in existing if e.id not in kept]
        for entry in stale:
            files.delete(entry.id, vector_store_id=store_id)
        action = "added" if not existing else "updated" if uploaded or stale else "skipped"
        return action, uploaded

    counts = dict(added=0, updated=0, skipped=0, files_embedded=0, chunks_embedded=0)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for number, (action, count) in enumerate(pool.map(reconcile, articles), 1):
            counts[action] += 1
            counts["files_embedded"] += count
            counts["chunks_embedded"] += count
            if number % 25 == 0:
                print(f"Checked {number}/{len(articles)} articles", flush=True)
    return counts
