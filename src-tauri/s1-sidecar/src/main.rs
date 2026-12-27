//! Isolated llama.cpp runner for Whisperpunk's S1-mini post-processor.
//!
//! This stays out of the desktop process because transcribe.cpp and llama.cpp
//! embed different GGML versions with overlapping native symbol names.

use anyhow::{anyhow, Context, Result};
use clap::{Parser, ValueEnum};
use llama_cpp_2::context::params::LlamaContextParams;
use llama_cpp_2::llama_backend::LlamaBackend;
use llama_cpp_2::llama_batch::LlamaBatch;
use llama_cpp_2::model::params::LlamaModelParams;
use llama_cpp_2::model::{AddBos, LlamaModel};
use llama_cpp_2::sampling::LlamaSampler;
use llama_cpp_2::token::LlamaToken;
use std::io::{Read, Write};
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};

const MAX_TRANSCRIPT_TOKENS: usize = 1_000;
const MAX_CONTEXT_TOKENS: usize = 4_096;
const PREFILL_CHUNK_TOKENS: usize = 128;
const SYSTEM_PROMPT: &str = "You are a text normalizer for speech-to-text transcripts. The input begins with a control line specifying the styling, structure, and context settings; clean the transcript to match those settings and output only the cleaned text.";
const RESERVED_INPUT_TOKENS: [&str; 5] = [
    "<|im_start|>",
    "<|im_end|>",
    "<|endoftext|>",
    "<think>",
    "</think>",
];

#[derive(Parser)]
#[command(about = "Whisperpunk S1-mini llama.cpp sidecar")]
struct Cli {
    #[arg(long)]
    serve: bool,
    #[arg(long)]
    model: PathBuf,
    #[arg(long, value_enum)]
    styling: Styling,
    #[arg(long, value_enum)]
    structure: Structure,
    #[arg(long, value_enum)]
    context: ContextKind,
}

#[derive(Clone, Copy, ValueEnum)]
enum Styling {
    Casual,
    SemiCasual,
    SemiFormal,
    Formal,
}

impl Styling {
    fn as_control_value(self) -> &'static str {
        match self {
            Self::Casual => "casual",
            Self::SemiCasual => "semi-casual",
            Self::SemiFormal => "semi-formal",
            Self::Formal => "formal",
        }
    }
}

#[derive(Clone, Copy, ValueEnum)]
enum Structure {
    Prose,
    Lists,
}

impl Structure {
    fn as_control_value(self) -> &'static str {
        match self {
            Self::Prose => "prose",
            Self::Lists => "lists",
        }
    }
}

#[derive(Clone, Copy, ValueEnum)]
enum ContextKind {
    General,
    Email,
}

impl ContextKind {
    fn as_control_value(self) -> &'static str {
        match self {
            Self::General => "general",
            Self::Email => "email",
        }
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error:#}");
        std::process::exit(1);
    }
}

fn run() -> Result<()> {
    let cli = Cli::parse();
    if cli.serve {
        use std::io::BufRead;
        let mut runtime = S1Runtime::load(&cli.model)?;
        for line in std::io::stdin().lock().lines() {
            let result = (|| -> Result<String> {
                let value: serde_json::Value = serde_json::from_str(&line?)?;
                let text = value["text"]
                    .as_str()
                    .ok_or_else(|| anyhow!("Missing transcript"))?;
                if text.trim().is_empty() {
                    return Ok(String::new());
                }
                runtime.generate(text, cli.styling, cli.structure, cli.context)
            })();
            let response = match result {
                Ok(text) => serde_json::json!({"text":text}),
                Err(error) => serde_json::json!({"error":format!("{error:#}")}),
            };
            println!("{response}");
            std::io::stdout().flush()?;
        }
        return Ok(());
    }
    let mut transcript = String::new();
    std::io::stdin()
        .read_to_string(&mut transcript)
        .context("Failed to read the S1-mini transcript")?;
    let mut runtime = S1Runtime::load(&cli.model)?;
    let output = runtime.generate(&transcript, cli.styling, cli.structure, cli.context)?;
    std::io::stdout()
        .write_all(output.as_bytes())
        .context("Failed to return the S1-mini output")
}

