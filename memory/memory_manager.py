import json
import re
from datetime import datetime
from threading import Lock
from pathlib import Path
import sys


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR         = get_base_dir()
MEMORY_PATH      = BASE_DIR / "memory" / "long_term.json"
_lock            = Lock()
MAX_VALUE_LENGTH = 380
MEMORY_MAX_CHARS = 3800


def _empty_memory() -> dict:
    return {
        "identity":      {},
        "preferences":   {},
        "projects":      {},
        "relationships": {},
        "wishes":        {},
        "notes":         {},
        "routines":      {}
    }


def load_memory() -> dict:
    if not MEMORY_PATH.exists():
        return _empty_memory()

    with _lock:
        try:
            data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                base = _empty_memory()
                for key in base:
                    if key not in data:
                        data[key] = {}
                return data
            return _empty_memory()
        except Exception as e:
            print(f"[Memory] ⚠️ Load error: {e}")
            return _empty_memory()


def _all_entries(memory: dict) -> list[tuple]:
    entries = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append((cat, key, entry))
    return entries


def _trim_to_limit(memory: dict) -> dict:
    serialized = json.dumps(memory, ensure_ascii=False)
    if len(serialized) <= MEMORY_MAX_CHARS:
        return memory

    entries = _all_entries(memory)
    entries.sort(key=lambda t: t[2].get("updated", "0000-00-00"))

    for cat, key, _ in entries:
        if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
            break
        del memory[cat][key]
        print(f"[Memory] 🗑️  Trimmed {cat}/{key} (limit: {MEMORY_MAX_CHARS} chars)")

    return memory


def save_memory(memory: dict) -> None:
    if not isinstance(memory, dict):
        return

    memory = _trim_to_limit(memory)

    MEMORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        MEMORY_PATH.write_text(
            json.dumps(memory, indent=2, ensure_ascii=False),
            encoding="utf-8"
        )


def _truncate_value(val: str) -> str:
    if isinstance(val, str) and len(val) > MAX_VALUE_LENGTH:
        return val[:MAX_VALUE_LENGTH].rstrip() + "…"
    return val


def _norm_value(v) -> str:
    """Normalized form for duplicate detection: case-, punctuation- and
    spacing-insensitive ('+216 95 213 640' == '+21695213640')."""
    return re.sub(r"[\W_]+", "", str(v).lower())


def _all_values(memory: dict) -> set:
    vals = set()
    for cat in memory.values():
        if not isinstance(cat, dict):
            continue
        for entry in cat.values():
            v = entry.get("value") if isinstance(entry, dict) else entry
            if v:
                vals.add(_norm_value(v))
    return vals


def _recursive_update(target: dict, updates: dict, seen_values: set) -> bool:
    changed = False
    for key, value in updates.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue

        if isinstance(value, dict) and "value" not in value:
            if key not in target or not isinstance(target[key], dict):
                target[key] = {}
                changed = True
            if _recursive_update(target[key], value, seen_values):
                changed = True
        else:
            if isinstance(value, dict) and "value" in value:
                new_val = _truncate_value(str(value["value"]))
            else:
                new_val = _truncate_value(str(value))

            # same fact already stored under ANOTHER key (any category) →
            # skip instead of creating a duplicate entry
            if key not in target and _norm_value(new_val) in seen_values:
                print(f"[Memory] ⏭ duplicate value, skipped: {key} = {new_val[:50]}")
                continue

            entry    = {"value": new_val, "updated": datetime.now().strftime("%Y-%m-%d")}
            existing = target.get(key, {})
            if not isinstance(existing, dict) or existing.get("value") != new_val:
                target[key] = entry
                seen_values.add(_norm_value(new_val))
                changed = True

    return changed


def update_memory(memory_update: dict) -> dict:
    if not isinstance(memory_update, dict) or not memory_update:
        return load_memory()

    memory = load_memory()
    if _recursive_update(memory, memory_update, _all_values(memory)):
        save_memory(memory)
        print(f"[Memory] 💾 Saved: {list(memory_update.keys())}")
    return memory


