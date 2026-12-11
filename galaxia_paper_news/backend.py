"""Paper news's backend: a plain program, run as its manifest says (`python -m galaxia_paper_news.backend`, in the app's
folder) -- `setup(galaxia)` registers what it answers on the `galaxia` object (connect()'s, or a test's FakeGalaxia's),
then `galaxia.run()` serves it. Each weekday's listing of the user's arXiv categories, fetched by its schedule just
after arXiv's feed takes it (feed.py), kept (store.py); its own agent picks the papers related to the user's research
(interests.py), and the user is told what is for them. Every agent of its group reads the listings with its tools.

What the user is interested in, and the agent:
  - The user tells the app what they work on (`interests`: their profile's address, keywords, topics, papers they want
    related work on, their own words). The app asks its agent -- its own, made with its instance (1.17's [[agents]],
    named "Paper news"; an instance from before with none: started with that first message, agents.start) -- to write
    a structured summary of it (interests.FIELDS), which
    the agent saves with paper_news_profile. The user can edit any field; the fields they wrote are kept as theirs.
  - Each day that comes in, its papers are picked by a job (Galaxia's apps protocol 1.19: here.agents.job): a new agent
    of the instance's own, started with the summary and the day's papers (titles, abstracts), which saves the ones
    relevant to the user with paper_news_relevant -- each with a score and why -- and is closed once its turn is over,
    so the picking never waits behind the user's conversation with its agent nor fills that agent's context. One job a
    day at a time; its agent is never taken for the app's own (the store's "job_agents"). The user is notified of the
    picks, and the panel opens on them ("For you"), the whole listing a tab away. A Galaxia that serves no agents.close
    (before 1.19): the day is sent to its agent, as before.
  - The user marks papers relevant or not. Every FEEDBACK_EVERY of their words since the summary was written, the agent
    is asked to write it again from what they told the app, the summary as it is and that feedback.
  - A message the agent's terminal can't take now (busy: a dialog open in it) waits and is sent again (SEND_RETRY);
    one refused otherwise (the agent gone, say) is not, and the panel says why (its status's `error`).
  - An ask to pick that never came back is asked again (`_ask_again`, the "picks" schedule, every 30 minutes): the
    message may never have reached the agent (typed into its terminal as the computer went back to sleep, 2026-11-13),
    or its turn may have ended before it saved any. The newest day only, once its ask is STALE, its agent has used none
    of the app's tools for as long (still at it, else) and no ask of it waits for the terminal: at most ASKS_TAKEN asks
    the agent took up (used a tool after) and ASKS_MAX in all, a day.

A run (`fetch`, the schedule's and the panel's "Fetch now"):
  1. The feed (one request for every category): the day it carries, kept if it is new to the app. Empty for the day
     expected (`feed.listing_day`) -- the announcement late, or the feed not yet rebuilt -- the run is tried again in
     WAIT_RETRY, until the next announcement's time, when the day is kept as "none" (arXiv announced nothing: a
     holiday).
  2. Days missed since the app's first (the platform not running when they were out, at most CATCHUP_DAYS back): each
     read from arXiv's catch-up pages, a category at a time; a day that can't be read is kept as "missed", tried again
     on the next run.
  3. The newest day that came in is told: a notification on each instance (one at a time: a newer one takes its place),
     and every open panel told to read the days again.

Its panel's requests, each a route (the panel's galaxia.request; what it refuses, the backend's errors by kind: Invalid
400, Refused 403, NotFound 404):

    GET  state                    {settings, days, status, saved}: what the panel shows around a day
    GET  day?day=YYYY-MM-DD       {day, papers}: a day's papers, in arXiv's order
    GET  saved                    {papers}: the saved ones, last saved first
    GET  search?q=words           {papers}: every day's papers holding the words
    GET  paper?id=<arXiv id>      {day}: the day it was listed (where a link to it opens it)
    POST save      {id, saved}    a paper saved, or not
    POST settings  {categories?, replacements?, notify_system?}   the settings changed: {settings}; new categories
                                                                  fetch the day's listing again
    POST fetch                    a run now, in the background: {started}
    GET  interests                {inputs, profile, fields, feedback, summarizing, agent}: what the user told it, the
                                  summary, the fields' meanings, their feedback and how many until the summary is
                                  written again
    POST interests {scholar, keywords, topics, papers, notes}   what the user told it: the agent asked to (re)write the
                                  summary from it
    POST profile   {fields}       summary fields written by the user: theirs from then on
    POST summarize                the agent asked again to write the summary (one asked for that never came)
    POST feedback  {id, verdict, day}   the user's word on a paper: "relevant", "not", or null (taken back)
    POST judge     {day}          the agent asked to pick a day's papers (again)

arXiv, in the app's own tests: a fake of its pages (feed.canned), named by PAPER_NEWS_ARXIV (FAKE_ENV), the file of
them -- what the browser tests run it against, in its own process."""

import os
import re
import threading
import time
from datetime import date, timedelta
from typing import Callable, List, Optional, Tuple

from galaxia_app import Busy, Caller, GalaxiaError, Gone, Here, Invalid, NotFound, Refused, ToolResult, connect
from galaxia_app.manifest import load

from galaxia_paper_news import feed
from galaxia_paper_news import interests as it
from galaxia_paper_news.store import Store

