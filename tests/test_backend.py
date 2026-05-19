import os
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

from backend.api import VoeloriAPI
from backend.context import ContextTracker
from backend.documents import DocumentService
from backend.engine import EngineSlot, UNIVERSAL_STOP_SEQUENCES
from backend.sanitize import StreamingSanitizer, binary_decision_prefix, sanitize_hidden_output
from backend.search import SearchService
from backend.storage import MODULE_IDS, StorageService
from backend.tui_service import TuiService
from backend.workflow import WorkflowService, fuzzy_match_workflow


class BackendTests(unittest.TestCase):
    def test_manifest_and_storage_are_link_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            boot = api.bootstrap()
            module_ids = [item["id"] for item in boot["modules"]]
            self.assertEqual(module_ids, ["v", "omni", "e"])
            self.assertNotIn("link", MODULE_IDS)
            self.assertNotIn("role", MODULE_IDS)
            self.assertNotIn("voenote", MODULE_IDS)
            self.assertNotIn("link_state", boot)
            for module_id in MODULE_IDS:
                self.assertTrue(os.path.isdir(os.path.join(tmp, module_id)))
                self.assertEqual(api.storage.ensure_chat(module_id, "default")["id"], "default")

    def test_no_model_auto_load_on_bootstrap(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            self.assertEqual(api.bootstrap()["engines"], {})
            api.save_settings("models", {"v:default": {"model_path": "C:/fake/model.gguf"}})
            self.assertEqual(api.bootstrap()["engines"], {})

    def test_hidden_reasoning_sanitation(self):
        self.assertEqual(sanitize_hidden_output("<think>secret</think>Final answer"), "Final answer")
        self.assertEqual(
            sanitize_hidden_output("<|channel|>analysis<|message|>hidden<|end|><|channel|>final<|message|>Visible"),
            "Visible",
        )
        marker, rest = binary_decision_prefix("<think>reviewing</think>0")
        self.assertEqual((marker, rest), ("0", ""))
        marker, rest = binary_decision_prefix("1 fix the prompt")
        self.assertEqual((marker, rest), ("1", "fix the prompt"))

    def test_streaming_sanitizer_strips_split_think_blocks(self):
        sanitizer = StreamingSanitizer(tail_size=32)
        parts = ["Visible opening " * 8, "<thi", "nk>hidden reasoning", "</thi", "nk> final answer " * 8]
        output = "".join(sanitizer.process(part) for part in parts) + sanitizer.flush()
        self.assertIn("Visible opening", output)
        self.assertIn("final answer", output)
        self.assertNotIn("hidden reasoning", output)
        self.assertNotIn("<think>", output)

    def test_engine_generation_streams_sanitized_chunks(self):
        class FakeModel:
            def create_chat_completion(self, **kwargs):
                for text in ["Visible start " * 12, "<think>secret</think>", " visible middle " * 12, " final"]:
                    yield {"choices": [{"delta": {"content": text}}]}

        slot = EngineSlot("test:default")
        slot.model = FakeModel()
        slot.model_label = "fake"
        slot.context_size = 1024
        output = "".join(chunk for chunk in slot.generate([{"role": "user", "content": "hello"}], sanitize=True) if chunk)
        self.assertIn("Visible start", output)
        self.assertIn("visible middle", output)
        self.assertNotIn("secret", output)

    def test_document_text_and_docx_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = os.path.join(tmp, "note.txt")
            with open(txt, "w", encoding="utf-8") as handle:
                handle.write("hello local document")
            service = DocumentService()
            self.assertIn("hello local document", service.process(txt)["text"])

            docx_path = os.path.join(tmp, "sample.docx")
            document_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>docx fallback text</w:t></w:r></w:p></w:body></w:document>"
            )
            with zipfile.ZipFile(docx_path, "w") as archive:
                archive.writestr("word/document.xml", document_xml)
            result = service.process(docx_path)
            self.assertTrue(result["ok"])
            self.assertIn("docx fallback text", result["text"])

    def test_context_tracker_large_text_is_fast_and_cached(self):
        tracker = ContextTracker()
        text = "large paste " * 200000
        start = time.time()
        result = tracker.estimate_text(text, exact=False)
        self.assertLess(time.time() - start, 0.5)
        self.assertGreater(result["tokens"], 0)
        self.assertEqual(result["hash"], tracker.estimate_text(text, exact=False)["hash"])

    def test_duckduckgo_search_parser_preserves_snippets(self):
        html = """
        <div class="result results_links">
          <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fmovies">Every Sci-Fi Movie Releasing In 2026</a>
          <a class="result__snippet" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fmovies">A guide to 2026 sci-fi movies including Project Hail Mary.</a>
        </div>
        """

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return html.encode("utf-8")

        with patch("urllib.request.urlopen", return_value=FakeResponse()):
            results = SearchService().web_search("2026 sci-fi movies", {}, limit=1)
        self.assertEqual(results[0]["url"], "https://example.com/movies")
        self.assertIn("Project Hail Mary", results[0]["content"])

    def test_workflow_matching_and_streaming(self):
        workflows = [{"id": "1", "name": "News Report"}, {"id": "2", "name": "Quantum Computing Brief"}]
        self.assertEqual(fuzzy_match_workflow(workflows, "quantum brief")["status"], "matched")

        class FakeSlot:
            def generate(self, messages, sanitize=True):
                yield "chunk one "
                yield "chunk two"

            def status(self):
                return {"context_size": 1000}

            def tokenizer(self):
                return None

        class FakeEngines:
            def slot(self, module_id, slot_name):
                return FakeSlot()

        with tempfile.TemporaryDirectory() as tmp:
            events = []
            service = WorkflowService(StorageService(tmp), FakeEngines(), events.append)
            result = service.run(
                "omni",
                {"name": "Stream Test", "steps": [{"type": "generate", "name": "Generate", "agent_id": "default_architect", "input_template": "{task}"}]},
                "stream this",
            )
            self.assertTrue(result["success"])
            chunks = [event for event in events if event.get("event") == "chunk"]
            self.assertEqual("".join(event["chunk"] for event in chunks), "chunk one chunk two")

    def test_connect_tools_use_search_and_local_workspace(self):
        class FakeSearch:
            def web_search(self, query, settings=None, limit=5):
                return [{"title": "Alpha", "url": "https://example.com", "content": f"result for {query}"}]

            def read_url(self, url, max_chars=4000):
                return f"read {url}"

        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            api.workflow_service.search = FakeSearch()
            self.assertIn("Alpha", api.workflow_service._execute_tool("omni", "web_search", {"query": "local llm"}))
            write_result = api.workflow_service._execute_tool("omni", "write_file", {"filename": "report.txt", "content": "hello"})
            self.assertIn("Successfully wrote", write_result)
            self.assertEqual(api.workflow_service._execute_tool("omni", "read_file", {"filename": os.path.join(tmp, "omni", "workspace", "report.txt")}), "hello")

    def test_omni_agent_and_workflow_builder_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            agent_result = api.save_agent("omni", {
                "name": "Research Worker",
                "engine_slot": "secondary",
                "tools": "web_search,read_url,read_file,write_file,execute_os_action",
                "system_prompt": "Research and write.",
            })
            agent = agent_result["agent"]
            self.assertEqual(agent["tools"], ["web_search", "read_url", "read_file", "write_file"])
            self.assertIn(agent["id"], [item["id"] for item in api.get_agents("omni")])

            workflow_result = api.save_workflow("omni", {
                "name": "Research Workflow",
                "steps": [
                    {"type": "generate", "name": "Plan", "agent_id": "default_architect", "input_template": "{task}"},
                    {"type": "synergy_loop", "name": "Build", "builder_agent_id": agent["id"], "reviewer_agent_id": "default_reviewer", "max_iterations": 2},
                ],
            })
            workflow = workflow_result["workflow"]
            self.assertEqual(workflow["steps"][1]["architect_agent_id"], "default_architect")
            self.assertNotIn("reviewer_agent_id", workflow["steps"][1])
            self.assertIn(workflow["id"], [item["id"] for item in api.get_workflows("omni")])
            self.assertFalse(api.delete_workflow("omni", "default_workflow")["deleted"])
            self.assertTrue(api.delete_workflow("omni", workflow["id"])["deleted"])
            self.assertTrue(api.delete_agent("omni", agent["id"])["deleted"])

    def test_invoe_quick_deep_and_document_research_modes_queue(self):
        class FakeSearch:
            def current_date_line(self):
                return "Current date: test"

            def web_search(self, query, settings=None, limit=5):
                return [{"title": "Source", "url": "https://example.com", "content": f"snippet {query}"}]

            def read_url(self, url, max_chars=4000):
                return "source body"

        class FakeSlot:
            def generate_with_continuations(self, messages, **kwargs):
                yield "research answer"

            def status(self):
                return {"model_label": "fake", "context_size": 2048}

            def tokenizer(self):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            api.search = FakeSearch()
            api.engines.slot = lambda module_id, slot_name="default": FakeSlot()
            doc_path = os.path.join(tmp, "brief.txt")
            with open(doc_path, "w", encoding="utf-8") as handle:
                handle.write("document evidence")
            api.upload_paths("e", [doc_path], options={"sync": True})

            for mode in ("quick_summary", "deep_research", "document_research"):
                result = api.send_message("e", {"chat_id": "default", "text": f"topic {mode}", "mode": mode, "web": False})
                self.assertTrue(result["queued"])

            deadline = time.time() + 2
            while time.time() < deadline:
                messages = api.storage.ensure_chat("e", "default")["messages"]
                assistant_modes = [item.get("mode") for item in messages if item.get("role") == "assistant"]
                if all(mode in assistant_modes for mode in ("quick_summary", "deep_research", "document_research")):
                    break
                time.sleep(0.05)
            self.assertTrue(all(mode in assistant_modes for mode in ("quick_summary", "deep_research", "document_research")))

    def test_v_workspace_tools_are_sandboxed_and_functional(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            written = api._execute_opus_tool("write_file", {"path": "src/app.py", "content": "print('hello')\n"})
            self.assertTrue(written["success"])
            read = api._execute_opus_tool("read_file", {"path": "src/app.py"})
            self.assertIn("print('hello')", read["content"])
            replaced = api._execute_opus_tool("replace_in_file", {"path": "src/app.py", "old": "hello", "new": "Voelori"})
            self.assertEqual(replaced["replacements"], 1)
            unsafe = api._execute_opus_tool("write_file", {"path": os.path.join(tmp, "outside.py"), "content": "bad"})
            self.assertFalse(unsafe["success"])
            self.assertFalse(os.path.exists(os.path.join(tmp, "outside.py")))

    def test_v_combines_chat_uploads_and_workspace_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = VoeloriAPI(storage_root=tmp)
            chat = api.storage.ensure_chat("v", "default")
            chat["uploads"] = [
                {"id": "notes", "name": "notes.txt", "extracted_text": "merged upload text", "tokens": 4, "ok": True},
            ]
            api.storage.save_chat("v", chat)
            messages = api._build_messages("v", "default", "rewrite", {})
            joined = "\n".join(str(item.get("content", "")) for item in messages)
            self.assertIn("merged upload text", joined)
            self.assertIn("VoeNote workspace", messages[0]["content"])

    def test_tui_service_bootstrap_switch_upload_and_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = TuiService(storage_root=tmp)
            self.assertEqual(service.module_ids(), ["v", "omni", "e"])
            self.assertNotIn("link", service.module_ids())
            self.assertNotIn("role", service.module_ids())
            service.switch_module("e")
            self.assertEqual(service.active_module, "e")

            path = os.path.join(tmp, "doc.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("terminal upload text")
            result = service.upload_paths([path], "v")
            self.assertIn("terminal upload text", result["chat"]["uploads"][0]["extracted_text"])
            events = service.drain_events()
            self.assertTrue(any(event.get("event") == "upload_complete" for event in events))

    def test_tui_service_streaming_callbacks_append_and_finalize(self):
        class FakeSlot:
            stop_flag = False

            def generate_with_continuations(self, messages, **kwargs):
                yield "hello "
                yield "from tui"

            def generate(self, messages, **kwargs):
                yield "hello "
                yield "from tui"

            def status(self):
                return {"model_label": "fake", "context_size": 2048}

            def tokenizer(self):
                return None

        with tempfile.TemporaryDirectory() as tmp:
            service = TuiService(storage_root=tmp)
            fake = FakeSlot()
            service.api.engines.slot = lambda module_id, slot_name="default": fake
            result = service.send_message("hi", "v")
            self.assertTrue(result["queued"])
            deadline = time.time() + 2
            seen_complete = False
            while time.time() < deadline:
                events = service.drain_events()
                seen_complete = seen_complete or any(event.get("event") == "stream_complete" for event in events)
                if seen_complete:
                    break
                time.sleep(0.05)
            self.assertTrue(seen_complete)
            self.assertEqual(service.api.storage.ensure_chat("v", "default")["messages"][-1]["content"], "hello from tui")

    def test_stop_generation_sets_active_slot_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = TuiService(storage_root=tmp)
            slot = service.api.engines.slot("v", "default")
            self.assertFalse(slot.stop_flag)
            service.switch_module("v")
            service.stop_generation()
            self.assertTrue(slot.stop_flag)

    def test_phase8_inline_stop_tokens_are_exact(self):
        self.assertEqual(
            UNIVERSAL_STOP_SEQUENCES,
            [
                "\nUSER:", "\nUser:", "\nHuman:", "\nQuestion:", "\n### User",
                "USER:", "User:", "Human:", "Question:", "### User",
                "<|im_start|>user", "<|user|>",
            ],
        )


if __name__ == "__main__":
    unittest.main()
