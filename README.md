# Voelori

Voelori is a slim Textual terminal program organized around three modules: V, O, and E.

The `VOE` rail maps `V` to the new VoeNote module, which merges focused local chat with protected workspace tools for reading, editing, creating, and searching files. `O` is OmniVoe for agent workflows with web and file tools. `E` is InVoe for quick summaries, deep research, and document research.

The application is offline-first. Saved model paths are remembered for convenience, but no GGUF model is auto-loaded on launch. Use each module's engine settings to explicitly load or unload models.

## Run

```powershell
cd "C:\Users\mat76\OneDrive\Documents\Voelori TUI\V"
python main.py
```

Keyboard shortcuts:

```text
v/o/e        Switch modules
Ctrl+S       Stop active generation
Ctrl+N       New chat
Ctrl+L       Clear active chat
F1           Help
```

Composer commands:

```text
/model C:\path\model.gguf
/unload
/upload C:\path\file.pdf | C:\path\notes.md
/mode quick_summary|deep_research|document_research
/quick query
/deep topic
/doc document question
/invoe web | quick|doc | on|off
/invoe deep | url_count | chars_per_source
/agents
/agent new | Name | primary|secondary|tertiary | web_search,read_url,read_file,write_file | system prompt
/agent update | id | Name | slot | tools | system prompt
/agent delete | id
/workflows
/workflow run | workflow name | task
/workflow new | Name | architect_agent_id | worker_agent_id | max_iterations
/workflow show | id-or-name
/workflow delete | id
```

## Test

```powershell
cd "C:\Users\mat76\OneDrive\Documents\Voelori TUI\V"
python -m unittest discover -s tests
```

## Data

Runtime data is stored in:

```text
%LOCALAPPDATA%\Voelori\Voelori\data
```

## Packaging

Use `build_release.ps1` from this folder. It builds PyInstaller output outside OneDrive by default and writes final artifacts under `release`.
