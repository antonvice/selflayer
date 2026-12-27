// Voice workflows store verified semantic actions, never raw utterances or screen data.
use super::plan::{Plan, Step};
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, path::Path};

#[derive(Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Recipe {
    steps: Vec<Step>,
    read: bool,
    expanded: BTreeMap<usize, bool>,
}

#[derive(Default)]
pub struct Learning {
    name: String,
    recipe: Recipe,
    reviewed: bool,
}

pub enum Reply {
    Message(String),
    Changed(String),
    Run(Plan, serde_json::Value),
}

type Library = BTreeMap<String, Recipe>;

fn load(path: &Path) -> Result<Library, String> {
    match std::fs::read(path) {
        Ok(bytes) => {
            serde_json::from_slice(&bytes).map_err(|_| "Invalid Live workflow file.".into())
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Library::new()),
        Err(e) => Err(e.to_string()),
    }
}

fn save(path: &Path, library: &Library) -> Result<(), String> {
    let mut file =
        tempfile::NamedTempFile::new_in(path.parent().ok_or("Missing workflow directory")?)
            .map_err(|e| e.to_string())?;
    serde_json::to_writer(&mut file, library).map_err(|e| e.to_string())?;
    file.as_file().sync_all().map_err(|e| e.to_string())?;
    file.persist(path).map_err(|e| e.to_string())?;
    Ok(())
}

