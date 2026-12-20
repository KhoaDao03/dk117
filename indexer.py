"""Synchronize immutable, citable Markdown chunks with a dedicated OpenAI store."""
import hashlib
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep

from openai import OpenAI

OWNER = "dk117-v1"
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
    return client.vector_stores.create(name="dk117", metadata={"owner": OWNER}).id


def sync(client: OpenAI, store_id, articles, workers=4):
    files = client.vector_stores.files
    remote = defaultdict(list)
    for entry in files.list(vector_store_id=store_id, limit=100):
        if entry.status == "in_progress":
            raise RuntimeError("Store is still indexing. Retry after the current upload finishes.")
        attrs = entry.attributes or {}
        if attrs.get("owner") == OWNER:
            remote[attrs["article"]].append(entry)

    counts = dict(added=0, updated=0, skipped=0, files_embedded=0, chunks_embedded=0)
    pending, stale = [], []
    for article in articles:
        existing = remote[article.id]
        kept = set()
        start = len(pending)
        for part, body in enumerate(chunks(article)):
            digest = hashlib.sha256(body).hexdigest()
            match = next((e for e in existing if e.status == "completed"
                          and e.attributes.get("digest") == digest
                          and e.attributes.get("part") == part), None)
            if match:
                kept.add(match.id)
                continue
            name = f"{article.id}-{part:03d}-{digest[:12]}.md"
            attrs = dict(owner=OWNER, article=article.id, digest=digest, part=part)
            pending.append((name, body, attrs))
        obsolete = [e for e in existing if e.id not in kept]
        stale.extend(obsolete)
        changed = len(pending) != start or bool(obsolete)
        counts["added" if not existing else "updated" if changed else "skipped"] += 1

    def upload(item):
        name, body, attrs = item
        f = client.files.create(file=(name, body, "text/markdown"), purpose="assistants")
        return dict(file_id=f.id, attributes=attrs, chunking_strategy=STRATEGY)

    print(f"Indexing {len(pending)} changed parts from {len(articles)} articles", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for offset in range(0, len(pending), 100):
            batch = list(pool.map(upload, pending[offset:offset + 100]))
            if len(batch) == 1:
                result = files.create_and_poll(vector_store_id=store_id, **batch[0],
                                               max_wait_seconds=300)
            else:
                batches = client.vector_stores.file_batches
                result = batches.create(vector_store_id=store_id, files=batch)
                deadline = monotonic() + 600
                while result.status == "in_progress" and monotonic() < deadline:
                    sleep(3)
                    result = batches.retrieve(result.id, vector_store_id=store_id)
                if result.file_counts.completed != len(batch):
                    raise RuntimeError(f"Batch incomplete: {result.file_counts}")
            if result.status != "completed":
                raise RuntimeError(f"Indexing ended with {result.status}")
            counts["files_embedded"] += len(batch)
            counts["chunks_embedded"] += len(batch)
            print(f"Indexed {counts['files_embedded']}/{len(pending)}", flush=True)

    # Retire previous versions only after ALL replacements have finished.
    for entry in stale:
        files.delete(entry.id, vector_store_id=store_id)
    return counts