struct S1Runtime {
    backend: LlamaBackend,
    model: LlamaModel,
    model_path: PathBuf,
    using_gpu: bool,
}

impl S1Runtime {
    fn load(model_path: &Path) -> Result<Self> {
        let mut backend = LlamaBackend::init().context("Failed to initialize llama.cpp")?;
        backend.void_logs();
        let (model, using_gpu) = if backend.supports_gpu_offload() {
            match load_model(&backend, model_path, true) {
                Ok(model) => (model, true),
                Err(error) => {
                    eprintln!("S1-mini GPU load failed; falling back to CPU: {error:#}");
                    (load_model(&backend, model_path, false)?, false)
                }
            }
        } else {
            (load_model(&backend, model_path, false)?, false)
        };
        Ok(Self {
            backend,
            model,
            model_path: model_path.to_path_buf(),
            using_gpu,
        })
    }

    fn generate(
        &mut self,
        transcript: &str,
        styling: Styling,
        structure: Structure,
        context: ContextKind,
    ) -> Result<String> {
        let prepared = prepare_generations(&self.model, transcript, styling, structure, context)?;
        match self.generate_prepared(&prepared) {
            Err(error) if self.using_gpu => {
                eprintln!("S1-mini GPU inference failed; falling back to CPU: {error:#}");
                self.model = load_model(&self.backend, &self.model_path, false)?;
                self.using_gpu = false;
                self.generate_prepared(&prepared)
                    .context("S1-mini CPU fallback failed")
            }
            result => result,
        }
    }

    fn generate_prepared(&self, prepared: &[PreparedGeneration]) -> Result<String> {
        let mut outputs = Vec::with_capacity(prepared.len());
        for generation in prepared {
            let output = self.generate_one(generation)?;
            if !output.is_empty() {
                outputs.push(output);
            }
        }
        Ok(outputs.join("\n\n"))
    }

    fn generate_one(&self, generation: &PreparedGeneration) -> Result<String> {
        let context_token_count = generation
            .prompt_tokens
            .len()
            .checked_add(generation.max_new_tokens)
            .ok_or_else(|| anyhow!("S1-mini context length overflow"))?;
        let context_tokens = u32::try_from(context_token_count)
            .context("S1-mini context length does not fit llama.cpp")?;
        let context_params = LlamaContextParams::default()
            .with_n_ctx(NonZeroU32::new(context_tokens))
            .with_n_batch(PREFILL_CHUNK_TOKENS as u32)
            .with_n_ubatch(PREFILL_CHUNK_TOKENS as u32);
        let mut llama_context = self
            .model
            .new_context(&self.backend, context_params)
            .context("Failed to create S1-mini llama.cpp context")?;
        let mut batch = LlamaBatch::new(PREFILL_CHUNK_TOKENS, 1);

        for (chunk_index, chunk) in generation
            .prompt_tokens
            .chunks(PREFILL_CHUNK_TOKENS)
            .enumerate()
        {
            batch.clear();
            let offset = chunk_index * PREFILL_CHUNK_TOKENS;
            for (index, token) in chunk.iter().enumerate() {
                let position = i32::try_from(offset + index)
                    .context("S1-mini prompt position does not fit llama.cpp")?;
                let needs_logits = offset + index + 1 == generation.prompt_tokens.len();
                batch.add(*token, position, &[0], needs_logits)?;
            }
            llama_context
                .decode(&mut batch)
                .context("S1-mini llama.cpp prompt decode failed")?;
        }

        let mut sampler = LlamaSampler::greedy();
        let mut decoder = encoding_rs::UTF_8.new_decoder();
        let mut output = String::new();
        for position in generation.prompt_tokens.len()..context_token_count {
            let token = sampler.sample(&llama_context, batch.n_tokens() - 1);
            sampler.accept(token);
            if self.model.is_eog_token(token) {
                break;
            }
            output.push_str(
                &self
                    .model
                    .token_to_piece(token, &mut decoder, false, None)?,
            );
            batch.clear();
            batch.add(
                token,
                i32::try_from(position)
                    .context("S1-mini generation position does not fit llama.cpp")?,
                &[0],
                true,
            )?;
            llama_context
                .decode(&mut batch)
                .context("S1-mini llama.cpp token decode failed")?;
        }
        Ok(output.trim().to_string())
    }
}

