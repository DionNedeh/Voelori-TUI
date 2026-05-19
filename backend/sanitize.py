import re


def detect_model_family(model_path):
    name = (model_path or "").lower()
    if "gpt-oss" in name:
        return "gpt-oss"
    if "nemotron" in name:
        return "nemotron"
    if "qwen" in name:
        return "qwen"
    if "gemma" in name:
        return "gemma"
    return "generic"


def strip_control_markers(text):
    if not text:
        return text
    cleaned = text
    patterns = [
        r"(?is)<\|start\|>assistant",
        r"(?is)<\|channel\|>final(?: [^<|]+)?<\|message\|>",
        r"(?is)<\|channel\|>commentary(?: [^<|]+)?<\|message\|>",
        r"(?is)<\|message\|>",
        r"(?is)<\|return\|>",
        r"(?is)<\|end\|>",
        r"(?is)</final>",
        r"(?is)<div[^>]*class=['\"]thinking-process['\"][^>]*>",
        r"(?is)</div>",
    ]
    for pattern in patterns:
        cleaned = re.sub(pattern, "", cleaned)
    return cleaned


def extract_from_final_cues(text):
    if not text:
        return text
    cue_patterns = [
        r"(?is)(?:thus\s+)?final answer\s*:\s*",
        r"(?is)final response\s*:\s*",
        r"(?is)provide final response\s*:\s*",
        r"(?is)plain text\s*:\s*",
        r"(?is)now respond\.\s*",
    ]
    last_match = None
    for pattern in cue_patterns:
        for match in re.finditer(pattern, text):
            last_match = match
    if last_match is None:
        return text
    suffix = text[last_match.end():].strip()
    lines = [line.strip() for line in suffix.splitlines() if line.strip()]
    if not lines:
        return text
    first_line = re.sub(r"^[\[{('\"]+", "", lines[0])
    first_line = re.sub(r"[\]})'\" ]+$", "", first_line)
    return first_line or text


def sanitize_hidden_output(text):
    """Best-effort cleanup for hidden reasoning across common local model formats."""
    if not text:
        return text

    cleaned = str(text)
    cleaned = re.sub(r"(?is)<think>.*?</think>", "", cleaned)

    lower = cleaned.lower()
    closing_tag = "</think>"
    if closing_tag in lower:
        idx = lower.rfind(closing_tag)
        cleaned = cleaned[idx + len(closing_tag):]

    cleaned = re.sub(r"(?is)<div[^>]*class=['\"]thinking-process['\"][^>]*>.*?</div>", "", cleaned)
    cleaned = re.sub(r"(?is)<think>.*", "", cleaned)
    cleaned = re.sub(r"(?is)<div[^>]*class=['\"]thinking-process['\"][^>]*>.*", "", cleaned)

    final_markers = [
        "<|start|>assistant<|channel|>final<|message|>",
        "<|start|>assistant<|channel|>final json<|message|>",
        "<|channel|>final<|message|>",
        "<|channel|>final json<|message|>",
    ]
    lower = cleaned.lower()
    final_idx = -1
    final_len = 0
    for marker in final_markers:
        idx = lower.rfind(marker.lower())
        if idx > final_idx:
            final_idx = idx
            final_len = len(marker)
    if final_idx != -1:
        cleaned = cleaned[final_idx + final_len:]
    else:
        cleaned = re.sub(r"(?is)<\|channel\|>analysis<\|message\|>.*?(?:<\|end\|>|$)", "", cleaned)

    cleaned = re.sub(r"(?is)<\|channel\|>analysis<\|message\|>.*?(?:<\|end\|>|$)", "", cleaned)
    cleaned = re.sub(r"(?is)<\|channel\|>commentary(?: [^<|]+)?<\|message\|>.*?(?:<\|end\|>|$)", "", cleaned)
    cleaned = strip_control_markers(cleaned)
    cleaned = extract_from_final_cues(cleaned)
    cleaned = strip_control_markers(cleaned)
    return cleaned.strip()


def binary_decision_prefix(text):
    cleaned = sanitize_hidden_output(text or "").strip()
    
    # 1. Check for explicit <verdict> tag
    verdict_match = re.search(r"<verdict>\s*([01])\s*</verdict>", cleaned, re.IGNORECASE)
    if verdict_match:
        marker = verdict_match.group(1)
        rest = cleaned[verdict_match.end():].strip()
        return marker, rest

    # 2. Check if it starts directly with 0 or 1 (avoiding "1.")
    if cleaned.startswith("0"):
        return "0", cleaned[1:].strip()
    if cleaned.startswith("1") and not cleaned.startswith("1."):
        return "1", cleaned[1:].strip()

    # 3. Check for standalone 0 or 1 at the beginning of a line (avoiding numbered lists)
    match = re.search(r"(?m)^\s*([01])(?!\.)\b", cleaned)
    if match:
        marker = match.group(1)
        rest = cleaned[match.end():].strip()
        return marker, rest

    # 4. Check if '0' or '1' is sitting alone at the very end of the text
    end_match = re.search(r"\b([01])\s*$", cleaned)
    if end_match:
        marker = end_match.group(1)
        rest = cleaned[:end_match.start()].strip()
        return marker, rest

    # 5. Last resort fallback (only if not a numbered list item)
    fallback = re.search(r"\b([01])(?!\.)\b", cleaned[:120])
    if fallback:
        marker = fallback.group(1)
        rest = cleaned[fallback.end():].strip()
        return marker, rest

    return None, cleaned


