import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

import app
import audit
import excel

KNOWN = "US8968688B2"
ABSENT = "US999999999999B2"


def event(q, state, name="search"):
    return dict(tool=name, query=q, result=app.tool(name, q, state))


class Regression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = Path(tmp.name) / "library.sqlite"
        with patch.object(app, "DB", db_path):
            app.init()
        db = app.sqlite3.connect(db_path)
        self.addCleanup(db.close)
        self.s = app.state(db)

    def test_seed_and_aliases(self):
        stats = self.s["stats"]
        self.assertEqual(
            (stats["total"], len(stats["regions"]), len(stats["topics"])), (79, 10, 8)
        )
        topic = "Редкоземельные элементы"
        expected = {
            r["publication_number"]
            for r in self.s["rows"]
            if r["search_topic"] == topic
        }
        self.assertEqual(len(expected), 10)
        for term in [topic, "rare earth", "rare earth elements", "РЗЭ", "REE"]:
            for field in ("topic", "q"):
                with self.subTest(term=term, field=field):
                    res = app.tool("search", {field: term}, self.s)
                    self.assertEqual((res["total"], res["category"]), (10, 10))
                    self.assertEqual(
                        {r["publication_number"] for r in res["records"]}, expected
                    )
                    if field == "q":
                        self.assertEqual(res["direct"], 6)
        self.assertEqual(app.tool("search", "rare earth", self.s)["literal"], 6)
        self.assertEqual(app.tool("search", "РЗЭ", self.s)["literal"], 0)

    def test_topic_filters(self):
        for term in (
            "concrete and aggregates",
            "geopolymers",
            "ash and slag",
            "bricks",
            "microspheres",
            "recycling",
            "rare earth elements",
            "sorbents",
        ):
            result = app.tool("statistics", dict(topic=term), self.s)
            self.assertEqual(list(result["topics"]), [app.ALIASES[term]])

    def test_required_id(self):
        res = app.tool("search", "rare earth " + KNOWN, self.s)
        self.assertEqual([r["publication_number"] for r in res["records"]], [KNOWN])
        res = app.tool("search", "rare earth " + ABSENT, self.s)
        self.assertEqual(res["records"], [])
        self.assertEqual(res["missing_ids"], [ABSENT])

    def test_compare(self):
        res = app.tool("compare", f"{KNOWN}, {ABSENT} {KNOWN}", self.s)
        self.assertEqual(res["requested_ids"], [KNOWN, ABSENT])
        self.assertEqual(res["found_ids"], [KNOWN])
        self.assertEqual(res["missing_ids"], [ABSENT])
        self.assertFalse(res["comparable"])
        self.assertEqual(res["total"], 1)

    def test_links(self):
        row = next(r for r in self.s["rows"] if r["publication_number"] == KNOWN)
        good = row["url"]
        for url in (
            good,
            None,
            good + "?next=other",
            good.replace(KNOWN, ABSENT),
            good.replace("google.com", "google.com.example.org"),
        ):
            row["url"] = url
            for name in ("search", "compare"):
                result = app.tool(name, KNOWN, self.s)
                self.assertEqual(
                    result["records"][0]["url"], good if url == good else ""
                )

    def test_audit(self):
        log = [event(dict(q=f"{KNOWN} {ABSENT}"), self.s, "compare")] * 2
        result = audit.check_sources(
            log, ABSENT, f"{ABSENT} не найден. {KNOWN} и EP12345A1"
        )
        self.assertEqual(result["unique_count"], 1)
        self.assertEqual(result["tool_calls"], 2)
        self.assertEqual(result["missing_ids"], [ABSENT])
        self.assertEqual(result["unverified_ids"], ["EP12345A1"])
        self.assertEqual(
            audit.check_sources(log, ABSENT, ABSENT + " найден")["unverified_ids"],
            [ABSENT],
        )
        self.assertEqual(
            audit.check_sources(log, "", ABSENT + " отсутствует")["unverified_ids"],
            [ABSENT],
        )

    def test_pages(self):
        log = [event(dict(q="", page=i), self.s) for i in range(1, 9)]
        self.assertTrue(audit.check_sources(log[:1] * 8, "", "")["warnings"])
        self.assertFalse(audit.check_sources(log, "", "")["warnings"])

    def test_table(self):
        table = "| Утверждение | Статус | Основание |\n| --- | --- | --- |\n"
        answer, counts, warning = audit.count_claims(
            table
            + "".join(
                f"| Тезис {i} | {status} | Поле |\n"
                for i, status in enumerate(audit.STATUSES)
            )
            + "Всего 55"
        )
        self.assertFalse(warning)
        self.assertEqual(sum(counts.values()), 4)
        self.assertIn("не подтверждено — 2", answer)
        self.assertNotIn("55", answer)
        self.assertTrue(audit.count_claims(table + "| Тезис | Да | Поле |")[2])

    def test_report(self):
        args = json.dumps(dict(q="rare earth", reasoning="hidden", token="test-token"))
        responses = iter(
            [
                dict(
                    tool_calls=[
                        dict(id="id", function=dict(name="search", arguments=args))
                    ]
                ),
                dict(
                    content=KNOWN + " Authorization: Bearer private-token",
                    reasoning_content="hidden",
                ),
            ]
        )
        result = app.agent(
            dict(key="my-api-key", question=KNOWN + " my-api-key token=secret-value"),
            self.s,
            lambda *_: next(responses),
        )
        report = result["report"]
        self.assertEqual(report["calls"], 2)
        self.assertEqual(report["tool_calls"], 1)
        self.assertEqual(report["log"][0]["result"]["total"], 1)
        self.assertEqual(report["parameters"], app.PARAMETERS)
        self.assertEqual(report["model"], app.MODEL)
        self.assertEqual(report["system_prompt"], (app.ROOT / "prompt.txt").read_text())
        for secret in (
            "my-api-key",
            "Authorization",
            "private-token",
            "secret-value",
            "hidden",
            "test-token",
        ):
            self.assertNotIn(secret, json.dumps(report))

    def test_workbook(self):
        book = load_workbook(BytesIO(excel.export(self.s)))
        sheet = book["Патентная библиотека"]
        self.assertEqual(sheet.max_row, 80)
        for index, row in enumerate(self.s["rows"], 2):
            self.assertEqual(sheet.cell(index, 12).hyperlink.target, row["url"])
            self.assertEqual(sheet.cell(index, 1).value, row["publication_number"])

    def test_startup(self):
        import errno
        from unittest.mock import MagicMock

        fake = MagicMock(server_port=8032)
        for errors in ([], [OSError(errno.EADDRINUSE, "busy")]):
            with patch("app.init"), patch(
                "app.ThreadingHTTPServer", side_effect=errors + [fake]
            ) as factory, patch("app.webbrowser.open") as browser:
                app.main()
                browser.assert_called_once_with("http://127.0.0.1:8032")
                self.assertEqual(
                    factory.call_args.args[0], ("127.0.0.1", 0 if errors else 8032)
                )
                fake.serve_forever.assert_called_once()
                fake.reset_mock()

    def test_limit_and_continuation_report(self):
        call = dict(
            id="a", function=dict(name="search", arguments=json.dumps({"q": KNOWN}))
        )
        replies = iter(
            [
                dict(tool_calls=[call] * 5),
                dict(content="Начало", _finish="length"),
                dict(content=" и конец", _finish="stop"),
            ]
        )
        res = app.agent(
            dict(key="dummy-key", question=KNOWN), self.s, lambda *_: next(replies)
        )
        report = res["report"]
        self.assertEqual(
            (report["tool_calls"], report["calls"], report["unique_count"]), (4, 3, 1)
        )
        self.assertEqual(report["answer"], "Начало и конец")
        self.assertTrue(report["warnings"])