fn load_model(backend: &LlamaBackend, model_path: &Path, gpu: bool) -> Result<LlamaModel> {
    let params = LlamaModelParams::default().with_n_gpu_layers(if gpu { u32::MAX } else { 0 });
    LlamaModel::load_from_file(backend, model_path, &params).with_context(|| {
        format!(
            "Failed to load S1-mini with llama.cpp from {}",
            model_path.display()
        )
    })
}

fn control_line(styling: Styling, structure: Structure, context: ContextKind) -> String {
    format!(
        "[Styling: {}] [Structure: {}] [Context: {}]",
        styling.as_control_value(),
        structure.as_control_value(),
        context.as_control_value()
    )
}

fn build_prompt(
    transcript: &str,
    styling: Styling,
    structure: Structure,
    context: ContextKind,
) -> String {
    format!(
        "<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n<|im_start|>user\n{}\n{transcript}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n",
        control_line(styling, structure, context)
    )
}

struct PreparedGeneration {
    prompt_tokens: Vec<LlamaToken>,
    max_new_tokens: usize,
}

fn prepare_generation(
    model: &LlamaModel,
    transcript: &str,
    styling: Styling,
    structure: Structure,
    context: ContextKind,
) -> Result<PreparedGeneration> {
    reject_reserved_tokens(transcript)?;
    let transcript_tokens = transcript_token_count(model, transcript)?;
    validate_transcript_token_count(transcript_tokens)?;
    let prompt_tokens = model
        .str_to_token(
            &build_prompt(transcript, styling, structure, context),
            AddBos::Never,
        )
        .context("Failed to tokenize the S1-mini prompt with llama.cpp")?;
    let max_new_tokens = max_new_tokens(transcript_tokens);
    if prompt_tokens.len() + max_new_tokens > MAX_CONTEXT_TOKENS {
        return Err(anyhow!("S1-mini input exceeds its context window"));
    }
    Ok(PreparedGeneration {
        prompt_tokens,
        max_new_tokens,
    })
}

fn prepare_generations(
    model: &LlamaModel,
    transcript: &str,
    styling: Styling,
    structure: Structure,
    context: ContextKind,
) -> Result<Vec<PreparedGeneration>> {
    split_transcript_chunks(transcript, |text| transcript_token_count(model, text))?
        .into_iter()
        .map(|chunk| prepare_generation(model, &chunk, styling, structure, context))
        .collect()
}

fn transcript_token_count(model: &LlamaModel, transcript: &str) -> Result<usize> {
    model
        .str_to_token(transcript, AddBos::Never)
        .map(|tokens| tokens.len())
        .context("Failed to tokenize the S1-mini transcript with llama.cpp")
}

fn split_transcript_chunks(
    transcript: &str,
    token_count: impl Fn(&str) -> Result<usize>,
) -> Result<Vec<String>> {
    if token_count(transcript)? <= MAX_TRANSCRIPT_TOKENS {
        return Ok(vec![transcript.to_string()]);
    }

    let mut remaining = transcript;
    let mut chunks = Vec::new();
    loop {
        if token_count(remaining)? <= MAX_TRANSCRIPT_TOKENS {
            let tail = remaining.trim();
            if !tail.is_empty() {
                chunks.push(tail.to_string());
            }
            break;
        }

        let max_byte = max_prefix_within_token_limit(remaining, &token_count)?;
        let min_byte = char_boundary_at_or_before(remaining, max_byte * 3 / 4);
        let boundary = select_chunk_boundary(remaining, min_byte, max_byte).unwrap_or(max_byte);
        if boundary == 0 || boundary >= remaining.len() {
            return Err(anyhow!(
                "S1-mini could not find a safe boundary for a long transcript"
            ));
        }
        let (head, tail) = remaining.split_at(boundary);
        let head = head.trim();
        if head.is_empty() {
            return Err(anyhow!("S1-mini produced an empty transcript chunk"));
        }
        chunks.push(head.to_string());
        remaining = tail.trim_start();
    }
    Ok(chunks)
}

