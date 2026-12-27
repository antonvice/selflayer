// Only the spoken request can supply steps. Resolve targets in the foreground
// app after each transition, never from page content or generated answers.
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::sync::LazyLock;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Step {
    Focus(String),
    Calculate(String),
    Window(String),
    Control(String),
    Tab(usize),
    OtherTab(bool),
    Find(String),
    Page { kind: String, label: String },
}

#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Plan {
    pub steps: Vec<Step>,
    pub read: bool,
}

impl Plan {
    pub fn calculator(&self) -> bool {
        matches!(self.steps.last(), Some(Step::Calculate(_)))
            || matches!(self.steps.last(), Some(Step::Focus(id)) if id == "com.apple.calculator")
    }
}

fn number(word: &str) -> Option<u32> {
    let value = match word {
        "zero" | "ноль" => 0,
        "one" | "first" | "один" | "первую" => 1,
        "two" | "second" | "два" | "вторую" => 2,
        "three" | "third" | "три" | "третью" => 3,
        "four" | "fourth" | "четыре" | "четвертую" => 4,
        "five" | "fifth" | "пять" | "пятую" => 5,
        "six" | "sixth" | "шесть" | "шестую" => 6,
        "seven" | "seventh" | "семь" | "седьмую" => 7,
        "eight" | "eighth" | "восемь" | "восьмую" => 8,
        "nine" | "ninth" | "девять" | "девятую" => 9,
        "ten" | "tenth" | "десять" | "десятую" => 10,
        s if s.len() <= 7 => s.parse().ok()?,
        _ => return None,
    };
    Some(value)
}

pub fn normalize(utterance: &str) -> String {
    static LEAD: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:(?:ok(?:ay)?|now|then|and then|and|please|can you|could you|давай|теперь|пожалуйста|можешь)[, .]+)+"
    ).unwrap()
    });
    let clean = utterance.to_lowercase().replace('ё', "е").replace('’', "'");
    LEAD.replace(clean.trim().trim_end_matches(['.', '?', '!']), "")
        .into_owned()
}

#[cfg(test)]
pub(super) fn parse(utterance: &str) -> Result<Option<Plan>, String> {
    parse_in_context(utterance, false)
}

