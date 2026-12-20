# Cairn 47

A one-shot Python job that syncs public English help articles into an OpenAI vector store. The CLI searches that store and answers with the [assignment prompt](prompt.txt).

### Run locally · Python 3.12

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp -n .env.sample .env     # set API_KEY in this private file
python main.py --scrape-only
python main.py
python ask.py "How do I add a YouTube video?"
python -m unittest discover -s tests -v
```

Only the live sync and Q&A require a key. The first sync creates a dedicated store, or reuses one tagged for this project. Save its printed ID as `VECTOR_STORE_ID` in `.env` for scheduled runs. Use a dedicated store and run one sync at a time.

### Run once in Docker

```bash
docker build -t cairn-47:local .
docker run --rm --env-file .env cairn-47:local
```

Run daily with the same key and store ID. Each process prints a JSON summary and exits. [First local run](evidence/first.json) · [Docker rerun](evidence/docker.json) · [Test output](evidence/tests.txt). These runs used public Zendesk data without a live upload. Hosted scheduling and a live Playground screenshot are pending.

### Design

Zendesk pagination yields article bodies without page navigation. Each `data/articles/<id>.md` has a title and canonical URL. The job splits on paragraphs, lines or words, falling back to UTF-8 boundaries. Each part repeats the source header. A 4,000-byte ceiling keeps it within one 4,096-token server chunk with zero overlap, so completed part uploads count as embedded chunks.

Live sync compares SHA-256 digests and part numbers against the store's file attributes. It detaches superseded parts only after replacements finish. It does not purge disappeared articles or delete underlying OpenAI Files. Local mode uses separate hashes and never marks a file as uploaded. The CLI rejects source lines outside the retrieved set.

### Live verification

Open [Playground](https://platform.openai.com/playground), use the exact text from `prompt.txt`, enable File Search with the same store and ask the sample question above. Check the steps against the [single-video guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns). Capture the question, answer and cited URL together, excluding keys and account details.