class StreamingSanitizer:
    """Incremental best-effort sanitizer that keeps output streaming responsive."""

    def __init__(self, tail_size=96):
        self.tail_size = max(32, int(tail_size or 96))
        self.buffer = ""
        self.in_think = False
        self.in_tool_call = False
        self.should_stop = False

    def process(self, text):
        if not text:
            return ""
        self.buffer += str(text)
        if self._hold_or_strip_initial_link_prompt():
            return ""
        if len(self.buffer) <= self.tail_size:
            return ""
        segment = self.buffer[:-self.tail_size]
        self.buffer = self.buffer[-self.tail_size:]
        return self._clean_segment(segment)

    def flush(self):
        self._hold_or_strip_initial_link_prompt(flush=True)
        segment = self.buffer
        self.buffer = ""
        return self._clean_segment(segment)

    def _hold_or_strip_initial_link_prompt(self, flush=False):
        stripped = self.buffer.lstrip()
        for prefix in ("add_text:", "image:", "add_image:"):
            if stripped.lower().startswith(prefix):
                stripped = stripped[len(prefix):].lstrip()
                break
        leading_len = len(self.buffer) - len(stripped)
        lower = stripped.lower()
        if not lower.startswith("you are link, a warm, witty"):
            return False
        markers = ("do not invent tool results.", "output the tool call and nothing else.", "stop immediately.")
        hits = [(lower.find(marker), marker) for marker in markers if lower.find(marker) != -1]
        if hits:
            end_idx, marker = max(hits, key=lambda item: item[0])
            self.buffer = stripped[end_idx + len(marker):]
            return False
        if flush or len(self.buffer) > 8000:
            first_break = stripped.find("\n")
            if first_break != -1:
                self.buffer = stripped[first_break:].strip()
            else:
                self.buffer = ""
            return False
        self.buffer = self.buffer[leading_len:]
        return True

    def _clean_segment(self, segment):
        output = []
        remaining = segment or ""
        while remaining:
            lower = remaining.lower()
            if self.in_tool_call:
                end = lower.find("</tool_call>")
                if end == -1:
                    return "".join(output)
                remaining = remaining[end + len("</tool_call>"):]
                self.in_tool_call = False
                continue

            if self.in_think:
                end = lower.find("</think>")
                if end == -1:
                    return "".join(output)
                remaining = remaining[end + len("</think>"):]
                self.in_think = False
                continue

            think_start = lower.find("<think")
            tool_start = lower.find("<tool_call")
            starts = [idx for idx in (think_start, tool_start) if idx != -1]
            start = min(starts) if starts else -1
            if start == -1:
                output.append(self._clean_visible(remaining))
                break

            before = remaining[:start]
            if before:
                output.append(self._clean_visible(before))
            after = remaining[start:]
            if lower[start:].startswith("<tool_call"):
                end = after.lower().find("</tool_call>")
                if end == -1:
                    self.in_tool_call = True
                    break
                remaining = after[end + len("</tool_call>"):]
                continue
            close_open = after.find(">")
            if close_open == -1:
                self.in_think = True
                break
            after_lower = after.lower()
            end = after_lower.find("</think>", close_open + 1)
            if end == -1:
                self.in_think = True
                break
            remaining = after[end + len("</think>"):]
        return "".join(part for part in output if part)

    def _clean_visible(self, segment):
        if not segment:
            return ""
        prompt_idx = segment.lower().find("you are link, a warm, witty")
        if prompt_idx == 0:
            lower_segment = segment.lower()
            markers = ("output the tool call and nothing else.", "stop immediately.")
            hits = [(lower_segment.find(marker), marker) for marker in markers if lower_segment.find(marker) != -1]
            end_idx, end_marker = max(hits, default=(-1, "stop immediately."), key=lambda item: item[0])
            if end_idx != -1:
                segment = segment[end_idx + len(end_marker):]
            else:
                return ""
        speaker_split = re.split(
            r"(?im)(?:^|\n|\s)\s*(?:USER|User|Human|Question|Q|### User|<\|user\|>)\b\s*[:\-]",
            segment,
            maxsplit=1,
        )
        if len(speaker_split) > 1:
            self.should_stop = True
            segment = speaker_split[0]
        lower = segment.lower()
        markers = (
            "<|channel|>",
            "<|start|>",
            "<|message|>",
            "<|end|>",
            "thinking-process",
        )
        if any(marker in lower for marker in markers):
            return sanitize_hidden_output(segment)
        return segment
