from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from launcher_files import Catalog
from workflow_recipes import Recipes, save, tick
import workflow_prompts as prompts


class PromptWorkflows(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cat = Catalog(root/"store", [root])
        self.plan = dict(kind="prompt", title="", instructions="Summarize the week", trigger="schedule",
                         schedule={"kind":"daily", "time":"09:00"}, zone="America/New_York", model="", effort="off",
                         notify="none", archive=False, webSearch=False, load=False, enabled=True)
        self.runner = Recipes(self.cat)

    def when(self, day, hour=0, minute=0, fold=0):
        return datetime.fromisoformat(day).replace(hour=hour, minute=minute, fold=fold,
            tzinfo=ZoneInfo(self.plan["zone"])).timestamp()

    def test_wall_clock_across_dst_month_end_and_once(self):
        due = lambda s, start: prompts.next_due({**self.plan,"schedule":s}, start)
        self.assertEqual(due({"kind":"daily","time":"02:30"}, self.when("2026-03-08")), self.when("2026-03-08",3,30))
        fall = {"kind":"weekly","time":"01:30","days":[7]}
        self.assertEqual(due(fall,self.when("2026-11-01")), self.when("2026-11-01",1,30))
        self.assertEqual(due(fall,self.when("2026-11-01",1,30)), self.when("2026-11-08",1,30))
        self.assertEqual(due({"kind":"monthly","day":31,"time":"09:00"}, self.when("2026-02-01")), self.when("2026-02-28",9))
        once={"kind":"once","date":"2026-04-02","time":"12:00"}
        self.assertEqual(due(once,self.when("2026-04-03")),0)
        with self.assertRaisesRegex(ValueError,"future"):
            save(self.cat,None,0,{**self.plan,"schedule":once},now=self.when("2026-04-03"))
        for field in ({"zone":"invalid/place"},{"notify":"sometimes"},{"instructions":" "},{"schedule":{"kind":"weekly","days":[],"time":"09:00"}}):
            with self.assertRaises(ValueError): prompts.validate({**self.plan,**field})

    def test_schedule_claims_once_and_preserves_due_on_edit(self):
        now=self.when("2026-12-08",8)
        s=save(self.cat,None,0,{**self.plan,"archive":True},now)
        self.assertEqual(s["plan"]["title"],self.plan["instructions"])
        s=save(self.cat,s["id"],s["revision"],{**s["plan"],"title":"Morning"},now+85)
        self.assertEqual(s["due"],self.when("2026-12-08",9))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _:tick(self.cat,s["due"]+60), range(2)))
        with self.assertRaisesRegex(ValueError,"already"):self.runner.command({"action":"run","recipe":s["id"]})
        def answer(_):
            # A concurrent writer must be able to take the SQLite write lock during inference.
            with closing(self.cat.connect()) as db,db: db.execute("BEGIN IMMEDIATE")
            return "A real result"
        self.assertTrue(prompts.run_one(self.cat,answer))
        self.assertFalse(prompts.run_one(self.cat,answer))
        with closing(self.cat.connect()) as db:
            row=db.execute("SELECT * FROM workflow_prompt_results").fetchone()
            self.assertEqual(row["archived"],1)
            self.assertEqual(self.runner.command({"action":"answer","run":row["run"]}),"A real result")
            self.assertIsNone(db.execute("SELECT notice FROM workflow_runs").fetchone()[0])
            self.assertEqual(db.execute("SELECT due FROM workflow_recipes").fetchone()[0], self.when("2026-12-09",9))

    def test_failure_and_restart_are_visible_without_rerunning(self):
        s=save(self.cat,None,0,{**self.plan,"notify":"failures","archive":True})
        self.runner.command({"action":"run","recipe":s["id"]})
        with closing(self.cat.connect()) as db,db:db.execute("UPDATE workflow_prompt_queue SET started=1")
        prompts.recover(self.cat);prompts.recover(self.cat)
        with closing(self.cat.connect()) as db:
            self.assertEqual(db.execute("SELECT result,macos FROM workflow_runs").fetchone()[:],("Failed","queued"))
            self.assertEqual(db.execute("SELECT archived FROM workflow_prompt_results").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM index_notices").fetchone()[0],1)
        self.assertFalse(prompts.run_one(self.cat,lambda _:self.fail("Replayed an interrupted run")))

    def test_pause_delete_and_legacy_recipes(self):
        s=save(self.cat,None,0,{**self.plan,"schedule":{"kind":"interval","minutes":60}},now=10)
        tick(self.cat,3610)
        save(self.cat,s["id"],s["revision"],{**s["plan"],"enabled":False},now=3620)
        self.assertFalse(prompts.run_one(self.cat,lambda _:self.fail("Ran after pause")))
        with self.assertRaises(ValueError):self.runner.command({"action":"delete","recipe":s["id"],"revision":1})
        self.runner.command({"action":"delete","recipe":s["id"],"revision":2})
        self.assertEqual(self.runner.command({"action":"list"}),[])

    @patch("studio_api.request")
    @patch("workflow_prompts.models")
    def test_current_chat_model_and_only_requested_tools(self,models,request):
        models.return_value=[{"id":"model/local","loaded":True,"quant":None}]
        request.return_value={"choices":[{"message":{"content":"OK"}}]}
        self.assertEqual(prompts.generate(self.plan),"OK")
        route,body=request.call_args.args
        self.assertEqual(route,"/v1/chat/completions")
        self.assertEqual((body["model"],body["tool_choice"],body["enabled_tools"]),("model/local","none",[]))
        request.return_value=(b'data: {"choices":[{"delta":{"content":"Looking it up"}}]}\n\n'
                              b'data: {"type":"tool_end","tool_name":"web_search","result":"Source text"}\n\n'
                              b'data: {"choices":[{"delta":{"content":"Sourced answer"}}]}\n\ndata: [DONE]\n')
        self.assertEqual(prompts.generate({**self.plan,"webSearch":True,"effort":"high"}),"Sourced answer")
        route,body=request.call_args.args
        self.assertEqual(route,"/api/inference/chat/completions")
        self.assertTrue(request.call_args.kwargs["event_stream"])
        self.assertEqual((body["enabled_tools"],body["mcp_enabled"],body["reasoning_effort"]),(["web_search"],False,"high"))
        self.assertEqual(body["tool_choice"]["function"]["name"],"web_search")
        with self.assertRaisesRegex(ValueError,"no web search result"):
            prompts.web_answer(b'data: {"choices":[{"delta":{"content":"Guessed answer"}}]}\n\ndata: [DONE]\n')
        with self.assertRaisesRegex(ValueError,"disconnected"):
            prompts.web_answer(b'data: {"type":"tool_end","tool_name":"web_search","result":"Partial"}\n')
        models.return_value=[]
        with self.assertRaisesRegex(ValueError,"Load a local chat model"):prompts.generate(self.plan)
