# Selflayer memory

Tap Option + Right Command, release both and say “Remember, Maya owns a Rose 29.” In Punk Bar, enter `note: Maya owns a Rose 29` and press Return. Both write to the **personal** scope. Say “Ask chat…” for a chat question. Ordinary dictation still pastes.

Search directly in Punk Bar, including with a paraphrase. Use `memory: Rose` to show only memories. Return opens the selected source in the graph. Enter `memory:` and press Return to open the browser viewer directly. Turn on **Show history** to follow a correction back to the original. **Source details** shows the editable note alongside the immutable source quote. The existing `notes:` shelf has its own records.

## Connect an agent

The installed adapter and CLI are in `/Applications/Selflayer.app/Contents/Resources/setup`. With that directory as the working directory, provision a named reader or writer once:

```sh
python3 -B brain.py grant project-reader lab-demo
python3 -B brain.py grant project-writer lab-demo --write
```

Configure a stdio MCP client with command `uv` and arguments `run`, `/Applications/Selflayer.app/Contents/Resources/setup/brain_mcp.py`, and the grant name. The adapter pins its MCP SDK. A Python environment already containing that version can run the script directly. Grant another client the same scope to share records. Use scope `personal` explicitly if an agent should see Punk Bar captures. The daemon starts on demand. A grant file contains a secret and belongs only on this Mac.

The access boundary is the tool interface. As with other same-user files, a process with unrestricted terminal access as the macOS owner can read the vault or grants. Remove a grant file to revoke further socket calls. Browser sessions are read-only, scoped, and valid for 30 minutes.

## Correct a fact

Use `brain_remember` with text, a source label, a unique request key and, optionally, a structured fact with subject, predicate, object and boolean polarity. Plain speech creates a note without inferring a fact. Use `brain_correct` with the returned event ID and revision, replacement text, source, a new key and an effective date. Use the same key and arguments to retry a write. Read the old event with `brain_get`. `brain_recall` accepts an inclusive effective date (`as_of`) and a timestamp with timezone (`known_at`). Dates default to the current UTC day.

For the CLI the shape is `python3 -B brain.py call CLIENT OPERATION 'JSON'`. Operations are `remember`, `recall`, `get`, `correct`, `link`, `neighborhood`, `forget`, and `viewer`. Use `forget` with the current ID, expected revision and a key. This hides the assertion from current recall and retains its history. A viewer URL includes a private, short-lived token in its fragment.

## Storage and verification

The vault is in `~/Library/Application Support/Selflayer/Brain/vault`. Back up both `notes/` and `journal/`. Keep grants separate from shared backups. Leave generated JSON-style YAML frontmatter intact when editing the Markdown body or renaming a note. The relative note path in a citation follows its stable ID. Mutations use a single writer, an immutable journal event, durable file replacement, then an SQLite transaction. FTS uses heading and paragraph chunks. Search reads direct edits and flags evidence whose revision has changed.

To verify a restore, copy only the vault into a private scratch directory, set `SELFLAYER_BRAIN_HOME` to that directory (mode 0700), and issue a fresh scratch grant. The service replays the journal and rebuilds SQLite. Do this outside the live directory. The automated two-client demo and restore checks live in `tests/test_brain_mcp.py` and `tests/test_brain.py`.

## Retrieval qualification

Selflayer combines FTS5 and the local Studio EmbeddingGemma 2 F16 GGUF using reciprocal rank fusion. Memory cards indicate matches by meaning. Studio receives different prefixes for queries and passages. The first 256 dimensions are L2-normalized. A model or index fingerprint change requires rebuilding disposable vectors. If Studio is unavailable, lexical recall and graph access still work. No model is downloaded.

SQLite keeps one vector per live Markdown chunk. Small scopes search all vectors. From 64 chunks, spherical E-means trains centroids per scope. New chunks remain searchable while the next partition is being built. Search checks scope, source chunk, and effective and recorded dates before returning citations.

File search uses LEANN IVF with the same centroid trainer. IVF stores full vectors. A compact LEANN archive for memory still requires a separate recomputation and retrieval benchmark. The semantic relevance cutoff is provisional until evaluated on labeled real queries.

### Hermes and Telegram

Open **Harness → Hermes → Connect memory**. Selflayer grants the Telegram owner named in the local Hermes profile read access to the personal vault. Disconnect revokes that access immediately for subsequent requests. Harness also shows gateway and Telegram connection status.

Tap Option + Right Command, release both and say “Remember, the spare keys are in the blue drawer.” After Selflayer acknowledges it, send “From my notes, where are the spare keys?” or `/recall spare keys` to the bot in your private chat. The bot quotes the stored note and date. Russian dictation accepts “Запомни” and the bot accepts “Из моих заметок”.

Hermes handles Telegram admission and dispatch. Its memory plugin queries Selflayer’s existing local brain service on demand. Selflayer owns the Markdown vault, index and embeddings. Owner memory queries do not require a Hermes model turn. The Mac and Hermes gateway must be available when you ask.