# Local pre-filter — NO API call. The old version asked an LLM "is this
# worth remembering?" after every utterance, which burned the entire
# OpenRouter free-tier daily quota (~50 req/day) in minutes of chatting.
# Only utterances matching these hints go on to the real extraction call.
_MEMORY_HINTS = [
    # identity
    "my name", "i am ", "i'm ", "call me", "i live", "i work", "my job",
    "my birthday", "i was born", "years old", "my school", "i study",
    # preferences
    "i like", "i love", "i hate", "i prefer", "favorite", "favourite",
    "my hobby",
    # relationships
    "my friend", "my brother", "my sister", "my mother", "my father",
    "my mom", "my dad", "my wife", "my husband", "my girlfriend",
    "my boyfriend", "my family", "my son", "my daughter", "my colleague",
    # projects / wishes
    "my project", "i'm building", "i am building", "we are building",
    "my company", "my startup", "i want to", "i plan", "i will buy",
    "i dream", "my goal",
    # explicit remember requests
    "remember that", "remember this", "don't forget", "note that",
    "from now on", "every time", "when i say",
    # french
    "je m'appelle", "j'habite", "je travaille", "j'aime", "je déteste",
    "mon ami", "ma famille", "mon projet", "je veux", "souviens-toi",
    "rappelle-toi", "mon frère", "ma sœur",
    # arabic
    "اسمي", "أحب", "أكره", "صديقي", "عائلتي", "أخي", "أختي",
    "مشروعي", "أريد", "تذكر", "لا تنسى",
]


def should_extract_memory(user_text: str, jarvis_text: str, api_key: str = "") -> bool:
    t = f" {(user_text or '').lower()} "
    return any(hint in t for hint in _MEMORY_HINTS)


# Values small models have fabricated before (copied from old prompt
# examples / stereotype form-filling). Any extracted entry matching one of
# these, or a placeholder-looking value, is rejected.
_HALLUCINATION_VALUES = {
    "ali", "blue", "close friend", "classmate", "usually active late at night",
    "wants an acoustic guitar", "shawarma", "the matrix", "call of duty",
    "football", "the alchemist", "eminem", "egypt",
    "coding, gaming, listening to music", "technology, ai, programming",
    "slow internet, crowded places", "wants to buy a new gaming laptop",
    "plans to visit dubai next year", "wants to learn spanish",
    "drinks coffee while coding", "sleeps 6 hours on weekdays",
}


def _drop_hallucinations(data: dict, conversation: str) -> dict:
    """Reject entries that look invented rather than extracted."""
    if not isinstance(data, dict):
        return {}
    out = {}
    for cat, entries in data.items():
        if not isinstance(entries, dict):
            continue
        kept = {}
        for key, entry in entries.items():
            val = entry.get("value") if isinstance(entry, dict) else entry
            if not val or not isinstance(val, str):
                continue
            v = val.strip()
            if v.lower() in _HALLUCINATION_VALUES:
                print(f"[Memory] 🚫 dropped known-fabricated value: {cat}/{key} = {v}")
                continue
            if v.startswith("<") or "placeholder" in v.lower():
                continue
            kept[key] = entry
        if kept:
            out[cat] = kept
    return out


