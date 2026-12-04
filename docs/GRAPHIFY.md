# Local code graph with Graphify

Graphify gives Codex a local index of code symbols and their relationships. This repository includes a
project-scoped Graphify skill in `.codex/skills/graphify/`; it does not add Graphify to the app's runtime
dependencies.

## Install

Graphify's official Python package is named `graphifyy` and installs the `graphify` command. With `uv`:

```powershell
uv tool install graphifyy
graphify install --project --platform codex
```

The Graphify CLI used for this repository audit was version `0.9.126`. The official project and current
install options are documented in [Graphify-Labs/graphify](https://github.com/Graphify-Labs/graphify).

## Build or refresh the local graph

Use code-only extraction and disable all LLM backends. This keeps graph construction local and leaves
documents, images and exports out of the extraction pass.

```powershell
$env:GRAPHIFY_BACKEND = "none"
graphify extract . --code-only --no-cluster
graphify cluster-only . --no-label --no-viz
```

The graph, report and caches are written under `graphify-out/`, which is ignored by Git because these
generated files are large and can become stale. Refresh after code changes:

```powershell
$env:GRAPHIFY_BACKEND = "none"
graphify update .
```

## Query the graph

In Codex, invoke the project skill with `$graphify`. From a terminal, ask focused questions or trace a
relationship directly:

```powershell
graphify query "How do imports reach the queue?"
graphify path "import_file()" "user_queue()"
graphify explain "record_decision()"
```

Graphify labels relationships as extracted or inferred. Use the graph to navigate, then verify security,
authorization and business-rule claims in the source files and tests. Code-only graph extraction is local;
do not use semantic document extraction on real exports or other private records.
