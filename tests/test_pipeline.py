import json
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from openai import OpenAI

from ask import FALLBACK, answer
from indexer import chunks, get_store, local_delta, sync
from scrape import Article, HOST, normalize, scrape

URL = f"https://{HOST}/hc/en-us/articles/42-Video"
ITEM = dict(id=42, title="Video", html_url=URL, body="<p>Hello</p>")
DOC = Article("42", "Video", URL, "Choose Apps.")


class ScrapeTests(unittest.TestCase):
    def test_markup(self):
        article = normalize(dict(ITEM, body="""
          <nav>Remove</nav><aside>Remove</aside><div class="ads">Remove</div>
          <h2>Setup</h2><a href="../other">More</a>
          <a href="#demo">Demo</a><a name="demo"></a>
          <pre><code class="language-python">if x &lt; y:
    print("ok")</code></pre><script>Remove</script>"""))
        for fragment in ("## Setup", "[More](../other)", '[Demo](#demo)', '<a id="demo">',
                         '```python\nif x < y:\n    print("ok")\n```', "Article URL: " + URL):
            self.assertIn(fragment, article.markdown)
        self.assertNotIn("Remove", article.markdown)

    @patch("scrape.time.sleep")
    def test_retry_pagination_and_deduplication(self, sleep):
        pages = iter([(429, {}), (200, {"articles": [ITEM], "next_page": f"https://{HOST}/page2"}),
                      (200, {"articles": [ITEM, dict(ITEM, id=2, draft=True)], "next_page": None})])

        def respond(request):
            code, data = next(pages)
            return httpx.Response(code, json=data, headers={"Retry-After": "2"})

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            self.assertEqual([a.id for a in scrape(client)], ["42"])
        sleep.assert_called_once_with(2)

    def test_foreign_next_page_rejected(self):
        reply = {"articles": [], "next_page": "https://example.net/next"}
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply))) as client:
            with self.assertRaises(ValueError):
                scrape(client)

    def test_unicode_and_boundaries(self):
        article = Article("42", "Video", URL, "漢字" * 2200 + "\n\nA new paragraph " * 220)
        pieces = list(chunks(article))
        self.assertTrue(all(len(p) <= 4000 for p in pieces))
        self.assertEqual("".join(p.decode().removeprefix(article.header) for p in pieces), article.body)

    def test_local_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hashes.json"
            self.assertEqual(local_delta([DOC], path)["added"], 1)
            self.assertEqual(local_delta([DOC], path)["skipped"], 1)
            self.assertEqual(local_delta([normalize(ITEM)], path)["updated"], 1)


class StoreTests(unittest.TestCase):
    def test_failed_replacement_leaves_previous_version(self):
        client = Mock()
        files = client.vector_stores.files
        files.list.return_value = [SimpleNamespace(id="old", attributes={
            "owner": "dk117-v1", "article": "42", "digest": "old"}, status="completed")]
        files.create_and_poll.return_value.status = "failed"
        with self.assertRaises(RuntimeError):
            sync(client, "vs_test", [DOC])
        files.delete.assert_not_called()

    def test_batch_attributes_and_count(self):
        client = Mock()
        client.vector_stores.files.list.return_value = []
        client.files.create.side_effect = [SimpleNamespace(id="a"), SimpleNamespace(id="b")]
        batch = client.vector_stores.file_batches
        batch.create.return_value = SimpleNamespace(
            status="completed", file_counts=SimpleNamespace(completed=2))
        other = Article("43", "Second", URL, "Content")
        report = sync(client, "vs", [DOC, other], workers=1)
        self.assertEqual(report["chunks_embedded"], 2)
        payload = batch.create.call_args.kwargs["files"]
        self.assertEqual([p["attributes"]["article"] for p in payload], ["42", "43"])
        self.assertTrue(all(p["chunking_strategy"]["type"] == "static" for p in payload))

    def test_overlapping_sync_is_rejected(self):
        client = Mock()
        client.vector_stores.files.list.return_value = [SimpleNamespace(status="in_progress")]
        with self.assertRaisesRegex(RuntimeError, "still indexing"):
            sync(client, "vs", [DOC])
        client.files.create.assert_not_called()

    def test_real_sdk_against_local_http_fixture(self):
        # Exercise multipart Files upload, attachment, polling, listing and replacement.
        records, uploaded = {}, []

        class API(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, value):
                body = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path.endswith("/files"):
                    return self.reply(dict(object="list", data=list(records.values()), has_more=False))
                if path.endswith("/vector_stores"):
                    return self.reply(dict(object="list", data=[], has_more=False))
                self.reply(records[path.split("/")[-1]])

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path == "/v1/vector_stores":
                    return self.reply(dict(id="vs_test", object="vector_store"))
                if self.path == "/v1/files":
                    uploaded.append(data)
                    return self.reply(dict(id=f"file-{len(uploaded)}", object="file"))
                payload = json.loads(data)
                key = payload["file_id"]
                records[key] = dict(id=key, object="vector_store.file", vector_store_id="vs_test",
                                    attributes=payload["attributes"], status="completed")
                self.reply(records[key])

            def do_DELETE(self):
                key = self.path.split("/")[-1]
                del records[key]
                self.reply(dict(id=key, object="vector_store.file.deleted", deleted=True))

        with HTTPServer(("127.0.0.1", 0), API) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with OpenAI(api_key="fixture", base_url=f"http://127.0.0.1:{server.server_port}/v1",
                            max_retries=0, timeout=5) as client:
                    store = get_store(client, create=True)
                    self.assertEqual(sync(client, store, [DOC])["added"], 1)
                    self.assertEqual(sync(client, store, [DOC])["skipped"], 1)
                    self.assertEqual(sync(client, store, [normalize(ITEM)])["updated"], 1)
                    self.assertEqual(list(records), ["file-2"])
                    self.assertEqual(len(uploaded), 2)
                    self.assertIn(DOC.body.encode(), uploaded[0])
            finally:
                server.shutdown()
                thread.join()

    def test_citation_validation(self):
        client = Mock()
        client.vector_stores.search.return_value.data = [SimpleNamespace(
            content=[SimpleNamespace(text=DOC.markdown)])]
        client.responses.create.return_value.output_text = "Choose Apps.\nArticle URL: " + URL
        self.assertIn(URL, answer(client, "vs", "How?"))
        client.responses.create.return_value.output_text += "-invented"
        self.assertEqual(answer(client, "vs", "How?"), FALLBACK)

    def test_no_results_means_no_generation(self):
        client = Mock()
        client.vector_stores.search.return_value.data = []
        self.assertEqual(answer(client, "vs", "Other?"), FALLBACK)
        client.responses.create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