#[derive(Deserialize)]
pub struct Entry {
    name: String,
    recipe: Recipe,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Edit {
    List,
    Save {
        previous: Option<Entry>,
        entry: Entry,
    },
    Delete(Entry),
}

fn name_for_voice(raw: &str) -> Result<String, String> {
    let name = raw
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase();
    if !name.chars().any(char::is_alphanumeric)
        || name.chars().count() > 48
        || name.contains(" with ")
        || name.contains(" с ")
        || !name
            .chars()
            .all(|c| c.is_alphanumeric() || c == ' ' || c == '-')
    {
        return Err("Use 1–48 letters, numbers, spaces or hyphens. Reserve “ with ” and “ с ” for the tab topic.".into());
    }
    Ok(name)
}

fn validate(recipe: &Recipe) -> Result<(), String> {
    if !(1..=5).contains(&recipe.steps.len())
        || !matches!(recipe.steps.first(), Some(Step::Focus(_)))
    {
        return Err("Start with an app and use up to five steps.".into());
    }
    let mut has_topic = false;
    let mut app = "";
    for (i, step) in recipe.steps.iter().enumerate() {
        if !valid(step) {
            return Err(format!("Unsupported action at step {}.", i + 1));
        }
        let label = |s: &str| {
            !s.trim().is_empty() && s.chars().count() <= 160 && !s.contains(char::is_control)
        };
        let ok = match step {
            Step::Focus(id) => {
                app = id;
                label(id) && !id.contains(['/', '\\'])
            }
            Step::Find(value) => {
                if has_topic || !value.is_empty() {
                    return Err("Use only one variable tab topic.".into());
                }
                has_topic = true;
                true
            }
            Step::Control(value) => label(value),
            Step::Page { kind, label: value } if !matches!(kind.as_str(), "sources" | "list") => {
                label(value)
            }
            Step::Calculate(expr) => {
                if app != "com.apple.calculator" {
                    return Err("Open Calculator before calculating.".into());
                }
                regex::Regex::new(r"^[0-9]{1,7}[+*/-][0-9]{1,7}$")
                    .unwrap()
                    .is_match(expr)
                    && !expr
                        .split_once('/')
                        .is_some_and(|(_, v)| v.trim_matches('0').is_empty())
            }
            _ => true,
        };
        if !ok {
            return Err(format!("Check the value for step {}.", i + 1));
        }
    }
    for &n in recipe.expanded.keys() {
        if !matches!(
            recipe.steps.get(n.wrapping_sub(1)),
            Some(Step::Page { .. } | Step::Control(_))
        ) {
            return Err("Check which control should expand or collapse.".into());
        }
    }
    Ok(())
}

// Voice and the editor share one atomic read/compare/write. Never hold
// this lock while asking for approval or waiting for the microphone.
fn edit(path: &Path, change: Edit) -> Result<Library, String> {
    static WRITER: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _guard = WRITER.lock().map_err(|_| "Workflow library unavailable.")?;
    let mut items = load(path)?;
    let (previous, next) = match change {
        Edit::List => return Ok(items),
        Edit::Delete(previous) => (Some(previous), None),
        Edit::Save { previous, entry } => (previous, Some(entry)),
    };
    if let Some(old) = previous {
        if items.remove(&old.name).as_ref() != Some(&old.recipe) {
            return Err(
                "This workflow changed. Close the editor and refresh before trying again.".into(),
            );
        }
    }
    if let Some(entry) = next {
        let name = name_for_voice(&entry.name)?;
        if items.contains_key(&name) {
            return Err("That workflow name is already in use.".into());
        }
        validate(&entry.recipe)?;
        items.insert(name, entry.recipe);
    }
    save(path, &items)?;
    Ok(items)
}

#[tauri::command]
pub fn live_workflows(window: tauri::WebviewWindow, request: Edit) -> Result<Library, String> {
    use tauri::Manager;
    if window.label() != "workflows" {
        return Err("Open the Workflows widget.".into());
    }
    edit(
        &super::task::path(window.app_handle()).with_file_name("live-workflows.json"),
        request,
    )
}

fn valid(step: &Step) -> bool {
    match step {
        Step::Page { kind, .. } => matches!(
            kind.as_str(),
            "field" | "list" | "sources" | "link" | "button" | "click"
        ),
        Step::Window(op) => matches!(
            op.as_str(),
            "up" | "down" | "search" | "left" | "right" | "center" | "maximize"
        ),
        Step::OtherTab(_) => false,
        Step::Tab(n) => (1..=999).contains(n),
        Step::Focus(id) => !id.is_empty(),
        Step::Control(_) | Step::Find(_) | Step::Calculate(_) => true,
    }
}

impl Learning {
    pub fn record(
        &mut self,
        plan: &Plan,
        expansion: &serde_json::Value,
        bundle: &str,
    ) -> Result<String, String> {
        let mut recipe = self.recipe.clone();
        if self.reviewed || recipe.read || plan.steps.is_empty() || !plan.steps.iter().all(valid) {
            return Err("That action can't be recorded.".into());
        }
        // Bind a standalone command to the app where it actually succeeded.
        if !matches!(plan.steps.first(), Some(Step::Focus(_))) {
            let last = recipe.steps.iter().rev().find_map(|step| match step {
                Step::Focus(id) => Some(id.as_str()),
                _ => None,
            });
            if bundle.is_empty() || plan.steps.iter().any(|s| matches!(s, Step::Focus(_))) {
                return Err("Start by naming the app.".into());
            }
            if last != Some(bundle) {
                recipe.steps.push(Step::Focus(bundle.into()));
            }
        }
        for (i, step) in plan.steps.iter().enumerate() {
            let step = match step {
                Step::Find(_) => Step::Find(String::new()), // supply the topic at replay
                other => other.clone(),
            };
            recipe.steps.push(step);
            if let Some(value) = expansion[(i + 1).to_string()].as_bool() {
                recipe.expanded.insert(recipe.steps.len(), value);
            }
        }
        recipe.read = plan.read;
        if recipe.steps.len() > 5
            || recipe
                .steps
                .iter()
                .filter(|s| matches!(s, Step::Find(_)))
                .count()
                > 1
        {
            return Err("Use up to five actions and one tab topic.".into());
        }
        self.recipe = recipe;
        Ok(format!(
            "Learning {} · {} steps · say “finish workflow”",
            self.name,
            self.recipe.steps.len()
        ))
    }