WAIT_RETRY = 1800.0          # seconds until a run waiting for the day's listing tries again
ERROR_RETRY = 900.0          # and one that couldn't reach arXiv
CATCHUP_DAYS = 7             # how far back missed days are read again (calendar days)
CHECK_EVERY = 1800.0         # the panel open and the day's listing not in: looked for, if not looked for this recently
CATEGORIES_MAX = 12
LIST_DEFAULT, LIST_MAX = 100, 500
PAPERS_MAX = 20
FEEDBACK_EVERY = 20          # the user's words on papers that make the agent write the summary again
STALE = 1800.0               # an ask of the agent not answered in this long is shown as not answered, to ask again
ASKS_TAKEN = 2               # asks to pick a day that its agent took up (used a tool after), then no more of that day
ASKS_MAX = 48                # and asks of a day in all, taken up or not (a day of the "picks" schedule's checks)
SEND_RETRY, SEND_TRIES = 60.0, 30   # a message its agent's terminal couldn't take: tried again this often, this often
AGENT_NAME = "Paper news"
JOB_NAME = "Paper news · picks"   # a picking job's agent, as the list shows it
JOB_TIMEOUT = 1800.0         # seconds a picking job may run before it's closed all the same
JOBS_KEPT = 100              # the job agents remembered ("job_agents"): never taken for its own agent
try:                         # (a galaxia_app of before Galaxia's apps protocol 1.19 has no agents.job)
    from galaxia_app.parts import HereAgentsOwn as _Agents
    SDK_JOBS = hasattr(_Agents, "job")
except ImportError:          # pragma: no cover
    SDK_JOBS = False
