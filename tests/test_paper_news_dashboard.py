"""Paper news against a real dashboard (application_layer.testing), its backend a process of its own on arXiv's pages
from a file (PAPER_NEWS_ARXIV: feed.canned) and the test home's clock (GALAXIA_CLOCK_BEHIND): opened with no panel, it
fetches the day's listing, keeps it and notifies the user; its schedule, run by the dashboard, does its work in its
process with no panel open; its tools answer through the dashboard."""
import json
import os
import time
import unittest
import unittest.mock

from test_paper_news import FOLDER, item, ny, rss  # noqa: E402 - (puts the app's folder on the path)

from application_layer.dashboard import app_schedules  # noqa: E402
from application_layer.testing import NOW, Dashboard, HomeBase, until  # noqa: E402
from backend import FAKE_ENV  # noqa: E402
from galaxia_app.app import CLOCK_ENV  # noqa: E402

FEED = "https://rss.arxiv.org/rss/cs.AI+cs.DB"
THURSDAY = rss("Thu, 01 Oct 2026 00:00:00 -0400",
               item("2610.00101", "Learned Indexes for Joins", "new", ("cs.DB", "cs.LG")),
               item("2610.00102", "Agents That Plan &amp; Query", "new", ("cs.AI",), "Mia Ruiz, Tom Ode"),
               item("2610.00103", "Vision for Tables", "cross", ("cs.CV", "cs.DB")))
FRIDAY = rss("Fri, 02 Oct 2026 00:00:00 -0400", item("2610.00201", "Friday's Paper", "new", ("cs.AI",)))


class DashboardTest(HomeBase):
    def setUp(self):
        super().setUp()
        self.pages = os.path.join(self.tmp.name, "arxiv.json")
        self.serve(THURSDAY)
        env = unittest.mock.patch.dict(os.environ, {FAKE_ENV: self.pages, CLOCK_ENV: repr(time.time() - NOW)})
        env.start()
        self.addCleanup(env.stop)
        self.d = Dashboard(apps=[FOLDER]).within(self)

    def serve(self, page: bytes) -> None:
        with open(self.pages, "w", encoding="utf-8") as fh:
            json.dump({FEED: page.decode()}, fh)

    def notices(self, inst) -> list:
        home = self.d.get("/api/home")
        g = next(g for g in home["gatherers"] if g["name"] == "g")
        return [n["title"] for n in ((g.get("apps") or {}).get(inst.id) or {}).get("notices", [])]

    def days(self, inst) -> dict:
        return {d["day"]: d["status"] for d in self.d.app_get("paper_news", inst, "state")["days"]}

    def test_opened_with_no_panel_it_fetches_the_day_and_tells_the_user_and_its_schedule_runs_in_its_process(self):
        inst = self.d.open("paper_news", "g")
        self.assertTrue(until(lambda: self.days(inst).get("2026-10-01") == "got", 30), self.days(inst))
        self.assertTrue(until(lambda: self.notices(inst), 10))
        self.assertEqual(self.notices(inst)[-1], "3 new papers · Thu, Oct 1")
        listed = self.d.post("/api/apps/call", {"app": "paper_news", "gatherer": "g", "instance": inst.id,
                                                "tool": "list", "args": {}})
        self.assertIn("2610.00102 [cs.AI] Agents That Plan & Query", listed["content"][0]["text"])
        # Friday's comes out: the dashboard's schedule runs the app's "listing" in its process, no panel open
        self.serve(FRIDAY)
        state = os.path.join(self.tmp.name, "schedules.json")
        s = app_schedules.Schedules(self.d.host, path=state, clock=lambda: NOW, threads=False, gatherers=lambda: ["g"])
        s.tick(NOW)                                               # first seen: from its next time on
        friday = ny(2026, 10, 2, 0, 20)                           # 00:20 in New York, Friday's listing out
        self.assertIn("paper_news/listing", s.tick(friday))
        self.assertTrue(s.state["paper_news/listing"]["last"]["ok"], s.state["paper_news/listing"])
        self.assertEqual(self.days(inst).get("2026-10-02"), "got")
        self.assertTrue(until(lambda: self.notices(inst) == ["1 new paper · Fri, Oct 2"], 10),   # Thursday's gone:
                        self.notices(inst))                                                  # of the same key


if __name__ == "__main__":
    unittest.main()
