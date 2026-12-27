# Connect a model server

## Blazer

[Blazer](https://github.com/antonvice/blazer) is the default for new Selflayer chat profiles and our preferred local engine. Existing profiles keep their provider. Build the [native Mac backend](https://github.com/antonvice/blazer#readme) once, then run these commands in the Blazer checkout. Skip the fetch if you already have the model.

```sh
./blazer fetch qwen3.5-4b
./blazer serve qwen3.5-4b --port 8080
```

Keep the server running. In **Punk Bar → Engine → Chat & screenshots**, select **Blazer · Qwen3.5 4B**. Ask “What is six times seven?” in chat. Select a vision-capable server and model before sending screenshots. Text-only servers cannot interpret images. Stop your foreground server with Control+C when you're finished.

## Switch providers

In **Chat → Settings**, choose a runtime, model ID and base URL if needed. Enter the API root without `/chat/completions`. Custom servers must be loopback HTTP services. They receive no Studio, Gemini or OpenRouter credentials.

| Runtime | Default base URL | Model |
| --- | --- | --- |
| Blazer | `http://127.0.0.1:8080/v1` | `qwen3.5-4b` |
| [Ollama](https://docs.ollama.com/api/openai-compatibility) | `http://127.0.0.1:11434/v1` | Use a tag from `ollama list` |
| [Unsloth Studio](getting-started.md#models) | `http://127.0.0.1:8888/v1` | Pick an installed model in Engine |
| OpenAI-compatible | Your local server's API root | Use the exact model ID it serves |

Chat uses streaming completions. SelfDive planning, spoken answers and widget proposals follow the selected local chat route. Planning needs structured JSON. With a cloud chat profile these tasks stay local on Studio. Some specialized tools still require Studio, including its model catalogue, fine-tuning and media jobs. Selecting Blazer does not install, start or stop any other engine.

## Dictation

**Keep the default for everyday dictation.** The Mac tries the bundled Metal runner with Nemotron 3.5 ASR Streaming 0.6B Q8_0, then uses Studio if the native runner or weights are absent. Blazer is the intended future speech backend. This release does not require or assume Blazer transcription support.

To opt into another local engine, start a server that accepts OpenAI-style multipart WAV uploads and returns JSON with a `text` field. Create `~/Library/Application Support/com.antonvice.murmur/speech-server.json` with your own URL and model ID, for example:

```json
{
  "endpoint": "http://127.0.0.1:8090/v1",
  "model": "your-transcription-model"
}
```

Restart Selflayer. The adapter sends 16 kHz mono WAV to `/v1/audio/transcriptions`. It submits chunks for partial results, so latency depends on the server. It requires no authentication and refuses redirects. An unavailable configured endpoint returns an error. Rename the file and restart to restore native speech. When Blazer exposes this interface you can test it using the same settings.