fn max_prefix_within_token_limit(
    text: &str,
    token_count: &impl Fn(&str) -> Result<usize>,
) -> Result<usize> {
    let boundaries = std::iter::once(0)
        .chain(
            text.char_indices()
                .map(|(index, character)| index + character.len_utf8()),
        )
        .collect::<Vec<_>>();
    let mut low = 0;
    let mut high = boundaries.len() - 1;
    while low < high {
        let middle = (low + high).div_ceil(2);
        if token_count(&text[..boundaries[middle]])? <= MAX_TRANSCRIPT_TOKENS {
            low = middle;
        } else {
            high = middle - 1;
        }
    }
    Ok(boundaries[low])
}

fn select_chunk_boundary(text: &str, min_byte: usize, max_byte: usize) -> Option<usize> {
    let mut paragraph = None;
    let mut sentence = None;
    let mut whitespace = None;
    let mut previous_newline_end = None;

    for (index, character) in text.char_indices() {
        let end = index + character.len_utf8();
        let within_window = end >= min_byte && end <= max_byte;
        if character == '\n' {
            if let Some(previous_end) = previous_newline_end {
                if within_window && text[previous_end..index].chars().all(char::is_whitespace) {
                    paragraph = Some(end);
                }
            }
            previous_newline_end = Some(end);
        } else if !character.is_whitespace() {
            previous_newline_end = None;
        }

        if within_window
            && matches!(character, '.' | '!' | '?')
            && text[end..]
                .chars()
                .next()
                .map(|next| next.is_whitespace())
                .unwrap_or(true)
        {
            sentence = Some(end);
        }
        if character.is_whitespace() && index >= min_byte && index <= max_byte {
            whitespace = Some(index);
        }
    }
    paragraph.or(sentence).or(whitespace)
}

fn char_boundary_at_or_before(text: &str, index: usize) -> usize {
    let mut boundary = index.min(text.len());
    while !text.is_char_boundary(boundary) {
        boundary -= 1;
    }
    boundary
}

fn max_new_tokens(transcript_tokens: usize) -> usize {
    (transcript_tokens * 13).div_ceil(10) + 32
}

fn validate_transcript_token_count(transcript_tokens: usize) -> Result<()> {
    if transcript_tokens > MAX_TRANSCRIPT_TOKENS {
        Err(anyhow!(
            "S1-mini accepts at most {MAX_TRANSCRIPT_TOKENS} transcript tokens; got {transcript_tokens}"
        ))
    } else {
        Ok(())
    }
}

