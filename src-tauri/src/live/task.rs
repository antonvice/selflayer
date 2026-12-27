// One private checkpoint for the current Live plan. Persist only action kinds
// after completion. A paused plan contains its unexecuted arguments, never audio,
// browser URLs, model responses, approval tokens or screen captures.
use super::plan::{Plan, Step};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    io::Write,
    path::{Path, PathBuf},
    sync::Mutex,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use tauri::{AppHandle, Manager};

const EXPIRED: &str = "Task expired. Please repeat the request.";
const UNVERIFIED: &str = "Step evidence missing or out of order. Check the last action.";
const STORAGE: &str = "Couldn’t save Live progress. Stopped.";
static WRITER: Mutex<()> = Mutex::new(());

pub fn path(app: &AppHandle) -> PathBuf {
    app.state::<crate::RuntimeDirectory>()
        .0
        .join("live-task.json")
}
fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

#[derive(Serialize, Deserialize, Default)]
pub struct Record {
    pub status: String,
    pub completed: Vec<String>,
    pub total: usize,
    pub time: u64,
    pub replans: usize,
    #[serde(default)]
    pub calls: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pending: Option<Value>,
}
impl Record {
    fn save(&self, path: &Path) -> Result<(), String> {
        let mut file =
            tempfile::NamedTempFile::new_in(path.parent().ok_or(STORAGE)?).map_err(|_| STORAGE)?;
        serde_json::to_writer(&mut file, self).map_err(|_| STORAGE)?;
        file.flush()
            .and_then(|_| file.as_file().sync_all())
            .map_err(|_| STORAGE)?;
        file.persist(path).map_err(|_| STORAGE)?;
        Ok(())
    }
    pub fn load(path: &Path) -> Result<Self, String> {
        let data = match std::fs::read(path) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Self::default()),
            Err(_) => return Err(STORAGE.into()),
            Ok(d) => d,
        };
        let mut current: Self = serde_json::from_slice(&data).map_err(|_| STORAGE)?;
        if current.pending.is_some() && !matches!(now().checked_sub(current.time), Some(0..=900)) {
            current.pending = None;
            current.status = "Expired".into();
            current.save(path)?;
        }
        Ok(current)
    }
    pub fn summary(&self) -> String {
        format!(
            "{} · {}/{} verified{}",
            self.status,
            self.completed.len(),
            self.total,
            if self.pending.is_some() {
                " · Say “resume task”"
            } else {
                ""
            }
        )
    }
}
pub fn card(app: &AppHandle) -> Option<Value> {
    let _lock = WRITER.lock().ok()?;
    let row = Record::load(&path(app)).ok()?;
    (row.total > 0).then(|| json!({"title":"Live task","detail":row.summary(),"date":row.time}))
}

pub struct Task {
    path: PathBuf,
    pub record: Record,
    request: Value,
    cursor: usize,
    started: bool,
    in_flight: bool,
    pub deadline: Instant,
    pub resumed: bool,
    pub paused: bool,
}

pub fn command(text: &str) -> Option<&'static str> {
    match super::phrase(text).to_lowercase().as_str() {
        "pause task" | "pause the task" | "pause" | "пауза" | "приостанови задачу" => {
            Some("pause")
        }
        "resume task" | "resume the task" | "resume" | "продолжи задачу" | "возобнови задачу" => {
            Some("resume")
        }
        "task status" | "task progress" | "статус задачи" => Some("status"),
        "cancel task" | "cancel the task" | "отмени задачу" => Some("cancel"),
        _ => None,
    }
}
impl Task {
    pub fn new(path: PathBuf) -> Self {
        Self {
            path,
            record: Record::default(),
            request: Value::Null,
            cursor: 0,
            started: false,
            in_flight: false,
            deadline: Instant::now() + Duration::from_secs(90),
            resumed: false,
            paused: false,
        }
    }