pub fn parse_in_context(utterance: &str, calculator: bool) -> Result<Option<Plan>, String> {
    static FOCUS: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:open|launch|(?:switch|swithc)(?: (?:over )?to)?|go to|focus(?: on)?|in|открой|запусти|переключись (?:на|в)|перейди в|в) (?:the )?(?:google )?(chrome|chome|crome|хроме?|safari|сафари|calculator|калькулятор)\b(?: browser)?(?:,? please)?"
    ).unwrap()
    });
    static MATH: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:type|put|enter|calculate|compute|введи|набери|посчитай) (?:in (?:the )?calculator |in |в калькуляторе? )?(\w+)\s*(plus|minus|times|multiplied by|divided by|плюс|минус|умножить на|разделить на|[+*/×÷-])\s*(\w+)(?:\s*(?:equals?|равно|=))?(?:[,. ]*(?:and |и )?(?:tell me the (?:answer|result)|what(?:'s| is) the (?:answer|result)|скажи (?:мне )?(?:ответ|результат)))?$"
    ).unwrap()
    });
    static TAB: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:select|open|switch to|go to|focus|открой|выбери|переключись на) (?:the )?(?:(\w+)(?:st|nd|rd|th)? (?:tab|вкладку)|(?:tab|вкладку) (\w+))\b"
    ).unwrap()
    });
    static FIND: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
        r"^(?:find|select|open|switch to|найди|открой|выбери) (?:the )?(?:(?:tab|вкладку) (?:(?:that |which )?(?:talks about |discusses |mentions |is about )|with |about |called |named |с |про |о |где говорится о )?([^,.?!]+?)|([^,.?!]+?) tab)(?:$|[,.?!]| and then | and | then | и | затем )"
    ).unwrap()
    });
    static SEPARATOR: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^[,. ]*(?:(?:and then|and|then|и затем|и|затем|потом) )?").unwrap()
    });
    static CLICK: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?:click(?: on)?|press|нажми(?: на)?|кликни(?: на)?) (?:the )?(?:(button|link|кнопку|ссылку) (?:called |named )?)?(.+?)(?: (button|link))?$").unwrap()
    });
    static FIELD: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"^(?:focus (?:the )?(?:field (?:called |named )?(.+)|(.+?) (?:field|box))|(?:выбери|активируй|перейди в) поле (.+))$").unwrap()
    });
    static CHAIN: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"[,;?!\n]|\b(?:and|then|и|затем|потом)\b").unwrap());
    // A position in the previous control list is not a literal AX label.
    static REFERENCE: LazyLock<Regex> = LazyLock::new(|| Regex::new(
        r"^(?:click|press|нажми) (?:on |на )?(?:the )?(?:it|that|this|(?:first|second|third|fourth|fifth|sixth|last|number|[1-9]|перв\w*|втор\w*|трет\w*|четверт\w*|пят\w*|шест\w*)\b.*)$"
    ).unwrap());
    let clean = normalize(utterance);
    if REFERENCE.is_match(&clean) {
        return Ok(None);
    }
    let mut s = clean.as_str();
    if matches!(s, "other tab" | "the other tab" | "switch to the other tab" | "другую вкладку" | "переключись на другую вкладку") {
        return Ok(Some(Plan {steps: vec![Step::OtherTab(true)], read: false}));
    }
    let mut plan = Plan::default();
    // Bind the two operations to one video. Never reduce a partial match to a close.
    static DISLIKE: LazyLock<Regex> = LazyLock::new(|| Regex::new(
        r"^(?:(?:click (?:on )?(?:the )?|press (?:the )?)?dislike(?: (?:on )?(?:(?:the|this|current) )?(?:youtube )?(?:video|button|it))?|(?:поставь |нажми )?дизлайк(?: (?:на |этому )?(?:это )?(?:видео|ролику|ролик))?)(?:[,. ]+(?:(?:and then|then|and|и затем|и|затем|потом) )?(close (?:it|(?:the |this |that |current )?(?:video|tab))|закрой (?:его|ее|видео|вкладку)))?$"
    ).unwrap());
    let video = if let Some(m) = DISLIKE.captures(s) {
        Some(if m.get(1).is_some() { "dislike_close" } else { "dislike" })
    } else if matches!(s, "close it" | "закрой его" | "закрой ее") {
        Some("close_video")
    } else if s.starts_with("dislike ") || s.contains("дизлайк") {
        return Err("Try “Dislike this video and close the tab”.".into());
    } else {
        None
    };
    if let Some(kind) = video {
        plan.steps.push(Step::Page { kind: kind.into(), label: String::new() });
        return Ok(Some(plan));
    }
    let invalid =
        || "Try “Open Calculator and type 2 plus 4” or “Select the second tab”.".to_string();
    if let Some(m) = FOCUS.captures(s) {
        let app = match &m[1] {
            "calculator" | "калькулятор" => "com.apple.calculator",
            "safari" | "сафари" => "com.apple.Safari",
            _ => "com.google.Chrome",
        };
        plan.steps.push(Step::Focus(app.into()));
        s = &s[m[0].len()..];
    }
    while !s.is_empty() {
        s = &s[SEPARATOR.find(s).unwrap().end()..];
        if s.is_empty() || plan.steps.len() >= 5 {
            return Err(invalid());
        }
        if plan.calculator() && matches!(s, "put" | "type" | "enter" | "введи" | "набери") {
            break;
        }
        let implicit = (plan.calculator() || (calculator && plan.steps.is_empty()))
            .then(|| format!("type {s}"));
        if let Some(m) = MATH.captures(s).or_else(|| implicit.as_deref().and_then(|v| MATH.captures(v))) {
            let a = number(&m[1]).ok_or_else(invalid)?;
            let b = number(&m[3]).ok_or_else(invalid)?;
            let op = match &m[2] {
                "plus" | "плюс" | "+" => '+',
                "minus" | "минус" | "-" => '-',
                "times" | "multiplied by" | "умножить на" | "*" | "×" => '*',
                _ if b != 0 => '/',
                _ => return Err("Cannot divide by zero.".into()),
            };
            if plan
                .steps
                .iter()
                .any(|step| !matches!(step,Step::Focus(id) if id == "com.apple.calculator"))
            {
                return Err(invalid());
            }
            plan.steps.push(Step::Calculate(format!("{a}{op}{b}")));
            break;
        }
        if let Some(m) = TAB.captures(s) {
            let ordinal = m.get(1).or(m.get(2)).unwrap().as_str();
            let ordinal = ["st", "nd", "rd", "th"]
                .iter()
                .find_map(|suffix| {
                    ordinal
                        .strip_suffix(suffix)
                        .filter(|v| v.parse::<u32>().is_ok())
                })
                .unwrap_or(ordinal);
            if let Some(n) = number(ordinal) {
                if !(1..=999).contains(&n) {
                    return Err(invalid());
                }
                plan.steps.push(Step::Tab(n as usize));
                s = &s[m[0].len()..];
                continue;
            }
        }
        if let Some(m) = FIND.captures(s) {
            let name = m.get(1).or(m.get(2)).unwrap().as_str().trim();
            if name.is_empty() || name.len() > 160 || name.contains([';', '\n']) {
                return Err(invalid());
            }
            plan.steps.push(Step::Find(name.into()));
            s = &s[m[0].len()..];
            continue;
        }
        static SOURCES: LazyLock<Regex> = LazyLock::new(|| {
            Regex::new(
            r"^(?:(?:scroll(?: down)? to|go to|find|show me) (?:the )?(?:sources|references|bibliography|citations)(?: section)?|(?:прокрути|пролистай)(?: вниз)? до источников|покажи источники)$"
        ).unwrap()
        });
        let page = if SOURCES.is_match(s) {
            Some(("sources", ""))
        } else if matches!(
            s,
            "what can i click"
                | "list controls"
                | "show controls"
                | "что можно нажать"
                | "покажи кнопки"
        ) {
            Some(("list", ""))
        } else if let Some(m) = FIELD.captures(s) {
            Some(("field", m.iter().skip(1).flatten().next().unwrap().as_str()))
        } else if let Some(m) = CLICK.captures(s) {
            let kind = match m.get(1).or(m.get(3)).map(|v| v.as_str()) {
                Some("button" | "кнопку") => "button",
                Some(_) => "link",
                None => "click",
            };
            Some((kind, m.get(2).unwrap().as_str()))
        } else {
            None
        };
        if let Some((kind, raw)) = page {
            let label = raw.trim_matches([' ', '"', '“', '”', '«', '»']);
            if (!matches!(kind, "list" | "sources") && label.is_empty())
                || label.chars().count() > 80
                || CHAIN.is_match(label)
                || matches!(plan.steps.first(), Some(Step::Focus(id)) if id != "com.google.Chrome")
            {
                return Err("Name one visible Chrome control.".into());
            }
            plan.steps.push(Step::Page {
                kind: kind.into(),
                label: label.into(),
            });
            break;
        }
        if matches!(
            s,
            "what does this page say"
                | "what does the page say"
                | "what's on this page"
                | "summarize this page"
                | "summarize the page"
                | "read this page"
                | "что на этой странице"
                | "что написано на этой странице"
                | "о чем эта страница"
        ) {
            if plan.steps.is_empty() {
                plan.steps.push(Step::Focus("com.google.Chrome".into()));
            }
            plan.read = true;
            break;
        }
        if plan.steps.is_empty() {
            return Ok(None);
        }
        return Err(invalid());
    }
    if matches!(plan.steps.first(),Some(Step::Focus(id)) if id=="com.apple.calculator")
        && (plan.read
            || plan
                .steps
                .iter()
                .skip(1)
                .any(|s| !matches!(s, Step::Calculate(_))))
    {
        return Err(invalid());
    }
    Ok((!plan.steps.is_empty()).then_some(plan))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn calculator_context_is_scoped_and_understands_put() {
        let first = parse("Open Calculator and put 2+2=").unwrap().unwrap();
        assert_eq!(first.steps, [Step::Focus("com.apple.calculator".into()), Step::Calculate("2+2".into())]);
        let pending = parse("Open Calculator and put").unwrap().unwrap();
        assert!(pending.calculator());
        for text in ["2+2", "two plus two equals", "два плюс два"] {
            assert!(parse(text).unwrap().is_none());
            let next = parse_in_context(text, pending.calculator()).unwrap().unwrap();
            assert_eq!(next.steps, [Step::Calculate("2+2".into())]);
        }
        assert!(parse_in_context("Don't type 2+2", true).unwrap().is_none());
        assert!(parse_in_context("2/0", true).is_err());
    }
    #[test]
    fn dislike_is_bound_to_one_video() {
        for (request, kind) in [
            ("Dislike the video, then close it.", "dislike_close"),
            ("Please dislike this YouTube video and close the tab", "dislike_close"),
            ("Поставь дизлайк и закрой вкладку", "dislike_close"),
            ("Dislike it", "dislike"),
            ("Then close it", "close_video"),
        ] {
            assert_eq!(parse(request).unwrap().unwrap().steps, [Step::Page { kind: kind.into(), label: String::new() }]);
        }
        assert!(parse("Don't dislike the video and close it").unwrap().is_none());
        assert!(parse("Dislike the comment and close everything").is_err());
    }
    #[test]
    fn article_navigation() {
        let p = parse("Okay, can you find the tab that talks about neuroscience?")
            .unwrap()
            .unwrap();
        assert_eq!(p.steps, vec![Step::Find("neuroscience".into())]);
        let p = parse("Find the tab about neuroscience and scroll down to the sources.")
            .unwrap()
            .unwrap();
        assert_eq!(
            p.steps,
            vec![
                Step::Find("neuroscience".into()),
                Step::Page {
                    kind: "sources".into(),
                    label: String::new()
                }
            ]
        );
        assert!(parse("Don't scroll to sources").unwrap().is_none());
    }
    #[test]
    fn action_chains() {
        for text in [
            "Open Calculator, type in Calculator two plus four equals and tell me the answer.",
            "Открой калькулятор и введи два плюс четыре равно",
            "Open calculator and type 2+4=",
        ] {
            assert_eq!(
                parse(text).unwrap().unwrap().steps,
                vec![
                    Step::Focus("com.apple.calculator".into()),
                    Step::Calculate("2+4".into())
                ]
            );
        }
        let summary = parse("Summarize this page").unwrap().unwrap();
        assert!(summary.read);
        assert_eq!(summary.steps, vec![Step::Focus("com.google.Chrome".into())]);
        let plan = parse("Switch to Chrome, open second tab, find the tab with neuroscience. What does this page say?").unwrap().unwrap();
        assert_eq!(
            plan.steps,
            vec![
                Step::Focus("com.google.Chrome".into()),
                Step::Tab(2),
                Step::Find("neuroscience".into())
            ]
        );
        assert!(plan.read);
        assert_eq!(
            parse("In Chrome, select second tab")
                .unwrap()
                .unwrap()
                .steps,
            vec![Step::Focus("com.google.Chrome".into()), Step::Tab(2)]
        );
        assert_eq!(
            parse("Выбери вторую вкладку").unwrap().unwrap().steps,
            vec![Step::Tab(2)]
        );
    }
    #[test]
    fn chrome_focus_routes_to_app_even_with_multiple_windows() {
        for text in ["swithc to chome", "focus on Google Chrome", "go to chrome", "переключись в хром"] {
            assert_eq!(parse(text).unwrap().unwrap().steps, [Step::Focus("com.google.Chrome".into())]);
        }
        assert!(parse("don’t switch to Chrome").unwrap().is_none());
        assert!(parse("open chromebook").unwrap().is_none());
    }

    #[test]
    fn chrome_page_controls() {
        for (text, kind, label) in [
            (
                "In Chrome, select the second tab, then click the Show details button.",
                "button",
                "show details",
            ),
            ("В Хроме нажми на кнопку «Справка».", "button", "справка"),
            ("Click the link News", "link", "news"),
            ("Нажми на ссылку Новости", "link", "новости"),
            ("Click Show details", "click", "show details"),
            ("Focus the search field", "field", "search"),
            ("Перейди в поле Поиск", "field", "поиск"),
            ("What can I click?", "list", ""),
        ] {
            let p = parse(text).unwrap().unwrap();
            assert_eq!(
                p.steps.last(),
                Some(&Step::Page {
                    kind: kind.into(),
                    label: label.into()
                }),
                "{text}"
            );
            assert!(!p.read);
        }
        for text in [
            "Click OK then click Buy",
            "Click OK, send it",
            "In Safari click Next",
        ] {
            assert!(parse(text).is_err());
        }
        for text in [
            "Don't click Send",
            "Should I click Next?",
            "Focus search",
            "Не нажми кнопку",
        ] {
            assert!(parse(text).unwrap().is_none());
        }
    }
    #[test]
    fn reject_partial_plans() {
        for text in [
            "Open Calculator and delete my files",
            "Open chrome and enter 1+1",
            "Select tab 0",
            "Open Calculator and type 3/0",
            "Select second tab then send mail",
        ] {
            assert!(parse(text).is_err(), "{text}");
        }
        for text in [
            "Don't open Calculator",
            "What if I say open Calculator",
            "Remember the second tab",
            "Open Mail",
        ] {
            assert!(parse(text).unwrap().is_none());
        }
    }
}
