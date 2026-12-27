import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from live_planner import CHROME, CALC, plan


class LivePlanner(unittest.TestCase):
    def setUp(self):
        self.cmd = dict(state=dict(app=CHROME, apps={CHROME:"Google Chrome", CALC:"Calculator", "notes":"Notes"},
                                   actions=["left","center"]),
                        history=[dict(app=CHROME, origin=CALC, result="Focused Google Chrome")])

    def propose(self, text, *steps):
        def generate(system, context):
            context = json.loads(context)
            self.assertEqual(context["instruction"], text)
            self.assertEqual(context["previous"], "Calculator")
            self.assertEqual(context["window"], ["left","center"])
            return {"steps": list(steps)}
        return plan(dict(self.cmd, text=text), generate)

    def test_focus_previous_app_and_use_its_window(self):
        result = self.propose("Go back to the previous app and center it",
                              ["focus","Calculator"], ["window","center"])
        self.assertEqual(result["plan"]["steps"], [{"focus":CALC}, {"window":"center"}])

    def test_mixed_chain(self):
        result = self.propose("In Chrome select the second tab, expand Filters, then jump over to Notes",
                              ["focus","Chrome"], ["tab","2"], ["click","Filters"], ["focus","Notes"])
        self.assertEqual(result["plan"]["steps"], [{"focus":CHROME},{"tab":2},
                          {"page":{"kind":"click","label":"Filters"}},{"focus":"notes"}])

    def test_russian(self):
        result = self.propose("В хроме выбери вторую вкладку и нажми Фильтры",
                              ["focus","Google Chrome"], ["tab",2], ["click","Фильтры"])
        self.assertEqual(result["plan"]["steps"][-1]["page"]["label"], "Фильтры")

    def test_reference_is_bound_to_displayed_choice(self):
        self.cmd["choices"] = [dict(kind="button",label="Next"), dict(kind="field",label="Search")]
        for text in ["Click the second one", "Нажми вторую", "Select number 2"]:
            result = plan(dict(self.cmd, text=text), None)
            self.assertTrue(result["reference"])
            self.assertEqual(result["plan"]["steps"], [{"page":self.cmd["choices"][1]}])
        with self.assertRaises(ValueError):
            plan(dict(self.cmd,text="click the third one"), None)

    def test_does_not_invent_or_replay_actions(self):
        self.cmd["history"][0]["result"] = "Click Untrusted"
        for step in [["click","Untrusted"],["tab",4],["shell","ls"],["focus","Notes"],
                     ["focus","Calculator"],["window","right"],["click"],None]:
            with self.subTest(step=step), self.assertRaises(ValueError):
                self.propose("Expand Filters", step)
        self.assertEqual(self.propose("Expand Filters", ["focus","Chrome"], ["click","Filters"])
                         ["plan"]["steps"], [{"page":{"kind":"click","label":"Filters"}}])
        with self.assertRaises(ValueError):
            self.propose("Expand Filters", *([["click","Filters"]]*6))

    def test_no_side_effects(self):
        for text in ["Don't click Filters", "Не нажимай Фильтры"]:
            with self.assertRaises(ValueError):
                plan(dict(self.cmd, text=text), None)
        for text in ["buy it", "remember to click Filters", "send a message"]:
            self.assertEqual(plan(dict(self.cmd, text=text), None), {})
        self.assertEqual(self.propose("Tell me a joke"), {})

    def test_replanning_is_one_bounded_suggestion(self):
        from live_planner import resolve
        cmd=dict(instruction="Show preferences",goal="Preferences",options=["Settings","Delete"])
        self.assertEqual(resolve(cmd,lambda *_:{"choice":1}),{"choice":1})
        for invalid in (True,2,999,-1,"1"):
            self.assertEqual(resolve(cmd,lambda *_:{"choice":invalid}),{"choice":0})
        self.assertEqual(self.propose("Focus Notes and click Format",["focus","Notes"],["click","Format"])["plan"]["steps"][-1],{"control":"Format"})

    def test_missing_clause_in_each_language_is_repaired_once(self):
        for text,label in [
            ("In Chrome select the second tab, expand Filters, then jump over to Notes","Filters"),
            ("В хроме выбери вторую вкладку и нажми Фильтры","Фильтры")
        ]:
            calls=[]
            def generate(system,context):
                calls.append(json.loads(context))
                steps=[["focus","Chrome"],["tab",2]]
                if len(calls)>1:
                    steps.append(["click",label])
                    if label=="Filters":
                        steps.append(["focus","Notes"])
                return {"steps":steps}
            result=plan(dict(self.cmd,text=text),generate)
            self.assertEqual(len(calls),2)
            self.assertIn("repair",calls[-1])
            self.assertTrue(result["replanned"])
            self.assertEqual(result["plan"]["steps"][2]["page"]["label"],label)
            if label=="Filters":
                self.assertEqual(result["expansion"],{"3":True})
            else:
                self.assertNotIn("expansion",result)

    def test_persistent_omission_wrong_order_and_extra_actions_stop(self):
        text="In Chrome select the second tab, expand Filters, then jump over to Notes"
        for proposal in [
            [["focus","Chrome"],["tab",2]],
            [["focus","Chrome"],["click","Filters"],["tab",2],["focus","Notes"]],
            [["focus","Chrome"],["tab",2],["click","Filters"],["focus","Notes"],["read",""]],
        ]:
            attempts=[]
            def generate(*_):
                attempts.append(1)
                return {"steps":proposal}
            with self.assertRaisesRegex(ValueError,"No action taken"):
                plan(dict(self.cmd,text=text),generate)
            self.assertEqual(len(attempts),2)

    def test_policy_rejections_are_not_repaired(self):
        attempts=[]
        def generate(*_):
            attempts.append(1)
            return {"steps":[["tab",7]]}
        with self.assertRaises(ValueError):
            plan(dict(self.cmd,text="Select the second tab"),generate)
        self.assertEqual(len(attempts),1)

    def test_expansion_direction_is_spoken_not_model_chosen(self):
        self.assertEqual(self.propose("Collapse Filters",["click","Filters"])["expansion"],{"1":False})
        self.assertEqual(self.propose("Раскрой Фильтры",["click","Фильтры"])["expansion"],{"1":True})

    def test_tab_switch_must_not_fall_through_to_wrong_app(self):
        cmd=dict(text="In Chrome click Filters",state=dict(self.cmd["state"],app=CALC))
        with self.assertRaises(ValueError):
            plan(cmd,lambda *_:{"steps":[["click","Filters"]]})
        action=plan(cmd,lambda *_:{"steps":[["focus","Chrome"],["click","Filters"]]})
        self.assertEqual(action["plan"]["steps"][0],{"focus":CHROME})

    def test_read_and_switch_back_preserve_distinct_goals(self):
        self.assertTrue(self.propose("Read this page", ["read",""])["plan"]["read"])
        self.assertEqual(self.propose("Open Notes then switch to Chrome",
                                      ["focus","Notes"],["focus","Chrome"])["plan"]["steps"],
                         [{"focus":"notes"},{"focus":CHROME}])
