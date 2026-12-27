fn addressed_to_selflayer(text: &str) -> Option<&str> {
    let text = text.trim();
    let lower = text.to_ascii_lowercase();
    let delimiter = |c: char| c.is_whitespace() || ",.:—-".contains(c);
    let lower = lower.strip_prefix("hey,").or_else(|| lower.strip_prefix("hey ")).unwrap_or(&lower).trim_start();
    for name in ["selfie", "selflayer", "self layer", "whisperpunk", "whisper punk"] {
        if let Some(suffix) = lower.strip_prefix(name).filter(|s| s.starts_with(delimiter)) {
            let command = text[text.len() - suffix.len()..].trim_start_matches(delimiter);
            return (!command.is_empty()).then_some(command);
        }
    }
    None
}

// Preview only. Existing "find/switch/close tab" commands still go to Mac actions.
pub fn tab_preview(text: &str) -> Option<String> {
    let lower = text.trim().trim_end_matches(['.', '!', '?']).to_lowercase();
    let query = if let Some(name) = lower.strip_prefix("show me the ").and_then(|s| s.strip_suffix(" tab")) {
        name
    } else if let Some(name) = lower.strip_prefix("покажи вкладку ") {
        name
    } else if lower.starts_with("search my ") || lower.starts_with("найди в моих вкладках") {
        return crate::launcher::tab_query(&lower);
    } else {
        return None;
    };
    let query = query.trim();
    (!query.is_empty()).then(|| query.to_string())
}

pub fn command(text: &str) -> Option<&str> {
    let text = text.trim();
    let mut command = addressed_to_selflayer(text).unwrap_or(text);
    for prefix in ["can you ", "could you ", "would you "] {
        if command.get(..prefix.len()).is_some_and(|start| start.eq_ignore_ascii_case(prefix)) {
            command = command[prefix.len()..].trim_start();
            break;
        }
    }
    let command = command.trim_end_matches(['.', '!', '?']).trim_end();
    if command.eq_ignore_ascii_case("stop listening") || crate::finish::HelpPage::spoken(command).is_some()
        || tab_preview(command).is_some()
    {
        return Some(command);
    }
    #[cfg(target_os = "macos")]
    if crate::mac_actions::is_direct_command(command) ||
        (addressed_to_selflayer(text).is_some() && crate::launcher::voice_tool(command).is_some()) {
        return Some(command);
    }
    None
}

pub fn request(text: &str) -> Option<&str> {
    command(text).or_else(|| addressed_to_selflayer(text))
}

#[cfg(test)]
mod tests {
    use super::*;


    #[test]
    fn previews_explicit_tab_searches_in_both_languages() {
        for (phrase, expected) in [
            ("Show me the shipping confirmation tab.", "shipping confirmation"),
            ("Search my tabs for Invoices", "invoices"),
            ("Покажи вкладку Доставка!", "доставка"),
            ("Найди в моих вкладках билеты", "билеты"),
        ] {
            assert_eq!(request(phrase).and_then(tab_preview).as_deref(), Some(expected));
        }
        for phrase in ["open the first tab", "close this tab", "show me the weather",
                       "search my tabs", "don't show me the email tab", "search my tabstop"] {
            assert_eq!(tab_preview(phrase), None);
        }
    }

    #[test]
    fn only_a_wake_name_at_the_start_can_route_a_command() {
        assert_eq!(addressed_to_selflayer("Hey Self Layer, open Safari."), Some("open Safari."));
        assert_eq!(addressed_to_selflayer("Selflayer: switch to Notes"), Some("switch to Notes"));
        for text in ["Open Safari", "She said, Selflayer open Safari", "Selflayers, close Safari", "Selflayer."] {
            assert_eq!(addressed_to_selflayer(text), None);
        }
    }

    #[test]
    fn conversational_requests_need_a_clear_address() {
        assert_eq!(request("Selflayer, what is a mutex?"), Some("what is a mutex?"));
        assert_eq!(request("what is a mutex?"), None);
        assert_eq!(request("Whisperpunk, what is a mutex?"), Some("what is a mutex?"));
        assert_eq!(request("She said Selflayer, what is a mutex?"), None);
    }

    #[cfg(target_os = "macos")]
    #[test]
    fn hands_free_accepts_a_direct_command_with_or_without_its_name() {
        for phrase in ["Open Calculator.", "Self Layer, open Calculator.", "Hey, Selflayer, can you open Calculator?"] {
            assert!(command(phrase).unwrap().eq_ignore_ascii_case("open Calculator"));
        }
        assert_eq!(command("show shortcuts"), Some("show shortcuts"));
        assert_eq!(command("Selflayer, stop listening."), Some("stop listening"));
        for phrase in ["We should open Calculator.", "I said open Calculator.", "Don't open Calculator.", "open Calculator then quit Notes", "Selflayer, how are you?"] {
            assert_eq!(command(phrase), None);
        }
    }
}
