"""Deterministic GitHub-only maintainer. Never calls Telegram or edits code.
A recovery is a normal ledger-backed delivery, not a resend of uncertain records.
All network writes are single, bounded requests to the same repository.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

REPO_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}")
WORKFLOW = "telegram-automation.yml"
WORKFLOW_NAME = "Public Islamic Telegram — Delivery"
BRANCH = "main"
MIN_GAP = timedelta(minutes=90)
MAX_GAP = timedelta(hours=48)
MAX_RETRY_AGE = timedelta(hours=3)
DISPATCH_WINDOW = timedelta(hours=24)
ACTIVE = {"queued", "in_progress", "waiting", "requested", "pending"}
STEP_CHECKOUT = "Checkout repository"
STEP_TEST = "Run offline regression checks"
STEP_SEND = "Run zero-dependency Telegram automation"
STEP_COMMIT = "Commit ledger only if changed"


class WatchdogError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token, opener=None, repository=None):
        repo=repository or os.environ.get("GITHUB_REPOSITORY","")
        if not REPO_PATTERN.fullmatch(repo) or any(part in (".","..") for part in repo.split("/")):
            raise WatchdogError("Invalid repository identity")
        self.repo=repo
        if not token:
            raise WatchdogError("GitHub workflow token unavailable")
        self.token = token
        self.opener = opener or urllib.request.build_opener(NoRedirect()).open

    def request(self, path, *, query=None, body=None):
        url = "https://api.github.com/repos/" + self.repo + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
            method="POST" if body is not None else "GET",
            headers={"Accept": "application/vnd.github+json", "Authorization": "Bearer " + self.token,
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "PublicTelegram-Watchdog/1.0",
                     "Content-Type": "application/json"})
        try:
            with self.opener(req, timeout=8) as resp:
                raw = resp.read(2_000_001)
                if len(raw)>2_000_000:
                    raise WatchdogError("GitHub response too large")
                if body is not None:
                    if resp.status not in (200, 204):
                        raise WatchdogError("Unexpected dispatch response")
                    return True
                if resp.status != 200:
                    raise WatchdogError("Unexpected GitHub read response")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            # Never log URL, request headers, response body or retry an ambiguous write.
            raise WatchdogError(f"GitHub HTTP {exc.code}; no retry this run") from None
        except (OSError, ValueError, TypeError) as exc:
            raise WatchdogError(f"GitHub request failed ({type(exc).__name__}); no retry") from None

    def active_workflow(self):
        data = self.request("/actions/workflows/" + WORKFLOW)
        return isinstance(data,dict) and data.get("path")==".github/workflows/"+WORKFLOW and data.get("state")=="active" and data.get("name")==WORKFLOW_NAME

    def runs(self, **filters):
        data = self.request("/actions/workflows/"+WORKFLOW+"/runs", query={"branch":BRANCH,"per_page":50,**filters})
        if not isinstance(data,dict) or type(data.get("total_count")) is not int or not isinstance(data.get("workflow_runs"),list):
            raise WatchdogError("Incomplete workflow run metadata")
        if data["total_count"] and not data["workflow_runs"]:
            raise WatchdogError("Workflow run list inconsistent")
        runs=data["workflow_runs"]
        if any(not isinstance(r,dict) or type(r.get("id")) is not int or r.get("head_branch")!=BRANCH for r in runs):
            raise WatchdogError("Unexpected workflow run identity")
        return runs,data["total_count"]

    def jobs(self, run):
        n=run.get("run_attempt")
        if type(n) is not int or n<1 or type(run.get("id")) is not int:
            raise WatchdogError("Unknown workflow attempt")
        data=self.request(f"/actions/runs/{run['id']}/attempts/{n}/jobs",query={"per_page":10})
        jobs=data.get("jobs") if isinstance(data,dict) else None
        if not isinstance(jobs,list) or data.get("total_count")!=1 or len(jobs)!=1:
            raise WatchdogError("Unexpected delivery job layout")
        job=jobs[0]
        if not isinstance(job,dict) or job.get("name")!="run-automation" or job.get("status")!="completed" or not isinstance(job.get("steps"),list):
            raise WatchdogError("Incomplete delivery job metadata")
        return job

    def dispatch(self, prior_id):
        return self.request("/actions/workflows/"+WORKFLOW+"/dispatches",body={
            "ref":BRANCH,"inputs":{"dry_run":"0","bootstrap_only":"0","recovery_of":str(prior_id)}
        })


def utc_time(value):
    try:
        parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed.astimezone(timezone.utc)
    except (ValueError,TypeError,AttributeError):
        raise WatchdogError("Unexpected workflow timestamp") from None


def steps_for(job):
    steps=job["steps"]
    names=[s.get("name") for s in steps if isinstance(s,dict)]
    if len(names)!=len(steps) or len(set(names))!=len(names):
        raise WatchdogError("Ambiguous delivery step metadata")
    return {s["name"]:s.get("conclusion") for s in steps}


def decision(run, job, now, trigger):
    """Return the one eligible recovery or a reason to leave state untouched."""
    if run.get("status")!="completed":
        return "wait", "A delivery run is still active."
    age=now-utc_time(run.get("created_at"))
    if age<timedelta(0) or age>MAX_GAP:
        return "manual", "Last delivery run is outside the recovery window."
    steps=steps_for(job)
    if run.get("conclusion")=="success":
        if trigger!="schedule":
            return "wait", "Successful delivery needs no recovery."
        if age<MIN_GAP:
            return "wait", "Delivery workflow is recent."
        if steps.get(STEP_SEND)=="success" and steps.get(STEP_COMMIT)=="success":
            return "recover", "Schedule gap; previous automation and ledger persistence succeeded."
        return "manual", "Previous success did not establish completed delivery and ledger checkpoint."
    if (run.get("event")=="schedule" and run.get("run_attempt")==1
        and run.get("conclusion")=="failure" and age<=MAX_RETRY_AGE
        and steps.get(STEP_CHECKOUT)=="failure" and steps.get(STEP_TEST)=="skipped"
        and steps.get(STEP_SEND)=="skipped" and steps.get(STEP_COMMIT)=="skipped"):
        return "recover", "A checkout failed before tests and all sends; safe recovery once."
    if steps.get(STEP_TEST)=="failure" and steps.get(STEP_SEND)=="skipped":
        return "manual", "Offline regression tests failed; code requires review, no automatic execution."
    if steps.get(STEP_SEND) not in (None,"skipped") and steps.get(STEP_COMMIT)!="success":
        return "manual", "Possible delivery without confirmed remote ledger persistence; reconcile channel and ledger."
    return "manual", "Delivery failed or metadata is inconclusive; no automatic resend."


def latest_run(api, exclude=None):
    runs,_=api.runs()
    if exclude is not None and not any(r["id"]==exclude for r in runs):
        return None, "Current recovery execution is not yet visible; no recovery."
    rows=[r for r in runs if r["id"]!=exclude]
    if any(r.get("status")!="completed" for r in rows):
        return None, "Active or unknown workflow status; no recovery."
    if not rows:
        return None, "No previous delivery execution found."
    return max(rows,key=lambda r:(utc_time(r.get("created_at")),r["id"])),None


def check(api, now, trigger, event_run_id=None):
    if not api.active_workflow():
        return "manual", "Delivery workflow is disabled or changed; do not re-enable automatically."
    prior, reason=latest_run(api)
    if prior is None:
        return "wait",reason
    if trigger=="workflow_run" and event_run_id!=prior["id"]:
        return "wait","A newer delivery run exists; no retry."
    job=api.jobs(prior)
    mode, detail=decision(prior,job,now,trigger)
    if mode!="recover":
        return mode,detail
    since=(now-DISPATCH_WINDOW).isoformat().replace("+00:00","Z")
    _, count=api.runs(event="workflow_dispatch",created=">="+since)
    if count:
        return "wait","Recovery/manual dispatch already used during rolling 24 hours."
    # Re-check current status after decision and quota check, then the delivery
    # workflow verifies this same prior ID again under its serial concurrency lock.
    prior2,reason=latest_run(api)
    if prior2 is None or prior2["id"]!=prior["id"]:
        return "wait","Delivery history changed; do not dispatch."
    if not api.dispatch(prior["id"]):
        raise WatchdogError("Unexpected dispatch result")
    return "dispatched",detail+" Recovery requested."


def guard(api, now, expected, current):
    """Called inside the delivery workflow lock, before any Telegram access."""
    if not api.active_workflow():
        return False,"Delivery workflow is not active."
    prior,reason=latest_run(api,exclude=current)
    if prior is None or prior["id"]!=expected:
        return False,"Another run intervened or history is unavailable; recovery skipped."
    mode,detail=decision(prior,api.jobs(prior),now,"schedule")
    return mode=="recover",detail


def positive_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[1-9][0-9]{0,19}",value):
        raise WatchdogError("Invalid workflow ID")
    return int(value)


def output(message):
    print("[WATCHDOG] "+message)
    path=os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path,"a",encoding="utf-8") as fh:
            fh.write("### Telegram maintenance\n\n"+message+"\n")


def main(argv=None):
    argv=sys.argv[1:] if argv is None else argv
    try:
        if os.environ.get("BOT_ENABLED")!="1":
            raise WatchdogError("Delivery disabled")
        if argv!=["guard"] and os.environ.get("WATCHDOG_ENABLED")!="1":
            raise WatchdogError("Maintainer disabled")
        api=GitHub(os.environ.get("GH_TOKEN",""))
        now=datetime.now(timezone.utc)
        if argv==["guard"]:
            expected=positive_id(os.environ.get("WATCHDOG_EXPECTED_RUN",""))
            current=positive_id(os.environ.get("GITHUB_RUN_ID",""))
            allowed,detail=guard(api,now,expected,current)
            output(detail)
            with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as fh:
                fh.write("proceed="+("true" if allowed else "false")+"\n")
            return 0
        if argv:
            raise WatchdogError("Unexpected arguments")
        trigger=os.environ.get("GITHUB_EVENT_NAME")
        event_run_id=None
        if trigger=="workflow_run":
            with open(os.environ["GITHUB_EVENT_PATH"],encoding="utf-8") as fh:
                event=json.load(fh)
            run=event.get("workflow_run",{})
            if (run.get("name")!=WORKFLOW_NAME or run.get("head_branch")!=BRANCH
                or run.get("head_repository",{}).get("full_name")!=api.repo
                or run.get("event")!="schedule" or run.get("conclusion") not in ("failure","timed_out")):
                output("Unrelated completion; no action.")
                return 0
            event_run_id=positive_id(str(run.get("id","")))
        elif trigger!="schedule":
            raise WatchdogError("Unexpected watchdog event")
        result,detail=check(api,now,trigger,event_run_id)
        output(result.upper()+": "+detail)
        return 1 if result=="manual" else 0
    except (WatchdogError,KeyError,OSError,ValueError,TypeError) as exc:
        # Never expose token, workflow event content, exception repr, or raw server data.
        message=str(exc) if isinstance(exc,WatchdogError) else type(exc).__name__
        output("MAINTENANCE STOPPED: "+message)
        return 1


if __name__=="__main__":
    sys.exit(main())