    fn review(&self) -> String {
        let mut lines = self
            .recipe
            .steps
            .iter()
            .map(|s| match s {
                Step::Focus(id) => format!("Open {}", id.rsplit('.').next().unwrap_or(id)),
                Step::Find(_) => "Find tab {topic}".into(),
                Step::Calculate(v) => format!("Calculate {v}"),
                Step::OtherTab(_) => "Other tab".into(),
                Step::Tab(n) => format!("Tab {n}"),
                Step::Control(v) => format!("Press {v}"),
                Step::Window(v) => format!("Window {v}"),
                Step::Page { kind, label } => format!("{kind} {label}"),
            })
            .collect::<Vec<_>>();
        if self.recipe.read {
            lines.push("Summarize".into());
        }
        format!(
            "{} · {}. Say “save workflow” or “discard workflow”.",
            self.name,
            lines.join(" → ")
        )
    }
}

pub fn command(
    text: &str,
    path: &Path,
    draft: &mut Option<Learning>,
    allow_delete: impl FnOnce(&str) -> Result<(), String>,
) -> Result<Option<Reply>, String> {
    let input = text.to_lowercase();
    let after = |prefixes: &[&str]| {
        prefixes
            .iter()
            .find_map(|p| input.strip_prefix(p).map(str::trim))
    };
    let message = |msg| Ok(Some(Reply::Message(msg)));
    if let Some(name) = after(&[
        "learn a workflow called ",
        "learn workflow called ",
        "learn workflow ",
        "запомни сценарий ",
        "создай сценарий ",
    ]) {
        let name = name_for_voice(name.trim_matches(['“', '”', '"', '«', '»']))?;
        if draft.is_some() {
            return Err("Save or discard your current workflow first.".into());
        }
        if load(path)?.contains_key(&name) {
            return Err("That workflow name is already in use.".into());
        }
        *draft = Some(Learning {
            name: name.to_owned(),
            ..Learning::default()
        });
        return message(format!(
            "Learning {name}. Give a command, then say “finish workflow”."
        ));
    }
    match input.as_str() {
        "discard workflow" | "cancel workflow" | "отмени сценарий" => {
            *draft = None;
            return message("Learning off. No workflow saved.".into());
        }
        "finish workflow" | "stop learning" | "review workflow" | "заверши сценарий" =>
        {
            let d = draft.as_mut().ok_or("No workflow in progress.")?;
            if d.recipe.steps.is_empty() {
                return Err("Give a command first.".into());
            }
            d.reviewed = true;
            return message(d.review());
        }
        "save workflow" | "сохрани сценарий" => {
            let d = draft.as_ref().ok_or("No workflow in progress.")?;
            if !d.reviewed {
                return Err("Say “finish workflow” to review your steps first.".into());
            }
            let usage = format!(
                "Saved. Say “run workflow {}{}”.",
                d.name,
                if d.recipe.steps.iter().any(|s| matches!(s, Step::Find(_))) {
                    " with a topic"
                } else {
                    ""
                }
            );
            edit(
                path,
                Edit::Save {
                    previous: None,
                    entry: Entry {
                        name: d.name.clone(),
                        recipe: d.recipe.clone(),
                    },
                },
            )?;
            *draft = None;
            return Ok(Some(Reply::Changed(usage)));
        }
        "list workflows" | "my workflows" | "мои сценарии" => {
            let items = load(path)?;
            return message(if items.is_empty() {
                "Say “learn workflow” and a name.".into()
            } else {
                items.into_keys().collect::<Vec<_>>().join(" · ")
            });
        }
        _ => {}
    }
    if draft.as_ref().is_some_and(|d| d.reviewed) {
        return Err("Say “save workflow” or “discard workflow” first.".into());
    }
    if let Some(name) = after(&["delete workflow ", "удали сценарий "]) {
        let recipe = load(path)?.remove(name).ok_or("Unknown Live workflow.")?;
        allow_delete(name)?;
        edit(
            path,
            Edit::Delete(Entry {
                name: name.into(),
                recipe,
            }),
        )?;
        return Ok(Some(Reply::Changed(format!("Deleted {name}."))));
    }
    let Some(run) = after(&["run workflow ", "запусти сценарий "]) else {
        return Ok(None);
    };
    if draft.is_some() {
        return Err("Finish learning before replay.".into());
    }
    let (name, topic) = run
        .split_once(" with ")
        .or_else(|| run.split_once(" с "))
        .unwrap_or((run, ""));
    let mut recipe = load(path)?
        .remove(name)
        .ok_or("Unknown workflow. Say “list workflows”.")?;
    validate(&recipe)?;
    if let Some(Step::Find(value)) = recipe.steps.iter_mut().find(|s| matches!(s, Step::Find(_))) {
        if topic.trim().is_empty() || topic.chars().count() > 100 {
            return Err(format!("Say “run workflow {name} with” and the tab topic."));
        }
        *value = topic.trim().into();
    } else if !topic.is_empty() {
        return Err("This workflow has no tab topic.".into());
    }
    Ok(Some(Reply::Run(
        Plan {
            steps: recipe.steps,
            read: recipe.read,
        },
        serde_json::json!(recipe.expanded),
    )))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn editor_and_voice_share_a_revision_safe_library() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("live-workflows.json");
        let entry = serde_json::json!({"name":"Research","recipe":{
            "steps":[{"focus":"com.google.Chrome"},{"find":""},{"page":{"kind":"click","label":"Filters"}}],
            "expanded":{"3":true},"read":true}});
        let ui = |request| edit(&path, serde_json::from_value(request).unwrap());
        let create = serde_json::json!({"save":{"previous":null,"entry":entry}});
        ui(create.clone()).unwrap();
        assert!(ui(create).is_err());
        let Some(Reply::Run(plan, expansion)) = command(
            "run workflow research with robotics",
            &path,
            &mut None,
            |_| Ok(()),
        )
        .unwrap() else {
            panic!()
        };
        assert_eq!(plan.steps[1], Step::Find("robotics".into()));
        assert!(plan.read);
        assert_eq!(expansion["3"], true);
        let mut old = entry.clone();
        old["name"] = serde_json::json!("research");
        let mut changed = old.clone();
        changed["name"] = serde_json::json!("обзор");
        changed["recipe"]["expanded"]["3"] = serde_json::json!(false);
        ui(serde_json::json!({"save":{"previous":old,"entry":changed}})).unwrap();
        assert!(ui(serde_json::json!({"delete":old})).is_err());
        let Some(Reply::Run(_, expansion)) = command(
            "запусти сценарий обзор с роботами",
            &path,
            &mut None,
            |_| Ok(()),
        )
        .unwrap() else {
            panic!()
        };
        assert_eq!(expansion["3"], false);
        ui(serde_json::json!({"delete":changed})).unwrap();
        assert!(ui(serde_json::json!("list")).unwrap().is_empty());
    }

