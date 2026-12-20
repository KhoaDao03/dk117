# dk117

A daily Python job that turns the public English OptiSigns help center into searchable Markdown. The CLI retrieves passages from OpenAI and answers with [the required prompt](prompt.txt).

### Run locally · Python 3.12

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp -n .env.sample .env     # add API_KEY privately
python main.py --scrape-only
python main.py             # save the printed VECTOR_STORE_ID in .env
python ask.py "How do I add a YouTube video?"
python -m unittest discover -s tests -v
```

Only live sync and Q&A need an API key. The first sync creates a dedicated store or reuses one tagged for dk117. Use a single writer per store. Run once in Docker with `docker build -t dk117:local .` followed by `docker run --rm --env-file .env dk117:local`.

### Sync and verification

[Run 1](evidence/hosted-1.json) and [run 2](evidence/hosted-2.json) each skipped 399 unchanged articles and uploaded zero files. [All 905 indexed parts matched](evidence/store-check.json).

[Daily job and logs](https://github.com/KhoaDao03/dk117/actions/workflows/daily.yml) · [Tests](evidence/tests.txt)

GitHub Actions runs at 06:17 UTC daily or on manual dispatch. Set repository secrets `API_KEY` and `VECTOR_STORE_ID`. Each successful run saves a count report for 30 days.

The scraper follows Zendesk pagination, removes page clutter and saves each article with its URL in `data/articles/<id>.md`. Parts split at paragraphs, lines or words with a UTF-8 fallback. The repeated title and URL count toward a 4,000-byte limit so each part fits one 4,096-token server chunk without overlap. The job indexes batches of up to 100 files. SHA-256 hashes and part numbers on the remote files let fresh containers skip unchanged content. Old parts detach after replacements succeed. Withdrawn articles and raw OpenAI Files require separate review.

### Playground · How do I add a YouTube video?

The same conversation appears below in three consecutive views. File Search retrieved the [single-video guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns). See also the [CLI answer](evidence/sample-answer.md).

| Question and File Search | Instructions | Citation |
| --- | --- | --- |
| ![Question](evidence/playground-question.jpg) | ![Answer](evidence/playground-answer.jpg) | ![Source](evidence/playground-citation.jpg) |
