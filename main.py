# ── macOS GUI-launch arch fix (must run before any action import) ──
# When Jarvis is launched from a .app (LaunchServices) instead of a terminal,
# `uname -p` reports "i386" on Apple Silicon, so platform.processor() returns
# "i386". rubicon-objc (pulled in by pyautogui → mouseinfo) then binds the
# x86-only objc_msgSendSuper_stret symbol and crashes on arm64. platform.machine()
# stays correct ("arm64"), so pin processor() to the real arch up front.
import platform as _platform
if _platform.system() == "Darwin":
    _mach = _platform.machine()
    if _mach == "arm64":
        _platform.processor = lambda: "arm"
    elif _mach in ("x86_64", "i386"):
        _platform.processor = (lambda _v=_mach: _v)

import asyncio
import collections
import threading
import json
import sys
import time
import traceback
from pathlib import Path

import sounddevice as sd
import numpy as np
from google import genai
from google.genai import types
from ui import JarvisUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    should_extract_memory, extract_memory
)

from actions.file_processor import file_processor
from actions.flight_finder     import flight_finder
from actions.open_app          import open_app
from actions.weather_report    import weather_action
from actions.send_message      import send_message
from actions.reminder          import reminder
from actions.computer_settings import computer_settings
from actions.window_control    import window_control
from actions.video_generator   import generate_video
from actions.screen_processor  import screen_process
from actions.youtube_video     import youtube_video
from actions.desktop           import desktop_control
from actions.browser_control   import browser_control
from actions.file_controller   import file_controller
from actions.code_helper       import code_helper
from actions.dev_agent         import dev_agent
from actions.web_search        import web_search as web_search_action
from actions.computer_control  import computer_control
from actions.game_updater      import game_updater
from actions.explain_file      import explain_file
from actions.send_email        import send_email
from actions.call_me           import call_me


def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
# Live models in preference order. If a model keeps killing sessions
# instantly (like gemini-3.8-live's server-side 1011 errors), JARVIS
# automatically rotates to the next one.
LIVE_MODELS = [
    "models/gemini-3.1-flash-live-preview",        # verified working 2026-10-05
    "models/gemini-2.5-flash-native-audio-latest", # verified working 2026-10-05
    "models/gemini-3.8-live",                      # broken server-side (1011) 2026-10-05
]
LIVE_MODEL          = LIVE_MODELS[0]
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )
    
_last_memory_input = ""

_CONNECTION_ERROR_NAMES = {
    "ConnectionClosed", "ConnectionClosedError", "ConnectionClosedOK",
    "APIError", "ServerError", "ClientError", "WebSocketException",
}

