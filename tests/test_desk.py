import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app import app
from desk import analysis, github, source, store, worker


class DeskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        for key, val in (("ROOT", root), ("TEMP", root / "work")):
            mock = patch.object(store, key, val)
            mock.start()
            self.addCleanup(mock.stop)
        store.setup()
        self.config = {**store.DEFAULTS, "api_key": "local-test", "model": "test"}
        self.client = app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as sess:
            self.csrf = sess["csrf"]

    def post(self, path, **data):
        return self.client.post(path, data={"csrf": self.csrf, **data})

    def test_douyin_connection_saves_only_after_reading_favorites(self):
        path = "/settings/douyin/connect"
        self.post("/settings", group="source", cookie="sessionid=old")
        self.assertEqual(self.client.post(path).status_code, 403)
        with patch.object(source, "connect_douyin", return_value="sessionid=new"):
            with patch.object(source, "read_pages", side_effect=store.Problem("读取失败")):
                self.assertEqual(self.post(path).status_code, 400)
                self.assertEqual(store.settings()["cookie"], "sessionid=old")
            with patch.object(source, "read_pages", return_value=(p for p in [([], 0, False)])):
                response = self.post(path)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"sessionid", response.data)
        self.assertEqual(store.settings()["cookie"], "sessionid=new")

    def item(self, key="1234"):
        return source.normalize(
            {
                "aweme_id": key,
                "images": [{"url_list": ["https://example.test/photo"]}],
                "desc": "author text must stay temporary",
            },
            "",
        )

    @staticmethod
    def output(projects=None):
        return {
            "summary": "作者展示了一种做法",
            "category": "经验分享",
            "projects": projects or [],
        }

    @staticmethod
    def info(slug="example/demo"):
        return {
            "slug": slug,
            "summary": "仓库用途",
            "category": "开发工具",
            "stars": 10,
            "forks": 2,
        }

    def run_sync(self, items):
        def pages(_):
            yield items[:1]
            yield items[1:]

        with store.db() as c:
            run = c.execute(
                "INSERT INTO runs(started,state) VALUES(?,'running')",
                (store.now().isoformat(),),
            ).lastrowid
        with patch.object(source, "collection_pages", pages):
            self.assertTrue(worker.lock.acquire(False))
            worker.execute(run, self.config, worker.sync)
        with store.db() as c:
            return dict(c.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone())

    def test_collection_date_boundary_and_unknown(self):
        a = datetime(2026, 1, 10, 23, 59, 59, tzinfo=store.ZONE).timestamp()
        row = {
            "aweme_id": "123",
            "create_time": int(a) - 86400,
            "collect_time": int(a * 1000),
        }
        one = source.normalize(row, "collect_time")
        two = source.normalize(
            {**row, "aweme_id": "124", "collect_time": a + 1}, "collect_time"
        )
        three = source.normalize({**row, "aweme_id": "125"}, "")
        four = source.normalize({"aweme_id": "126", "create_time": a}, "collect_time")
        store.index_items([one, two, three, four, one])
        self.assertEqual(
            [r["id"] for r in store.collection_view("2026-01-10")], ["123"]
        )
        self.assertEqual(
            [r["id"] for r in store.collection_view("2026-01-11")], ["124"]
        )
        self.assertEqual(len(store.collection_view("unknown")), 2)
        self.assertEqual(len(store.collection_view("all")), 4)

    def test_collection_search_date_range_and_pagination(self):
        items = [
            {**self.item(str(key)), "collected": "2026-01-11T00:00:00+08:00"}
            for key in range(100, 121)
        ]
        unknown = self.item("200")
        older = {**self.item("201"), "collected": "2026-01-09T23:59:59+08:00"}
        store.index_items([*items, unknown, older])
        for item in [*items, unknown, older]:
            store.save_analysis(
                item["id"], {**self.output(), "summary": f"Markdown 示例 {item['id']}"}
            )

        filters = dict(q="markdown", start="2026-01-10", end="2026-01-11",
                       category="经验分享", tag="none")
        first = self.client.get("/", query_string=filters).get_data(as_text=True)
        self.assertEqual(first.count('class="entry"'), 20)
        self.assertIn("共 21 条", first)
        self.assertIn("Markdown 示例 120", first)
        self.assertNotIn("Markdown 示例 100", first)
        last = self.client.get("/", query_string={**filters, "p": 999}).get_data(as_text=True)
        self.assertEqual(last.count('class="entry"'), 1)
        self.assertIn("Markdown 示例 100", last)
        self.assertIn("start=2026-01-10", last)
        pending = self.client.get("/?time=unknown&q=markdown").get_data(as_text=True)
        self.assertEqual(pending.count('class="entry"'), 1)
        self.assertIn("Markdown 示例 200", pending)

        item = items[0]
        store.save_analysis(item["id"], self.output([{"name": "Editor Kit", "slug": "example/editor"}]))
        found = self.client.get("/?q=EDITOR+KIT").get_data(as_text=True)
        self.assertEqual(found.count('class="entry"'), 1)
        self.assertIn("Editor Kit", found)

    def test_photo_without_github_survives_retry_and_cleans_files(self):
        def download(_, path):
            Image.new("RGB", (24, 24)).save(path, "PNG")

        with (
            patch.object(analysis, "download", download),
            patch.object(analysis, "call", return_value=self.output()) as model,
            patch.object(github, "get") as lookup,
        ):
            self.assertEqual(self.run_sync([self.item()])["state"], "done")
            self.run_sync([self.item()])
            self.assertEqual(model.call_count, 1)
            self.assertFalse(lookup.called)
        (row,) = store.collection_view("all", tag="none")
        self.assertEqual(row["projects"], [])
        self.assertEqual(row["clues"], [])
        self.assertTrue(row["summary"])
        self.assertEqual(list(store.TEMP.iterdir()), [])
        html = self.client.get("/?day=all&tag=none").get_data(as_text=True)
        self.assertIn("未提及 GitHub", html)
        self.assertIn("作者展示", html)
        self.assertNotIn("author text", html)

    def test_invalid_model_result_does_not_label_as_none_and_files_removed(self):
        def fail(_, item, path):
            (path / "transcript").write_text("sensitive transcript")
            return analysis.validate({"summary": "摘要", "category": "其他"})

        with patch.object(analysis, "analyze", fail):
            self.assertEqual(self.run_sync([self.item()])["state"], "partial")
        self.assertEqual(store.collection_view("all", tag="none"), [])
        self.assertEqual(store.collection_view("all")[0]["state"], "error")
        self.assertEqual(list(store.TEMP.iterdir()), [])
        with patch.object(analysis, "analyze", return_value=self.output()):
            self.run_sync([self.item()])
        self.assertEqual(store.collection_view("all")[0]["tag"], "none")

    def test_repository_shared_and_open_state_survives_upsert(self):
        result = self.output([{"name": "Demo", "slug": "Example/Demo"}])
        with (
            patch.object(analysis, "analyze", return_value=result),
            patch.object(github, "project", return_value=self.info()),
        ):
            self.run_sync([self.item(), self.item("4567")])
            self.assertEqual(self.post("/open/example/demo").status_code, 303)
            self.run_sync([self.item("5678")])
        (lib,) = store.library()
        self.assertEqual(len(lib["sources"]), 3)
        self.assertEqual(lib["opened"], 1)
        self.assertEqual(len(store.collection_view("all", tag="github")), 3)
        self.assertIn(
            "example/demo", self.client.get("/projects?opened=1").get_data(as_text=True)
        )

    def test_github_failure_retries_only_the_clue_and_never_guesses_name(self):
        result = self.output([{"name": "Demo", "slug": None}])
        with (
            patch.object(analysis, "analyze", return_value=result),
            patch.object(github, "candidates", side_effect=store.Problem("暂时失败")),
        ):
            self.assertEqual(self.run_sync([self.item()])["state"], "partial")
        with (
            patch.object(github, "candidates", return_value=["a/demo", "b/demo"]),
            patch.object(analysis, "analyze") as media,
        ):
            self.assertEqual(worker.enrich(self.config), [])
            media.assert_not_called()
        (row,) = store.collection_view("all", tag="review")
        self.assertEqual(row["projects"], [])
        (clue,) = row["clues"]
        self.assertEqual(clue["options"], ["a/demo", "b/demo"])
        with patch.object(github, "project", return_value=self.info("b/demo")):
            response = self.post(
                "/confirm/" + str(clue["id"]), slug="https://github.com/b/demo"
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(store.collection_view("all")[0]["tag"], "github")

    def test_recovery_and_settings_secret_is_hidden(self):
        crash = store.TEMP / "task-abandoned"
        crash.mkdir()
        (crash / "video").touch()
        store.recover()
        self.assertFalse(crash.exists())
        self.assertEqual(self.client.post("/settings").status_code, 403)
        self.post("/settings", api_key="private-apikey", cookie="private-cookie")
        html = self.client.get("/settings").get_data(as_text=True)
        self.assertNotIn("private-apikey", html)
        self.assertNotIn("private-cookie", html)
        self.post("/settings", model="vision", api_key="")
        self.assertEqual(store.settings()["api_key"], "private-apikey")
        self.post("/settings", provider="anthropic", api_key="")
        self.assertEqual(store.settings()["provider"], "openai")

    def test_model_autosave_is_scoped_and_used_by_tests(self):
        self.post("/settings", api_key="old-key", daily="08:00")
        rejected = self.post("/settings", group="model", base_url="https://gateway.example/v1")
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(store.settings()["base_url"], "")

        saved = self.post(
            "/settings", group="model", base_url="https://gateway.example/v1",
            api_key="new-key", model="vision", daily="10:00",
        )
        self.assertEqual(saved.json["saved"], {"api_key": True})
        self.assertEqual(store.settings()["daily"], "08:00")
        self.assertNotIn("new-key", saved.get_data(as_text=True))
        with (
            patch.object(analysis, "list_models", return_value=["vision"]) as list_models,
            patch.object(analysis, "vision_probe", return_value="识别成功") as probe,
        ):
            self.assertEqual(self.post("/test/models").json["models"], ["vision"])
            self.assertEqual(list_models.call_args.args[0]["api_key"], "new-key")
            self.assertEqual(list_models.call_args.args[0]["base_url"], "https://gateway.example/v1")
            self.assertEqual(self.post("/test/ai").json["message"], "识别成功")
            self.assertEqual(probe.call_args.args[0]["model"], "vision")

        self.post("/settings", group="source", cookie="sample", time_field=store.CURSOR_TIME)
        self.assertEqual(store.settings()["cookie"], "sample")
        self.assertEqual(store.settings()["time_field"], "")
        cleared = self.post("/settings", group="model", clear_api_key="on")
        self.assertEqual(cleared.json["saved"], {"api_key": False})
        self.assertEqual(store.settings()["api_key"], "")

    def test_video_without_speech_still_analyzes_frames(self):
        def movie(_, path):
            analysis.command(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=green:s=160x120:d=1",
                    "-c:v",
                    "mpeg4",
                    "-f",
                    "mp4",
                    str(path),
                ]
            )

        item = self.item()
        item.update(images=[], video=["sample"])
        with (
            patch.object(analysis, "download", movie),
            patch.object(analysis, "call", return_value=self.output()) as model,
        ):
            self.run_sync([item])
            self.assertEqual(len(model.call_args.args[3]), 4)
        self.assertEqual(list(store.TEMP.iterdir()), [])

    def test_singleton_cursor_is_bound_to_one_visible_post(self):
        raw = {"aweme_id": "1", "create_time": 1600000000}
        page = {"aweme_list": [raw], "cursor": 1700000000123456}
        self.assertEqual(source.single_item_time(page), source.timestamp(1700000000))
        for changes in (
            {"cursor": 0},
            {"cursor": 1700000000},
            {"cursor": 9900000000000000},
            {"aweme_list": []},
            {"aweme_list": [raw, raw]},
            {"invalid_item_count": 1},
            {"disabled_item_ids": ["2"]},
            {"aweme_list": [{"create_time": 1710000000}]},
        ):
            self.assertIsNone(source.single_item_time({**page, **changes}))
        self.assertIsNone(source.single_item_time(page, page["cursor"]))

    def test_date_sync_resumes_and_prioritizes_cached_time_from_bulk_index(self):
        config = {**self.config, "time_field": store.CURSOR_TIME}
        order = [9, 8, 7, 6]
        starts = []

        def read(cfg, *, single, after=0):
            starts.append(after)
            for n in order:
                if not after or n < after:
                    row = self.item(str(n))
                    row["collected"] = (
                        store.yesterday() + "T20:00:00+08:00"
                        if n >= 9
                        else "2020-01-01T09:00:00+08:00"
                    )
                    yield [row], n, n != 6

        with patch.object(source, "read_pages", read):
            worker.sync_collection_times(config, history_batch=1)
            self.assertEqual(starts, [0])
            self.assertEqual(len(store.collection_view("all")), 2)
            order.insert(0, 10)
            worker.sync_collection_times(config, history_batch=5)
            self.assertEqual(starts, [0, 0, 8])
            self.assertEqual(len(store.collection_view("all")), 5)
            worker.sync_collection_times(config)
            self.assertEqual(starts, [0, 0, 8, 0])

        def bulk(cfg):
            yield [self.item("9")]

        pending = {}
        with patch.object(source, "collection_pages", bulk):
            worker.collect_index(0, config, pending)
        self.assertTrue(pending["9"]["collected"].startswith(store.yesterday()))

    def test_browser_reads_two_favorite_pages(self):
        from playwright.sync_api import Browser

        original_context = Browser.new_context
        times = []

        def new_context(browser, **options):
            context = original_context(browser, **options)

            def fixture(route):
                url = route.request.url
                if "listcollection/" in url:
                    second = "page=2" in url
                    times.append(second)
                    route.fulfill(
                        json={
                            "status_code": 0,
                            "has_more": int(not second),
                            "aweme_list": [
                                {
                                    "aweme_id": "222" if second else "111",
                                    "collect_time": 1700000000,
                                    "create_time": 1600000000,
                                }
                            ],
                        }
                    )
                elif "/user/self" in url:
                    route.fulfill(
                        content_type="text/html",
                        body="""<body style="height:8000px">
                        <script>const url='/aweme/v1/web/aweme/listcollection/';
                        fetch(url+'?page=1');
                        addEventListener('wheel',()=>fetch(url+'?page=2'),{once:true});</script></body>""",
                    )
                else:
                    route.abort()

            context.route("**/*", fixture)
            return context

        with patch.object(Browser, "new_context", new_context):
            pages = list(
                source.collection_pages(
                    {
                        **self.config,
                        "cookie": "sessionid=test-only",
                        "time_field": "collect_time",
                    }
                )
            )
        self.assertEqual([p[0]["id"] for p in pages], ["111", "222"])
        self.assertEqual(times, [False, True])
        self.assertEqual(pages[0][0]["collected"], source.timestamp(1700000000))

    def test_singleton_paging_resumes_after_removed_favorite(self):
        from urllib.parse import parse_qs

        from playwright.sync_api import Browser

        before = 1700000003000000
        removed = 1700000002000000
        visible = 1700000001000000
        original_context = Browser.new_context
        received = []

        def make_context(browser, **options):
            context = original_context(browser, **options)

            def fixture(route):
                if "/user/self" in route.request.url:
                    route.fulfill(
                        content_type="text/html",
                        body="""<script>
                    fetch('/aweme/v1/web/aweme/listcollection/',{method:'POST',
                        body:new URLSearchParams({cursor:'0',count:'10'})});</script>""",
                    )
                elif "listcollection" in route.request.url:
                    params = parse_qs(route.request.post_data)
                    received.append((int(params["cursor"][0]), int(params["count"][0])))
                    if received[-1][0] == before:
                        route.fulfill(
                            json={
                                "status_code": 0,
                                "cursor": removed,
                                "has_more": 1,
                                "aweme_list": None,
                                "disabled_item_ids": ["2"],
                            }
                        )
                    else:
                        route.fulfill(
                            json={
                                "status_code": 0,
                                "cursor": visible,
                                "has_more": 0,
                                "aweme_list": [
                                    {"aweme_id": "3", "create_time": 1600000000}
                                ],
                            }
                        )
                else:
                    route.abort()

            context.route("**/*", fixture)
            return context

        cfg = {
            **self.config,
            "time_field": store.CURSOR_TIME,
            "cookie": "sessionid=test-only",
        }
        with patch.object(Browser, "new_context", make_context):
            rows = list(source.read_pages(cfg, single=True, after=before))
        self.assertEqual(received, [(before, 1), (removed, 1)])
        self.assertEqual(rows[0], ([], removed, True))
        self.assertEqual(
            rows[1][0][0]["collected"], source.timestamp(visible // 1000000)
        )

    def test_partial_scan_keeps_finished_items_and_never_claims_complete_index(self):
        def broken(_config):
            yield [self.item()]
            raise store.Problem("第二页未读到")

        with store.db() as c:
            key = c.execute(
                "INSERT INTO runs(state,started) VALUES('running',?)",
                (store.now().isoformat(),),
            ).lastrowid
        with (
            patch.object(source, "collection_pages", broken),
            patch.object(analysis, "analyze", return_value=self.output()),
        ):
            state, detail = worker.sync(key, self.config)
        self.assertEqual(state, "partial")
        self.assertIn("第二页未读到", detail)
        self.assertEqual(store.collection_view("all")[0]["tag"], "none")
        with store.db() as c:
            self.assertFalse(
                c.execute("SELECT * FROM meta WHERE key='last_index'").fetchone()
            )

    def test_providers_send_images_and_read_json(self):
        for provider in ("openai", "anthropic"):
            result = self.output()
            raw = json.dumps(result, ensure_ascii=False)
            wire = (
                {"content": [{"type": "text", "text": raw}]}
                if provider == "anthropic"
                else {"choices": [{"message": {"content": raw}}]}
            )
            with patch("desk.analysis.requests.post") as post:
                post.return_value.status_code = 200
                post.return_value.json.return_value = wire
                self.assertEqual(
                    analysis.call(
                        {**self.config, "provider": provider},
                        "instruction",
                        "text",
                        [b"img"],
                    ),
                    result,
                )
                parts = post.call_args.kwargs["json"]["messages"][-1]["content"]
                self.assertIn(parts[-1]["type"], ("image", "image_url"))


if __name__ == "__main__":
    unittest.main()