    #[test]
    fn reject_unsafe_editor_steps_and_stale_overwrites() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("live-workflows.json");
        let make = |step| Entry {
            name: "morning".into(),
            recipe: Recipe {
                steps: vec![Step::Focus("com.google.Chrome".into()), step],
                ..Default::default()
            },
        };
        for step in [
            Step::Calculate("2+2".into()),
            Step::Tab(0),
            Step::Find("private".into()),
            Step::Page {
                kind: "close_video".into(),
                label: String::new(),
            },
        ] {
            assert!(edit(
                &path,
                Edit::Save {
                    previous: None,
                    entry: make(step)
                }
            )
            .is_err());
        }
        edit(
            &path,
            Edit::Save {
                previous: None,
                entry: make(Step::Tab(2)),
            },
        )
        .unwrap();
        assert!(edit(
            &path,
            Edit::Save {
                previous: Some(make(Step::Tab(1))),
                entry: make(Step::Tab(3))
            }
        )
        .is_err());
        assert_eq!(load(&path).unwrap()["morning"].steps[1], Step::Tab(2));
    }

    #[test]
    fn review_then_run_with_a_different_tab_topic() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("workflows.json");
        let mut draft = None;
        let say = |text: &str, d: &mut Option<Learning>| {
            command(text, &path, d, |_| Err("blocked".into()))
        };
        say("learn a workflow called research", &mut draft).unwrap();
        let plan = super::super::plan::parse(
            "Find the tab about neuroscience and scroll down to the sources.",
        )
        .unwrap()
        .unwrap();
        draft
            .as_mut()
            .unwrap()
            .record(&plan, &serde_json::Value::Null, "com.google.Chrome")
            .unwrap();
        assert!(say("save workflow", &mut draft).is_err());
        assert!(!path.exists());
        let Some(Reply::Message(summary)) = say("finish workflow", &mut draft).unwrap() else {
            panic!()
        };
        assert!(summary.contains("{topic}"));
        say("save workflow", &mut draft).unwrap();
        assert!(!std::fs::read_to_string(&path)
            .unwrap()
            .contains("neuroscience"));
        assert!(say("run workflow research", &mut draft).is_err());
        assert!(say("delete workflow research", &mut draft).is_err());
        let Some(Reply::Run(plan, _)) =
            say("запусти сценарий research с фотонами", &mut draft).unwrap()
        else {
            panic!()
        };
        assert_eq!(plan.steps[0], Step::Focus("com.google.Chrome".into()));
        assert_eq!(plan.steps[1], Step::Find("фотонами".into()));
        assert_eq!(plan.steps.len(), 3);
    }

    #[test]
    fn reject_destructive_or_overlong_demonstrations() {
        let mut d = Learning::default();
        for steps in [
            vec![Step::Page {
                kind: "close_video".into(),
                label: String::new(),
            }],
            vec![Step::Window("up".into()); 5],
        ] {
            assert!(d
                .record(
                    &Plan { steps, read: false },
                    &serde_json::Value::Null,
                    "com.google.Chrome"
                )
                .is_err());
            assert!(d.recipe.steps.is_empty());
        }
    }
}
