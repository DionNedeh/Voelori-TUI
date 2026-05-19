import queue
import time

from .api import VoeloriAPI


class TuiService:
    """Terminal-facing adapter around the Voelori backend.

    The old desktop shell received asynchronous backend updates through
    browser events. The TUI receives the same payloads through this queue.
    """

    def __init__(self, storage_root=None):
        self.events = queue.Queue()
        self.api = VoeloriAPI(storage_root=storage_root, event_sink=self.emit)
        self.state = self.api.bootstrap()
        self.active_module = "v"
        self.active_chat_ids = {
            module["id"]: "default"
            for module in self.state.get("modules", [])
        }

    def emit(self, payload):
        self.events.put(dict(payload or {}))

    def refresh(self):
        self.state = self.api.bootstrap()
        return self.state

    def drain_events(self):
        drained = []
        while True:
            try:
                drained.append(self.events.get_nowait())
            except queue.Empty:
                return drained

    def modules(self):
        return list(self.state.get("modules", []))

    def module_ids(self):
        return [item["id"] for item in self.modules()]

    def switch_module(self, module_id):
        if module_id not in self.module_ids():
            raise ValueError(f"Unknown module: {module_id}")
        self.active_module = module_id
        return module_id

    def active_chat_id(self, module_id=None):
        module_id = module_id or self.active_module
        return self.active_chat_ids.get(module_id, "default")

    def set_active_chat(self, module_id, chat_id):
        self.active_chat_ids[module_id] = chat_id or "default"

    def get_chat(self, module_id=None, chat_id=None):
        module_id = module_id or self.active_module
        chat_id = chat_id or self.active_chat_id(module_id)
        return self.api.get_chat(module_id, chat_id)

    def list_chats(self, module_id=None):
        module_id = module_id or self.active_module
        return self.api.storage.list_chats(module_id)

    def create_chat(self, module_id=None, title="New Chat"):
        module_id = module_id or self.active_module
        chat = self.api.create_chat(module_id, title)
        self.set_active_chat(module_id, chat["id"])
        self.refresh()
        return chat

    def clear_chat(self, module_id=None, chat_id=None, suite=None):
        module_id = module_id or self.active_module
        chat_id = chat_id or self.active_chat_id(module_id)
        result = self.api.clear_chat(module_id, chat_id, suite=suite)
        self.refresh()
        return result

    def send_message(self, text, module_id=None, **payload):
        module_id = module_id or self.active_module
        payload.setdefault("chat_id", self.active_chat_id(module_id))
        payload["text"] = text
        return self.api.send_message(module_id, payload)

    def upload_paths(self, paths, module_id=None, chat_id=None, **options):
        module_id = module_id or self.active_module
        chat_id = chat_id or self.active_chat_id(module_id)
        result = self.api.upload_paths(module_id, paths, targetId=chat_id, options={**options, "sync": True})
        self.refresh()
        return result

    def load_engine(self, module_id, config, slot="default"):
        result = self.api.load_engine(module_id, slot, config)
        self.refresh()
        return result

    def unload_engine(self, module_id, slot="default"):
        result = self.api.unload_engine(module_id, slot)
        self.refresh()
        return result

    def stop_generation(self, module_id=None):
        return self.api.stop_generation(module_id or self.active_module)

    def wait_for_queue_idle(self, seconds=0.25):
        deadline = time.time() + seconds
        while time.time() < deadline:
            time.sleep(0.01)