    pub fn control(&mut self, verb: &str) -> Result<Option<String>, String> {
        let _lock = WRITER.lock().map_err(|_| STORAGE)?;
        let mut row = Record::load(&self.path)?;
        if row.total == 0 {
            return Err("No recent Live task.".into());
        }
        match verb {
            "status" => return Ok(Some(row.summary())),
            "cancel" if row.pending.is_some() => {
                row.pending = None;
                row.status = "Cancelled".into();
                row.save(&self.path)?;
                return Ok(Some("Cancelled the paused task.".into()));
            }
            "resume" if row.pending.is_some() => {
                self.resumed = true;
                self.record = row;
                return Ok(None);
            }
            _ => {}
        }
        Err(if row.status == "Expired" {
            EXPIRED.into()
        } else {
            "No paused task. Check task status.".into()
        })
    }

    pub fn remaining(&self) -> Result<Plan, String> {
        let request = self.record.pending.as_ref().ok_or(EXPIRED)?;
        let plan: Plan = serde_json::from_value(request.clone()).map_err(|_| EXPIRED)?;
        if plan.steps.is_empty()
            || plan.steps.len() > 5
            || plan.steps.len() + self.record.completed.len() + usize::from(plan.read)
                != self.record.total
            || !request["resume"].as_str().is_some_and(|s| s.len() == 44)
        {
            return Err(EXPIRED.into());
        }
        Ok(plan)
    }
    pub fn begin(&mut self, request: &mut Value, plan: &Plan) -> Result<(), String> {
        let _lock = WRITER.lock().map_err(|_| STORAGE)?;
        let previous = Record::load(&self.path)?;
        if self.resumed {
            if previous.pending.is_none() || previous.pending != self.record.pending {
                return Err(EXPIRED.into());
            }
            let saved = self.record.pending.as_ref().unwrap();
            request["resume"] = saved["resume"].clone();
            request["expansion"] = saved["expansion"].clone();
        } else {
            if previous.pending.is_some() {
                return Err("Say “resume task” or “cancel task” first.".into());
            }
            self.record.total = plan.steps.len() + usize::from(plan.read);
        }
        request["track"] = json!(true);
        self.request = request.clone();
        Ok(())
    }
    pub fn check_time(&self) -> Result<(), String> {
        if Instant::now() >= self.deadline {
            Err("Live time limit reached. Check task status.".into())
        } else {
            Ok(())
        }
    }
    pub fn limit(&self, seconds: u64) -> Result<Duration, String> {
        self.check_time()?;
        Ok(self
            .deadline
            .saturating_duration_since(Instant::now())
            .min(Duration::from_secs(seconds)))
    }
    pub fn model_call(&mut self) -> Result<Duration, String> {
        self.check_time()?;
        if self.record.calls >= 4 {
            return Err("Live model request limit reached.".into());
        }
        self.record.calls += 1;
        self.limit(24)
    }
    fn save(&mut self, status: &str) -> Result<(), String> {
        self.record.status = status.into();
        self.record.time = now();
        self.record.save(&self.path)
    }
    // The helper must report the exact request and ordinal before AND after
    // each action. A receipt for another step cannot satisfy this one.
    pub fn observe(&mut self, event: &Value) -> Result<(), String> {
        let expected = &self.request["steps"][self.cursor];
        if expected.is_null() || *expected != event["action"] {
            return Err(UNVERIFIED.into());
        }
        if event["start_step"] == self.cursor + 1 && !self.started {
            self.started = true;
            self.record.pending = None;
            if let Some(binding) = event["binding"].as_str().filter(|b| b.len() == 44) {
                let rest = &self.request["steps"].as_array().unwrap()[self.cursor..];
                let mut expansion = json!({});
                for i in 1..=rest.len() {
                    let v = &self.request["expansion"][(self.cursor + i).to_string()];
                    if v.is_boolean() {
                        expansion[i.to_string()] = v.clone();
                    }
                }
                self.record.pending = Some(
                    json!({"steps":rest,"read":self.request["read"],"resume":binding,"expansion":expansion}),
                );
            }
            if self.record.pending.is_some() {
                self.save("At checkpoint")?;
            }
            return Ok(());
        }
        if event["verified_step"] != self.cursor + 1 || !self.started || !self.in_flight {
            return Err(UNVERIFIED.into());
        }
        let receipt = event["receipt"]
            .as_str()
            .filter(|s| !s.trim().is_empty() && !s.ends_with("effect unverified"))
            .ok_or(UNVERIFIED)?;
        let step: Step = serde_json::from_value(expected.clone()).map_err(|_| UNVERIFIED)?;
        let kind = match step {
            Step::Focus(id) if event["bundle"] == id && receipt.starts_with("Focused ") => "focus",
            Step::Calculate(expr) if receipt.starts_with(&format!("{expr} = ")) => "calculate",
            Step::Tab(_) | Step::OtherTab(true) | Step::Find(_) if receipt.starts_with("Selected ") => "tab",
            Step::Window(direction)
                if !matches!(direction.as_str(), "up" | "down")
                    || receipt == format!("Scrolled {direction}") =>
            {
                "window"
            }
            Step::Control(_) | Step::Page { .. } => {
                if let Some(open) =
                    self.request["expansion"][(self.cursor + 1).to_string()].as_bool()
                {
                    let prefix = if open {
                        ["Expanded ", "Already expanded "]
                    } else {
                        ["Collapsed ", "Already collapsed "]
                    };
                    if !prefix.iter().any(|p| receipt.starts_with(p)) {
                        return Err(UNVERIFIED.into());
                    }
                }
                expected["page"]["kind"].as_str().unwrap_or("control")
            }
            _ => return Err(UNVERIFIED.into()),
        };
        self.record.completed.push(kind.into());
        self.started = false;
        self.in_flight = false;
        self.cursor += 1;
        if self.record.total > 1 {
            self.save("Last checkpoint")?;
        }
        Ok(())
    }
    pub fn pause(&mut self) -> Result<(), String> {
        if self.started && !self.in_flight {
            if self.record.pending.is_none() {
                return Err("Stopped. No stable window for resume.".into());
            }
            self.save("Paused")?;
            self.paused = true;
            return Err("Paused · say “resume task” or “cancel task”.".into());
        }
        Ok(())
    }
    pub fn dispatch(&mut self) -> Result<(), String> {
        self.check_time()?;
        if self.started && !self.in_flight {
            self.record.pending = None;
            self.in_flight = true;
            if self.record.total > 1 {
                self.save("Awaiting evidence")?;
            }
        }
        Ok(())
    }
    pub fn assess(&self, result: &Value) -> Result<(), String> {
        self.check_time()?;
        if result["verified"] != true
            || self.started
            || self.request["steps"].as_array().map(Vec::len) != Some(self.cursor)
            || (self.request["read"] == true) != (result["page"] == true)
        {
            return Err(UNVERIFIED.into());
        }
        Ok(())
    }
    pub fn finish(&mut self, answer: bool, success: bool) -> Result<(), String> {
        if self.request.is_null()
            || self.paused
            || (self.resumed && self.cursor == 0 && !self.in_flight && !self.started)
        {
            return Ok(());
        }
        let _lock = WRITER.lock().map_err(|_| STORAGE)?;
        self.record.pending = None;
        if success && answer && self.request["read"] == true {
            self.record.completed.push("summary".into())
        }
        let complete = success && self.record.completed.len() == self.record.total;
        self.save(if complete {
            "Completed"
        } else if self.in_flight {
            "Unverified"
        } else {
            "Stopped"
        })?;
        if success && !complete {
            return Err(UNVERIFIED.into());
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample(path: &Path) -> Task {
        let plan = Plan {
            steps: vec![
                Step::Focus("com.google.Chrome".into()),
                Step::Page {
                    kind: "click".into(),
                    label: "Filters".into(),
                },
            ],
            read: false,
        };
        let mut task = Task::new(path.to_owned());
        let mut request = json!(plan);
        request["expansion"] = json!({"2":true});
        task.begin(&mut request, &plan).unwrap();
        task
    }
    fn start(task: &mut Task) {
        task.observe(&json!({"start_step":task.cursor+1,"action":task.request["steps"][task.cursor],"binding":"a".repeat(44)})).unwrap();
    }
    fn focus(task: &mut Task) -> Value {
        start(task);
        task.dispatch().unwrap();
        let proof = json!({"verified_step":1,"action":{"focus":"com.google.Chrome"},"receipt":"Focused Google Chrome","bundle":"com.google.Chrome"});
        task.observe(&proof).unwrap();
        proof
    }
    #[test]
    fn no_skips_reused_evidence_or_wrong_effect() {
        let dir = tempfile::tempdir().unwrap();
        let mut t = sample(&dir.path().join("task"));
        let proof = focus(&mut t);
        assert!(t.assess(&json!({"verified":true})).is_err());
        start(&mut t);
        t.dispatch().unwrap();
        assert!(t.observe(&proof).is_err());
        let mut proof = json!({"verified_step":2,"action":{"page":{"kind":"click","label":"Filters"}},"receipt":"Collapsed Filters"});
        assert!(t.observe(&proof).is_err());
        proof["receipt"] = json!("Expanded Filters");
        t.observe(&proof).unwrap();
        assert!(t.assess(&json!({"message":"done"})).is_err());
        t.assess(&json!({"verified":true})).unwrap();
        t.finish(false, true).unwrap();
        assert_eq!(Record::load(&t.path).unwrap().status, "Completed");
        assert!(!std::fs::read_to_string(&t.path)
            .unwrap()
            .contains("Filters"));
    }
    #[test]
    fn restart_resumes_only_unexecuted_tail_and_drops_it_before_dispatch() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("task");
        let mut t = sample(&path);
        focus(&mut t);
        start(&mut t);
        assert!(t.pause().is_err());
        t.finish(false, false).unwrap();
        let mut r = Task::new(path.clone());
        r.control("resume").unwrap();
        let plan = r.remaining().unwrap();
        assert!(matches!(plan.steps.as_slice(),[Step::Page{label,..}] if label=="Filters"));
        let mut request = json!(plan);
        r.begin(&mut request, &plan).unwrap();
        assert_eq!(request["expansion"]["1"], true);
        assert_eq!(request["resume"], "a".repeat(44));
        start(&mut r);
        r.dispatch().unwrap();
        assert!(Task::new(path.clone()).control("resume").is_err());
        r.observe(
            &json!({"verified_step":1,"action":request["steps"][0],"receipt":"Expanded Filters"}),
        )
        .unwrap();
        r.finish(false, true).unwrap();
        assert_eq!(
            Record::load(&path).unwrap().completed,
            vec!["focus", "click"]
        );
    }
    #[test]
    fn cancelled_expired_and_uncertain_tasks_never_auto_retry() {
        let dir = tempfile::tempdir().unwrap();
        for outcome in ["expired", "cancelled", "uncertain"] {
            let path = dir.path().join(outcome);
            let mut t = sample(&path);
            start(&mut t);
            match outcome {
                "expired" => {
                    t.record.time = now() - 901;
                    t.record.save(&path).unwrap();
                }
                "cancelled" => {
                    Task::new(path.clone()).control("cancel").unwrap();
                }
                _ => {
                    t.dispatch().unwrap();
                    t.finish(false, false).unwrap();
                }
            }
            assert!(Task::new(path.clone()).control("resume").is_err());
            assert!(Record::load(&path).unwrap().pending.is_none());
        }
    }
    #[test]
    fn time_and_request_limits_are_shared() {
        let mut t = Task::new(PathBuf::new());
        t.record.calls = 2;
        t.model_call().unwrap();
        t.model_call().unwrap();
        assert!(t.model_call().is_err());
        t.deadline = Instant::now();
        assert!(t.dispatch().is_err());
        assert!(t.limit(25).is_err());
    }
}
