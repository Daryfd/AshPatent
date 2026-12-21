import unittest, app, tempfile
from pathlib import Path
from contextlib import closing


class Test(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        old = app.DB
        self.addCleanup(setattr, app, "DB", old)
        app.DB = Path(t.name) / "test"
        app.init()
        self.db = app.sqlite3.connect(app.DB)
        self.addCleanup(self.db.close)
        self.s = app.state(self.db)

    def test_repeat(self):
        self.assertEqual(app.ingest(self.db, app.SEED), {"Без изменений": 79})

    def test_diff(self):
        self.assertEqual(
            app.ingest(self.db, app.SEED.replace("alumina", "ALUMINA"))["Изменены"], 1
        )
        self.assertEqual(len(app.tool("changes", "", app.state(self.db))), 1)

    def test_search(self):
        self.assertEqual(
            app.tool("search", "alumina", self.s)["records"][0]["publication_number"],
            "US20100119426A1",
        )

    def test_readonly(self):
        self.assertIn("error", app.tool("delete", "", self.s))

    def test_loop_mock(self):
        def fake(msgs, *args):
            if len(msgs) == 2:
                return dict(
                    tool_calls=[
                        dict(
                            id="1",
                            type="function",
                            function=dict(name="statistics", arguments='{"q":""}'),
                        )
                    ]
                )
            return dict(content=str(app.json.loads(msgs[-1]["content"])["total"]))

        self.assertEqual(
            app.agent(dict(key="test", question="Сколько?"), self.s, fake)["answer"],
            "79",
        )

    def test_long_search(self):
        terms = iter(["rare earth", "coal ash", "fly ash", "rare earth elements"])

        def fake(msgs, tools, *args):
            if tools:
                q = next(terms)
                return dict(
                    tool_calls=[
                        dict(
                            id=str(len(msgs)),
                            type="function",
                            function=dict(
                                name="search", arguments=app.json.dumps(dict(q=q))
                            ),
                        )
                    ]
                )
            results = [
                app.json.loads(m["content"]) for m in msgs if m["role"] == "tool"
            ]
            return dict(content=results[0]["records"][0]["publication_number"])

        r = app.agent(
            dict(key="test", question="Редкоземельные элементы"), self.s, fake
        )
        self.assertEqual(r["calls"], 5)
        self.assertEqual(len(r["log"]), 4)
        self.assertIn("answer", r)

    def test_final_request(self):
        from unittest.mock import patch

        with patch("app.urllib.request.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = (
                b'{"choices":[{"message":{"content":"ok"}}]}'
            )
            app.generate([], [], "test", "test")
            self.assertNotIn("tools", app.json.loads(send.call_args.args[0].data))

    def test_migrate_02(self):
        self.db.executescript("DROP TABLE personal; DROP TABLE imports;")
        before = [
            self.db.execute("SELECT * FROM " + t).fetchall()
            for t in ("docs", "history")
        ]
        app.init()
        app.init()
        self.assertEqual(
            before,
            [
                self.db.execute("SELECT * FROM " + t).fetchall()
                for t in ("docs", "history")
            ],
        )
        self.assertEqual(app.state(self.db)["imports"], [])

    def test_stats(self):
        a = self.s["stats"]
        self.assertEqual(
            (
                a["total"],
                len(a["regions"]),
                len(a["topics"]),
                a["review"],
                a["favorites"],
            ),
            (79, 10, 8, 56, 0),
        )
        for field in ("topics", "regions", "years"):
            self.assertEqual(sum(a[field].values()), 79)
        self.assertEqual(app.tool("statistics", dict(region="US"), self.s)["total"], 31)
        self.assertEqual(
            app.tool("statistics", dict(start="2025-01-01", end="2025-12-31"), self.s)[
                "total"
            ],
            4,
        )

    def test_all_pages(self):
        numbers = []
        for page in range(1, 9):
            res = app.tool("search", dict(q="", page=page), self.s)
            self.assertEqual(res["total"], 79)
            numbers.extend(r["publication_number"] for r in res["records"])
        self.assertEqual(len(set(numbers)), 79)
        self.assertEqual(
            len(app.tool("compare", " ".join(numbers[:3]), self.s)["records"]), 3
        )

    def test_terms(self):
        for q in ["rare earth", "редкоземельные элементы"]:
            result = app.tool("search", q, self.s)
            self.assertEqual(
                (result["category"], result["direct"], result["total"]), (10, 6, 10)
            )
        self.assertEqual(
            app.tool("search", "глинозем", self.s)["records"][0]["publication_number"],
            "US20100119426A1",
        )
        self.assertEqual(
            app.tool("search", dict(topic="Редкоземельные"), self.s)["total"], 10
        )
        for a, b in [
            ("coal fly ash", "зола-унос"),
            ("bottom ash", "донная зола"),
            ("coal ash", "угольная зола"),
            ("geopolymer", "геополимер"),
            ("cenospheres", "микросферы"),
        ]:
            self.assertEqual(
                app.tool("search", a, self.s)["total"],
                app.tool("search", b, self.s)["total"],
            )

    def test_personal(self):
        from unittest.mock import patch

        r = self.s["rows"][0]
        p = dict(id=r["publication_number"], favorite=True, key="test")
        app.personalize(self.db, p)
        with patch("app.generate", return_value=dict(content="Перевод")) as fake:
            app.personalize(self.db, p, True)
            fake.assert_called_once()
        app.ingest(self.db, app.SEED)
        s = app.state(self.db)
        self.assertEqual(len(s["history"]), 79)
        self.assertEqual(s["imports"][0]["counts"], {"Без изменений": 79})
        self.assertEqual(s["rows"][0]["title"], r["title"])
        self.assertEqual(s["rows"][0]["title_ru"], "Перевод")
        self.assertEqual(s["stats"]["favorites"], 1)
        app.personalize(self.db, dict(id=p["id"], favorite=False))
        self.assertEqual(app.state(self.db)["stats"]["favorites"], 0)

    def test_excel(self):
        from excel import export
        from openpyxl import load_workbook

        app.personalize(self.db, dict(id="US20100119426A1", favorite=True))
        s = app.state(self.db)
        s["rows"][0]["title"] = "=1+1"
        wb = load_workbook(app.io.BytesIO(export(s)))
        self.assertEqual(
            wb.sheetnames,
            ["Патентная библиотека", "Избранное", "Изменения", "Статистика"],
        )
        self.assertEqual(wb.worksheets[0].max_row, 80)
        self.assertEqual(wb.worksheets[0]["C2"].data_type, "s")
        self.assertEqual(wb.worksheets[1].max_row, 2)
        self.assertIn("US20100119426A1", wb.worksheets[1]["L2"].hyperlink.target)
        for ws in wb:
            self.assertEqual(ws.freeze_panes, "A2")
            self.assertTrue(ws.auto_filter.ref)

    def test_http_without_network(self):
        from types import SimpleNamespace
        from io import BytesIO

        def post(path, payload, origin="http://127.0.0.1:12345"):
            raw = app.json.dumps(payload).encode()
            request = (
                f"POST /{path} HTTP/1.0\r\nHost: 127.0.0.1:12345\r\nOrigin: {origin}\r\nContent-Length: {len(raw)}\r\n\r\n"
            ).encode() + raw
            output = BytesIO()
            socket = SimpleNamespace(
                makefile=lambda *args: BytesIO(request), sendall=output.write
            )
            app.Handler(socket, ("127.0.0.1", 1234), SimpleNamespace(server_port=12345))
            return output.getvalue().split(b"\r\n\r\n", 1)

        self.assertIn(b"403", post("favorite", {}, "https://example.org")[0])
        self.assertEqual(app.json.loads(post("data", {})[1])["stats"]["total"], 79)
        self.assertTrue(
            app.json.loads(
                post("favorite", dict(id="US20100119426A1", favorite=True))[1]
            )["favorite"]
        )
        self.assertEqual(
            app.json.loads(post("import", dict(csv=app.SEED))[1])["counts"],
            {"Без изменений": 79},
        )
        self.assertTrue(post("xlsx", {})[1].startswith(b"PK"))

    def check_partial(self,finish):
        replies=iter([dict(tool_calls=[dict(id='1',function=dict(name='statistics',arguments='{"q":""}'))]),
                      dict(content='От',_finish='length'),dict(content='вет',_finish=finish)])
        def mock(messages,tools,*_):
            if len(messages)>4:
                self.assertEqual(tools,[])
            return next(replies)
        r=app.agent(dict(key='test',question='Обзор'),self.s,mock)
        self.assertEqual(r['calls'],3)
        self.assertEqual(r['answer'],'Ответ')
        self.assertEqual(bool(r['warning']),finish=='length')

    def test_resume(self):
        self.check_partial('stop')

    def test_short_warning(self):
        self.check_partial('length')