LISTED = ("new", "cross")
UPDATED = ("replace", "replace-cross")
WHY_CHARS = 300
FAKE_ENV = "PAPER_NEWS_ARXIV"   # a file of arXiv's pages (feed.canned), for the app's own tests: arXiv not reached
FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # the app's: its app.toml
_ID = re.compile(r"^(?:arXiv:)?(?:\S*/abs/)?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.I)


def setup(galaxia, fetch: Optional[Callable[[str], bytes]] = None, clock: Optional[Callable[[], float]] = None,
          pause: Optional[float] = None) -> "PaperNews":
    """Paper news's handlers, registered on `galaxia` -> what it keeps (PaperNews), for its program to stop and a test
    to look into. `fetch`, `clock`, `pause`: arXiv, the time and the wait between arXiv's pages, a test's own."""
    news = PaperNews(galaxia, fetch, clock, pause)

    @galaxia.instances.on_open
    def opened(here, args):
        if not news.store.days():                         # the first: today's listing now, not at the schedule's
            news.fetch_later()
        return {"title": "Paper news"}

    @galaxia.schedules.on("listing")
    def listing(due):
        return news.scheduled("listing", due)

    @galaxia.schedules.on("picks")
    def picks(due):
        return news.scheduled("picks", due)

    # -- its agents' tools

    @galaxia.tools.handle("list")
    def list_(here, args, caller):
        news.used(caller)
        return ToolResult.text(news.listed(args))

    @galaxia.tools.handle("paper")
    def paper(here, args, caller):
        news.used(caller)
        return ToolResult.text(news.papers(args))

    @galaxia.tools.handle("profile")
    def profile(here, args, caller):
        news.used(caller)
        return news.profile_tool(args)

    @galaxia.tools.handle("relevant")
    def relevant(here, args, caller):
        news.used(caller)
        return news.relevant_tool(args)

    # -- its panel's requests (module doc)

    @galaxia.requests.get("state")
    def state(here, query):
        return news.state()

    @galaxia.requests.get("day")
    def day(here, query):
        return news.day(str(query.get("day") or ""))

    @galaxia.requests.get("interests")
    def interests(here, query):
        return news.interests()

    @galaxia.requests.get("saved")
    def saved(here, query):
        return {"papers": news.store.saved()}

    @galaxia.requests.get("search")
    def search(here, query):
        return {"papers": news.store.search(str(query.get("q") or ""))}

    @galaxia.requests.get("paper")
    def paper_day(here, query):                           # where a link to one opens it: its day's listing
        return {"day": news.store.day_of(str(query.get("id") or ""))}

    @galaxia.requests.post("save")
    def save(here, body):
        pid, on = str(_object(body).get("id") or ""), bool(body.get("saved", True))
        if not news.store.save(pid, on):
            raise NotFound("no such paper")
        news.tell_panels({"news": "saved", "id": body.get("id"), "saved": on})
        return {"ok": True}

    @galaxia.requests.post("settings")
    def settings(here, body):
        return {"settings": news.settings(_object(body))}

    @galaxia.requests.post("fetch")
    def fetch_now(here, body):
        return {"started": news.fetch_later(force=bool(_object(body).get("force")))}

    @galaxia.requests.post("interests")
    def tell_interests(here, body):
        try:
            inputs = it.clean_inputs(_object(body))
        except it.InterestError as exc:
            raise Invalid(str(exc)) from None
        first = not news.store.get("profile")
        news.store.put("interests", inputs)
        news.ask_summary("first" if first else "inputs", here)
        return news.interests()

    @galaxia.requests.post("profile")
    def edit_profile(here, body):
        news.edit_profile(_object(body))
        return news.interests()

    @galaxia.requests.post("summarize")
    def summarize(here, body):
        news.ask_summary("first" if not news.store.get("profile") else "inputs", here)
        return news.interests()

    @galaxia.requests.post("feedback")
    def feedback(here, body):
        return news.feedback(_object(body), here)

    @galaxia.requests.post("judge")
    def judge(here, body):
        day = str(_object(body).get("day") or "")
        if not news.ask_judge(day, here):
            raise Refused("no summary of your interests yet, or no such day")
        news.tell_panels({"news": "days", "day": day})
        return {"asked": True}

    return news


class PaperNews:
    """What the backend keeps (module doc): the listings and the user's interests (Store), the status of its runs, the
    messages waiting for its agent's terminal -- and the `galaxia` object, to reach its instances unasked."""

    def __init__(self, galaxia, fetch: Optional[Callable[[str], bytes]] = None,
                 clock: Optional[Callable[[], float]] = None, pause: Optional[float] = None):
        canned = os.environ.get(FAKE_ENV)
        if fetch is None:
            fetch = feed.canned(canned) if canned else feed.get
        if pause is None:
            pause = 0.0 if canned else feed.PAUSE
        self.galaxia = galaxia
        self._get, self._clock, self._pause = fetch, clock or time.time, pause
        self.manifest = load(FOLDER)
        self.store = Store(galaxia.data.folder())
        self._run = threading.Lock()                      # one run at a time
        self._state = threading.Lock()
        self._again: Optional[threading.Timer] = None      # a run of its own tried again (not the schedule's)
        self._outbox: List[list] = []                      # messages to its agent not taken yet: [text, tries, key, said]
        self._outbox_timer: Optional[threading.Timer] = None
        self._stopped = False
        self.status = {"fetching": False, "waiting": None, "error": None, "checked": None}
        self.jobs: Optional[bool] = None                   # its picking as jobs (None: where Galaxia serves them)
        self._jobs_running: dict = {}                      # each job running, by its key ("judge:<day>")

    def instances(self) -> List[Here]:
        """Its instances open, in every group."""
        return [self.galaxia.at(i) for i in self.galaxia.instances.list()]

    def stop(self) -> None:
        """Its timers stopped and its store closed: the program's end (what follows galaxia.run())."""
        self._stopped = True
        self._wait_again(None)
        with self._state:
            if self._outbox_timer is not None:
                self._outbox_timer.cancel()
        self.store.close()

    # -- a run

    def scheduled(self, schedule: str, due: float) -> Optional[float]:
        if schedule == "picks":
            self._ask_again()
            return None
        if schedule != "listing":
            return None
        self._wait_again(None)                            # the schedule tries its run again itself
        return self.fetch()

    def fetch_later(self, force: bool = False) -> bool:
        """A run in a thread of its own, unless one is going: whether it started. One that has to be tried again (the
        day's listing not out yet) is, until it is done, as the schedule's runs are."""
        if self.status["fetching"]:
            return False
        threading.Thread(target=self._fetch_until_done, args=(force,), name="paper-news-fetch", daemon=True).start()
        return True

    def _fetch_until_done(self, force: bool = False) -> None:
        self._wait_again(self.fetch(force))

    def _wait_again(self, seconds: Optional[float]) -> None:
        """A run of its own tried again in `seconds` -- None: not -- in place of one waiting."""
        with self._state:
            if self._again is not None:
                self._again.cancel()
                self._again = None
            if seconds and not self._stopped:
                self._again = threading.Timer(seconds, self._fetch_until_done)
                self._again.daemon = True
                self._again.start()

    def fetch(self, force: bool = False) -> Optional[float]:
        """A run (module doc): the feed, then the days missed, then the newest day told. -> seconds until it should be
        tried again (the day's listing not out yet, arXiv unreachable), or None: done. `force`: the feed's day kept
        again even if it was kept already (the categories changed)."""
        with self._run:
            self._set(fetching=True, error=None)
            try:
                return self._fetch(force)
            finally:
                self._set(fetching=False, checked=self._clock())
                self.tell_panels({"news": "status"})

    def _fetch(self, force: bool) -> Optional[float]:
        now = self._clock()
        cats = self.store.settings()["categories"]
        expected = feed.listing_day(now)
        came: List[str] = []
        kept_before = {d["day"]: d["status"] for d in self.store.days()}
        try:
            listing = feed.rss(cats, self._get)
        except feed.FetchError as exc:
            self._set(error=str(exc))
            return ERROR_RETRY if exc.later else None
        waiting = None
        if listing.day:
            had = kept_before.get(listing.day)
            if listing.papers:
                if force or had != "got":
                    self.store.put_day(listing.day, feed.merged([listing.papers], cats), "rss", cats)
                    came.append(listing.day)
            elif listing.day >= expected:
                if now < feed.next_announced(listing.day):
                    waiting = listing.day
                else:
                    self.store.mark_day(listing.day, "none", "rss", cats)
            if listing.day < expected:                     # the feed not rebuilt yet for today
                waiting = expected
        came += self._catch_up(cats, kept_before, listing.day or expected, expected)
        self._set(waiting=waiting)
        if came:
            self._told(max(came), len(came))
        return WAIT_RETRY if waiting else None

    def _catch_up(self, cats: List[str], kept: dict, feed_day: str, expected: str) -> List[str]:
        """The days missed before the feed's, read from arXiv's catch-up pages: those after the app's first day (none
        kept: the one listing day before the feed's, so the panel has a day to show) and at most CATCHUP_DAYS back, not
        kept or kept as "missed". -> the days that came in."""
        first = min(kept) if kept else feed.weekdays(_back(feed_day, 4), feed_day)[-1]
        oldest = _back(expected, CATCHUP_DAYS)
        todo = [d for d in feed.weekdays(_back(first, 1), feed_day)
                if d >= oldest and kept.get(d) in (None, "missed")]
        came = []
        for n, day in enumerate(todo):
            lists, note = [], ""
            for k, cat in enumerate(cats):
                if n or k:
                    time.sleep(self._pause)
                try:
                    lists.append(feed.catchup(cat, day, self._get, self._pause))
                except feed.FetchError as exc:
                    note = str(exc)
                    break
            if note:
                self.store.mark_day(day, "missed", "catchup", cats, note)
                continue
            papers = feed.merged(lists, cats)
            if papers:
                self.store.put_day(day, papers, "catchup", cats)
                came.append(day)
            else:
                self.store.mark_day(day, "none", "catchup", cats)
        return came

    def _told(self, day: str, days: int) -> None:
        """The newest day that came in, told: with a summary of the user's interests, its agent asked to pick from it --
        the user notified once it has; without, a notification of the day on each instance. Its panels told to read
        again."""
        if self.store.get("profile"):
            self.ask_judge(day)
            self.tell_panels({"news": "days", "day": day})
            return
        s = self.store.settings()
        info = next((d for d in self.store.days() if d["day"] == day), None)
        if info is None:
            return
        listed = info["kinds"].get("new", 0) + info["kinds"].get("cross", 0)
        title = f"{listed} new paper{'s' if listed != 1 else ''} · {_said(day)}"
        text = " · ".join(f"{c} {v['listed']}" for c, v in info["by_category"].items())
        if days > 1:
            text += f" · {days - 1} earlier day{'s' if days > 2 else ''} caught up"
        text += " · set up your interests to see picks for you"
        show = ("ag", "system") if s["notify_system"] else ("ag",)
        for i in self.instances():
            try:
                i.notices.send(title, text, "listing", list(show), {"day": day})
            except GalaxiaError:
                pass
        self.tell_panels({"news": "days", "day": day})

    def tell_panels(self, message: dict) -> None:
        """`message` to every open panel of each instance (what changed: {news: ...})."""
        for i in self.instances():
            try:
                i.panels.tell(message)
            except GalaxiaError:
                pass

    def _set(self, **values) -> None:
        with self._state:
            self.status.update(values)

    # -- its agent

    def _agent(self) -> Optional[Tuple[Here, str]]:
        """(instance, channel) of its agent: the one kept ("agent"), while it is attached to an instance open -- the
        one it was kept in, or another it works with now (the platform's: one of a group the agent moved to, which had
        its own); else -- none kept, or the one kept gone (discarded: attached to no instance, never sent to) -- the
        instance's own (`_own`). None: neither."""
        a = self.store.get("agent")
        if a:
            found = [i for i in self.instances() if a.get("channel") in i.agents.attached()]
            inst = next((i for i in found if i.instance.id == a.get("instance")), found[0] if found else None)
            if inst is not None:
                return inst, a["channel"]
        return self._own()

    def _own(self) -> Optional[Tuple[Here, str]]:
        """The agent the platform made with an instance ([[agents]], attached to it): (1.18) the one agents.list says
        is its own (`own`) -- an instance whose rows say `own` and none true has none, whatever their names; on an older
        Galaxia (1.17), which says no `own`, the one named AGENT_NAME, else -- renamed by the user -- an instance's one
        attached agent (since Galaxia's step 44 an app's own agents alone are attached). Kept as its agent from now on
        -> it and its instance; None: no instance has one."""
        listed = []
        for i in self.instances():
            try:
                rows = [r for r in i.agents.list() if r.get("channel")]
            except GalaxiaError:
                continue
            if any("own" in r for r in rows):                       # (1.18) the platform says which are its own
                jobs = set(self.store.get("job_agents") or [])       # (a job's agent is its own too: never this)
                own = next((r for r in rows if r.get("own") and r["channel"] not in jobs), None)
                if own is not None:
                    return self._keep_agent(i, str(own["channel"]))
                continue
            listed.append((i, rows))
            for r in rows:
                name = r.get("name")
                name = name.get("text") if isinstance(name, dict) else name
                if name == AGENT_NAME:
                    return self._keep_agent(i, str(r["channel"]))
        lone = next(((i, rows[0]) for i, rows in listed if len(rows) == 1), None)
        return self._keep_agent(lone[0], str(lone[1]["channel"])) if lone else None

    def _keep_agent(self, inst: Here, channel: str) -> Tuple[Here, str]:
        """`channel` kept as its agent ("agent"), with the instance it is attached to."""
        self.store.put("agent", {"instance": inst.instance.id, "gatherer": inst.instance.gatherer, "channel": channel})
        return inst, channel

    def _tell_agent(self, text: str, instance: Optional[Here] = None, key: Optional[str] = None,
                    said: Optional[dict] = None) -> bool:
        """`text` to its agent -- one started with it, in `instance` (else the first open), if it has none. A terminal
        that can't take it now (agents.send refused): kept, sent again later -- in place of one of the same `key` kept.
        `said` (1.11): what it is, {kind, fields} of the app's [[messages]] -- a new agent's first message too (1.16:
        agents.start takes them, as agents.send does). -> whether it went, or waits to."""
        got = self._agent()
        try:
            if got is not None:
                got[0].agents.send(got[1], text, **(said or {}))
                return True
            inst = instance or next(iter(self.instances()), None)
            if inst is None:
                return False                                 # open nowhere: no one to tell
            # (an instance with no agent of its own: one opened before Galaxia's step 44, 1.17's [[agents]])
            ch = inst.agents.start(text, name=AGENT_NAME, **(said or {}))
            self.store.put("agent", {"instance": inst.instance.id, "gatherer": inst.instance.gatherer, "channel": ch})
            self.tell_panels({"news": "agent"})
            return True
        except Busy:                                         # its terminal can't take it now: sent again later
            self._later(text, key, said)
            return True
        except GalaxiaError as exc:                          # refused (the agent gone, say): said, not sent again
            self._set(error=f"couldn't reach the Paper news agent: {exc}")
            return False

    def _use_jobs(self) -> bool:
        """Whether its picking runs as jobs (module doc): as `jobs` says (its tests), else where Galaxia serves
        agents.close and the library has agents.job (Galaxia's apps protocol 1.19)."""
        if self.jobs is not None:
            return self.jobs
        return SDK_JOBS and bool(self.galaxia.has("agents.close"))

    def _job(self, text: str, said: dict, key: str, instance: Optional[Here] = None) -> bool:
        """`text` run as a job (module doc), in a thread of its own: a new agent of the instance's own started with it,
        closed once its turn is over. Where Galaxia runs no jobs, sent to its agent (`_tell_agent`). -> whether it
        started, or one of the same `key` runs already; not where no instance is open."""
        if not self._use_jobs():
            return self._tell_agent(text, instance, key=key, said=said)
        got = self._agent()                                 # (its own found and kept first: never a job's)
        inst = got[0] if got is not None else instance or next(iter(self.instances()), None)
        if inst is None:
            return False                                    # open nowhere: no one to run it
        with self._state:
            if key in self._jobs_running:
                return True
            t = threading.Thread(target=self._run_job, args=(inst, text, said, key), daemon=True,
                                 name=f"paper-news-job-{key}")
            self._jobs_running[key] = t
        t.start()
        return True

    def _run_job(self, inst: Here, text: str, said: dict, key: str) -> None:
        got: dict = {}
        try:
            got = inst.agents.job(text, name=JOB_NAME, timeout=JOB_TIMEOUT, **said)
            self._set(error=None)
        except GalaxiaError as exc:
            self._set(error=f"couldn't run the Paper news agent's job: {exc}")
        finally:
            with self._state:
                self._jobs_running.pop(key, None)
                if got.get("channel") and not self._stopped:
                    kept = [c for c in self.store.get("job_agents") or [] if c != got["channel"]]
                    self.store.put("job_agents", (kept + [got["channel"]])[-JOBS_KEPT:])

    def _later(self, text: str, key: Optional[str] = None, said: Optional[dict] = None) -> None:
        with self._state:
            self._outbox = [m for m in self._outbox if key is None or m[2] != key] + [[text, 0, key, said]]
            if self._outbox_timer is None and not self._stopped:
                self._outbox_timer = threading.Timer(SEND_RETRY, self._send_later)
                self._outbox_timer.daemon = True
                self._outbox_timer.start()

    def _send_later(self) -> None:
        with self._state:
            self._outbox_timer = None
            waiting, self._outbox = self._outbox, []
        for text, tries, key, said in waiting:
            got = self._agent()
            try:
                if got is None:
                    self._tell_agent(text, key=key, said=said)
                else:
                    got[0].agents.send(got[1], text, **(said or {}))
            except Busy:
                if tries + 1 < SEND_TRIES:
                    with self._state:
                        if key is None or all(m[2] != key for m in self._outbox):    # not one newer of it, meanwhile
                            self._outbox.append([text, tries + 1, key, said])
            except GalaxiaError as exc:                      # refused otherwise: said, not sent again
                self._set(error=f"couldn't reach the Paper news agent: {exc}")
        with self._state:
            if self._outbox and self._outbox_timer is None and not self._stopped:
                self._outbox_timer = threading.Timer(SEND_RETRY, self._send_later)
                self._outbox_timer.daemon = True
                self._outbox_timer.start()

    def _asking(self, key: str) -> Optional[dict]:
        """An ask of the agent's not answered yet (`summarizing`), unless it is STALE."""
        a = self.store.get(key)
        return a if a and self._clock() - a.get("at", 0) < STALE else None

    def ask_summary(self, why: str, instance: Optional[Here] = None) -> None:
        inputs = self.store.get("interests")
        if not inputs:
            raise Refused("Set up your interests first.")
        prof = self.store.get("profile")
        feedback = self.store.feedback_since(prof["feedback_seq"] if prof else 0)
        text = it.summarize_message(inputs, prof["fields"] if prof else None, prof.get("edited", []) if prof else [],
                                    feedback, why)
        self.store.put("summarizing", {"at": self._clock(), "why": why, "feedback_seq": self.store.feedback_seq()})
        self.tell_panels({"news": "interests"})
        said = {"kind": "summarize", "fields": {"what": it.summarize_head(why, len(feedback))}}
        if not self._tell_agent(text, instance, said=said):
            self.store.put("summarizing", None)
            raise Gone("the Paper news agent couldn't be reached" + (f": {self.status['error']}"
                                                                   if self.status.get("error") else ""))

    def ask_judge(self, day: str, instance: Optional[Here] = None, again: bool = False) -> bool:
        """The agent asked to pick `day`'s papers related to the user: False if there's no summary yet, or no such
        day. A day with no new papers is judged at once, with none. Not `again` (`_ask_again`'s): the day's asks
        counted from this one."""
        prof = self.store.get("profile")
        info = self.store.day(day)
        if not prof or not info or info["status"] != "got":
            return False
        kinds = LISTED + (UPDATED if self.store.settings()["replacements"] else ())
        papers = [p for p in self.store.papers(day) if p["kind"] in kinds]
        if not papers:
            self.store.pick(day, [])
            return True
        self.store.asked(day, self._clock())
        if not again:
            self.store.put("asks", {"day": day, "asks": 1, "taken": 0})
        said = {"kind": "pick", "fields": {"day": _said(day), "count": len(papers), "categories": ", ".join(info["categories"])}}
        return self._job(it.judge_message(_said(day), day, info["categories"], prof["fields"], papers), said,
                         f"judge:{day}", instance)

    def _ask_again(self) -> None:
        """The newest day's ask to pick, not answered: asked again (module doc) -- STALE after it, its agent idle as long,
        none of it waiting for the terminal; at most ASKS_TAKEN asks it took up, ASKS_MAX in all."""
        day = self._latest()
        if day is None or not self.store.get("profile"):
            return
        j = self.store.judged(day) or {}
        asked = j.get("asked_at")
        if not asked or j.get("done_at"):
            return
        now, used = self._clock(), self.store.get("agent_used") or 0
        if now - asked < STALE or now - used < STALE:          # asked lately, or its agent still at it
            return
        with self._state:
            if any(m[2] == f"judge:{day}" for m in self._outbox) or f"judge:{day}" in self._jobs_running:
                return                                          # still waiting for its terminal, or its job runs
        a = self.store.get("asks") or {}
        if a.get("day") != day:
            a = {"day": day, "asks": 1, "taken": 0}
        taken = a["taken"] + (used > asked)                     # the last ask taken up: a tool used after it
        if taken >= ASKS_TAKEN or a["asks"] >= ASKS_MAX:
            return
        self.store.put("asks", {"day": day, "asks": a["asks"] + 1, "taken": taken})
        self.ask_judge(day, again=True)

    def _latest(self) -> Optional[str]:
        return next((d["day"] for d in self.store.days() if d["status"] == "got"), None)

    def profile_tool(self, args: dict) -> ToolResult:
        given = {k: v for k, v in args.items() if k != "instance"}      # the host's own argument
        if not given:
            inputs, prof = self.store.get("interests"), self.store.get("profile")
            out = ["What the user told the app:", it.inputs_text(inputs) if inputs else "(nothing yet)", "",
                   "The summary you judge papers by:", it.profile_text(prof["fields"]) if prof else "(none yet)"]
            if prof and prof.get("edited"):
                out.append("Fields the user wrote themselves: " + ", ".join(prof["edited"]))
            return ToolResult.text("\n".join(out))
        try:
            fields = it.clean_profile(given)
        except it.InterestError as exc:
            return ToolResult.error(f"paper_news_profile: {exc}")
        if not (fields["summary"] or fields["core_topics"]):
            return ToolResult.error("paper_news_profile: the summary needs at least `summary` and `core_topics`")
        was = self.store.get("profile") or {}
        asked = self.store.get("summarizing") or {}
        self.store.put("profile", {"fields": fields, "at": self._clock(), "by": "agent",
                                   "edited": was.get("edited", []), "version": was.get("version", 0) + 1,
                                   "feedback_seq": asked.get("feedback_seq", self.store.feedback_seq())})
        self.store.put("summarizing", None)
        self.tell_panels({"news": "interests"})
        said = "Saved the summary."
        latest = self._latest()
        if latest and not (self.store.judged(latest) or {}).get("done_at") and self.ask_judge(latest):
            said += (f" {_said(latest)}'s papers are picked next, by a job of the app's own: nothing more for you to "
                     "do." if self._use_jobs() else
                     f" Next, {_said(latest)}'s papers to pick from: they come in a message of their own.")
        return ToolResult.text(said)

    def relevant_tool(self, args: dict) -> ToolResult:
        day = str(args.get("day") or "").strip()
        info = self.store.day(day)
        if not info or info["status"] != "got":
            got = ", ".join(d["day"] for d in self.store.days() if d["status"] == "got")
            return ToolResult.error(f"paper_news_relevant: no listing kept for {day!r} (days kept: {got or 'none'})")
        listed = {p["id"] for p in self.store.papers(day)}
        given = args.get("picks") or []
        if not isinstance(given, list):
            return ToolResult.error("paper_news_relevant: `picks` is a list of {id, score, why}")
        picks, unknown = [], []
        for p in given:
            if not isinstance(p, dict):
                return ToolResult.error("paper_news_relevant: each pick is {id, score, why}")
            m = _ID.match(str(p.get("id") or "").strip())
            pid = m.group(1) if m else str(p.get("id"))
            if pid not in listed:
                unknown.append(pid)
                continue
            try:
                score = int(p.get("score"))
            except (TypeError, ValueError):
                score = 0
            if score not in (1, 2, 3):
                return ToolResult.error(f"paper_news_relevant: {pid}'s score is 1, 2 or 3")
            why = " ".join(str(p.get("why") or "").split())[:WHY_CHARS]
            if not why:
                return ToolResult.error(f"paper_news_relevant: why {pid}? A line the user reads")
            picks = [x for x in picks if x["id"] != pid] + [{"id": pid, "score": score, "why": why}]
        if unknown:
            return ToolResult.error(f"paper_news_relevant: not in {day}'s listing: {', '.join(unknown)}. Nothing was "
                                    f"saved: call it again with ids from that day's papers.")
        self.store.pick(day, picks)
        self.tell_panels({"news": "days", "day": day})
        if picks:
            self._notify_picks(day, picks)
        return ToolResult.text(f"Saved {len(picks)} pick{'s' if len(picks) != 1 else ''} for {day}.")

    def _notify_picks(self, day: str, picks: List[dict]) -> None:
        best = sorted(picks, key=lambda p: -p["score"])
        titles = {p["id"]: p["title"] for p in self.store.papers(day)}
        text = " · ".join(titles[p["id"]] for p in best[:2])[:380] + (f" · and {len(best) - 2} more" if len(best) > 2
                                                                      else "")
        show = ("ag", "system") if self.store.settings()["notify_system"] else ("ag",)
        for i in self.instances():
            try:
                i.notices.send(f"{len(picks)} paper{'s' if len(picks) != 1 else ''} for you · {_said(day)}", text,
                               "listing", list(show), {"day": day})
            except GalaxiaError:
                pass

    def interests(self) -> dict:
        prof = self.store.get("profile")
        since = self.store.feedback_since(prof["feedback_seq"] if prof else 0)
        recent = self.store.feedback_since(0)[-40:][::-1]
        asking = self.store.get("summarizing")
        got = self._agent()
        return {"inputs": self.store.get("interests"), "profile": prof,
                "fields": [{"name": n, "kind": k, "label": label, "help": h} for n, k, label, h in it.FIELDS],
                "feedback": {"count": len(since), "every": FEEDBACK_EVERY, "recent": recent},
                "summarizing": {**asking, "stale": self._asking("summarizing") is None} if asking else None,
                "agent": got[1] if got else None}

    def edit_profile(self, ask: dict) -> None:
        try:
            given = it.clean_profile(ask.get("fields") or {}, partial=True)
        except it.InterestError as exc:
            raise Invalid(str(exc)) from None
        was = self.store.get("profile")
        fields = {**(was["fields"] if was else it.clean_profile({})), **given}
        changed = [k for k in given if not was or was["fields"].get(k) != given[k]]
        self.store.put("profile", {"fields": fields, "at": self._clock(), "by": "user",
                                   "edited": sorted(set((was or {}).get("edited", [])) | set(changed)),
                                   "version": (was or {}).get("version", 0) + 1,
                                   "feedback_seq": (was or {}).get("feedback_seq", self.store.feedback_seq())})
        self.tell_panels({"news": "interests"})

    def feedback(self, ask: dict, instance: Optional[Here]) -> dict:
        verdict = ask.get("verdict")
        if verdict not in ("relevant", "not", None):
            raise Invalid('verdict: "relevant", "not", or null')
        day = str(ask.get("day") or "") or None
        if not self.store.feedback(str(ask.get("id") or ""), verdict, day):
            raise NotFound("no such paper")
        prof = self.store.get("profile")
        count = len(self.store.feedback_since(prof["feedback_seq"] if prof else 0))
        asked = False
        if prof and count >= FEEDBACK_EVERY and not self._asking("summarizing"):
            self.ask_summary("feedback", instance)
            asked = True
        self.tell_panels({"news": "feedback"})
        return {"count": 0 if asked else count, "every": FEEDBACK_EVERY, "summarizing": asked}

    # -- the panel

    def _look_if_missing(self) -> None:
        """The day's listing not kept, and not looked for in CHECK_EVERY: a run now. The panel asks, as it opens: a run
        of the app's own that was waiting for the day goes with the platform, and the schedule runs at its next time."""
        now = self._clock()
        if self.store.day(feed.listing_day(now)) is not None:
            return
        checked = self.status.get("checked")
        if checked is None or now - checked >= CHECK_EVERY:
            self.fetch_later()

    def state(self) -> dict:
        self._look_if_missing()
        now = self._clock()
        fetches = [s for s in self.manifest.schedules if s.name == "listing"]                     # not "picks"
        nxt = min((t for t in (s.next(now) for s in fetches) if t), default=None)
        with self._state:
            status = dict(self.status)
        prof = self.store.get("profile")
        asking = self._asking("summarizing")
        return {"settings": self.store.settings(), "days": self.store.days(), "saved": len(self.store.saved()),
                "interests": {"told": bool(self.store.get("interests")), "profile": bool(prof),
                              "summarizing": bool(asking), "feedback": len(self.store.feedback_since(
                                  prof["feedback_seq"] if prof else 0)), "every": FEEDBACK_EVERY,
                              "agent": (self._agent() or (None, None))[1]},
                "status": {**status, "next": nxt, "expected": feed.listing_day(now),
                           "schedule": [s.to_dict()["said"] for s in fetches]}}

    def day(self, day: str) -> dict:
        """A day's papers, in arXiv's order, and how its picks stand (`stale`: asked, not answered in STALE)."""
        j = self.store.judged(day)
        if j and j.get("asked_at") and not j.get("done_at"):
            j["stale"] = self._clock() - j["asked_at"] >= STALE
        return {"day": self.store.day(day), "papers": self.store.papers(day), "judged": j,
                "profile": bool(self.store.get("profile"))}

    def settings(self, ask: dict) -> dict:
        values = {}
        if "categories" in ask:
            cats = ask["categories"]
            if isinstance(cats, str):
                cats = cats.replace(",", " ").split()
            if not isinstance(cats, list) or not cats or len(cats) > CATEGORIES_MAX:
                raise Invalid(f"Enter 1 to {CATEGORIES_MAX} arXiv categories, such as cs.AI.")
            bad = [c for c in cats if not feed.is_category(c)]
            if bad:
                raise Invalid(f"Not an arXiv category: {', '.join(map(str, bad))}. "
                              "Categories look like cs.AI or stat.ML.")
            values["categories"] = list(dict.fromkeys(cats))
        for k in ("replacements", "notify_system"):
            if k in ask:
                values[k] = bool(ask[k])
        before = self.store.settings()
        after = self.store.set(**values)
        if after["categories"] != before["categories"]:
            self.fetch_later(force=True)
        self.tell_panels({"news": "settings"})
        return after

    # -- agents

    def used(self, caller: Caller) -> None:
        """One of its tools called: by its own agent, it at work (`_ask_again` waits)."""
        a = self.store.get("agent")
        if a and caller.channel and caller.channel == a.get("channel"):
            self.store.put("agent_used", self._clock())

    def listed(self, args: dict) -> str:
        days = [d for d in self.store.days() if d["status"] == "got"]
        which = str(args.get("day") or "latest").strip()
        query = str(args.get("query") or "").strip()
        cat = str(args.get("category") or "").strip()
        kind = str(args.get("kind") or "listed").strip()
        try:
            limit = max(1, min(LIST_MAX, int(args.get("limit") or LIST_DEFAULT)))
        except (TypeError, ValueError):
            limit = LIST_DEFAULT
        kept = ", ".join(f"{d['day']} ({d['kinds'].get('new', 0) + d['kinds'].get('cross', 0)})" for d in days[:10])
        if which == "saved":
            papers, head = self.store.saved(), "The user's saved papers"
        else:
            if which == "latest":
                if not days:
                    return "No listing has come in yet." + self._waiting_said()
                which = days[0]["day"]
            info = next((d for d in days if d["day"] == which), None)
            if info is None:
                return f"No listing kept for {which!r}. Days kept: {kept or 'none'}."
            papers = self.store.papers(which)
            k = info["kinds"]
            head = (f"arXiv listing of {_said(which)} ({', '.join(info['categories'])}): "
                    f"{k.get('new', 0) + k.get('cross', 0)} papers ({k.get('new', 0)} new, {k.get('cross', 0)} "
                    f"cross-lists), and {k.get('replace', 0) + k.get('replace-cross', 0)} updated")
        if kind == "listed":
            papers = [p for p in papers if p["kind"] in ("new", "cross", "")]
        elif kind == "updated":
            papers = [p for p in papers if p["kind"] in ("replace", "replace-cross")]
        elif kind in ("new", "cross"):
            papers = [p for p in papers if p["kind"] == kind]
        if cat:
            papers = [p for p in papers if cat in p["categories"]]
        if query:
            terms = query.lower().split()
            papers = [p for p in papers
                      if all(t in f"{p['title']} {' '.join(p['authors'])} {p['abstract']}".lower() for t in terms)]
        shown = papers[:limit]
        said = head + (f"; {len(papers)} match" if (query or cat or kind != "listed") else "") + \
            (f"; showing the first {len(shown)}" if len(shown) < len(papers) else "") + "."
        lines = [said] + [_line(p) for p in shown]
        lines.append(f"Days kept: {kept or 'none'}. paper_news_paper gives a paper's abstract.")
        return "\n".join(lines)

    def papers(self, args: dict) -> str:
        raw = args.get("id") or ""
        ids = [x for x in str(raw).replace(",", " ").split() if x][:PAPERS_MAX]
        if not ids:
            return "paper_news_paper: which paper? Its arXiv id, such as 2611.06952."
        out = []
        for pid in ids:
            m = _ID.match(pid)
            base = m.group(1) if m else pid
            p = self.store.paper(base)
            if p is None:
                out.append(f"{pid}: not in a listing the app has kept. Its page: {feed.links(base)['abs']}")
                continue
            listed = ", ".join(f"{x['day']} ({x['kind']})" for x in p["listed"])
            out.append("\n".join(x for x in (
                f"{p['id']}{'v' + str(p['version']) if p['version'] else ''}: {p['title']}",
                f"Authors: {', '.join(p['authors'])}",
                f"Categories: {', '.join(p['categories'])}" + (" · saved by the user" if p["saved"] else ""),
                f"Listed: {listed}",
                f"Journal: {p['journal_ref']}" if p["journal_ref"] else "",
                f"Comments: {p['comments']}" if p["comments"] else "",
                f"Links: {p['links']['abs']} · PDF {p['links']['pdf']} · HTML {p['links']['html']}",
                f"Abstract: {p['abstract']}") if x))
        return "\n\n".join(out)

    def _waiting_said(self) -> str:
        w = self.status.get("waiting")
        return f" The listing of {_said(w)} isn't out yet." if w else ""


def _line(p: dict) -> str:
    authors = ", ".join(p["authors"][:4]) + (" et al." if len(p["authors"]) > 4 else "")
    kind = {"cross": " (cross-list)", "replace": " (updated)", "replace-cross": " (updated cross-list)"}.get(p["kind"], "")
    return f"{p['id']} [{'; '.join(p['categories'])}]{kind} {p['title']} — {authors}"


def _back(day: str, days: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=days)).isoformat()


def _said(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.strftime('%a')}, {d.strftime('%b')} {d.day}"


def _object(body) -> dict:
    """A request's JSON body, which is an object (Invalid: not one)."""
    if not isinstance(body, dict):
        raise Invalid("a JSON object, please")
    return body


if __name__ == "__main__":
    galaxia = connect()
    news = setup(galaxia)
    galaxia.run()
    news.stop()
