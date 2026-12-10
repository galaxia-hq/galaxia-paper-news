"""Paper news against a real platform (galaxia.testing), its backend a process of its own on arXiv's pages
from a file (PAPER_NEWS_ARXIV: feed.canned) and the test home's clock (GALAXIA_CLOCK_BEHIND): opened with no panel, it
fetches the day's listing, keeps it and notifies the user; its schedule, run by the platform, does its work in its
process with no panel open; its tools answer through the platform."""
import json
import os
import time
import unittest
import unittest.mock

from galaxia.testing import NOW, Platform, HomeBase, until
from galaxia_app.app import CLOCK_ENV

from galaxia_paper_news.backend import FAKE_ENV
from test_paper_news import FOLDER, item, ny, rss

FEED = "https://rss.arxiv.org/rss/cs.AI+cs.DB"
THURSDAY = rss("Thu, 01 Oct 2026 00:00:00 -0400",
               item("2610.00101", "Learned Indexes for Joins", "new", ("cs.DB", "cs.LG")),
               item("2610.00102", "Agents That Plan &amp; Query", "new", ("cs.AI",), "Mia Ruiz, Tom Ode"),
               item("2610.00103", "Vision for Tables", "cross", ("cs.CV", "cs.DB")))
FRIDAY = rss("Fri, 02 Oct 2026 00:00:00 -0400", item("2610.00201", "Friday's Paper", "new", ("cs.AI",)))


class PlatformTest(HomeBase):
    def setUp(self):
        super().setUp()
        self.pages = os.path.join(self.tmp.name, "arxiv.json")
        self.serve(THURSDAY)
        env = unittest.mock.patch.dict(os.environ, {FAKE_ENV: self.pages, CLOCK_ENV: repr(time.time() - NOW)})
        env.start()
        self.addCleanup(env.stop)
        self.d = Platform(apps=[FOLDER]).within(self)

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
        # Friday's comes out: the platform's schedule runs the app's "listing" in its process, no panel open
        self.serve(FRIDAY)
        s = self.d.schedules()                                    # its schedules, as the platform runs them
        s.tick(NOW)                                               # first seen: from its next time on
        friday = ny(2026, 10, 2, 0, 20)                           # 00:20 in New York, Friday's listing out
        self.assertIn("paper_news/listing", s.tick(friday))
        self.assertTrue(s.state["paper_news/listing"]["last"]["ok"], s.state["paper_news/listing"])
        self.assertEqual(self.days(inst).get("2026-10-02"), "got")
        self.assertTrue(until(lambda: self.notices(inst) == ["1 new paper · Fri, Oct 2"], 10),   # Thursday's gone:
                        self.notices(inst))                                                  # of the same key


    def test_its_own_agent_made_as_it_opens_is_the_one_asked(self):
        """(1.17, Galaxia's DESIGN.md step 44) A new instance's own agent, made as it opens -- named "Paper news",
        attached to it -- the one asked to write the summary of the user's interests; no other agent started."""
        inst = self.d.open("paper_news", "g")
        (own,) = self.d.agents_of(inst)
        status, got, _ = self.d.app_ask("paper_news", inst, "POST", "interests",
                                        {"keywords": "learned indexes", "notes": "Systems papers."})
        self.assertLess(status, 400, got)
        self.assertTrue(until(lambda: self.d.app_get("paper_news", inst, "state")["interests"]["agent"] == own, 10))
        self.assertEqual(self.d.agents_of(inst), [own])               # no other agent started for it

if __name__ == "__main__":
    unittest.main()
