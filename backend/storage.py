import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone


MODULE_IDS = ("v", "omni", "e")
LEGACY_MODULE_IDS = ("omni_connect", "echo", "opus", "invoe", "voenote", "role")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def slugify(value):
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return cleaned or "role"


class StorageService:
    def __init__(self, root=None):
        self._locks = {}
        self._global_lock = threading.RLock()
        self._explicit_root = root is not None
        if root is None:
            local = os.getenv("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            root = os.path.join(local, "Voelori", "Voelori", "data")
        try:
            self.root = os.path.abspath(ensure_dir(root))
            self._assert_writable_root()
        except PermissionError:
            self._use_project_data_root()
        try:
            self.settings_dir = ensure_dir(os.path.join(self.root, "settings"))
            self._assert_writable_dir(self.settings_dir)
        except PermissionError:
            self._use_project_data_root()
            self.settings_dir = ensure_dir(os.path.join(self.root, "settings"))
            self._assert_writable_dir(self.settings_dir)
        for module_id in MODULE_IDS:
            ensure_dir(os.path.join(self.root, module_id))
        try:
            self._init_defaults()
            self._migrate_omni_connect_to_omni()
            self._migrate_legacy_modules()
        except PermissionError:
            if self._explicit_root:
                raise
            self._use_temp_data_root()
            self.settings_dir = ensure_dir(os.path.join(self.root, "settings"))
            for module_id in MODULE_IDS:
                ensure_dir(os.path.join(self.root, module_id))
            self._init_defaults()
            self._migrate_omni_connect_to_omni()
            self._migrate_legacy_modules()

    def _use_project_data_root(self):
        if self._explicit_root:
            raise PermissionError(f"Configured storage root is not writable: {self.root}")
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.root = os.path.abspath(ensure_dir(os.path.join(project_root, "tui_data")))
        self._assert_writable_root()

    def _use_temp_data_root(self):
        self.root = os.path.abspath(ensure_dir(os.path.join("C:\\tmp", "Voelori", "data")))
        self._assert_writable_root()

    def _assert_writable_root(self):
        ensure_dir(self.root)
        self._assert_writable_dir(self.root)

    @staticmethod
    def _assert_writable_dir(directory):
        ensure_dir(directory)
        probe = os.path.join(directory, ".write-test")
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        try:
            os.remove(probe)
        except OSError:
            pass

    def _init_defaults(self):
        self.read_json("settings/global.json", {
            "active_module": "v",
            "theme": "voelori-dark",
            "web_enabled_by_default": False,
        }, write_default=True)
        self.read_json("settings/models.json", {}, write_default=True)

    def _merge_json_lists_by_id_or_name(self, target_relative, source_relative):
        source = self.read_json(source_relative, None)
        if not isinstance(source, list) or not source:
            return
        target = self.read_json(target_relative, [], write_default=True)
        if not isinstance(target, list):
            target = []
        seen_ids = {item.get("id") for item in target if isinstance(item, dict) and item.get("id")}
        seen_names = {(item.get("name") or "").strip().lower() for item in target if isinstance(item, dict)}
        changed = False
        for item in source:
            if not isinstance(item, dict):
                continue
            item_id = item.get("id")
            item_name = (item.get("name") or "").strip().lower()
            if (item_id and item_id in seen_ids) or (item_name and item_name in seen_names):
                continue
            target.append(item)
            if item_id:
                seen_ids.add(item_id)
            if item_name:
                seen_names.add(item_name)
            changed = True
        if changed:
            self.write_json(target_relative, target)

    def _migrate_omni_connect_to_omni(self):
        legacy_dir = self.path("omni_connect")
        if not os.path.isdir(legacy_dir):
            return
        self._merge_json_lists_by_id_or_name("omni/workflows.json", "omni_connect/workflows.json")
        self._merge_json_lists_by_id_or_name("omni/agents.json", "omni_connect/agents.json")

        legacy_settings = self.read_json("omni_connect/settings.json", None)
        if isinstance(legacy_settings, dict) and legacy_settings:
            current = self.read_json("omni/settings.json", {}, write_default=True) or {}
            merged = dict(current)
            for key, value in legacy_settings.items():
                if key not in merged or merged.get(key) in (None, "", []):
                    merged[key] = value
            if merged != current:
                self.write_json("omni/settings.json", merged)

        models = self.model_settings()
        changed = False
        for slot in ("primary", "secondary", "tertiary"):
            legacy_key = f"omni_connect:{slot}"
            target_key = f"omni:{slot}"
            if legacy_key in models and target_key not in models:
                models[target_key] = models[legacy_key]
                changed = True
        if changed:
            self.write_json("settings/models.json", models)

        global_settings = self.read_json("settings/global.json", {}, write_default=True) or {}
        if global_settings.get("active_module") == "omni_connect":
            global_settings["active_module"] = "omni"
            self.write_json("settings/global.json", global_settings)

    def _merge_chat_indexes(self, target_module, source_module, title_prefix=None):
        source_dir = self.path(f"{source_module}/chats")
        if not os.path.isdir(source_dir):
            return
        target_dir = self.chat_dir(target_module)
        changed = False
        for entry in os.scandir(source_dir):
            if not entry.is_file() or not entry.name.endswith(".json") or entry.name == "index.json":
                continue
            chat = self._read_json_path(entry.path, None)
            if not isinstance(chat, dict):
                continue
            chat_id = chat.get("id") or entry.name[:-5]
            target_id = chat_id
            if self.get_chat(target_module, target_id):
                target_id = f"{source_module}_{chat_id}"
            chat["id"] = target_id
            chat["module_id"] = target_module
            if title_prefix and chat.get("title") and not chat.get("title", "").startswith(title_prefix):
                chat["title"] = f"{title_prefix}: {chat['title']}"
            destination = os.path.join(target_dir, f"{target_id}.json")
            self._write_json_path(destination, chat)
            self._upsert_chat_index(target_module, chat)
            changed = True
        if changed:
            self._rebuild_chat_index(target_module)

    def _migrate_module_settings(self, target_module, source_module):
        source = self.read_json(f"{source_module}/settings.json", None)
        if isinstance(source, dict) and source:
            current = self.read_json(f"{target_module}/settings.json", {}, write_default=True) or {}
            merged = dict(current)
            for key, value in source.items():
                if key not in merged or merged.get(key) in (None, "", []):
                    merged[key] = value
            if merged != current:
                self.write_json(f"{target_module}/settings.json", merged)

    def _migrate_model_scope(self, models, source_module, target_module):
        changed = False
        for key, value in list(models.items()):
            prefix = f"{source_module}:"
            if not key.startswith(prefix):
                continue
            target_key = f"{target_module}:{key[len(prefix):]}"
            if target_key not in models:
                models[target_key] = value
                changed = True
        return changed

    def _migrate_legacy_modules(self):
        self._merge_chat_indexes("v", "echo", "Echo")
        self._merge_chat_indexes("v", "opus", "Opus")
        self._merge_chat_indexes("e", "invoe", "InVoe")
        self._migrate_module_settings("v", "echo")
        self._migrate_module_settings("v", "opus")
        self._migrate_module_settings("e", "invoe")

        models = self.model_settings()
        changed = False
        for source, target in (("echo", "v"), ("opus", "v"), ("invoe", "e"), ("voenote", "v")):
            changed = self._migrate_model_scope(models, source, target) or changed
        if changed:
            self.write_json("settings/models.json", models)

        global_settings = self.read_json("settings/global.json", {}, write_default=True) or {}
        if global_settings.get("active_module") in {"echo", "opus", "voenote", "role"}:
            global_settings["active_module"] = "v"
            self.write_json("settings/global.json", global_settings)
        elif global_settings.get("active_module") == "invoe":
            global_settings["active_module"] = "e"
            self.write_json("settings/global.json", global_settings)

    def path(self, relative):
        resolved = os.path.abspath(
            os.path.join(self.root, *relative.replace("\\", "/").split("/"))
        )
        if not resolved.startswith(self.root + os.sep) and resolved != self.root:
            raise ValueError(f"Path traversal attempt blocked: {relative!r}")
        return resolved

    def _get_lock(self, path):
        normalized = os.path.abspath(path)
        with self._global_lock:
            if normalized not in self._locks:
                self._locks[normalized] = threading.RLock()
            return self._locks[normalized]

    def read_json(self, relative, default=None, write_default=False):
        path = self.path(relative)
        if not os.path.exists(path):
            if write_default:
                self.write_json(relative, default if default is not None else {})
            return default
        try:
            with self._get_lock(path):
                with open(path, "r", encoding="utf-8") as handle:
                    return json.load(handle)
        except Exception:
            return default

    def write_json(self, relative, payload):
        path = self.path(relative)
        return self._write_json_path(path, payload)

    def module_settings(self, module_id):
        return self.read_json(f"{module_id}/settings.json", {}, write_default=True)

    def save_module_settings(self, module_id, payload):
        current = self.module_settings(module_id)
        current.update(payload or {})
        return self.write_json(f"{module_id}/settings.json", current)

    def model_settings(self):
        return self.read_json("settings/models.json", {}, write_default=True)

    def save_model_config(self, scope, slot, config):
        models = self.model_settings()
        key = f"{scope}:{slot or 'default'}"
        current = models.get(key, {})
        current.update(config or {})
        models[key] = current
        self.write_json("settings/models.json", models)
        return current

    def ensure_chat(self, module_id, chat_id="default"):
        chat = self.get_chat(module_id, chat_id)
        if chat:
            return chat
        chat = {
            "id": chat_id,
            "module_id": module_id,
            "title": "New Chat",
            "messages": [],
            "uploads": [],
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        return self.save_chat(module_id, chat)

    def chat_dir(self, module_id):
        return ensure_dir(self.path(f"{module_id}/chats"))

    def chat_index_path(self, module_id):
        return self.path(f"{module_id}/chats/index.json")

    def _chat_summary(self, chat):
        return {
            "id": chat.get("id"),
            "title": chat.get("title", "New Chat"),
            "message_count": len(chat.get("messages", [])),
            "upload_count": len(chat.get("uploads", [])),
            "updated_at": chat.get("updated_at", ""),
            "last_model_label": chat.get("last_model_label", ""),
        }

    def _read_chat_index(self, module_id):
        data = self._read_json_path(self.chat_index_path(module_id), None)
        if isinstance(data, list):
            return data
        directory = self.chat_dir(module_id)
        rows = []
        for entry in os.scandir(directory):
            if entry.is_file() and entry.name.endswith(".json") and entry.name != "index.json":
                chat_id = entry.name[:-5]
                rows.append({
                    "id": chat_id,
                    "title": "Default Chat" if chat_id == "default" else chat_id,
                    "updated_at": "",
                    "message_count": 0,
                    "upload_count": 0,
                    "last_model_label": "",
                })
        return rows

    def _write_chat_index(self, module_id, rows):
        rows = sorted(rows or [], key=lambda item: item.get("updated_at", ""), reverse=True)
        return self._write_json_path(self.chat_index_path(module_id), rows)

    def _upsert_chat_index(self, module_id, chat):
        if not chat.get("id"):
            return
        rows = [row for row in self._read_chat_index(module_id) if row.get("id") != chat.get("id")]
        rows.append(self._chat_summary(chat))
        self._write_chat_index(module_id, rows)

    def _remove_chat_index(self, module_id, chat_id):
        rows = [row for row in self._read_chat_index(module_id) if row.get("id") != chat_id]
        self._write_chat_index(module_id, rows)

    def _rebuild_chat_index(self, module_id):
        directory = self.chat_dir(module_id)
        chats = []
        for entry in os.scandir(directory):
            if entry.is_file() and entry.name.endswith(".json") and entry.name != "index.json":
                chat = self.read_json(f"{module_id}/chats/{entry.name}", None)
                if chat:
                    chats.append(self._chat_summary(chat))
        self._write_chat_index(module_id, chats)
        return sorted(chats, key=lambda item: item.get("updated_at", ""), reverse=True)

    def get_chat(self, module_id, chat_id="default"):
        return self.read_json(f"{module_id}/chats/{chat_id}.json", None)

    def list_chats(self, module_id):
        return self._read_chat_index(module_id)

    def create_chat(self, module_id, title="New Chat"):
        chat_id = uuid.uuid4().hex
        return self.save_chat(module_id, {
            "id": chat_id,
            "module_id": module_id,
            "title": title or "New Chat",
            "messages": [],
            "uploads": [],
            "created_at": utc_now(),
            "updated_at": utc_now(),
        })

    def save_chat(self, module_id, chat):
        chat["updated_at"] = utc_now()
        if not chat.get("title") or chat.get("title") == "New Chat":
            for message in chat.get("messages", []):
                if message.get("role") == "user" and message.get("content"):
                    chat["title"] = message["content"].strip()[:60] or "New Chat"
                    break
        saved = self.write_json(f"{module_id}/chats/{chat['id']}.json", chat)
        self._upsert_chat_index(module_id, saved)
        return saved

    def delete_chat(self, module_id, chat_id):
        path = self.path(f"{module_id}/chats/{chat_id}.json")
        if os.path.exists(path):
            os.remove(path)
        self._remove_chat_index(module_id, chat_id)
        upload_dir = self.path(f"{module_id}/uploads/{chat_id}")
        if os.path.exists(upload_dir):
            shutil.rmtree(upload_dir, ignore_errors=True)
        return True

    @staticmethod
    def _voenote_upload_matches_suite(upload, suite):
        suite = suite or ""
        if not suite or suite == "procomm":
            return False
        upload_suite = upload.get("suite")
        if upload_suite:
            return upload_suite == suite
        return suite == "docintel"

    def clear_uploads(self, module_id, chat_id, metadata=None):
        metadata = metadata or {}
        chat = self.ensure_chat(module_id, chat_id)
        suite = metadata.get("suite")
        if module_id == "voenote" and suite:
            kept = []
            for upload in chat.get("uploads", []):
                if self._voenote_upload_matches_suite(upload, suite):
                    path = upload.get("stored_path", "")
                    if path and os.path.exists(path):
                        try:
                            os.remove(path)
                        except Exception:
                            pass
                else:
                    kept.append(upload)
            chat["uploads"] = kept
            return self.save_chat(module_id, chat)

        chat["uploads"] = []
        upload_dir = self.path(f"{module_id}/uploads/{chat_id}")
        if os.path.exists(upload_dir):
            shutil.rmtree(upload_dir, ignore_errors=True)
        return self.save_chat(module_id, chat)

    def add_upload_record(self, module_id, chat_id, source_path, extracted, metadata=None):
        metadata = metadata or {}
        chat = self.ensure_chat(module_id, chat_id)
        upload_id = uuid.uuid4().hex
        upload_dir = ensure_dir(self.path(f"{module_id}/uploads/{chat_id}"))
        safe_name = f"{upload_id}_{os.path.basename(source_path)}"
        destination = os.path.join(upload_dir, safe_name)
        try:
            shutil.copy2(source_path, destination)
        except Exception:
            destination = source_path
        record = {
            "id": upload_id,
            "name": os.path.basename(source_path),
            "stored_path": destination,
            "extracted_text": extracted.get("text", ""),
            "tokens": extracted.get("tokens", 0),
            "ok": extracted.get("ok", False),
            "error": extracted.get("error", ""),
            "added_at": utc_now(),
        }
        for key, value in metadata.items():
            if value not in (None, ""):
                record[key] = value
        chat.setdefault("uploads", []).append(record)
        return self.save_chat(module_id, chat)

    def workflows(self, module_id):
        return self.read_json(f"{module_id}/workflows.json", [], write_default=True)

    def save_workflows(self, module_id, workflows):
        return self.write_json(f"{module_id}/workflows.json", workflows or [])

    def agents(self, module_id):
        return self.read_json(f"{module_id}/agents.json", [], write_default=True)

    def save_agents(self, module_id, agents):
        return self.write_json(f"{module_id}/agents.json", agents or [])

    def roles_dir(self):
        return ensure_dir(self.path("role/roles"))

    def role_dir(self, role_id):
        return ensure_dir(os.path.join(self.roles_dir(), role_id))

    def role_file(self, role_id):
        return os.path.join(self.role_dir(role_id), "role.json")

    def role_memory_file(self, role_id):
        return os.path.join(self.role_dir(role_id), "memory.json")

    def role_knowledge_dir(self, role_id):
        return ensure_dir(os.path.join(self.role_dir(role_id), "knowledge"))

    def role_avatar_dir(self, role_id):
        return ensure_dir(os.path.join(self.role_dir(role_id), "avatar"))

    def role_chat_dir(self, role_id):
        return ensure_dir(os.path.join(self.role_dir(role_id), "chats"))

    def role_chat_file(self, role_id, chat_id):
        return os.path.join(self.role_chat_dir(role_id), f"{chat_id}.json")

    def role_chat_upload_dir(self, role_id, chat_id):
        return ensure_dir(os.path.join(self.role_dir(role_id), "chat_uploads", chat_id))

    def _read_json_path(self, path, default):
        if not os.path.exists(path):
            return default
        try:
            with self._get_lock(path):
                with open(path, "r", encoding="utf-8") as handle:
                    return json.load(handle)
        except Exception:
            return default

    def _write_json_path(self, path, payload):
        directory = ensure_dir(os.path.dirname(path))
        temp_path = os.path.join(directory, f".{os.path.basename(path)}.{uuid.uuid4().hex}.tmp")
        with self._get_lock(path):
            try:
                with open(temp_path, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, indent=2, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                try:
                    os.replace(temp_path, path)
                except PermissionError:
                    with open(path, "w", encoding="utf-8") as handle:
                        json.dump(payload, handle, indent=2, ensure_ascii=False)
                        handle.flush()
                        os.fsync(handle.fileno())
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass
            finally:
                if os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except Exception:
                        pass
        return payload

    def _copy_into(self, source_path, target_dir, target_name=None):
        ensure_dir(target_dir)
        file_name = target_name or os.path.basename(source_path)
        destination = os.path.join(target_dir, file_name)
        try:
            shutil.copy2(source_path, destination)
        except Exception:
            destination = source_path
        return destination

    def normalize_role(self, role):
        if not role:
            return role
        tools = role.get("enabled_tools") or {}
        role["enabled_tools"] = {
            "web_search": bool(tools.get("web_search", True)),
            "role_knowledge": bool(tools.get("role_knowledge", True)),
            "chat_files": bool(tools.get("chat_files", True)),
        }
        role["memory_enabled"] = bool(role.get("memory_enabled", False))
        role["memory_interval"] = max(1, int(role.get("memory_interval", 2) or 2))
        role["knowledge_files"] = role.get("knowledge_files") or []
        role["avatar_path"] = role.get("avatar_path")
        role["memory_facts"] = role.get("memory_facts") or []
        return role

    def normalize_role_chat(self, chat):
        if not chat:
            return chat
        chat["messages"] = chat.get("messages") or []
        chat["uploads"] = chat.get("uploads") or []
        return chat

    def ensure_default_role(self):
        roles = self.list_roles()
        if roles:
            role = self.get_role(roles[0]["id"])
            if role and not self.list_role_chats(role["id"]):
                self.create_role_chat(role["id"], "New Chat")
            return role

        role = self.create_role({
            "name": "General Assistant",
            "description": "A general-purpose RoleVoe assistant.",
            "instructions": "You are a helpful, clear, and capable local assistant. Use role knowledge, chat uploads, and memory only when they are enabled and relevant.",
            "enabled_tools": {
                "web_search": True,
                "role_knowledge": True,
                "chat_files": True,
            },
            "memory_enabled": False,
            "memory_interval": 2,
        })
        self.create_role_chat(role["id"], "New Chat")
        return role

    def list_roles(self):
        roles = []
        directory = self.roles_dir()
        for entry in os.scandir(directory):
            if not entry.is_dir():
                continue
            role = self.get_role(entry.name)
            if role:
                roles.append(self.role_summary(role))
        return sorted(roles, key=lambda item: item.get("updated_at", ""), reverse=True)

    def get_role(self, role_id):
        if not role_id:
            return None
        return self.normalize_role(self._read_json_path(self.role_file(role_id), None))

    def role_summary(self, role):
        role = self.normalize_role(dict(role))
        chats = self.list_role_chats(role["id"])
        return {
            "id": role["id"],
            "name": role.get("name", "Untitled Role"),
            "description": role.get("description", ""),
            "avatar_path": role.get("avatar_path"),
            "memory_enabled": role.get("memory_enabled", False),
            "updated_at": role.get("updated_at", ""),
            "chat_count": len(chats),
            "knowledge_count": len(role.get("knowledge_files", [])),
        }

    def create_role(self, payload):
        payload = payload or {}
        role_id = f"{slugify(payload.get('name') or 'role')}-{uuid.uuid4().hex}"
        now = utc_now()
        role = self.normalize_role({
            "id": role_id,
            "name": (payload.get("name") or "Untitled Role").strip() or "Untitled Role",
            "description": (payload.get("description") or "").strip(),
            "instructions": (payload.get("instructions") or "").strip(),
            "enabled_tools": payload.get("enabled_tools") or {},
            "memory_enabled": payload.get("memory_enabled", False),
            "memory_interval": payload.get("memory_interval", 2),
            "avatar_path": None,
            "knowledge_files": [],
            "memory_facts": [],
            "created_at": now,
            "updated_at": now,
        })
        self._write_json_path(self.role_file(role_id), role)
        self._write_json_path(self.role_memory_file(role_id), {
            "facts": [],
            "pending_messages": 0,
            "updated_at": now,
        })
        return role

    def update_role(self, role_id, payload):
        payload = payload or {}
        role = self.get_role(role_id)
        if not role:
            return None
        if "name" in payload:
            role["name"] = (payload.get("name") or role["name"]).strip() or role["name"]
        if "description" in payload:
            role["description"] = (payload.get("description") or "").strip()
        if "instructions" in payload:
            role["instructions"] = (payload.get("instructions") or "").strip()
        if "enabled_tools" in payload:
            role["enabled_tools"] = payload.get("enabled_tools") or {}
        if "memory_enabled" in payload:
            role["memory_enabled"] = payload.get("memory_enabled", False)
        if "memory_interval" in payload:
            role["memory_interval"] = payload.get("memory_interval", 2)
        role["updated_at"] = utc_now()
        self._write_json_path(self.role_file(role_id), self.normalize_role(role))
        return self.get_role(role_id)

    def delete_role(self, role_id):
        role_path = os.path.join(self.roles_dir(), role_id)
        if os.path.exists(role_path):
            shutil.rmtree(role_path, ignore_errors=True)
        if not self.list_roles():
            self.ensure_default_role()
        return True

    def get_role_memory(self, role_id):
        return self._read_json_path(self.role_memory_file(role_id), {
            "facts": [],
            "pending_messages": 0,
            "updated_at": utc_now(),
        })

    def save_role_memory(self, role_id, memory):
        memory = memory or {}
        memory["updated_at"] = utc_now()
        return self._write_json_path(self.role_memory_file(role_id), memory)

    def set_role_avatar(self, role_id, source_path):
        role = self.get_role(role_id)
        if not role:
            return None
        avatar_dir = self.role_avatar_dir(role_id)
        for entry in os.scandir(avatar_dir):
            if entry.is_file():
                os.remove(entry.path)
        destination = os.path.join(avatar_dir, "avatar.png")
        try:
            from PIL import Image, ImageOps

            with Image.open(source_path) as image:
                image = ImageOps.exif_transpose(image)
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA")
                image = ImageOps.fit(image, (256, 256), Image.Resampling.LANCZOS)
                image.save(destination, "PNG", optimize=True)
        except Exception:
            destination = self._copy_into(source_path, avatar_dir, "avatar.png")
        role["avatar_path"] = destination
        role["updated_at"] = utc_now()
        self._write_json_path(self.role_file(role_id), role)
        return self.get_role(role_id)

    def clear_role_avatar(self, role_id):
        role = self.get_role(role_id)
        if not role:
            return None
        avatar_dir = self.role_avatar_dir(role_id)
        for entry in os.scandir(avatar_dir):
            if entry.is_file():
                os.remove(entry.path)
        role["avatar_path"] = None
        role["updated_at"] = utc_now()
        self._write_json_path(self.role_file(role_id), role)
        return self.get_role(role_id)

    def add_role_knowledge(self, role_id, source_paths, document_service):
        role = self.get_role(role_id)
        if not role:
            return None
        knowledge_dir = self.role_knowledge_dir(role_id)
        for source_path in source_paths or []:
            file_id = uuid.uuid4().hex
            file_name = os.path.basename(source_path)
            destination = self._copy_into(source_path, knowledge_dir, f"{file_id}_{file_name}")
            extracted = document_service.process(destination)
            role.setdefault("knowledge_files", []).append({
                "id": file_id,
                "name": file_name,
                "stored_path": destination,
                "extracted_text": extracted.get("text", ""),
                "tokens": extracted.get("tokens", 0),
                "ok": extracted.get("ok", False),
                "error": extracted.get("error", ""),
                "added_at": utc_now(),
            })
        role["updated_at"] = utc_now()
        self._write_json_path(self.role_file(role_id), role)
        return self.get_role(role_id)

    def remove_role_knowledge(self, role_id, knowledge_id):
        role = self.get_role(role_id)
        if not role:
            return None
        kept = []
        for item in role.get("knowledge_files", []):
            if item.get("id") == knowledge_id:
                path = item.get("stored_path", "")
                if os.path.exists(path):
                    os.remove(path)
            else:
                kept.append(item)
        role["knowledge_files"] = kept
        role["updated_at"] = utc_now()
        self._write_json_path(self.role_file(role_id), role)
        return self.get_role(role_id)

    def clear_role_knowledge(self, role_id):
        role = self.get_role(role_id)
        if not role:
            return None
        for item in role.get("knowledge_files", []):
            path = item.get("stored_path", "")
            if os.path.exists(path):
                os.remove(path)
        knowledge_dir = self.role_knowledge_dir(role_id)
        for entry in os.scandir(knowledge_dir):
            if entry.is_file():
                os.remove(entry.path)
        role["knowledge_files"] = []
        role["updated_at"] = utc_now()
        self._write_json_path(self.role_file(role_id), role)
        return self.get_role(role_id)

    def list_role_chats(self, role_id):
        chats = []
        directory = self.role_chat_dir(role_id)
        for entry in os.scandir(directory):
            if not entry.is_file() or not entry.name.endswith(".json"):
                continue
            chat = self._read_json_path(entry.path, None)
            if chat:
                chat = self.normalize_role_chat(chat)
                chats.append({
                    "id": chat.get("id"),
                    "role_id": role_id,
                    "title": chat.get("title", "New Chat"),
                    "message_count": len(chat.get("messages", [])),
                    "upload_count": len(chat.get("uploads", [])),
                    "updated_at": chat.get("updated_at", ""),
                })
        return sorted(chats, key=lambda item: item.get("updated_at", ""), reverse=True)

    def get_role_chat(self, role_id, chat_id):
        if not role_id or not chat_id:
            return None
        return self.normalize_role_chat(self._read_json_path(self.role_chat_file(role_id, chat_id), None))

    def ensure_role_chat(self, role_id, chat_id="default"):
        chat = self.get_role_chat(role_id, chat_id)
        if chat:
            return chat
        return self.create_role_chat(role_id, "New Chat", chat_id=chat_id)

    def create_role_chat(self, role_id, title="New Chat", chat_id=None):
        chat_id = chat_id or uuid.uuid4().hex
        now = utc_now()
        chat = self.normalize_role_chat({
            "id": chat_id,
            "role_id": role_id,
            "title": title or "New Chat",
            "messages": [],
            "uploads": [],
            "created_at": now,
            "updated_at": now,
        })
        self._write_json_path(self.role_chat_file(role_id, chat_id), chat)
        role = self.get_role(role_id)
        if role:
            role["updated_at"] = now
            self._write_json_path(self.role_file(role_id), role)
        return chat

    def save_role_chat(self, role_id, chat):
        chat = self.normalize_role_chat(chat)
        chat["updated_at"] = utc_now()
        if not chat.get("title") or chat.get("title") == "New Chat":
            for message in chat.get("messages", []):
                if message.get("role") == "user" and message.get("content"):
                    chat["title"] = message["content"].strip()[:60] or "New Chat"
                    break
        self._write_json_path(self.role_chat_file(role_id, chat["id"]), chat)
        role = self.get_role(role_id)
        if role:
            role["updated_at"] = chat["updated_at"]
            self._write_json_path(self.role_file(role_id), role)
        return self.get_role_chat(role_id, chat["id"])

    def delete_role_chat(self, role_id, chat_id):
        path = self.role_chat_file(role_id, chat_id)
        if os.path.exists(path):
            os.remove(path)
        upload_dir = self.role_chat_upload_dir(role_id, chat_id)
        if os.path.exists(upload_dir):
            shutil.rmtree(upload_dir, ignore_errors=True)
        if not self.list_role_chats(role_id):
            self.create_role_chat(role_id, "New Chat")
        return True

    def add_role_chat_uploads(self, role_id, chat_id, source_paths, document_service):
        chat = self.ensure_role_chat(role_id, chat_id)
        upload_dir = self.role_chat_upload_dir(role_id, chat_id)
        for source_path in source_paths or []:
            file_id = uuid.uuid4().hex
            file_name = os.path.basename(source_path)
            destination = self._copy_into(source_path, upload_dir, f"{file_id}_{file_name}")
            extracted = document_service.process(destination)
            chat.setdefault("uploads", []).append({
                "id": file_id,
                "name": file_name,
                "stored_path": destination,
                "extracted_text": extracted.get("text", ""),
                "tokens": extracted.get("tokens", 0),
                "ok": extracted.get("ok", False),
                "error": extracted.get("error", ""),
                "added_at": utc_now(),
            })
        return self.save_role_chat(role_id, chat)

    def clear_role_chat_uploads(self, role_id, chat_id):
        chat = self.ensure_role_chat(role_id, chat_id)
        for item in chat.get("uploads", []):
            path = item.get("stored_path", "")
            if os.path.exists(path):
                os.remove(path)
        upload_dir = self.role_chat_upload_dir(role_id, chat_id)
        if os.path.exists(upload_dir):
            shutil.rmtree(upload_dir, ignore_errors=True)
        chat["uploads"] = []
        return self.save_role_chat(role_id, chat)
