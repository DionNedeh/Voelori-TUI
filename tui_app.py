from __future__ import annotations

from typing import Iterable

from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.reactive import reactive
from textual.widgets import Footer, Header, Input, Label, ListItem, ListView, RichLog, Static

from backend.tui_service import TuiService


MODULE_KEYS = {
    "v": "v",
    "o": "omni",
    "e": "e",
}


class VoeloriTui(App):
    CSS = """
    Screen {
        background: #080b12;
    }

    #layout {
        height: 1fr;
    }

    #rail {
        width: 18;
        border-right: solid #27344d;
        padding: 1;
    }

    #main {
        width: 1fr;
    }

    #side {
        width: 34;
        border-left: solid #27344d;
        padding: 1;
    }

    #module-title {
        height: 3;
        padding: 0 1;
        border-bottom: solid #27344d;
    }

    #messages {
        height: 1fr;
        padding: 1;
    }

    #composer {
        height: 3;
        border-top: solid #27344d;
        padding: 0 1;
    }

    .rail-item {
        height: 3;
    }

    .hint {
        color: #9aa6bd;
    }
    """

    BINDINGS = [
        ("ctrl+c", "quit", "Quit"),
        ("ctrl+s", "stop", "Stop"),
        ("ctrl+n", "new_chat", "New chat"),
        ("ctrl+l", "clear_chat", "Clear chat"),
        ("f1", "help", "Help"),
        ("v", "switch('v')", "VoeNote"),
        ("o", "switch('omni')", "Omni"),
        ("e", "switch('e')", "InVoe"),
    ]

    active_module = reactive("v")

    def __init__(self, storage_root: str | None = None):
        super().__init__()
        self.service = TuiService(storage_root=storage_root)
        self.stream_buffers: dict[tuple[str, str], str] = {}

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="layout"):
            with Vertical(id="rail"):
                yield Label("VOE", classes="hint")
                yield ListView(id="module-list")
            with Vertical(id="main"):
                yield Static(id="module-title")
                yield RichLog(id="messages", wrap=True, markup=True)
                yield Input(placeholder="Type a message. Commands: /upload PATH, /mode NAME, /model PATH, /workflow TASK", id="composer")
            with Vertical(id="side"):
                yield Static(id="status")
                yield Static(id="side-info")
        yield Footer()

    def on_mount(self) -> None:
        self.set_interval(0.15, self.poll_events)
        self.populate_modules()
        self.render_all()

    def populate_modules(self) -> None:
        module_list = self.query_one("#module-list", ListView)
        module_list.clear()
        for module in self.service.modules():
            label = f"{module['letter']}  {module['name']}"
            module_list.append(ListItem(Label(label), classes="rail-item", id=f"module-{module['id']}"))

    def render_all(self) -> None:
        self.active_module = self.service.active_module
        self.render_title()
        self.render_messages()
        self.render_side()

    def render_title(self) -> None:
        module = self.current_module()
        title = Text()
        title.append(module.get("name", self.active_module), style="bold #e7eefc")
        title.append("\n")
        title.append(module.get("tagline", ""), style="#9aa6bd")
        self.query_one("#module-title", Static).update(title)

    def render_messages(self) -> None:
        log = self.query_one("#messages", RichLog)
        log.clear()
        messages = self.service.get_chat(self.active_module).get("messages", [])
        if not messages:
            log.write(Panel("No messages yet.", style="#55627a"))
            return
        for message in messages:
            self.write_message(message.get("role", "user"), message.get("content", ""))

    def render_side(self) -> None:
        status = self.query_one("#status", Static)
        side = self.query_one("#side-info", Static)
        engine = self.service.api.module_status(self.active_module)
        loaded = [value.get("model_label") for value in engine.values() if value.get("loaded")]
        data_root = self.service.state.get("data_root", "")
        status.update(
            Panel(
                f"Module: {self.active_module}\n"
                f"Engine: {', '.join(loaded) if loaded else 'offline'}\n"
                f"Data: {data_root}",
                title="Status",
            )
        )
        if self.active_module == "v":
            workspace = self.service.api.opus_workspace_status(max_items=12)
            rows = [item["path"] for item in workspace.get("files", [])] or ["Workspace empty"]
            chats = self.service.list_chats(self.active_module)
            chat_rows = [f"{chat.get('title', 'New Chat')} ({chat.get('message_count', 0)})" for chat in chats]
            side.update(Panel("Chats\n" + ("\n".join(chat_rows) or "No chats") + "\n\nWorkspace\n" + "\n".join(rows), title="VoeNote"))
        elif self.active_module == "omni":
            workflows = self.service.api.get_workflows("omni")
            agents = self.service.api.get_agents("omni")
            workflow_rows = [f"{wf.get('name', 'Workflow')} [{wf.get('id', '')}]" for wf in workflows]
            agent_rows = [
                f"{agent.get('name', 'Agent')} [{agent.get('id', '')}] {agent.get('engine_slot', 'primary')}"
                for agent in agents
            ]
            side.update(
                Panel(
                    "Workflows\n"
                    + ("\n".join(workflow_rows) or "No workflows")
                    + "\n\nAgents\n"
                    + ("\n".join(agent_rows) or "No agents"),
                    title="OmniVoe",
                )
            )
        else:
            chats = self.service.list_chats(self.active_module)
            rows = [f"{chat.get('title', 'New Chat')} ({chat.get('message_count', 0)})" for chat in chats]
            mode = getattr(self, "invoe_mode", "quick_summary")
            settings = self.service.api.get_settings("e")
            side.update(
                Panel(
                    f"Mode: {mode}\n"
                    f"Quick web: {'on' if settings.get('quick_web_enabled') else 'off'}\n"
                    f"Document web: {'on' if settings.get('document_web_enabled') else 'off'}\n"
                    f"Deep URLs: {settings.get('deep_num_urls')}\n"
                    f"Deep chars: {settings.get('deep_max_chars')}\n\n"
                    + ("\n".join(rows) or "No chats"),
                    title="InVoe",
                )
            )

    def current_module(self) -> dict:
        for module in self.service.modules():
            if module["id"] == self.active_module:
                return module
        return {"id": self.active_module, "name": self.active_module, "tagline": ""}

    def write_message(self, role: str, content: str) -> None:
        log = self.query_one("#messages", RichLog)
        title = "You" if role == "user" else "Assistant" if role == "assistant" else role.title()
        body = Markdown(content or "") if role == "assistant" else Text(content or "")
        log.write(Panel(body, title=title, border_style="#3d7eff" if role == "user" else "#32d583"))

    def poll_events(self) -> None:
        events = self.service.drain_events()
        if not events:
            return
        for payload in events:
            self.handle_event(payload)

    def handle_event(self, payload: dict) -> None:
        event = payload.get("event")
        module = payload.get("module") or self.active_module
        if event == "status":
            self.query_one("#status", Static).update(Panel(payload.get("text", "Working..."), title="Status"))
        elif event == "message_added" and module == self.active_module:
            self.write_message(payload.get("message", {}).get("role", "user"), payload.get("message", {}).get("content", ""))
        elif event == "stream_start":
            self.stream_buffers[(module, payload.get("message_id", ""))] = ""
        elif event == "stream_chunk" and module == self.active_module:
            key = (module, payload.get("message_id", ""))
            self.stream_buffers[key] = self.stream_buffers.get(key, "") + payload.get("chunk", "")
            self.render_messages()
            if self.stream_buffers[key]:
                self.write_message("assistant", self.stream_buffers[key])
        elif event == "stream_complete":
            self.service.refresh()
            if module == self.active_module:
                self.render_all()
        elif event == "workflow_result":
            self.service.refresh()
            if module == self.active_module:
                result = payload.get("result", {})
                self.write_message("assistant", result.get("output") or result.get("error") or "Workflow complete.")
                self.render_side()
        elif event == "error":
            self.write_message("system", payload.get("text", "Unknown error"))

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        try:
            await self.handle_command_or_message(text)
        except Exception as exc:
            self.write_message("system", str(exc))

    async def handle_command_or_message(self, text: str) -> None:
        if text.startswith("/"):
            self.handle_command(text)
            return
        payload = self.payload_for_active_module()
        result = self.service.send_message(text, self.active_module, **payload)
        if result.get("queued") is False:
            self.write_message("system", result.get("error", "Message was not queued."))

    def handle_command(self, text: str) -> None:
        command, _, rest = text.partition(" ")
        command = command.lower()
        rest = rest.strip()
        if command == "/upload":
            paths = [part.strip().strip('"') for part in rest.split("|") if part.strip()]
            result = self.service.upload_paths(paths, self.active_module, **self.upload_options())
            if result.get("error"):
                self.write_message("system", result["error"])
            else:
                self.write_message("system", "Upload complete.")
                self.render_all()
            return
        if command == "/model":
            result = self.service.load_engine(self.active_module, {"model_path": rest})
            self.write_message("system", result.get("error") or result.get("label") or "Model load requested.")
            self.render_side()
            return
        if command == "/unload":
            self.service.unload_engine(self.active_module)
            self.write_message("system", "Engine unloaded.")
            self.render_side()
            return
        if command == "/mode":
            self.set_mode(rest)
            return
        if command == "/agents":
            self.handle_agents_command(rest)
            return
        if command == "/agent":
            self.handle_agent_command(rest)
            return
        if command == "/workflows":
            self.handle_workflows_command(rest)
            return
        if command == "/workflow":
            self.handle_workflow_command(rest)
            return
        if command in {"/quick", "/deep", "/doc"}:
            self.handle_invoe_shortcut(command, rest)
            return
        if command == "/invoe":
            self.handle_invoe_command(rest)
            return
        if command == "/help":
            self.action_help()
            return
        self.write_message("system", f"Unknown command: {command}")

    @staticmethod
    def command_parts(rest: str) -> list[str]:
        return [part.strip() for part in (rest or "").split("|")]

    def handle_agents_command(self, rest: str) -> None:
        agents = self.service.api.get_agents("omni")
        rows = [
            f"{agent.get('id')} | {agent.get('name')} | {agent.get('engine_slot', 'primary')} | {', '.join(agent.get('tools', [])) or 'no tools'}"
            for agent in agents
        ]
        self.write_message("system", "\n".join(rows) or "No Omni agents.")

    def handle_agent_command(self, rest: str) -> None:
        parts = self.command_parts(rest)
        action = (parts[0] if parts else "").lower()
        if action in {"new", "create"} and len(parts) >= 5:
            payload = {
                "name": parts[1],
                "engine_slot": parts[2] or "primary",
                "tools": parts[3],
                "system_prompt": parts[4],
            }
            result = self.service.api.save_agent("omni", payload)
            self.write_message("system", f"Saved agent {result['agent'].get('name')} [{result['agent'].get('id')}].")
            self.render_side()
            return
        if action in {"update", "edit"} and len(parts) >= 6:
            payload = {
                "id": parts[1],
                "name": parts[2],
                "engine_slot": parts[3] or "primary",
                "tools": parts[4],
                "system_prompt": parts[5],
            }
            result = self.service.api.save_agent("omni", payload)
            self.write_message("system", f"Updated agent {result['agent'].get('name')} [{result['agent'].get('id')}].")
            self.render_side()
            return
        if action == "delete" and len(parts) >= 2:
            result = self.service.api.delete_agent("omni", parts[1])
            self.write_message("system", "Agent deleted." if result.get("deleted") else "Default or unknown agent was not deleted.")
            self.render_side()
            return
        self.write_message(
            "system",
            "Agent commands:\n"
            "/agents\n"
            "/agent new | Name | primary|secondary|tertiary | web_search,read_url,read_file,write_file | system prompt\n"
            "/agent update | id | Name | slot | tools | system prompt\n"
            "/agent delete | id",
        )

    def handle_workflows_command(self, rest: str) -> None:
        workflows = self.service.api.get_workflows("omni")
        rows = [
            f"{workflow.get('id')} | {workflow.get('name')} | {len(workflow.get('steps', []))} step(s)"
            for workflow in workflows
        ]
        self.write_message("system", "\n".join(rows) or "No Omni workflows.")

    def handle_workflow_command(self, rest: str) -> None:
        parts = self.command_parts(rest)
        action = (parts[0] if parts else "").lower()
        if action in {"run", "start"} and len(parts) >= 3:
            result = self.service.api.run_workflow_by_name("omni", parts[1], parts[2])
            match = result.get("match") if isinstance(result, dict) else None
            if match and match.get("status") != "matched":
                self.write_message("system", self.workflow_match_message(match))
                return
            self.write_message("system", f"Started workflow: {parts[1]}")
            return
        if action in {"new", "create"} and len(parts) >= 5:
            payload = self.workflow_from_parts(parts[1:])
            result = self.service.api.save_workflow("omni", payload)
            workflow = result["workflow"]
            self.write_message("system", f"Saved workflow {workflow.get('name')} [{workflow.get('id')}].")
            self.render_side()
            return
        if action == "delete" and len(parts) >= 2:
            result = self.service.api.delete_workflow("omni", parts[1])
            self.write_message("system", "Workflow deleted." if result.get("deleted") else "Default or unknown workflow was not deleted.")
            self.render_side()
            return
        if action in {"show", "inspect"} and len(parts) >= 2:
            workflow = self.find_workflow(parts[1])
            self.write_message("system", self.format_workflow(workflow) if workflow else "Workflow not found.")
            return
        if not action and rest:
            result = self.service.api.run_workflow_by_name("omni", "Default Code & Review Workflow", rest)
            if result.get("queued"):
                self.write_message("system", "Started workflow: Default Code & Review Workflow")
            else:
                self.write_message("system", result.get("error") or "Workflow was not started.")
            return
        self.write_message(
            "system",
            "Workflow commands:\n"
            "/workflows\n"
            "/workflow run | workflow name | task\n"
            "/workflow new | Name | architect_agent_id | worker_agent_id | max_iterations\n"
            "/workflow show | id-or-name\n"
            "/workflow delete | id",
        )

    @staticmethod
    def workflow_from_parts(parts: list[str]) -> dict:
        name = parts[0] or "New Workflow"
        architect_id = parts[1] or "default_architect"
        worker_id = parts[2] or "default_worker"
        try:
            max_iterations = max(1, min(12, int(parts[3] or 5)))
        except ValueError:
            max_iterations = 5
        return {
            "name": name,
            "steps": [
                {"type": "generate", "name": "Architect Planning", "agent_id": architect_id, "input_template": "{task}"},
                {
                    "type": "synergy_loop",
                    "name": "Worker & Architect Verification",
                    "builder_agent_id": worker_id,
                    "architect_agent_id": architect_id,
                    "max_iterations": max_iterations,
                },
            ],
        }

    def find_workflow(self, query: str) -> dict | None:
        query = (query or "").strip().lower()
        for workflow in self.service.api.get_workflows("omni"):
            if query in {str(workflow.get("id", "")).lower(), workflow.get("name", "").lower()}:
                return workflow
        return None

    @staticmethod
    def format_workflow(workflow: dict) -> str:
        rows = [f"{workflow.get('name')} [{workflow.get('id')}]", ""]
        for index, step in enumerate(workflow.get("steps", []), 1):
            rows.append(f"{index}. {step.get('type', 'generate')} | {step.get('name', 'Step')}")
            if step.get("agent_id"):
                rows.append(f"   agent: {step.get('agent_id')}")
            if step.get("builder_agent_id"):
                rows.append(f"   builder: {step.get('builder_agent_id')}")
            if step.get("architect_agent_id"):
                rows.append(f"   architect: {step.get('architect_agent_id')}")
        return "\n".join(rows)

    @staticmethod
    def workflow_match_message(match: dict) -> str:
        if match.get("status") == "ambiguous":
            names = ", ".join(item.get("name", "Workflow") for item in match.get("matches", []))
            return f"Ambiguous workflow name. Matches: {names}"
        return "No saved workflow matched that name."

    def handle_invoe_shortcut(self, command: str, rest: str) -> None:
        mode = {
            "/quick": "quick_summary",
            "/deep": "deep_research",
            "/doc": "document_research",
        }[command]
        if self.active_module != "e":
            self.service.switch_module("e")
            self.render_all()
        self.invoe_mode = mode
        result = self.service.send_message(rest, "e", mode=mode)
        if result.get("queued") is False:
            self.write_message("system", result.get("error", "Research was not queued."))
        else:
            self.write_message("system", f"InVoe mode: {mode}")
            self.render_side()

    def handle_invoe_command(self, rest: str) -> None:
        parts = self.command_parts(rest)
        action = (parts[0] if parts else "").lower()
        if action == "web" and len(parts) >= 3:
            setting = parts[1].lower()
            enabled = parts[2].lower() in {"on", "true", "yes", "1"}
            if setting in {"quick", "quick_summary"}:
                self.service.api.save_settings("e", {"quick_web_enabled": enabled})
            elif setting in {"doc", "document", "document_research"}:
                self.service.api.save_settings("e", {"document_web_enabled": enabled})
            else:
                self.write_message("system", "Use /invoe web | quick|doc | on|off")
                return
            self.service.refresh()
            self.write_message("system", f"InVoe {setting} web: {'on' if enabled else 'off'}")
            self.render_side()
            return
        if action == "deep" and len(parts) >= 3:
            try:
                urls = max(1, min(20, int(parts[1])))
                chars = max(500, min(10000, int(parts[2])))
            except ValueError:
                self.write_message("system", "Use /invoe deep | url_count | chars_per_source")
                return
            self.service.api.save_settings("e", {"deep_num_urls": urls, "deep_max_chars": chars})
            self.service.refresh()
            self.write_message("system", f"InVoe deep research settings: {urls} URLs, {chars} chars.")
            self.render_side()
            return
        if action == "tavily" and len(parts) >= 2:
            self.service.api.save_settings("e", {"tavily_api_key": parts[1]})
            self.service.refresh()
            self.write_message("system", "InVoe Tavily key saved.")
            return
        self.write_message(
            "system",
            "InVoe commands:\n"
            "/quick query\n"
            "/deep topic\n"
            "/doc question after uploading documents\n"
            "/invoe web | quick|doc | on|off\n"
            "/invoe deep | url_count | chars_per_source\n"
            "/invoe tavily | API_KEY",
        )

    def payload_for_active_module(self) -> dict:
        if self.active_module == "e":
            return {"mode": getattr(self, "invoe_mode", "quick_summary")}
        return {}

    def upload_options(self) -> dict:
        return {}

    def set_mode(self, mode: str) -> None:
        mode = (mode or "").strip().lower()
        if self.active_module == "e" and mode in {"quick_summary", "deep_research", "document_research"}:
            self.invoe_mode = mode
            self.write_message("system", f"InVoe mode: {mode}")
        else:
            self.write_message("system", "Supported E modes: quick_summary, deep_research, document_research.")

    def action_switch(self, module_id: str) -> None:
        self.service.switch_module(module_id)
        self.render_all()

    def action_stop(self) -> None:
        self.service.stop_generation(self.active_module)
        self.write_message("system", "Stop requested.")

    def action_new_chat(self) -> None:
        self.service.create_chat(self.active_module)
        self.render_all()

    def action_clear_chat(self) -> None:
        self.service.clear_chat(self.active_module)
        self.render_all()

    def action_help(self) -> None:
        help_text = (
            "Keys: v/o/e switch modules, Ctrl+S stop, Ctrl+N new chat, Ctrl+L clear chat.\n\n"
            "Commands:\n"
            "/model C:\\path\\model.gguf\n"
            "/unload\n"
            "/upload C:\\path\\file.pdf | C:\\path\\notes.md\n"
            "/mode quick_summary|deep_research|document_research\n"
            "/quick query, /deep topic, /doc document question\n"
            "/agents, /agent new | Name | slot | tools | prompt\n"
            "/workflows, /workflow run | name | task, /workflow new | Name | architect | worker | max_iterations"
        )
        self.write_message("system", help_text)


def run() -> None:
    VoeloriTui().run()


if __name__ == "__main__":
    run()
