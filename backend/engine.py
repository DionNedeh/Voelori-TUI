import gc
import os
import subprocess
import threading
import traceback

from .sanitize import StreamingSanitizer, detect_model_family, sanitize_hidden_output

try:
    from llama_cpp import Llama
except Exception:
    Llama = None


UNIVERSAL_STOP_SEQUENCES = [
    "\nUSER:", "\nUser:", "\nHuman:", "\nQuestion:", "\n### User",
    "USER:", "User:", "Human:", "Question:", "### User",
    "<|im_start|>user", "<|user|>"
]


class EngineSlot:
    def __init__(self, key):
        self.key = key
        self.model = None
        self.model_path = ""
        self.model_label = ""
        self.context_size = 0
        self.temperature = 0.7
        self.thinking = False
        self.chat_format = ""
        self.clip_model_path = ""
        self.gpu_layers = 0
        self.gpu_safety_note = ""
        self.model_family = "generic"
        self.stop_flag = False
        self.is_generating = False
        self._lock = threading.Lock()

    def load(self, config):
        if Llama is None:
            return {"success": False, "error": "llama-cpp-python is not installed."}
        path = (config or {}).get("model_path") or (config or {}).get("path") or ""
        if not path:
            return {"success": False, "error": "Select a GGUF model before loading."}
        n_ctx = int((config or {}).get("n_ctx") or 8192)
        n_gpu = int((config or {}).get("n_gpu") if (config or {}).get("n_gpu") not in (None, "") else -1)
        temp = float((config or {}).get("temperature") or 0.7)
        thinking = bool((config or {}).get("thinking", False))
        chat_format = ((config or {}).get("chat_format") or "").strip()
        clip_model_path = ((config or {}).get("clip_model_path") or (config or {}).get("mmproj_path") or "").strip()
        try:
            self.unload()
            # Respect the requested n_gpu value (allow -1 for full auto-offload)
            llama_kwargs = {
                "model_path": path,
                "n_ctx": n_ctx,
                "n_gpu_layers": n_gpu,
                "flash_attn": True,
                "n_batch": 1024,
                "verbose": False,
            }
            if chat_format:
                llama_kwargs["chat_format"] = chat_format
            if clip_model_path:
                try:
                    from llama_cpp.llama_chat_format import Llava15ChatHandler
                except Exception as exc:
                    return {"success": False, "error": f"Vision adapter support is unavailable: {exc}"}
                llama_kwargs["chat_handler"] = Llava15ChatHandler(clip_model_path=clip_model_path)
            try:
                self.model = Llama(**llama_kwargs)
            except TypeError as exc:
                if "flash_attn" in str(exc) or "n_batch" in str(exc):
                    llama_kwargs.pop("flash_attn", None)
                    llama_kwargs.pop("n_batch", None)
                    self.model = Llama(**llama_kwargs)
                else:
                    raise
            self.model_path = path
            self.model_label = path.replace("\\", "/").split("/")[-1].replace(".gguf", "")
            self.context_size = n_ctx
            self.temperature = temp
            self.thinking = thinking
            self.chat_format = chat_format
            self.clip_model_path = clip_model_path
            self.gpu_layers = n_gpu
            self.gpu_safety_note = "GPU auto-offload enabled."
            self.model_family = detect_model_family(path)
            return {"success": True, "label": self.model_label, "context_size": self.context_size}
        except MemoryError:
            self.unload()
            return {"success": False, "error": "Out of memory. Try reducing context window or GPU layers."}
        except Exception as exc:
            traceback.print_exc()
            return {"success": False, "error": str(exc)}

    def unload(self):
        self.stop_flag = True
        if self.model is not None:
            with self._lock:
                del self.model
                self.model = None
        self.chat_format = ""
        self.clip_model_path = ""
        self.gpu_layers = 0
        self.gpu_safety_note = ""
        gc.collect()
        self.stop_flag = False
        return True

    def status(self):
        return {
            "loaded": self.model is not None,
            "model_path": self.model_path,
            "model_label": self.model_label,
            "context_size": self.context_size,
            "temperature": self.temperature,
            "thinking": self.thinking,
            "chat_format": self.chat_format,
            "clip_model_path": self.clip_model_path,
            "gpu_layers": self.gpu_layers,
            "gpu_safety_note": self.gpu_safety_note,
            "is_generating": self.is_generating,
        }

    def set_thinking(self, enabled):
        self.thinking = bool(enabled)
        return self.status()

    def tokenizer(self):
        if self.model is not None and hasattr(self.model, "tokenize"):
            return self.model.tokenize
        return None

    def generate(self, messages, max_tokens=1024, temperature=None, thinking=None, sanitize=True):
        if self.model is None:
            yield "Error: Engine is offline. Load a GGUF model first."
            return
        self.stop_flag = False
        self.is_generating = True
        temp = self.temperature if temperature is None else float(temperature)
        allow_thinking = self.thinking if thinking is None else bool(thinking)
        raw = ""
        try:
            kwargs = {
                "messages": messages,
                "stream": True,
                "max_tokens": int(max_tokens),
                "temperature": temp,
                "top_p": 0.95 if allow_thinking else 0.8,
                "top_k": 20,
                "presence_penalty": 0.0,
                "repeat_penalty": 1.1,
                "stop": UNIVERSAL_STOP_SEQUENCES,
            }
            with self._lock:
                stream = self.model.create_chat_completion(**kwargs)
                if sanitize or not allow_thinking:
                    stream_sanitizer = StreamingSanitizer()
                    for chunk in stream:
                        if self.stop_flag:
                            raw += "\n\n[Generation stopped]"
                            break
                        text = self._extract_chunk_text(chunk)
                        if text:
                            raw += text
                            cleaned = stream_sanitizer.process(text)
                            if cleaned:
                                yield cleaned
                            if stream_sanitizer.should_stop:
                                self.stop_flag = True
                                break
                    cleaned = stream_sanitizer.flush()
                    if cleaned:
                        yield cleaned
                else:
                    for chunk in stream:
                        if self.stop_flag:
                            yield "\n\n[Generation stopped]"
                            break
                        text = self._extract_chunk_text(chunk)
                        if text:
                            yield text
        except Exception as exc:
            traceback.print_exc()
            yield f"\n[Generation Error: {exc}]"
        finally:
            self.is_generating = False
            self.stop_flag = False

    def generate_with_continuations(
        self,
        messages,
        max_tokens=1024,
        temperature=None,
        thinking=None,
        sanitize=True,
        max_continuations=0,
        continuation_prompt="Please continue exactly where you left off.",
    ):
        if self.model is None:
            yield "Error: Engine is offline. Load a GGUF model first."
            return

        working_messages = list(messages or [])
        continuation_count = 0
        self.stop_flag = False
        self.is_generating = True
        temp = self.temperature if temperature is None else float(temperature)
        allow_thinking = self.thinking if thinking is None else bool(thinking)
        try:
            while True:
                current_raw = ""
                finish_reason = None
                kwargs = {
                    "messages": working_messages,
                    "stream": True,
                    "max_tokens": int(max_tokens),
                    "temperature": temp,
                    "top_p": 0.95 if allow_thinking else 0.8,
                    "top_k": 20,
                    "presence_penalty": 0.0,
                    "repeat_penalty": 1.1,
                    "stop": UNIVERSAL_STOP_SEQUENCES,
                }
                stream_sanitizer = StreamingSanitizer()
                with self._lock:
                    stream = self.model.create_chat_completion(**kwargs)
                    for chunk in stream:
                        if self.stop_flag:
                            current_raw += "\n\n[SYSTEM: Generation Stopped.]\n"
                            break
                        if isinstance(chunk, dict):
                            choices = chunk.get("choices") or []
                            if choices and choices[0].get("finish_reason"):
                                finish_reason = choices[0].get("finish_reason")
                        text = self._extract_chunk_text(chunk)
                        if text:
                            current_raw += text
                            if not sanitize and allow_thinking:
                                yield text
                            elif sanitize or not allow_thinking:
                                cleaned = stream_sanitizer.process(text)
                                if cleaned:
                                    yield cleaned
                                if stream_sanitizer.should_stop:
                                    self.stop_flag = True
                                    break

                output = sanitize_hidden_output(current_raw) if sanitize or not allow_thinking else current_raw
                if sanitize or not allow_thinking:
                    cleaned = stream_sanitizer.flush()
                    if cleaned:
                        yield cleaned

                if self.stop_flag:
                    break
                if finish_reason != "length":
                    break
                if continuation_count >= int(max_continuations or 0):
                    yield "\n\n[SYSTEM: Auto-continue limit reached. Output may be incomplete; increase Auto-Continue Turns for longer workflows.]\n"
                    break
                continuation_count += 1
                notice = "\n\n[SYSTEM: Reached agent output limit. Continuing generation...]\n\n"
                yield notice
                working_messages.append({"role": "assistant", "content": output or current_raw})
                working_messages.append({"role": "user", "content": continuation_prompt})
        except Exception as exc:
            traceback.print_exc()
            yield f"\n[Generation Error: {exc}]"
        finally:
            self.is_generating = False
            self.stop_flag = False

    @staticmethod
    def _extract_chunk_text(chunk):
        if not isinstance(chunk, dict):
            return ""
        choices = chunk.get("choices")
        if not choices:
            return ""
        delta = choices[0].get("delta", {})
        return delta.get("content", "") if isinstance(delta, dict) else ""
    


class EngineManager:
    def __init__(self):
        self._slots = {}
        self._lock = threading.Lock()

    def key(self, scope, slot="default"):
        return f"{scope}:{slot or 'default'}"

    def slot(self, scope, slot="default"):
        key = self.key(scope, slot)
        with self._lock:
            if key not in self._slots:
                self._slots[key] = EngineSlot(key)
            return self._slots[key]

    def load(self, scope, slot, config):
        return self.slot(scope, slot).load(config or {})

    def unload(self, scope, slot="default"):
        return self.slot(scope, slot).unload()

    def stop(self, scope, slot="default"):
        self.slot(scope, slot).stop_flag = True
        return True

    def set_thinking(self, scope, slot="default", enabled=False):
        return self.slot(scope, slot).set_thinking(enabled)

    def statuses(self):
        with self._lock:
            return {key: slot.status() for key, slot in self._slots.items()}
