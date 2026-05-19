import hashlib
import threading
import time
from collections import OrderedDict


class ContextTracker:
    def __init__(self, max_entries=500):
        self.max_entries = max(1, int(max_entries or 500))
        self._cache = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _hash(text):
        return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()

    @staticmethod
    def heuristic_tokens(text):
        if not text:
            return 0
        return max(1, len(text) // 4)

    def estimate_text(self, text, tokenizer=None, exact=False):
        key = self._hash(text)
        with self._lock:
            cached = self._cache.get(key)
            if cached:
                self._cache.move_to_end(key)
        if cached and (cached.get("exact") or not exact):
            return dict(cached)

        result = {
            "tokens": self.heuristic_tokens(text),
            "exact": False,
            "hash": key,
            "updated_at": time.time(),
        }

        if exact and tokenizer is not None:
            try:
                result["tokens"] = len(tokenizer((text or "").encode("utf-8"), add_bos=False, special=True))
                result["exact"] = True
            except TypeError:
                try:
                    result["tokens"] = len(tokenizer((text or "").encode("utf-8")))
                    result["exact"] = True
                except Exception:
                    pass
            except Exception:
                pass

        with self._lock:
            self._cache[key] = dict(result)
            self._cache.move_to_end(key)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)
        return result

    def estimate_messages(self, messages, uploads=None, context_size=0, tokenizer=None, exact=False):
        prompt_text = "\n".join(f"{m.get('role', 'user')}: {m.get('content', '')}" for m in messages or [])
        upload_text = "\n".join(item.get("extracted_text", "") for item in uploads or [])
        prompt = self.estimate_text(prompt_text, tokenizer=tokenizer, exact=exact)
        upload = self.estimate_text(upload_text, tokenizer=tokenizer, exact=exact)
        total = prompt["tokens"] + upload["tokens"]
        pct = (total / int(context_size) * 100.0) if context_size else 0.0
        return {
            "conversation_tokens": prompt["tokens"],
            "upload_tokens": upload["tokens"],
            "prompt_tokens": total,
            "completion_tokens": 0,
            "total_tokens": total,
            "context_size": int(context_size or 0),
            "context_percent": round(pct, 1),
            "exact": prompt["exact"] and upload["exact"],
        }