def _is_connection_error(exc: BaseException) -> bool:
    """Transient network / Gemini Live session drop — expected, auto-reconnected."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError, asyncio.CancelledError)):
        return True
    for cls in type(exc).__mro__:
        if cls.__name__ in _CONNECTION_ERROR_NAMES:
            return True
    return False

def _network_up() -> bool:
    """Fast offline check — DNS resolution fails immediately without a route."""
    import socket
    try:
        socket.getaddrinfo("generativelanguage.googleapis.com", 443)
        return True
    except OSError:
        return False


def _flatten_exceptions(exc: BaseException) -> list:
    """Unwrap (nested) ExceptionGroups into a flat list of leaf exceptions."""
    if isinstance(exc, BaseExceptionGroup):
        leaves = []
        for sub in exc.exceptions:
            leaves.extend(_flatten_exceptions(sub))
        return leaves
    return [exc]


def _update_memory_async(user_text: str, jarvis_text: str) -> None:
    global _last_memory_input

    user_text   = (user_text   or "").strip()
    jarvis_text = (jarvis_text or "").strip()

    if len(user_text) < 5 or user_text == _last_memory_input:
        return
    _last_memory_input = user_text

    try:
        api_key = _get_api_key()
        if not should_extract_memory(user_text, jarvis_text, api_key):
            return
        data = extract_memory(user_text, jarvis_text, api_key)
        if data:
            update_memory(data)
            print(f"[Memory] ✅ {list(data.keys())}")
    except Exception as e:
        if "429" not in str(e):
            print(f"[Memory] ⚠️ {e}")

TOOL_DECLARATIONS = [
    {
        "name": "open_app",
        "description": (
            "Opens any application or website on the computer. "
            "Use this whenever the user asks to open, launch, or start any app, "
            "website (e.g. 'open LinkedIn', 'open Facebook' — these open in the "
            "user's own browser), or program. "
            "Always call this tool — never just say you opened it."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Exact name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify')"
                }
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "window_control",
        "description": (
            "Switch focus between ALREADY-OPEN apps and windows. It NEVER launches "
            "anything — use open_app to launch. Use this when the user says "
            "'switch to Teams', 'go to / show / bring up the Teams window (or "
            "screen)', 'move to WhatsApp', 'show me Chrome'. When the user says "
            "'no, the OTHER one / the other account / the other window' because "
            "two windows of the same app are open (e.g. two Brave windows or "
            "profiles), call action 'next_window' (optionally with app_name) to "
            "flip to the other window, or 'raise_window' with target=<some text "
            "from that window's title> to jump to a specific one. 'list_windows' "
            "shows every open window and its title (use it to find the right "
            "target, or when unsure which window the user means)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "switch_to | next_window | raise_window | list_windows"},
                "app_name": {"type": "STRING", "description": "App to focus/switch (e.g. 'Teams', 'Brave', 'WhatsApp')"},
                "target":   {"type": "STRING", "description": "For raise_window: text contained in the target window's title (e.g. a profile/account/page name)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "generate_video",
        "description": (
            "Generate a short AI VIDEO from a text description using Google Veo. "
            "Use when the user asks to 'make/create/generate a video of …', 'make "
            "me a clip of …', 'animate …'. Write a vivid, detailed prompt yourself "
            "(scene, subject, action, camera, style, lighting). Takes 1-3 minutes "
            "and saves the mp4 to Downloads, then opens it. Tell the user it will "
            "take a minute before calling. (This spends the user's Google quota.)"
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "prompt":          {"type": "STRING", "description": "Detailed description of the video to generate"},
                "aspect_ratio":    {"type": "STRING", "description": "16:9 (default) or 9:16 for vertical"},
                "duration_seconds":{"type": "INTEGER", "description": "Clip length in seconds (optional)"},
                "negative_prompt": {"type": "STRING", "description": "What to avoid (optional)"},
            },
            "required": ["prompt"]
        }
    },
    {
        "name": "web_search",
        "description": "Searches the web for any information.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query":  {"type": "STRING", "description": "Search query"},
                "mode":   {"type": "STRING", "description": "search (default) or compare"},
                "items":  {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Items to compare"},
                "aspect": {"type": "STRING", "description": "price | specs | reviews"}
            },
            "required": ["query"]
        }
    },
    {
        "name": "call_me",
        "description": (
            "Rings the owner's phone through their private Telegram bot: "
            "sends loud repeated alert notifications plus a voice message "
            "that speaks the text aloud. Use when the user asks to be "
            "called, phoned, or alerted on their phone about something."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "message":  {"type": "STRING", "description": "What the voice should say on the call, max 250 characters"},
                "language": {"type": "STRING", "description": "Voice language: english, french, arabic, german, spanish, italian, turkish. Default english"},
                "repeat":   {"type": "NUMBER", "description": "How many times to repeat the message, 1-5. Default 2"}
            },
            "required": ["message"]
        }
    },
    {
        "name": "send_email",
        "description": (
            "Sends an email. Use when the user asks to email them something: "
            "a note, reminder, summary, search result, or any information. "
            "If no recipient is given, it goes to the owner's own address."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "subject": {"type": "STRING", "description": "Email subject line"},
                "body":    {"type": "STRING", "description": "Full email message text. Write it out completely."},
                "to":      {"type": "STRING", "description": "Optional recipient email address. Omit to send to the owner."}
            },
            "required": ["subject", "body"]
        }
    },
    {
        "name": "explain_file",
        "description": (
            "Writes an explanation, lesson, summary, or notes about any topic "
            "into a document file, saves it to the Desktop and opens it on screen. "
            "Use when the user asks to explain something in a file, write notes or "
            "a summary to a file, or create a document about a topic."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "topic":     {"type": "STRING", "description": "What to explain, including any details the user gave"},
                "file_name": {"type": "STRING", "description": "Optional file name without extension"},
                "format":    {"type": "STRING", "description": "txt (default), md, or html"},
                "detail":    {"type": "STRING", "description": "short or detailed (default: detailed)"},
                "language":  {"type": "STRING", "description": "Language to write in, e.g. English, French, Arabic. Default: language the user spoke"}
            },
            "required": ["topic"]
        }
    },
    {
        "name": "weather_report",
        "description": "Gives the weather report to user",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "city": {"type": "STRING", "description": "City name"}
            },
            "required": ["city"]
        }
    },
    {
        "name": "send_message",
        "description": (
            "Sends a text message via WhatsApp, Telegram, or other messaging "
            "platform. WhatsApp: finds the contact by NAME in the chat list "
            "automatically — never ask for a phone number up front. If the "
            "result says MULTIPLE MATCHES, show the option picker. Only if "
            "the result explicitly asks for a phone number, ask the user and "
            "retry with 'phone' filled (it is remembered afterwards)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":     {"type": "STRING", "description": "Recipient contact name"},
                "message_text": {"type": "STRING", "description": "The message to send"},
                "platform":     {"type": "STRING", "description": "Platform: WhatsApp, Telegram, etc."},
                "phone":        {"type": "STRING", "description": "Recipient phone number with country code (e.g. +216...). Only needed once per contact for WhatsApp."}
            },
            "required": ["receiver", "message_text", "platform"]
        }
    },
    {
        "name": "reminder",
        "description": (
            "Sets a timed reminder for a future time: at that moment it shows "
            "a notification on the computer AND rings the owner's phone. "
            "Use for 'remind me at/in X' and also 'call me in N minutes' or "
            "'call me at X time' — compute the exact date and time from the "
            "current time context."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date":    {"type": "STRING", "description": "Date in YYYY-MM-DD format"},
                "time":    {"type": "STRING", "description": "Time in HH:MM format (24h)"},
                "message": {"type": "STRING", "description": "Reminder message text"}
            },
            "required": ["date", "time", "message"]
        }
    },
    {
        "name": "youtube_video",
        "description": (
            "Opens a NEW YouTube video. Use ONLY when the user names new content "
            "to search and play. action 'search' returns the TOP 5 results to "
            "show in the option picker (use when the user wants to choose: "
            "'give me options', 'search youtube for X'); action 'play_url' "
            "plays a chosen result's url. NEVER use this to pause/resume media "
            "already open — that is computer_settings 'play_pause'. "
            "Also: summarizing a video's content, video info, trending videos."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play | search | play_url | summarize | get_info | trending (default: play)"},
                "query":  {"type": "STRING", "description": "Search query for play action"},
                "save":   {"type": "BOOLEAN", "description": "Save summary to Notepad (summarize only)"},
                "region": {"type": "STRING", "description": "Country code for trending e.g. TR, US"},
                "url":    {"type": "STRING", "description": "Video URL for get_info action"},
            },
            "required": []
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures and analyzes the screen or webcam image. "
            "MUST be called when user asks what is on screen, what you see, "
            "analyze my screen, look at camera, etc. "
            "You have NO visual ability without this tool. "
            "After calling this tool, stay SILENT — the vision module speaks directly."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "computer_settings",
        "description": (
            "Controls the computer: volume, brightness, window management, keyboard shortcuts, "
            "typing text on screen, closing apps, fullscreen, dark mode, WiFi, restart, shutdown, "
            "scrolling, tab management, zoom, screenshots, lock screen, refresh/reload page. "
            "To close a SPECIFIC app, use action 'close_app' and ALWAYS pass its name in app_name "
            "(e.g. app_name='Teams') — never rely on the focused window when the user named an app. "
            "Use action 'list_apps' to see which applications are currently open. "
            "Use for ANY single computer control command. NEVER route to agent_task."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "The action to perform (e.g. close_app, list_apps, volume_set)"},
                "description": {"type": "STRING", "description": "Natural language description of what to do"},
                "value":       {"type": "STRING", "description": "Optional value: volume level, text to type, etc."},
                "app_name":    {"type": "STRING", "description": "Target application name for close_app (e.g. 'Teams', 'Chrome'). REQUIRED when the user names an app to close."}
            },
            "required": []
        }
    },
    {
        "name": "prayer_times",
        "description": (
            "Islamic prayer times (الفجر/الظهر/العصر/المغرب/العشاء) for the "
            "user's city. Use for 'prayer times', 'when is maghrib/asr', "
            "'how long until the next prayer', 'what time is the next salah'. "
            "Defaults to the user's saved city (Tunisia). Pass 'prayer' for a "
            "specific one."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "prayer":  {"type": "STRING", "description": "A specific prayer: fajr | dhuhr | asr | maghrib | isha (optional)"},
                "city":    {"type": "STRING", "description": "City (optional, defaults to the user's)"},
                "country": {"type": "STRING", "description": "Country (optional)"},
            },
            "required": []
        }
    },
    {
        "name": "auto_screenshot",
        "description": (
            "Screenshots, including automated multi-capture. "
            "action 'fullpage': capture a WHOLE web page as one tall image "
            "(auto-split into several images if very long). It reads the "
            "front browser's current tab automatically (or pass a LINK as "
            "'url') and captures the entire page reliably. Use for "
            "'screenshot the whole page / this website / this link / all the "
            "content'. For a LOGGED-IN page the headless capture can't see, "
            "pass onscreen=true to scroll-capture what's on screen instead. "
            "action 'document': every page of a PDF/document — drag-select "
            "once, then Jarvis shoots and presses next-page (needs 'pages'). "
            "action 'capture': one screenshot, full screen, or area=true to "
            "drag-select a region."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "capture | document | fullpage"},
                "url":         {"type": "STRING", "description": "Web page link to full-page screenshot (fullpage). If omitted, the front browser tab is used."},
                "onscreen":    {"type": "BOOLEAN", "description": "fullpage: true → scroll-capture what's on screen (for logged-in pages), instead of loading the URL headless"},
                "slice_height":{"type": "INTEGER", "description": "Optional: height per image when a tall page is split (default 1800)"},
                "pages":       {"type": "INTEGER", "description": "Number of pages to capture (document)"},
                "name":        {"type": "STRING", "description": "Base name for the files/folder"},
                "area":        {"type": "BOOLEAN", "description": "true → user drag-selects the region first"},
                "advance_key": {"type": "STRING", "description": "Key to flip pages: right (default) | down | space"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "air_control",
        "description": (
            "AIR CONTROL — control the Mac with BOTH hands via the webcam. "
            "Right hand = mouse (open palm moves, fist clicks/drags, index "
            "up/down scrolls). Left hand = commands (index up/down volume, "
            "two fingers switch app, three fingers Mission Control, fist "
            "right-click) — OR the user's OWN trained gestures if set. "
            "action 'start' for 'air control' / 'control mode' / 'hand "
            "control'; action 'stop' for 'stop control'; action 'train' "
            "when the user wants to RECORD/CUSTOMIZE their own gestures "
            "('let me set my own gestures', 'train air control')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "start | stop | train"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "interview_prep",
        "description": (
            "Mock-interview PRACTICE. action 'start' (cv_file = CV file "
            "name/path, job = the job description text, language) → returns "
            "the CV and instructions: YOU become the interviewer, ask one "
            "question at a time; after each user answer call action 'log' "
            "with question, user_answer (verbatim) and improved_answer "
            "(your corrected natural rewrite). action 'finish' saves and "
            "opens the practice file."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":          {"type": "STRING", "description": "start | log | finish"},
                "cv_file":         {"type": "STRING", "description": "CV file name or path (pdf/docx/txt)"},
                "job":             {"type": "STRING", "description": "Job title/description text"},
                "language":        {"type": "STRING", "description": "Interview language (English/French…)"},
                "question":        {"type": "STRING", "description": "The question asked (for log)"},
                "user_answer":     {"type": "STRING", "description": "User's answer verbatim (for log)"},
                "improved_answer": {"type": "STRING", "description": "Corrected, natural rewrite (for log)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "interview_meet",
        "description": (
            "SILENT live-interview copilot for a REAL meeting/call. "
            "action 'start' when the user says they are in the interview "
            "now: Jarvis goes mute, a copilot window opens with live "
            "transcript + translation + suggested answers based on the CV; "
            "everything is saved to a file. action 'stop' when the meeting "
            "ends. After starting, say ONE short phrase then STAY SILENT."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":       {"type": "STRING", "description": "start | stop"},
                "cv_file":      {"type": "STRING", "description": "CV file (only if not given before)"},
                "job":          {"type": "STRING", "description": "Job description (optional)"},
                "translate_to": {"type": "STRING", "description": "Translation language (default Arabic)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "whatsapp_chats",
        "description": (
            "READS WhatsApp (macOS app). action 'unread' — which chats have "
            "new/unread messages. action 'read' — the last messages of a "
            "chat by contact name ('what did X say', 'read my messages with "
            "X', 'any news from X'). To REPLY afterwards use send_message. "
            "Note: reading a chat marks it as read in WhatsApp."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "unread | read"},
                "chat":   {"type": "STRING", "description": "Contact/chat name for 'read'"},
                "limit":  {"type": "INTEGER", "description": "How many last messages (default 8)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "local_media",
        "description": (
            "The user's LOCAL video library — downloaded films and series "
            "episodes in Downloads/Movies, with watch status detected from VLC "
            "progress. Use for: 'which episodes/films do I have', 'what have I "
            "watched', 'delete the watched ones' (cleanup → confirm → "
            "delete_watched), 'play/give me the next episode of X' "
            "(next_episode), 'play episode N of X' (play), 'suggest me a "
            "series/film' (suggest returns the watch history — then YOU "
            "recommend similar titles yourself)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":  {"type": "STRING", "description": "overview | cleanup | delete_watched | next_episode | play | suggest"},
                "series":  {"type": "STRING", "description": "Series or film name (for next_episode / play)"},
                "episode": {"type": "INTEGER", "description": "Episode number (for play)"},
                "confirm": {"type": "BOOLEAN", "description": "true only AFTER the user confirmed deletion"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "browser_control",
        "description": (
            "Controls the web browser. Use for: opening websites, searching the web, "
            "clicking elements, filling forms, scrolling, any web-based task. "
            "go_to/search open in the user's OWN browser (the one already running — "
            "Brave, Chrome, …). Set interactive=true on go_to ONLY when you will "
            "click/type/read the page afterwards (that uses an automated window)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "go_to | search | click | type | scroll | fill_form | smart_click | smart_type | get_text | press | close"},
                "url":         {"type": "STRING", "description": "URL for go_to action"},
                "query":       {"type": "STRING", "description": "Search query for search action"},
                "selector":    {"type": "STRING", "description": "CSS selector for click/type"},
                "text":        {"type": "STRING", "description": "Text to click or type"},
                "description": {"type": "STRING", "description": "Element description for smart_click/smart_type"},
                "direction":   {"type": "STRING", "description": "up or down for scroll"},
                "key":         {"type": "STRING", "description": "Key name for press action"},
                "interactive": {"type": "BOOLEAN", "description": "For go_to/search: true only when you will click/type/read the page next (opens an automated window instead of the user's browser)"},
                "incognito":   {"type": "BOOLEAN", "description": "Open in private/incognito mode"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "file_controller",
        "description": "Manages files and folders: list, create, delete, move, copy, rename, read, write, find, disk usage.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "list | create_file | create_folder | delete | move | copy | rename | read | write | find | largest | disk_usage | organize_desktop | info"},
                "path":        {"type": "STRING", "description": "File/folder path or shortcut: desktop, downloads, documents, home"},
                "destination": {"type": "STRING", "description": "Destination path for move/copy"},
                "new_name":    {"type": "STRING", "description": "New name for rename"},
                "content":     {"type": "STRING", "description": "Content for create_file/write"},
                "name":        {"type": "STRING", "description": "File name to search for"},
                "extension":   {"type": "STRING", "description": "File extension to search (e.g. .pdf)"},
                "count":       {"type": "INTEGER", "description": "Number of results for largest"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "desktop_control",
        "description": "Controls the desktop: wallpaper, organize, clean, list, stats.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"},
                "path":   {"type": "STRING", "description": "Image path for wallpaper"},
                "url":    {"type": "STRING", "description": "Image URL for wallpaper_url"},
                "mode":   {"type": "STRING", "description": "by_type or by_date for organize"},
                "task":   {"type": "STRING", "description": "Natural language desktop task"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "code_helper",
        "description": "Writes, edits, explains, runs, or builds code files.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "write | edit | explain | run | build | auto (default: auto)"},
                "description": {"type": "STRING", "description": "What the code should do or what change to make"},
                "language":    {"type": "STRING", "description": "Programming language (default: python)"},
                "output_path": {"type": "STRING", "description": "Where to save the file"},
                "file_path":   {"type": "STRING", "description": "Path to existing file for edit/explain/run/build"},
                "code":        {"type": "STRING", "description": "Raw code string for explain"},
                "args":        {"type": "STRING", "description": "CLI arguments for run/build"},
                "timeout":     {"type": "INTEGER", "description": "Execution timeout in seconds (default: 30)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "dev_agent",
        "description": "Builds complete multi-file projects from scratch: plans, writes files, installs deps, opens VSCode, runs and fixes errors.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "description":  {"type": "STRING", "description": "What the project should do"},
                "language":     {"type": "STRING", "description": "Programming language (default: python)"},
                "project_name": {"type": "STRING", "description": "Optional project folder name"},
                "timeout":      {"type": "INTEGER", "description": "Run timeout in seconds (default: 30)"},
            },
            "required": ["description"]
        }
    },
    {
        "name": "agent_task",
        "description": (
            "Executes complex multi-step tasks requiring multiple different tools. "
            "Examples: 'research X and save to file', 'find and organize files'. "
            "DO NOT use for single commands. NEVER use for Steam/Epic — use game_updater."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "goal":     {"type": "STRING", "description": "Complete description of what to accomplish"},
                "priority": {"type": "STRING", "description": "low | normal | high (default: normal)"}
            },
            "required": ["goal"]
        }
    },
    {
        "name": "computer_control",
        "description": "Direct computer control: type, click, hotkeys, scroll, move mouse, screenshots, find elements on screen.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "type | smart_type | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"},
                "text":        {"type": "STRING", "description": "Text to type or paste"},
                "x":           {"type": "INTEGER", "description": "X coordinate"},
                "y":           {"type": "INTEGER", "description": "Y coordinate"},
                "keys":        {"type": "STRING", "description": "Key combination e.g. 'ctrl+c'"},
                "key":         {"type": "STRING", "description": "Single key e.g. 'enter'"},
                "direction":   {"type": "STRING", "description": "up | down | left | right"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount (default: 3)"},
                "seconds":     {"type": "NUMBER",  "description": "Seconds to wait"},
                "title":       {"type": "STRING",  "description": "Window title for focus_window"},
                "description": {"type": "STRING",  "description": "Element description for screen_find/screen_click"},
                "type":        {"type": "STRING",  "description": "Data type for random_data"},
                "field":       {"type": "STRING",  "description": "Field for user_data: name|email|city"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
                "path":        {"type": "STRING",  "description": "Save path for screenshot"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "game_updater",
        "description": (
            "THE ONLY tool for ANY Steam or Epic Games request. "
            "Use for: installing, downloading, updating games, listing installed games, "
            "checking download status, scheduling updates. "
            "ALWAYS call directly for any Steam/Epic/game request. "
            "NEVER use agent_task, browser_control, or web_search for Steam/Epic."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING",  "description": "update | install | list | download_status | schedule | cancel_schedule | schedule_status (default: update)"},
                "platform":  {"type": "STRING",  "description": "steam | epic | both (default: both)"},
                "game_name": {"type": "STRING",  "description": "Game name (partial match supported)"},
                "app_id":    {"type": "STRING",  "description": "Steam AppID for install (optional)"},
                "hour":      {"type": "INTEGER", "description": "Hour for scheduled update 0-23 (default: 3)"},
                "minute":    {"type": "INTEGER", "description": "Minute for scheduled update 0-59 (default: 0)"},
                "shutdown_when_done": {"type": "BOOLEAN", "description": "Shut down PC when download finishes"},
            },
            "required": []
        }
    },
    {
        "name": "flight_finder",
        "description": "Searches Google Flights and speaks the best options.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "origin":      {"type": "STRING",  "description": "Departure city or airport code"},
                "destination": {"type": "STRING",  "description": "Arrival city or airport code"},
                "date":        {"type": "STRING",  "description": "Departure date (any format)"},
                "return_date": {"type": "STRING",  "description": "Return date for round trips"},
                "passengers":  {"type": "INTEGER", "description": "Number of passengers (default: 1)"},
                "cabin":       {"type": "STRING",  "description": "economy | premium | business | first"},
                "save":        {"type": "BOOLEAN", "description": "Save results to Notepad"},
            },
            "required": ["origin", "destination", "date"]
        }
    },
    {
    "name": "file_processor",
    "description": (
        "Processes any file that the user has uploaded or dropped onto the interface. "
        "Use this when the user refers to an uploaded file and wants an action on it. "
        "Supports: images (describe/ocr/resize/compress/convert), "
        "PDFs (summarize/extract_text/to_word), "
        "Word docs & text files (summarize/fix/reformat/translate), "
        "CSV/Excel (analyze/stats/filter/sort/convert), "
        "JSON/XML (validate/format/analyze), "
        "code files (explain/review/fix/optimize/run/document/test), "
        "audio (transcribe/trim/convert/info), "
        "video (trim/extract_audio/extract_frame/compress/transcribe/info), "
        "archives (list/extract), "
        "presentations (summarize/extract_text). "
        "ALWAYS call this tool when a file has been uploaded and the user gives a command about it. "
        "If the user's command is ambiguous, pick the most logical action for that file type."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "file_path": {
                "type": "STRING",
                "description": "Full path to the uploaded file. Leave empty to use the currently uploaded file."
            },
            "action": {
                "type": "STRING",
                "description": (
                    "What to do with the file. Examples by type:\n"
                    "image: describe | ocr | resize | compress | convert | info\n"
                    "pdf: summarize | extract_text | to_word | info\n"
                    "docx/txt: summarize | fix | reformat | translate_hint | word_count | to_bullet\n"
                    "csv/excel: analyze | stats | filter | sort | convert | info\n"
                    "json: validate | format | analyze | to_csv\n"
                    "code: explain | review | fix | optimize | run | document | test\n"
                    "audio: transcribe | trim | convert | info\n"
                    "video: trim | extract_audio | extract_frame | compress | transcribe | info | convert\n"
                    "archive: list | extract\n"
                    "pptx: summarize | extract_text | analyze"
                )
            },
            "instruction": {
                "type": "STRING",
                "description": "Free-form instruction if action doesn't cover it. E.g. 'translate this to Turkish', 'find all email addresses'"
            },
            "format": {
                "type": "STRING",
                "description": "Target format for conversion. E.g. 'mp3', 'pdf', 'csv', 'png'"
            },
            "width":     {"type": "INTEGER", "description": "Target width for image resize"},
            "height":    {"type": "INTEGER", "description": "Target height for image resize"},
            "scale":     {"type": "NUMBER",  "description": "Scale factor for image resize (e.g. 0.5)"},
            "quality":   {"type": "INTEGER", "description": "Quality 1-100 for image/video compress"},
            "start":     {"type": "STRING",  "description": "Start time for trim: seconds or HH:MM:SS"},
            "end":       {"type": "STRING",  "description": "End time for trim: seconds or HH:MM:SS"},
            "timestamp": {"type": "STRING",  "description": "Timestamp for video frame extraction HH:MM:SS"},
            "column":    {"type": "STRING",  "description": "Column name for CSV filter/sort"},
            "value":     {"type": "STRING",  "description": "Filter value for CSV filter"},
            "condition": {"type": "STRING",  "description": "Filter condition: equals|contains|gt|lt"},
            "ascending": {"type": "BOOLEAN", "description": "Sort order for CSV sort (default: true)"},
            "save":      {"type": "BOOLEAN", "description": "Save result to file (default: true)"},
            "destination": {"type": "STRING", "description": "Output folder for archive extract"},
        },
        "required": []
    }
},
    {
    "name": "shutdown_jarvis",
    "description": (
        "Shuts down the assistant completely. "
        "Call this when the user expresses intent to end the conversation, "
        "close the assistant, say goodbye, or stop Jarvis. "
        "The user can say this in ANY language."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {},
    }
    },
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Amen, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "save_routine",
        "description": (
            "Teach yourself a custom command/habit the user wants automated. "
            "Call this whenever the user says things like: 'when I say X, do Y', "
            "'every time I ask for X you should...', 'always open X fullscreen', "
            "'from now on...', or teaches you a shortcut phrase. "
            "From then on, when the user says the trigger phrase, you execute the "
            "saved actions immediately with your tools, without asking. "
            "Store actions concretely (which tools, which apps, what order). "
            "Values in English regardless of conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "trigger": {"type": "STRING", "description": "The phrase that activates it, snake_case (e.g. start_work, movie_mode)"},
                "actions": {"type": "STRING", "description": "Exactly what to do, step by step (e.g. 'open_app Google Chrome, then open_app Microsoft Teams, then open_app Visual Studio Code')"},
            },
            "required": ["trigger", "actions"]
        }
    },
    {
        "name": "show_option_picker",
        "description": (
            "Show choices as a CIRCLE on the HUD, controlled by HAND GESTURES "
            "through the camera (1 finger = next, pinch = select, open palm = "
            "cancel) or mouse. This is the DEFAULT way to present ANY choice "
            "of 2-8 things: multiple matching files/videos/apps/results, any "
            "'which one?' moment, or the user saying 'give me options / let me "
            "choose'. Do not read choice-lists aloud — show them here. "
            "on_select='play' auto-plays the chosen title from media history; "
            "'say' (default) reports the choice back to you to act on."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "title":     {"type": "STRING", "description": "Short title shown in the center"},
                "options":   {"type": "ARRAY", "items": {"type": "STRING"},
                              "description": "2-8 option labels"},
                "on_select": {"type": "STRING", "description": "'play' (play from media history) or 'say' (default)"},
            },
            "required": ["options"]
        }
    },
    {
        "name": "media_history",
        "description": (
            "The user's YouTube listening/watching history (music, quran, videos "
            "JARVIS saw them play). Actions: "
            "'replay' — reopen the most recent video from the start ('replay it', "
            "'play it again from the beginning'); "
            "'play' — find a remembered video by query and play it ('play my "
            "quran', 'play that song I always listen to', 'play X from my history'); "
            "'list' — tell the user what they listened to recently / most; "
            "'dismiss' — stop offering a video they declined."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":   {"type": "STRING", "description": "replay | play | list | dismiss"},
                "query":    {"type": "STRING", "description": "What to find for play/dismiss (title words, 'quran', artist)"},
                "category": {"type": "STRING", "description": "Optional filter for list: music | quran"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "read_document",
        "description": (
            "Read a document and answer about it. Three sources: "
            "url — any web page, online PDF, or Google Drive/Docs share link; "
            "file_name — a file on this computer: a full path, or a (partial) "
            "name found in Desktop/Downloads/Documents (pdf, docx, html, txt, "
            "code, images). Scanned PDFs and images are OCR'd automatically — "
            "ALWAYS call this for PDFs, never say you can't read one. "
            "source='screen' — read the document currently visible on screen. "
            "Use when the user says 'read this pdf', 'summarize this link', "
            "'what does the file X say', 'read the document on my screen'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "url":       {"type": "STRING", "description": "Web/Drive URL to read"},
                "file_name": {"type": "STRING", "description": "File name (or part of it) to find locally"},
                "source":    {"type": "STRING", "description": "'screen' to read what is displayed"},
                "question":  {"type": "STRING", "description": "What the user wants to know about it"},
            },
            "required": []
        }
    },
    {
        "name": "analyze_habits",
        "description": (
            "Analyze the user's observed behaviour patterns (which apps they open, "
            "when, what they do repeatedly). Call when the user asks about their "
            "habits, routines, usage, or 'what do you know about how I work'."
        ),
        "parameters": {"type": "OBJECT", "properties": {}}
    },
    {
        "name": "behavior_suggestion_response",
        "description": (
            "Record the user's answer to a habit suggestion you presented "
            "(messages starting with [HABIT]). accepted=true also saves the "
            "routine automatically — do NOT call save_routine yourself."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "id":       {"type": "STRING", "description": "The suggestion id given in the [HABIT] message"},
                "accepted": {"type": "BOOLEAN", "description": "true if the user said yes"},
            },
            "required": ["id", "accepted"]
        }
    },
    {
        "name": "forget_routine",
        "description": "Delete a saved routine/custom command when the user asks to remove or change it.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "trigger": {"type": "STRING", "description": "The trigger phrase of the routine to delete"},
            },
            "required": ["trigger"]
        }
    },
]


class JarvisLive:

    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        self.session        = None
        self.audio_in_queue = None
        self.out_queue      = None
        self._loop          = None
        self._is_speaking   = False
        self._speaking_lock = threading.Lock()
        self._resume_handle = None
        self._silence_turn  = False   # drop the rest of this turn's audio (stop word)
        # echo control: True when output is built-in speakers (his voice
        # leaks into the mic). Refreshed when a speaking turn begins.
        self._echo_risk        = True
        self._echo_checked_at  = 0.0
        self._speech_tail_until = 0.0
        self._lvl_sent_at      = 0.0        # throttle for reactor audio level
        self._mic_floor        = 0.004      # adaptive mic noise-floor (RMS)
        # Far-field boost: amplify the mic so Jarvis hears you from across the room.
        # Set "mic_gain" in config/api_keys.json (1.0 = off; try 3-5 for ~2 m).
        try:
            self._mic_gain = float(json.loads(
                API_CONFIG_PATH.read_text(encoding="utf-8")).get("mic_gain", 1.0))
        except Exception:
            self._mic_gain = 1.0
        self._mic_gain = max(1.0, min(12.0, self._mic_gain))   # clamp to a sane range
        self.ui.on_text_command = self._on_text_command
        # Global summon hotkey (⌃⌥J): wake Jarvis to listen without the wake word.
        try:
            self.ui.on_hotkey = self._wake_up
        except Exception:
            pass
        # Capture real system OUTPUT audio (music + Jarvis's voice) via a BlackHole
        # loopback device, so the AUDIO OUT graph shows the true spectrum.
        self._out_cap_sent = 0.0
        self._start_output_capture()

        # Wake-word standby: when enabled, mic audio is analysed on-device
        # and nothing streams to Gemini until "hey Jarvis" is heard.
        self._wake_detector = None
        self._awake_until   = 0.0      # awake while time.time() < this
        self._was_awake     = True
        try:
            cfg = json.loads(API_CONFIG_PATH.read_text(encoding="utf-8"))
            if cfg.get("wake_word", False):
                from actions.wake_word import WakeWordDetector
                det = WakeWordDetector()
                if det.available:
                    self._wake_detector = det
                    self._was_awake     = False
        except Exception as e:
            print(f"[WakeWord] init failed: {e}")

    # "Make him stop" phrases — English / Arabic / Tunisian, many spellings.
    _STOP_PHRASES = (
        "shut up", "shutup", "shut app", "sharap", "sharup", "shurup",
        "stop talking", "stop it", "be quiet", "quiet",
        "oskot", "oskout", "osko", "uskut", "uskout", "skout",
        "saker famek", "sakker famek", "saker famak", "sakar famek",
        "saker fomek", "saker fommek", "skar famek",
        "ochh", "ochhh", "och", "okhrss", "okhroj",
        "أسكت", "اسكت", "اصمت", "سكر فمك", "سكّر فمك", "اوقف", "خلاص",
    )

    def _is_stop_phrase(self, text: str) -> bool:
        t = (text or "").strip().lower()
        if not t:
            return False
        # match whole-ish tokens so normal speech ("don't stop the music") is safe
        for p in self._STOP_PHRASES:
            if p in t:
                # for very short/ambiguous ones, require the utterance to be mostly that
                if len(p) <= 5 and len(t) > len(p) + 10:
                    continue
                return True
        return False

    def _is_awake(self) -> bool:
        return self._wake_detector is None or time.time() < self._awake_until

    def _extend_awake(self, seconds: float = 45.0):
        if self._wake_detector is not None:
            self._awake_until = max(self._awake_until, time.time() + seconds)

    def _wake_up(self):
        print("[WakeWord] 🟢 'hey Jarvis' — listening")
        self._extend_awake(45)
        self._was_awake = True
        self.ui.write_log("SYS: Wake word — at your service.")
        self._badge("core", "AI CORE\nACTIVE", "#00ff88")
        self.ui.set_state("LISTENING")
        if self.session and self._loop:
            asyncio.run_coroutine_threadsafe(
                self.session.send_client_content(
                    turns={"role": "user",
                           "parts": [{"text": "[WAKE] The user just said the wake "
                                              "word. Reply with only: 'Yes, sir?'"}]},
                    turn_complete=True),
                self._loop)

    def _on_text_command(self, text: str):
        # offline (or no session yet): answer with the local Ollama brain
        if getattr(self, "_offline", False) or not self._loop or not self.session:
            threading.Thread(target=self._local_reply, args=(text,),
                             daemon=True).start()
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def _local_reply(self, text: str):
        """Offline text chat via the local Ollama model."""
        try:
            from or_client import client
            memory_ctx = ""
            try:
                memory_ctx = format_memory_for_prompt(load_memory()) or ""
            except Exception:
                pass
            system = (
                "You are JARVIS, the user's personal AI assistant, running in "
                "OFFLINE mode on their computer — no internet, no tools. Answer "
                "from knowledge, concisely (2-3 sentences max), address the user "
                "as 'sir', reply in the user's language.\n" + memory_ctx
            )
            reply = client.chat(text, system=system, max_tokens=512) or ""
        except Exception as e:
            reply = f"Local brain unavailable, sir: {str(e)[:100]}"
        self.ui.write_log(f"Jarvis: {reply}")
        try:
            import subprocess
            subprocess.Popen(["say", reply[:400]],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def _badge(self, which: str, text: str, color: str):
        try:
            self.ui.set_badge(which, text, color)
        except Exception:
            pass

    @staticmethod
    def _model_short(model: str) -> str:
        s = model.split("/")[-1].replace("gemini-", "")
        return "-".join(s.split("-")[:2]).upper()

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            was = self._is_speaking
            self._is_speaking = value
        if value:
            # refresh echo-risk at the start of a turn (≤ every 2s) so
            # plugging/unplugging headphones mid-session is picked up
            if not was and time.monotonic() - self._echo_checked_at > 2.0:
                try:
                    from actions.audio_devices import output_is_speakers
                    self._echo_risk = output_is_speakers()
                except Exception:
                    self._echo_risk = True
                self._echo_checked_at = time.monotonic()
            self.ui.set_state("SPEAKING")
        else:
            if was:
                # ignore the echo TAIL ringing right after he stops
                self._speech_tail_until = time.monotonic() + 0.4
            if not self.ui.muted:
                self.ui.set_state("LISTENING")

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        parts = [time_ctx]
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)

        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": TOOL_DECLARATIONS}],
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name="Charon"
                    )
                )
            ),
        )

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[JARVIS] 🔧 {name}  {args}")
        try:
            from memory import behavior
            behavior.log_event(name, args)
        except Exception:
            pass
        self.ui.set_state("THINKING")

        if name == "analyze_habits":
            from memory import behavior
            summary = behavior.habits_summary()
            return types.FunctionResponse(id=fc.id, name=name,
                                          response={"result": summary})

        if name == "behavior_suggestion_response":
            from memory import behavior
            try:
                self.ui.hide_offer()
            except Exception:
                pass
            sid      = str(args.get("id", ""))
            accepted = str(args.get("accepted", "")).lower() in ("true", "1", "yes")
            result   = behavior.respond_suggestion(sid, accepted)
            print(f"[Behavior] 💡 suggestion {sid}: "
                  f"{'accepted' if accepted else 'dismissed'}")
            return types.FunctionResponse(id=fc.id, name=name,
                                          response={"result": result})
        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        if name == "save_routine":
            trigger = args.get("trigger", "").strip().lower().replace(" ", "_")
            actions = args.get("actions", "").strip()
            if trigger and actions:
                update_memory({"routines": {trigger: {"value": actions}}})
                print(f"[Memory] 🤖 save_routine: '{trigger}' → {actions[:80]}")
                self.ui.write_log(f"SYS: Learned command '{trigger.replace('_', ' ')}'")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": f"Routine '{trigger}' saved. Execute it whenever the user says it."}
            )

        if name == "forget_routine":
            from memory.memory_manager import forget
            trigger = args.get("trigger", "").strip().lower().replace(" ", "_")
            result  = forget(trigger, "routines") if trigger else "No trigger given."
            print(f"[Memory] 🗑️ forget_routine: {trigger}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": result}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."
        ok     = True

        try:
            if name == "open_app":
                r = await loop.run_in_executor(None, lambda: open_app(parameters=args, response=None, player=self.ui))
                result = r or f"Opened {args.get('app_name')}."

            elif name == "window_control":
                r = await loop.run_in_executor(None, lambda: window_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "generate_video":
                r = await loop.run_in_executor(None, lambda: generate_video(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "weather_report":
                r = await loop.run_in_executor(None, lambda: weather_action(parameters=args, player=self.ui))
                result = r or "Weather delivered."

            elif name == "browser_control":
                r = await loop.run_in_executor(None, lambda: browser_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "file_controller":
                r = await loop.run_in_executor(None, lambda: file_controller(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "send_message":
                r = await loop.run_in_executor(None, lambda: send_message(parameters=args, response=None, player=self.ui, session_memory=None))
                result = r or f"Message sent to {args.get('receiver')}."

            elif name == "reminder":
                r = await loop.run_in_executor(None, lambda: reminder(parameters=args, response=None, player=self.ui))
                result = r or "Reminder set."

            elif name == "youtube_video":
                r = await loop.run_in_executor(None, lambda: youtube_video(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "local_media":
                from actions.local_media import local_media
                r = await loop.run_in_executor(None, lambda: local_media(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "whatsapp_chats":
                from actions.whatsapp_ui import whatsapp_chats
                r = await loop.run_in_executor(None, lambda: whatsapp_chats(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "auto_screenshot":
                from actions.auto_screenshot import auto_screenshot
                r = await loop.run_in_executor(None, lambda: auto_screenshot(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "prayer_times":
                from actions.prayer_times import prayer_times
                r = await loop.run_in_executor(None, lambda: prayer_times(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "air_control":
                from actions.air_control import air_control
                r = await loop.run_in_executor(None, lambda: air_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "interview_prep":
                from actions.interview_assist import interview_prep
                r = await loop.run_in_executor(None, lambda: interview_prep(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "interview_meet":
                from actions.interview_assist import interview_meet
                act = (args.get("action") or "").lower()
                if act == "start":
                    self.ui.muted = True          # release the mic for the copilot
                    await asyncio.sleep(0.8)
                r = await loop.run_in_executor(None, lambda: interview_meet(parameters=args, player=self.ui))
                if act == "start" and not str(r).startswith("MEETING MODE ON"):
                    self.ui.muted = False         # failed to start — restore mic
                if act == "stop":
                    self.ui.muted = False
                result = r or "Done."

            elif name == "explain_file":
                r = await loop.run_in_executor(None, lambda: explain_file(parameters=args, player=self.ui))
                result = r or "Explanation file created and opened."

            elif name == "send_email":
                r = await loop.run_in_executor(None, lambda: send_email(parameters=args, player=self.ui))
                result = r or "Email sent."

            elif name == "call_me":
                r = await loop.run_in_executor(None, lambda: call_me(parameters=args, player=self.ui))
                result = r or "Call placed."
            elif name == "file_processor":
                if not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                r = await loop.run_in_executor(
                    None,
                    lambda: file_processor(parameters=args, player=self.ui, speak=self.speak)
                )
                result = r or "Done."


            elif name == "screen_process":
                threading.Thread(
                    target=screen_process,
                    kwargs={"parameters": args, "response": None,
                            "player": self.ui, "session_memory": None},
                    daemon=True
                ).start()
                result = "Vision module activated. Stay completely silent — vision module will speak directly."

            elif name == "computer_settings":
                r = await loop.run_in_executor(None, lambda: computer_settings(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "show_option_picker":
                options = [str(o) for o in (args.get("options") or []) if str(o).strip()]
                title   = args.get("title") or "Choose"
                mode    = (args.get("on_select") or "say").lower()
                if len(options) < 2:
                    result = "Need at least two options for the picker."
                else:
                    def _picker_done(choice, _mode=mode):
                        if choice is None:
                            self.ui.write_log("SYS: Picker cancelled")
                            self._on_text_command(
                                "[PICKER] cancelled by the user — acknowledge in 3 words.")
                            return
                        self.ui.write_log(f"SYS: Selected ▸ {choice}")
                        if _mode == "play":
                            try:
                                from memory import media_history as mh
                                from actions import youtube_tab
                                e = mh.find(choice)
                                if e:
                                    youtube_tab.play_in_background(e["url"], e["title"])
                            except Exception as ex:
                                print(f"[Picker] play failed: {ex}")
                            self._on_text_command(
                                f"[PICKER] the user chose '{choice}' and it is now "
                                f"playing — confirm in one short sentence.")
                        else:
                            self._on_text_command(
                                f"[PICKER] the user chose: {choice} — act on it now.")

                    self.ui.show_option_picker(title, options, _picker_done)
                    from actions import gesture_picker
                    threading.Thread(
                        target=lambda: (time.sleep(0.4), gesture_picker.run(self.ui)),
                        daemon=True).start()
                    result = ("Circle picker shown with camera gesture control. "
                              "Tell the user briefly: raise ONE finger and "
                              "lower it to move one step, hold TWO fingers to "
                              "select, open palm to quit — or click.")

            elif name == "media_history":
                from memory import media_history as mh
                import subprocess as _sp
                try:
                    self.ui.hide_offer()
                except Exception:
                    pass
                action = (args.get("action") or "").lower()
                query  = args.get("query") or ""
                from actions import youtube_tab
                if action == "replay":
                    result = await loop.run_in_executor(
                        None, youtube_tab.replay_current)
                elif action == "play":
                    e = mh.find(query)
                    if not e:
                        result = (f"Nothing matching '{query}' in your history, sir. "
                                  f"Use youtube_video to search YouTube instead.")
                    else:
                        result = await loop.run_in_executor(
                            None, lambda: youtube_tab.play_in_background(
                                e["url"], e["title"]))
                elif action == "dismiss":
                    result = mh.dismiss(query)
                else:
                    cat   = (args.get("category") or "").lower()
                    rec   = mh.recent(6, cat)
                    fav   = mh.favorites(3, cat)
                    if not rec:
                        result = "I haven't seen you play anything yet, sir."
                    else:
                        result = ("Recently: "
                                  + "; ".join(e["title"][:50] for e in rec)
                                  + ". Most played: "
                                  + "; ".join(f"{e['title'][:50]} ({e['count']}×)"
                                              for e in fav) + ".")

            elif name == "read_document":
                from actions.read_document import read_document
                # a file dropped into the UI is the implicit target
                if (not args.get("url") and not args.get("file_name")
                        and (args.get("source") or "").lower() != "screen"
                        and self.ui.current_file):
                    args["file_name"] = self.ui.current_file
                r = await loop.run_in_executor(None, lambda: read_document(parameters=args, player=self.ui))
                result = r or "Could not read the document."

            elif name == "desktop_control":
                r = await loop.run_in_executor(None, lambda: desktop_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "code_helper":
                r = await loop.run_in_executor(None, lambda: code_helper(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "dev_agent":
                r = await loop.run_in_executor(None, lambda: dev_agent(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "agent_task":
                from agent.task_queue import get_queue, TaskPriority
                priority_map = {"low": TaskPriority.LOW, "normal": TaskPriority.NORMAL, "high": TaskPriority.HIGH}
                priority = priority_map.get(args.get("priority", "normal").lower(), TaskPriority.NORMAL)
                task_id  = get_queue().submit(goal=args.get("goal", ""), priority=priority, speak=self.speak)
                result   = f"Task started (ID: {task_id})."

            elif name == "web_search":
                r = await loop.run_in_executor(None, lambda: web_search_action(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "computer_control":
                r = await loop.run_in_executor(None, lambda: computer_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "game_updater":
                r = await loop.run_in_executor(None, lambda: game_updater(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "flight_finder":
                r = await loop.run_in_executor(None, lambda: flight_finder(parameters=args, player=self.ui))
                result = r or "Done."
            elif name == "shutdown_jarvis":
                self.ui.write_log("SYS: Shutdown requested.")
                self.speak("Goodbye, sir.")

                def _shutdown():
                    import time, sys, os
                    time.sleep(1)
                    os._exit(0)

                threading.Thread(target=_shutdown, daemon=True).start()
            else:
                result = f"Unknown tool: {name}"

        except Exception as e:
            ok = False
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        if not self.ui.muted:
            self.ui.set_state("LISTENING")

        print(f"[JARVIS] 📤 {name} → {str(result)[:80]}")

        # Per-tool result in the activity log (✓/✗ + ↻ retry on failure).
        try:
            rlow = str(result).lower()
            soft_fail = any(w in rlow for w in (
                "failed", "error", "could not", "couldn't",
                "unable", "unknown tool", "no such", "not found"))
            self.ui.log_tool(name, ok and not soft_fail,
                             "" if (ok and not soft_fail) else str(result)[:80])
        except Exception:
            pass

        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result}
        )

    def _enqueue_mic_audio(self, item: dict):
        """Runs on the event loop. Live audio must never error on overflow:
        if the uploader falls behind, drop the oldest frame and move on."""
        q = self.out_queue
        if q is None:
            return
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
                q.put_nowait(item)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

    async def _maybe_suggest_habit(self):
        """Once per day, propose turning an observed habit into a routine."""
        await asyncio.sleep(12)   # let the session settle first
        try:
            from memory import behavior
            s = behavior.get_startup_suggestion()
        except Exception as e:
            print(f"[Behavior] suggestion check failed: {e}")
            return
        if not s or not self.session:
            # no app habit today — maybe offer a favourite video instead
            try:
                from memory import media_history
                e = media_history.get_daily_offer()
            except Exception:
                e = None
            if e and self.session:
                print(f"[MediaHistory] 💿 offering: {e['title'][:50]}")
                try:
                    self.ui.show_offer(
                        "MEDIA OFFER",
                        f"Play it again?\n{e['title'][:90]}\n(played {e['count']}×)")
                except Exception:
                    pass
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text":
                        f"[MEDIA] (system observation, not the user speaking) "
                        f"The user has played '{e['title'][:70]}' {e['count']} "
                        f"times. In ONE short sentence offer to put it on now, "
                        f"yes/no. Yes → media_history action='play' "
                        f"query='{e['title'][:50]}'. No → media_history "
                        f"action='dismiss' with the same query."}]},
                    turn_complete=True)
            return
        print(f"[Behavior] 💡 suggesting habit: {s['id']}")
        try:
            self.ui.show_offer(
                "HABIT SUGGESTION",
                f"Create voice command '{s['trigger']}' → opens "
                f"{', '.join(s['apps'])}?")
        except Exception:
            pass
        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text":
                f"[HABIT] (system observation, not the user speaking) The user "
                f"opens {', '.join(s['apps'])} together around {s['hour']:02d}:00 "
                f"— seen on {s['days']} different days. Briefly propose creating "
                f"the voice command '{s['trigger']}' that opens them all, and ask "
                f"yes or no. When they answer, call behavior_suggestion_response "
                f"with id='{s['id']}' and accepted=true/false."}]},
            turn_complete=True)

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            await self.session.send_realtime_input(
                audio=types.Blob(data=msg["data"], mime_type=msg["mime_type"])
            )

    def _start_output_capture(self):
        """Capture system audio OUTPUT via a BlackHole loopback device (if the
        user has one set up) and push a real waveform + level to the AUDIO OUT
        graph. No device → logs a hint and leaves AUDIO OUT flat (honest)."""
        def worker():
            try:
                dev = None
                for i, d in enumerate(sd.query_devices()):
                    if d.get("max_input_channels", 0) > 0 and "blackhole" in d["name"].lower():
                        dev = i
                        break
                if dev is None:
                    print("[OutputCapture] No BlackHole device found — AUDIO OUT stays "
                          "flat. To see the real output spectrum: install BlackHole "
                          "(`brew install blackhole-2ch`) and route output through a "
                          "Multi-Output Device that includes BlackHole.")
                    return
                info = sd.query_devices(dev)
                sr = int(info.get("default_samplerate", 48000)) or 48000
                ch = min(2, int(info.get("max_input_channels", 1)) or 1)

                def cb(indata, frames, t, status):
                    try:
                        now = time.monotonic()
                        if now - self._out_cap_sent < 0.045:        # ~22 fps
                            return
                        self._out_cap_sent = now
                        mono = indata[:, 0] if getattr(indata, "ndim", 1) > 1 else indata
                        x = mono.astype("float32")
                        rms = float((x ** 2).mean()) ** 0.5
                        # 64-bucket PEAK amplitude envelope → a clean "sound wave"
                        # look (not an aliased raw-sample zig-zag)
                        buckets = np.array_split(np.abs(x), 64)
                        env = [float(min(1.0, b.max() * 7.0)) for b in buckets if b.size]
                        self.ui.set_output_audio(env, min(1.0, rms * 16.0))
                    except Exception:
                        pass

                print(f"[OutputCapture] 🎧 capturing system output from [{dev}] "
                      f"{info['name']}")
                with sd.InputStream(device=dev, channels=ch, samplerate=sr,
                                    dtype="float32", blocksize=1024, callback=cb):
                    while True:
                        time.sleep(1.0)
            except Exception as e:
                print(f"[OutputCapture] disabled ({e})")

        threading.Thread(target=worker, daemon=True).start()

    async def _listen_audio(self):
        print("[JARVIS] 🎤 Mic started")
        loop = asyncio.get_event_loop()

        # While JARVIS speaks, his own voice (echo) must not reach the model —
        # the model's voice detector would mistake it for the user and keep
        # interrupting his sentence, making his speech stutter word-by-word.
        #
        # ON BUILT-IN SPEAKERS (echo risk): the mic is FULLY GATED during
        #   playback — nothing is sent — so his speech stays smooth like text
        #   mode. A short tail cooldown after he stops ignores the ringing
        #   echo. (Voice barge-in is off here because echo can't be told
        #   apart from your voice; use the Mute key or just wait for a pause.)
        # ON HEADPHONES / AIRPODS (no echo): barge-in is allowed — a
        #   deliberate, sustained-loud interruption ("shut up") opens the mic.
        try:
            BARGE_IN_RMS = int(json.loads(
                (Path(__file__).resolve().parent / "config" / "api_keys.json")
                .read_text()).get("barge_in_rms", 2200))
        except Exception:
            BARGE_IN_RMS = 2200
        BARGE_IN_FRAMES = 4                 # ~0.25 s sustained loud = real interrupt
        bargein = {"loud": 0, "active": False,
                   "preroll": collections.deque(maxlen=6)}

        def callback(indata, frames, time_info, status):
            # Far-field boost: amplify distant/quiet speech (with clip protection)
            # so Gemini's voice detector actually hears you from across the room.
            if self._mic_gain != 1.0:
                indata = np.clip(indata.astype(np.int32) * self._mic_gain,
                                 -32768, 32767).astype(np.int16)

            # standby: analyse locally for "hey Jarvis", stream nothing
            if not self._is_awake():
                if self._wake_detector.feed(indata.copy()):
                    loop.call_soon_threadsafe(self._wake_up)
                return

            # feed the reactor a live level + the SYSTEM VISUALIZER a real
            # waveform (oscilloscope) and FFT spectrum of the mic input, so the
            # panel reflects actual audio (the user's voice / a playing song).
            try:
                now_l = time.monotonic()
                if now_l - self._lvl_sent_at > 0.045:         # ~22 fps
                    self._lvl_sent_at = now_l
                    mono = indata[:, 0] if getattr(indata, "ndim", 1) > 1 else indata
                    x    = mono.astype("float32") / 32768.0
                    rms  = float((x ** 2).mean()) ** 0.5
                    self.ui.set_level(max(0.0, min(1.0, rms * 18.0)))
                    # oscilloscope: downsample to 64 points
                    step = max(1, x.shape[0] // 64)
                    wave = (x[::step][:64] * 2.4).clip(-1.0, 1.0).tolist()
                    # spectrum: FFT magnitude → 28 log-spaced-ish bins (0..1)
                    win  = x * np.hanning(x.shape[0])
                    mag  = np.abs(np.fft.rfft(win))
                    usable = mag[1:min(len(mag), 512)]        # drop DC, cap highs
                    if usable.size:
                        bins = np.array_split(usable, 28)
                        # ADAPTIVE noise floor: learn the ambient level, then only go
                        # BIG when your voice clearly rises above it. Background noise
                        # stays small (like before); speaking fills the bars.
                        floor = self._mic_floor
                        if rms < floor:                 # quiet → track down fast
                            floor = 0.30 * rms + 0.70 * floor
                        else:                           # noisy → creep up slowly
                            floor = 0.0025 * rms + 0.9975 * floor
                        self._mic_floor = max(floor, 1e-4)
                        ratio = rms / self._mic_floor   # how far above ambient
                        g = (ratio - 2.5) / (6.0 - 2.5)             # 2.5x floor→start
                        g = 0.0 if g < 0.0 else (1.0 if g > 1.0 else g)
                        g = g * g * (3.0 - 2.0 * g)                  # smoothstep
                        gain = 0.20 + g * 6.0           # noise→0.2 (tiny), speech→6.2
                        spec = [float(min(1.0,
                                    (max(0.0, float(b.mean()) - 0.0010)) ** 0.5 * gain))
                                for b in bins if b.size]
                    else:
                        spec = []
                    self.ui.set_audio(wave, spec)
            except Exception:
                pass

            with self._speaking_lock:
                jarvis_speaking = self._is_speaking

            if not jarvis_speaking:
                # just-stopped echo tail → stay quiet a moment
                if time.monotonic() < self._speech_tail_until:
                    return
                bargein["loud"] = 0
                bargein["active"] = False
                bargein["preroll"].clear()
            elif self._echo_risk:
                # built-in speakers: full gate, no echo reaches the model
                return
            elif not bargein["active"]:
                # headphones: only a sustained loud interruption gets through
                rms = float((indata.astype("float32") ** 2).mean()) ** 0.5
                if rms >= BARGE_IN_RMS:
                    bargein["loud"] += 1
                    bargein["preroll"].append(indata.tobytes())
                    if bargein["loud"] >= BARGE_IN_FRAMES:
                        bargein["active"] = True      # real barge-in → open mic
                        for chunk in bargein["preroll"]:
                            loop.call_soon_threadsafe(
                                self._enqueue_mic_audio,
                                {"data": chunk, "mime_type": "audio/pcm;rate=16000"})
                        bargein["preroll"].clear()
                else:
                    bargein["loud"] = 0
                    bargein["preroll"].clear()
                return

            data = indata.tobytes()
            loop.call_soon_threadsafe(
                self._enqueue_mic_audio,
                {"data": data, "mime_type": "audio/pcm;rate=16000"}
            )

        # Capture from the BUILT-IN mic, not the Bluetooth headset: opening
        # the mic on a BT device forces it into HFP (call) mode and music
        # turns muddy / unlistenable. Using the built-in mic keeps the BT
        # device output-only, so it stays in hi-fi A2DP. Override with
        # "mic_device" in config ("default" uses the system mic).
        try:
            from actions.audio_devices import resolve_input_device
            mic_pref = json.loads(
                (Path(__file__).resolve().parent / "config" / "api_keys.json")
                .read_text()).get("mic_device", "builtin")
            mic_dev = resolve_input_device(mic_pref)
        except Exception:
            mic_dev = None
        if mic_dev is not None:
            try:
                print(f"[JARVIS] 🎤 Using input device [{mic_dev}] "
                      f"{sd.query_devices(mic_dev)['name']} (hi-fi BT audio)")
            except Exception:
                pass

        # While muted the input device is fully RELEASED (not just ignored):
        # holding a mic open forces Bluetooth headphones into low-quality
        # call mode (HFP) — releasing it lets music return to hi-fi A2DP.
        stream     = None
        open_fails = 0
        err_count  = 0
        try:
            while True:
                # Each iteration is self-healing: a transient PortAudio error
                # (dead pointer -9988 after a device switch / mute) must reset the
                # stream and retry — NEVER crash the whole task group.
                try:
                    if self.ui.muted:
                        if stream is not None:
                            try:
                                stream.stop(); stream.close()
                            except Exception:
                                pass
                            stream = None
                            print("[JARVIS] 🎤 Mic released (muted) — audio back to hi-fi")
                    else:
                        # device switched (e.g. Bluetooth) → stream goes inactive.
                        # Guard .active: an invalid pointer raises PortAudioError.
                        dead = False
                        if stream is not None:
                            try:
                                dead = not stream.active
                            except Exception:
                                dead = True
                        if stream is not None and dead:
                            print("[JARVIS] 🎤 Mic stream died — reopening")
                            try:
                                stream.close()
                            except Exception:
                                pass
                            stream = None
                        if stream is None:
                            try:
                                stream = sd.InputStream(
                                    samplerate=SEND_SAMPLE_RATE,
                                    channels=CHANNELS,
                                    dtype="int16",
                                    blocksize=CHUNK_SIZE,
                                    device=mic_dev,
                                    callback=callback,
                                )
                                stream.start()
                                if open_fails:
                                    print("[JARVIS] 🎤 Mic recovered")
                                else:
                                    print("[JARVIS] 🎤 Mic stream open")
                                open_fails = 0
                            except Exception as e:
                                stream = None
                                open_fails += 1
                                if open_fails in (1, 4):
                                    print(f"[JARVIS] 🎤 Mic unavailable ({e}) — retrying")
                                await asyncio.sleep(1.5)
                                continue

                    # awake window expired → announce standby once
                    if self._wake_detector is not None:
                        awake = self._is_awake()
                        if self._was_awake and not awake:
                            self._was_awake = False
                            self._wake_detector.reset()
                            print("[WakeWord] 💤 Standby — say 'hey Jarvis' to wake me")
                            self.ui.write_log("SYS: Standby — say 'hey Jarvis'.")
                            self._badge("core", "AI CORE\nSTANDBY", "#5ab8cc")
                    err_count = 0
                    await asyncio.sleep(0.3)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    # self-heal: drop the bad stream and keep the loop alive
                    err_count += 1
                    if err_count in (1, 5, 25):
                        print(f"[JARVIS] 🎤 Mic hiccup ({e}) — recovering")
                    try:
                        if stream is not None:
                            stream.close()
                    except Exception:
                        pass
                    stream = None
                    await asyncio.sleep(1.0)
        finally:
            if stream is not None:
                try:
                    stream.stop(); stream.close()
                except Exception:
                    pass

    async def _receive_audio(self):
        print("[JARVIS] 👂 Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():

                    sru = getattr(response, "session_resumption_update", None)
                    if sru and sru.resumable and sru.new_handle:
                        self._resume_handle = sru.new_handle

                    go_away = getattr(response, "go_away", None)
                    if go_away:
                        print(f"[JARVIS] 🔌 Server closing session soon "
                              f"(time left: {go_away.time_left})")

                    if response.data:
                        if not self._silence_turn:   # dropped after a stop phrase
                            self.audio_in_queue.put_nowait(response.data)
                            self._extend_awake(30)   # he's mid-answer — stay awake

                    if response.server_content:
                        sc = response.server_content

                        if sc.input_transcription and sc.input_transcription.text:
                            self._extend_awake(45)   # user is talking

                        if sc.interrupted:
                            # user talked over JARVIS — dump every chunk of
                            # buffered speech so he goes quiet immediately
                            flushed = 0
                            while not self.audio_in_queue.empty():
                                try:
                                    self.audio_in_queue.get_nowait()
                                    flushed += 1
                                except asyncio.QueueEmpty:
                                    break
                            self.set_speaking(False)
                            out_buf = []
                            self._silence_turn = False
                            print(f"[JARVIS] 🤫 Interrupted — flushed {flushed} audio chunks")

                        if sc.output_transcription and sc.output_transcription.text:
                            self.set_speaking(True)
                            txt = sc.output_transcription.text.strip()
                            if txt:
                                out_buf.append(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = sc.input_transcription.text.strip()
                            if txt:
                                in_buf.append(txt)
                                # "shut up / oskot / saker famek / ochh …" WHILE he's
                                # talking → go silent instantly (drop the rest of the turn)
                                with self._speaking_lock:
                                    sp = self._is_speaking
                                if sp and self._is_stop_phrase(" ".join(in_buf)):
                                    self._silence_turn = True
                                    flushed = 0
                                    while not self.audio_in_queue.empty():
                                        try:
                                            self.audio_in_queue.get_nowait(); flushed += 1
                                        except asyncio.QueueEmpty:
                                            break
                                    self.set_speaking(False)
                                    out_buf = []
                                    in_buf = []
                                    print(f"[JARVIS] 🤫 Stop phrase — silenced "
                                          f"({flushed} chunks dropped)")

                        if sc.turn_complete:
                            self.set_speaking(False)
                            self._silence_turn = False   # next turn speaks normally

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self.ui.write_log(f"You: {full_in}")
                                if self._wake_detector is not None and any(
                                        p in full_in.lower() for p in
                                        ("go to sleep", "standby", "stand by",
                                         "va dormir", "mets-toi en veille")):
                                    self._awake_until = 0.0
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            if full_out:
                                self.ui.write_log(f"Jarvis: {full_out}")
                                try:
                                    from actions import telegram_bridge
                                    telegram_bridge.on_turn_output(full_out)
                                except Exception:
                                    pass
                                try:
                                    from actions import app_bridge
                                    app_bridge.on_turn_output(full_out)
                                except Exception:
                                    pass
                                try:
                                    from actions import phone_bridge
                                    phone_bridge.on_turn_output(full_out)
                                except Exception:
                                    pass
                            out_buf = []

                            if full_in and len(full_in) > 5:
                                threading.Thread(
                                    target=_update_memory_async,
                                    args=(full_in, full_out),
                                    daemon=True
                                ).start()

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[JARVIS] 📞 {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )

        except Exception as e:
            if _is_connection_error(e):
                print(f"[JARVIS] 🔌 Live connection dropped (will reconnect): {e}")
            else:
                print(f"[JARVIS] ❌ Recv: {e}")
                traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[JARVIS] 🔊 Play started")

        # The output device can vanish mid-session (Bluetooth headphones
        # switching profiles / disconnecting) — PortAudio then fails with
        # -9986 until re-initialized. Open lazily, retry, reopen on death;
        # never let a dead speaker kill the whole session.
        stream     = None
        open_fails = 0
        try:
            while True:
                chunk = await self.audio_in_queue.get()

                # SILENT MODE (toggled from the HUD) — JARVIS keeps listening and
                # running tools, but his voice is suppressed.
                try:
                    if self.ui.silent:
                        self.set_speaking(False)
                        continue
                except Exception:
                    pass

                # single-voice rule: while the vision module is speaking,
                # the main session's audio is dropped so the two Gemini
                # voices never overlap on the speakers
                try:
                    from actions import screen_processor
                    if screen_processor.vision_is_speaking():
                        self.set_speaking(False)
                        continue
                except Exception:
                    pass

                if stream is None:
                    try:
                        stream = sd.RawOutputStream(
                            samplerate=RECEIVE_SAMPLE_RATE,
                            channels=CHANNELS,
                            dtype="int16",
                            blocksize=CHUNK_SIZE,
                        )
                        stream.start()
                        if open_fails:
                            print("[JARVIS] 🔊 Speaker recovered")
                        open_fails = 0
                    except Exception as e:
                        stream = None
                        open_fails += 1
                        if open_fails in (1, 4):
                            print(f"[JARVIS] 🔇 Speaker unavailable ({e}) — retrying")
                        if open_fails == 4:
                            from actions.audio_io import reset_portaudio
                            reset_portaudio()
                        await asyncio.sleep(1.5)
                        continue   # this chunk is dropped — stale anyway

                try:
                    self.set_speaking(True)
                    await asyncio.to_thread(stream.write, chunk)
                except Exception as e:
                    print(f"[JARVIS] 🔇 Output stream died ({e}) — reopening")
                    try:
                        stream.close()
                    except Exception:
                        pass
                    stream = None
        finally:
            self.set_speaking(False)
            if stream is not None:
                try:
                    stream.stop(); stream.close()
                except Exception:
                    pass

    async def run(self):
        client = genai.Client(
            api_key=_get_api_key(),
            http_options={"api_version": "v1beta"}
        )

        model_idx     = 0
        fail_streak   = 0
        self._offline = False

        while True:
            # no network? don't hammer Google or rotate models — wait for it
            # to return; typed commands are answered by the local brain.
            if not _network_up():
                if not self._offline:
                    self._offline = True
                    print("[JARVIS] 📡 Offline — local brain handles typed commands")
                    self.ui.write_log("SYS: Offline — type to me, the local "
                                      "brain will answer. Voice needs internet.")
                    self._badge("core",  "AI CORE\nOFFLINE", "#ff6b00")
                    self._badge("model", "MODEL\nLOCAL",     "#ffcc00")
                    self.ui.set_state("THINKING")
                await asyncio.sleep(4)
                continue
            if self._offline:
                self._offline = False
                fail_streak   = 0
                print("[JARVIS] 📡 Network restored — reconnecting")
                self.ui.write_log("SYS: Back online — reconnecting.")

            model = LIVE_MODELS[model_idx % len(LIVE_MODELS)]
            session_start = None
            connected = False
            resuming  = bool(self._resume_handle)
            try:
                print(f"[JARVIS] 🔌 Connecting ({model.split('/')[-1]})...")
                self.ui.set_state("THINKING")
                self._badge("core", "AI CORE\nBOOTING", "#ffcc00")
                config    = self._build_config()

                async with (
                    client.aio.live.connect(model=model, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    connected           = True
                    session_start       = time.time()
                    self.session        = session
                    self._loop          = asyncio.get_event_loop()
                    self.audio_in_queue = asyncio.Queue()
                    self.out_queue      = asyncio.Queue(maxsize=32)

                    if resuming:
                        print("[JARVIS] ✅ Connected (session resumed).")
                        self.ui.write_log("SYS: JARVIS back online — conversation resumed.")
                    else:
                        print("[JARVIS] ✅ Connected.")
                        self.ui.write_log("SYS: JARVIS online.")
                    self.ui.set_state("LISTENING")

                    self._badge("core", "AI CORE\nACTIVE", "#00ff88")
                    self._badge("model", f"MODEL\n{self._model_short(model)}", "#00d4ff")
                    try:
                        cfg = json.loads(API_CONFIG_PATH.read_text(encoding="utf-8"))
                        if str(cfg.get("telegram_bot_token", "")).strip():
                            self._badge("bridge", "BRIDGE\nLOCAL", "#00ff88")
                        else:
                            self._badge("bridge", "BRIDGE\nOFF", "#3a8a9a")
                    except Exception:
                        pass

                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    if not resuming:
                        tg.create_task(self._maybe_suggest_habit())

            except Exception as e:
                leaves = _flatten_exceptions(e)
                if leaves and all(_is_connection_error(x) for x in leaves):
                    print(f"[JARVIS] 🔌 Session ended ({leaves[0]})")
                    self.ui.write_log("SYS: Connection lost — reconnecting...")
                else:
                    print(f"[JARVIS] ⚠️ {e}")
                    traceback.print_exc()

                if not connected and self._resume_handle:
                    print("[JARVIS] ⚠️ Resume handle rejected — starting a fresh session.")
                    self._resume_handle = None

            self.session = None

            # Model failover: two sessions in a row dying within 30s means
            # the model itself is broken (e.g. server-side 1011) — rotate.
            # Network outages don't count against the model.
            alive = (time.time() - session_start) if session_start else 0
            if not _network_up():
                pass
            elif alive < 30:
                fail_streak += 1
                if fail_streak >= 2:
                    model_idx  += 1
                    fail_streak = 0
                    self._resume_handle = None  # handles don't transfer between models
                    nxt = LIVE_MODELS[model_idx % len(LIVE_MODELS)].split('/')[-1]
                    print(f"[JARVIS] 🔁 {model.split('/')[-1]} keeps failing — switching to {nxt}")
                    self.ui.write_log(f"SYS: Model unstable — switching to {nxt}")
            else:
                fail_streak = 0

            self.set_speaking(False)
            self.ui.set_state("THINKING")
            self._badge("core", "AI CORE\nLINK LOST", "#ff3355")
            print("[JARVIS] 🔄 Reconnecting in 3s...")
            await asyncio.sleep(3)

def main():
    ui = JarvisUI("face.png")

    def runner():
        ui.wait_for_api_key()
        jarvis = JarvisLive(ui)
        try:
            from actions import telegram_bridge
            telegram_bridge.set_app(jarvis)
        except Exception:
            pass
        try:
            from actions import app_bridge
            app_bridge.set_app(jarvis)
        except Exception:
            pass
        try:
            from actions import phone_bridge
            phone_bridge.set_app(jarvis)
        except Exception:
            pass
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\n🔴 Shutting down...")

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()


if __name__ == "__main__":
    from actions.typing_utils import detect_layout
    detect_layout()
    from actions.telegram_bridge import start_telegram_bridge
    start_telegram_bridge()
    from actions.app_bridge import start_app_bridge
    start_app_bridge()
    from actions.phone_bridge import start_phone_bridge
    start_phone_bridge()
    main()