def extract_memory(user_text: str, jarvis_text: str, api_key: str = "") -> dict:
    try:
        from or_client import client

        combined = f"User: {user_text[:600]}\nJarvis: {jarvis_text[:300]}"

        raw = client.chat(
            f"Extract personal facts the user EXPLICITLY STATED in this "
            f"conversation. Any language.\n"
            f"Return ONLY valid JSON. Use {{}} if nothing was stated.\n\n"
            f"Categories (use only the ones the conversation actually "
            f"contains facts for):\n"
            f"  identity      → name, age, birthday, city, job, school, language\n"
            f"  preferences   → things the user SAID they like/prefer (hobbies, favorites, dislikes)\n"
            f"  projects      → projects/work the user described\n"
            f"  relationships → people the user mentioned\n"
            f"  wishes        → future plans the user stated\n"
            f"  notes         → other stated facts (habits, schedule)\n\n"
            f"STRICT RULES — violating any of these corrupts the user's memory:\n"
            f"- ONLY facts literally present in the conversation text below.\n"
            f"- NEVER invent, guess, or complete a category that was not mentioned.\n"
            f"- An empty {{}} is a GOOD answer when the conversation has no personal facts.\n"
            f"- Skip: weather, reminders, search results, one-time commands.\n"
            f"- Use concise English values regardless of conversation language.\n\n"
            f"Output shape (placeholders only — NEVER copy them):\n"
            f'{{"<category>":{{"<short_key>":{{"value":"<fact from the conversation>"}}}}}}\n\n'
            f"Conversation:\n{combined}\n\nJSON:",
            system="Return ONLY valid JSON. No markdown, no explanation, no extra text.",
            max_tokens=1024,
            temperature=0.1,
        )

        clean = raw.strip()
        clean = re.sub(r"```(?:json)?", "", clean).strip().rstrip("`").strip()

        if not clean or clean == "{}":
            return {}

        data = json.loads(clean)
        return _drop_hallucinations(data, combined)

    except json.JSONDecodeError:
        return {}
    except Exception as e:
        if "429" not in str(e):
            print(f"[Memory] ⚠️ Extract failed: {e}")
        return {}


def format_memory_for_prompt(memory: dict | None) -> str:
    if not memory:
        return ""

    lines = []

    identity  = memory.get("identity", {})
    id_fields = ["name", "age", "birthday", "city", "job", "language", "school", "nationality"]
    for field in id_fields:
        entry = identity.get(field)
        if entry:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"{field.title()}: {val}")
    for key, entry in identity.items():
        if key in id_fields:
            continue
        val = entry.get("value") if isinstance(entry, dict) else entry
        if val:
            lines.append(f"{key.replace('_', ' ').title()}: {val}")

    prefs = memory.get("preferences", {})
    if prefs:
        lines.append("")
        lines.append("Preferences:")
        for key, entry in list(prefs.items())[:15]:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"  - {key.replace('_', ' ').title()}: {val}")

    projects = memory.get("projects", {})
    if projects:
        lines.append("")
        lines.append("Active Projects / Goals:")
        for key, entry in list(projects.items())[:8]:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"  - {key.replace('_', ' ').title()}: {val}")

    rels = memory.get("relationships", {})
    if rels:
        lines.append("")
        lines.append("People in their life:")
        for key, entry in list(rels.items())[:10]:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"  - {key.replace('_', ' ').title()}: {val}")

    wishes = memory.get("wishes", {})
    if wishes:
        lines.append("")
        lines.append("Wishes / Plans / Wants:")
        for key, entry in list(wishes.items())[:8]:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"  - {key.replace('_', ' ').title()}: {val}")

    notes = memory.get("notes", {})
    if notes:
        lines.append("")
        lines.append("Other notes:")
        for key, entry in list(notes.items())[:8]:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"  - {key}: {val}")

    routines = memory.get("routines", {})
    if routines:
        lines.append("")
        lines.append("SAVED COMMANDS — when the user says the trigger phrase (any wording "
                     "close to it, any language), execute the saved actions IMMEDIATELY "
                     "with your tools, without asking for confirmation:")
        for key, entry in list(routines.items())[:15]:
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"  - \"{key.replace('_', ' ')}\" → {val}")

    if not lines:
        return ""

    header = "[WHAT YOU KNOW ABOUT THIS PERSON — use naturally, never recite like a list]\n"
    result = header + "\n".join(lines)
    if len(result) > 3200:
        result = result[:3197] + "…"

    return result + "\n"


def remember(key: str, value: str, category: str = "notes") -> str:
    valid = {"identity", "preferences", "projects", "relationships", "wishes", "notes", "routines"}
    if category not in valid:
        category = "notes"
    update_memory({category: {key: {"value": value}}})
    return f"Remembered: {category}/{key} = {value}"


def forget(key: str, category: str = "notes") -> str:
    memory = load_memory()
    cat    = memory.get(category, {})
    if key in cat:
        del cat[key]
        memory[category] = cat
        save_memory(memory)
        return f"Forgotten: {category}/{key}"
    return f"Not found: {category}/{key}"

forget_memory = forget