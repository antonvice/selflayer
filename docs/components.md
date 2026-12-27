# One app, three components

Install [Selflayer](getting-started.md) once. It owns permissions, shortcuts, shared state, chat and the connection to [Blazer](providers.md). Each component is a source repository with its own checks. You don't need three apps or three servers.

```mermaid
flowchart LR
  M[Microphone] --> W[Whisperpunk]
  W -->|Dictate| P[Focused editor]
  W -->|Live| D[SelfDive]
  K[Keyboard] --> B[Punk Bar]
  B -->|Run a workflow| D
  B <-->|Search| I[(Local index)]
  D <-->|Plan and answer| H[Selflayer harness]
  B <-->|Ask AI| H
  H <--> L[Blazer or another local server]
  D -->|Check permission and target| A[Mac apps]
```

| Source | Responsibility | Try it |
| --- | --- | --- |
| [Whisperpunk](https://github.com/antonvice/whisperpunk-dictation) | Audio capture, native Nemotron decoding, optional speech adapter and paste delivery | Hold Right ⌘, dictate, release |
| [SelfDive](https://github.com/antonvice/selfdive) | Live planning, browser and desktop actions, learned routines, schedules and triggers | Tap ⌥ + Right ⌘, then say “Open Calculator” |
| [Punk Bar](https://github.com/antonvice/punkbar) | Launcher, widgets, semantic search, the memory vault and its index | Press ⌘ Space and enter `note: My bike is blue` |

## Updating a component

The host vendors the source files from each repo at their original paths. This keeps native builds, resource packaging and offline development working with a single clone. [The lockfile](../components.lock.json) pins the source commit and SHA-256 of every imported file. Nothing is downloaded during the check.

```sh
python3 scripts/components.py
```

For a component change, edit its own repository, update `component.files` if adding paths, run the checks in its README and commit. From a clean Selflayer checkout import that reviewed commit, for example from a sibling directory.

```sh
python3 scripts/components.py --vendor selfdive --from-dir ../selfdive
git diff --stat
python3 scripts/components.py
npm test
```

Review and commit the changed source and lockfile together. Updates are explicit. A component push alone never changes a running Mac. Host integration tests stay here when they require more than one component.
