import io
import json
import os
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch,Mock,mock_open
from urllib.error import HTTPError
from scripts import maintenance as wd

NOW=datetime(2027,1,1,12,tzinfo=timezone.utc)
def run(id=1,minutes=120,conclusion="success",event="schedule",attempt=1,status="completed"):
    return {"id":id,"head_branch":"main","created_at":(NOW-timedelta(minutes=minutes)).isoformat(),"conclusion":conclusion,"event":event,"run_attempt":attempt,"status":status}

def job(checkout="success",test="success",send="success",commit="success"):
    return {"name":"run-automation","status":"completed","steps":[{"name":name,"conclusion":value} for name,value in [(wd.STEP_CHECKOUT,checkout),(wd.STEP_TEST,test),(wd.STEP_SEND,send),(wd.STEP_COMMIT,commit)]]}

def api(prior=None, result=None, dispatched=0, active=True):
    mock=Mock()
    mock.active_workflow.return_value=active
    prior=prior or run()
    def runs(**kwargs):
        if kwargs.get("event")=="workflow_dispatch":
            return ([run(event="workflow_dispatch")] if dispatched else [],dispatched)
        return [prior],1
    mock.runs.side_effect=runs
    mock.jobs.return_value=result or job()
    mock.dispatch.return_value=True
    return mock

class WatchdogTests(unittest.TestCase):
    def test_recent_success_no_dispatch(self):
        a=api(run(minutes=20))
        self.assertEqual(wd.check(a,NOW,"schedule")[0],"wait")
        a.dispatch.assert_not_called()

    def test_stale_success_can_recover_once(self):
        a=api()
        self.assertEqual(wd.check(a,NOW,"schedule")[0],"dispatched")
        a.dispatch.assert_called_once_with(1)
        limited=api(dispatched=1)
        self.assertEqual(wd.check(limited,NOW,"schedule")[0],"wait")
        limited.dispatch.assert_not_called()

    def test_checkout_failure_proven_presend(self):
        a=api(run(minutes=30,conclusion="failure"),job("failure","skipped","skipped","skipped"))
        self.assertEqual(wd.check(a,NOW,"workflow_run",1)[0],"dispatched")
        a.dispatch.assert_called_once_with(1)

    def test_missing_step_or_regression_failure_no_dispatch(self):
        for j in (job("success","failure","skipped","skipped"), {"steps":[{"name":wd.STEP_CHECKOUT,"conclusion":"failure"}]}):
            a=api(run(conclusion="failure"),j)
            self.assertEqual(wd.check(a,NOW,"schedule")[0],"manual")
            a.dispatch.assert_not_called()

    def test_uncertain_or_postsend_failure_no_dispatch(self):
        for send,commit in (("failure","success"),("success","failure"),("cancelled","skipped")):
            a=api(run(conclusion="failure"),job(send=send,commit=commit))
            self.assertEqual(wd.check(a,NOW,"schedule")[0],"manual")
            a.dispatch.assert_not_called()

    def test_failed_recovery_not_retried(self):
        for r in (run(conclusion="failure",event="workflow_dispatch"),run(conclusion="failure",attempt=2)):
            a=api(r,job("failure","skipped","skipped","skipped"))
            self.assertEqual(wd.check(a,NOW,"schedule")[0],"manual")
            a.dispatch.assert_not_called()

    def test_disabled_and_active_no_dispatch(self):
        for a in (api(active=False),api(run(status="in_progress",conclusion=None))):
            wd.check(a,NOW,"schedule")
            a.dispatch.assert_not_called()

    def test_old_dormant_no_dispatch(self):
        a=api(run(minutes=3000))
        self.assertEqual(wd.check(a,NOW,"schedule")[0],"manual")
        a.dispatch.assert_not_called()

    def test_new_run_race_no_dispatch(self):
        a=api()
        a.runs.side_effect=[([run()],1),([],0),([run(id=2,minutes=1)],1)]
        self.assertEqual(wd.check(a,NOW,"schedule")[0],"wait")
        a.dispatch.assert_not_called()

    def test_wrong_event_identity_no_dispatch(self):
        a=api()
        self.assertEqual(wd.check(a,NOW,"workflow_run",5)[0],"wait")
        a.dispatch.assert_not_called()

    def test_guard_inside_lock_checks_prior_again(self):
        current=run(id=99,minutes=0,event="workflow_dispatch",status="in_progress",conclusion=None)
        a=api()
        a.runs.side_effect=None
        a.runs.return_value=([current,run()],2)
        self.assertTrue(wd.guard(a,NOW,1,99)[0])
        a.runs.return_value=([current,run(id=2,minutes=1),run()],3)
        self.assertFalse(wd.guard(a,NOW,1,99)[0])
        a.runs.return_value=([current,run(id=2,status="queued",conclusion=None),run()],3)
        self.assertFalse(wd.guard(a,NOW,1,99)[0])
        a.dispatch.assert_not_called()

    def test_dispatch_http_ambiguous_no_retry(self):
        opener=Mock(side_effect=TimeoutError("ambiguous"))
        with self.assertRaises(wd.WatchdogError):
            wd.GitHub("mock-token",opener,repository="example-owner/example-repo").dispatch(1)
        opener.assert_called_once()
        req=opener.call_args.args[0]
        self.assertEqual(req.method,"POST")
        self.assertEqual(req.full_url,"https://api.github.com/repos/"+"example-owner/example-repo"+"/actions/workflows/"+wd.WORKFLOW+"/dispatches")
        self.assertEqual(json.loads(req.data)["inputs"]["recovery_of"],"1")

    def test_actual_watchdog_entry_point(self):
        a=api()
        with patch.dict(os.environ,{"GITHUB_REPOSITORY":"example-owner/example-repo","GH_TOKEN":"mock","BOT_ENABLED":"1","WATCHDOG_ENABLED":"1","GITHUB_EVENT_NAME":"schedule"},clear=True),patch.object(wd,"GitHub",return_value=a),patch.object(wd,"datetime") as clock:
            # Keep actual timestamp parser for decision paths.
            clock.fromisoformat.side_effect=datetime.fromisoformat
            clock.now.return_value=NOW
            self.assertEqual(wd.main([]),0)
        a.dispatch.assert_called_once_with(1)

    def test_actual_guard_entry_point_no_action_if_new_run(self):
        a=api(run(id=2))
        file=mock_open()
        with patch.dict(os.environ,{"GITHUB_REPOSITORY":"example-owner/example-repo","GH_TOKEN":"mock","BOT_ENABLED":"1","WATCHDOG_ENABLED":"1","WATCHDOG_EXPECTED_RUN":"1","GITHUB_RUN_ID":"99","GITHUB_OUTPUT":"output"},clear=True),patch.object(wd,"GitHub",return_value=a),patch("builtins.open",file),patch.object(wd,"datetime") as clock:
            clock.fromisoformat.side_effect=datetime.fromisoformat
            clock.now.return_value=NOW
            self.assertEqual(wd.main(["guard"]),0)
        file().write.assert_called_once_with("proceed=false\n")
        a.dispatch.assert_not_called()

if __name__=="__main__":unittest.main()
