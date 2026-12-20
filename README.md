# dk117

A Python job syncs OptiSigns help articles to an OpenAI vector store. The CLI searches that store and answers with citations using [this prompt](prompt.txt).

### Run locally · Python 3.12

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp -n .env.sample .env     # Set API_KEY in .env for live requests
python main.py             # Save the printed VECTOR_STORE_ID in .env
python ask.py "How do I add a YouTube video?"
```

Without a key, run `python main.py --scrape-only` or `python -m unittest discover -s tests -v`. For a single Docker run, use `docker build -t main.py .` then `docker run --rm --env-file .env main.py`.

### Daily sync

[GitHub Actions](https://github.com/KhoaDao03/dk117/actions/workflows/daily.yml) runs at 06:17 UTC using secrets `API_KEY` and `VECTOR_STORE_ID`. [Run 1](https://github.com/KhoaDao03/dk117/actions/runs/50586368185) and [run 2](https://github.com/KhoaDao03/dk117/actions/runs/50586461720) each skipped all 399 unchanged articles and uploaded zero files.

The scraper saves `data/articles/<id>.md` from Zendesk. Each part repeats the title and URL, splitting at paragraph, line or word boundaries when possible. The 4,000-byte limit keeps each part within one 4,096-token chunk without overlap. The first load indexed 905 parts. Subsequent runs compare SHA-256 hashes and part numbers, upload only changes and detach old versions after indexing succeeds.

### Playground · How do I add a YouTube video?

Three views of one response citing the [YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns).

<a href="evidence/playground-question.jpg"><img src="evidence/playground-question.jpg" width="31%" alt="Question and File Search"></a> <a href="evidence/playground-answer.jpg"><img src="evidence/playground-answer.jpg" width="31%" alt="Answer"></a> <a href="evidence/playground-citation.jpg"><img src="evidence/playground-citation.jpg" width="31%" alt="Cited article"></a>