fn reject_reserved_tokens(transcript: &str) -> Result<()> {
    if let Some(token) = RESERVED_INPUT_TOKENS
        .iter()
        .find(|token| transcript.contains(**token))
    {
        Err(anyhow!(
            "S1-mini transcript contains reserved control token '{token}'"
        ))
    } else {
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prompt_matches_the_model_card_contract() {
        assert_eq!(
            build_prompt(
                "so um send the report by uh friday",
                Styling::SemiFormal,
                Structure::Prose,
                ContextKind::General,
            ),
            concat!(
                "<|im_start|>system\n",
                "You are a text normalizer for speech-to-text transcripts. The input begins with a control line specifying the styling, structure, and context settings; clean the transcript to match those settings and output only the cleaned text.",
                "<|im_end|>\n<|im_start|>user\n",
                "[Styling: semi-formal] [Structure: prose] [Context: general]\n",
                "so um send the report by uh friday",
                "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n",
            )
        );
    }

    #[test]
    fn max_new_token_formula_uses_a_safe_ceiling() {
        assert_eq!(max_new_tokens(0), 32);
        assert_eq!(max_new_tokens(1), 34);
        assert_eq!(max_new_tokens(10), 45);
        assert_eq!(max_new_tokens(1_000), 1_332);
    }

    #[test]
    fn long_chunk_boundary_prefers_paragraph_then_sentence_then_whitespace() {
        let paragraph_text = "start words. middle words\n\nnext paragraph tail";
        assert_eq!(
            select_chunk_boundary(paragraph_text, 6, 35),
            Some(paragraph_text.find("\n\n").unwrap() + 2)
        );

        let sentence_text = "start words middle sentence. next sentence tail";
        assert_eq!(
            select_chunk_boundary(sentence_text, 6, 35),
            Some(sentence_text.find('.').unwrap() + 1)
        );

        let whitespace_text = "start alpha beta gamma delta tail";
        let boundary = select_chunk_boundary(whitespace_text, 10, 27).unwrap();
        assert!((10..=27).contains(&boundary));
        assert!(whitespace_text[boundary..].starts_with(char::is_whitespace));
    }

    #[test]
    fn tokenizer_aware_chunking_keeps_every_chunk_within_the_model_limit() {
        let transcript = format!("{}\n\n{}", "word ".repeat(900), "word ".repeat(1_400));
        let count = |text: &str| Ok(text.split_whitespace().count());
        let chunks = split_transcript_chunks(&transcript, count).unwrap();

        assert_eq!(chunks.len(), 3);
        assert_eq!(
            chunks
                .iter()
                .map(|chunk| chunk.split_whitespace().count())
                .sum::<usize>(),
            2_300
        );
        assert!(chunks
            .iter()
            .all(|chunk| chunk.split_whitespace().count() <= MAX_TRANSCRIPT_TOKENS));
    }

    #[test]
    fn token_limit_search_returns_a_utf8_boundary() {
        let text = "日本語 ".repeat(1_100);
        let boundary =
            max_prefix_within_token_limit(&text, &|prefix| Ok(prefix.split_whitespace().count()))
                .unwrap();
        assert!(text.is_char_boundary(boundary));
        assert_eq!(text[..boundary].split_whitespace().count(), 1_000);
    }

    #[test]
    fn reserved_control_tokens_are_rejected() {
        for token in RESERVED_INPUT_TOKENS {
            let error = reject_reserved_tokens(&format!("hello {token} goodbye")).unwrap_err();
            assert!(error.to_string().contains(token));
        }
        assert!(reject_reserved_tokens("ordinary dictated text").is_ok());
    }

    #[test]
    fn oversized_transcript_error_is_clear() {
        assert!(validate_transcript_token_count(MAX_TRANSCRIPT_TOKENS).is_ok());
        let error = validate_transcript_token_count(MAX_TRANSCRIPT_TOKENS + 1).unwrap_err();
        assert!(error.to_string().contains("at most 1000 transcript tokens"));
    }

    /// Real Q4 integration gate. Place the pinned model in
    /// `<system temp>/s1-mini-runtime` (or set `HANDY_S1_SMOKE_DIR`) and run:
    /// `cargo test --bin whisperpunk-s1 official_s1_mini_q4_smoke -- --ignored --nocapture`.
    #[test]
    #[ignore = "requires the pinned 484 MB GGUF artifact"]
    fn official_s1_mini_q4_smoke() {
        let directory = std::env::var_os("HANDY_S1_SMOKE_DIR")
            .map(PathBuf::from)
            .unwrap_or_else(|| std::env::temp_dir().join("s1-mini-runtime"));
        let model = directory.join("s1-mini-q4_k_m.gguf");
        let mut runtime = S1Runtime::load(&model).expect("load pinned official S1-mini artifact");
        let output = runtime
            .generate(
                "so um i need to like send the the report by uh friday no wait make that thursday",
                Styling::SemiFormal,
                Structure::Prose,
                ContextKind::General,
            )
            .expect("run greedy S1-mini inference");
        assert_eq!(output, "So I need to send the report by Thursday.");
        drop(runtime);
        S1Runtime::load(&model).expect("reload the model in a fresh llama.cpp runtime");
    }
}
