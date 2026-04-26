import importlib
import json
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
import webbrowser
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox

try:
    import pyautogui
except Exception:
    pyautogui = None

try:
    import sounddevice as sd
except Exception:
    sd = None

try:
    from google import genai
except Exception:
    genai = None

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "egor_config.json"
NOTES_DIR = BASE_DIR / "egor_notes"
SCREENSHOTS_DIR = BASE_DIR / "screenshots"
VOICE_PACKAGES = ["google-genai", "sounddevice", "pyautogui", "pillow"]

APP = {
    "chrome": "start chrome",
    "edge": "start msedge",
    "notepad": "start notepad",
    "explorer": "start explorer",
    "powershell": "start powershell",
    "браузер": "start msedge",
    "блокнот": "start notepad",
    "проводник": "start explorer",
}

SITE = {
    "google": "https://google.com",
    "github": "https://github.com",
    "youtube": "https://youtube.com",
    "гугл": "https://google.com",
    "ютуб": "https://youtube.com",
}


class EgorAssistant:
    def __init__(self):
        self.cfg = self._load_cfg()
        self.ai = None
        self.hist = []
        self.voice_lock = threading.Lock()
        self.voice_worker = None
        self.continuous_voice_thread = None
        self.listening_event = threading.Event()
        self.speaking_event = threading.Event()

        self.root = tk.Tk()
        self.root.title("Егор")
        self.root.geometry("1160x780")
        self.root.minsize(960, 640)
        self.root.configure(bg="#f4f1ea")

        self.palette = {
            "bg": "#f4f1ea",
            "panel": "#fbf8f2",
            "panel_alt": "#efe9dc",
            "text": "#1f1f1c",
            "muted": "#6e675d",
            "line": "#ddd3c0",
            "accent": "#1e5f4e",
            "danger": "#a24538",
            "input": "#ffffff",
        }

        self.status = tk.StringVar(value="Готов к командам")
        self.workdir = tk.StringVar(value=str(BASE_DIR))
        self.cmd = tk.StringVar()
        self.api = tk.StringVar(value=self.cfg.get("google_ai_api_key", ""))
        self.py = tk.StringVar(value=self.cfg.get("python_path", ""))
        self.voice = tk.BooleanVar(value=bool(self.cfg.get("voice_output", True)))
        self.continuous_voice = tk.BooleanVar(value=bool(self.cfg.get("continuous_voice", False)))

        self._ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._sys("Егор запущен. Можно писать команды, запускать голосовой ввод и включать постоянное прослушивание.")
        if self.continuous_voice.get():
            self._toggle_continuous_voice()

    def _ui(self):
        main = tk.Frame(self.root, bg=self.palette["bg"])
        main.pack(fill="both", expand=True, padx=18, pady=18)

        left = tk.Frame(main, bg=self.palette["bg"])
        left.pack(side="left", fill="both", expand=True)

        right = tk.Frame(main, bg=self.palette["panel"], width=340, highlightbackground=self.palette["line"], highlightthickness=1)
        right.pack(side="right", fill="y", padx=(16, 0))
        right.pack_propagate(False)

        header = tk.Frame(left, bg=self.palette["panel"], highlightbackground=self.palette["line"], highlightthickness=1)
        header.pack(fill="x")
        tk.Label(header, text="Егор", font=("Segoe UI Semibold", 22), bg=self.palette["panel"], fg=self.palette["text"]).pack(anchor="w", padx=18, pady=(18, 2))
        tk.Label(header, text="Минималистичный локальный ассистент для команд, Gemini и фонового голосового режима.", font=("Segoe UI", 10), bg=self.palette["panel"], fg=self.palette["muted"]).pack(anchor="w", padx=18, pady=(0, 18))

        console_wrap = tk.Frame(left, bg=self.palette["panel"], highlightbackground=self.palette["line"], highlightthickness=1)
        console_wrap.pack(fill="both", expand=True, pady=(14, 14))
        self.log = tk.Text(console_wrap, bg=self.palette["panel"], fg=self.palette["text"], insertbackground=self.palette["text"], wrap="word", borderwidth=0, relief="flat", font=("Consolas", 11), padx=18, pady=18)
        self.log.pack(fill="both", expand=True)
        self.log.config(state="disabled")
        for tag, color in [("user", self.palette["text"]), ("assistant", self.palette["accent"]), ("system", "#8b6a2d"), ("error", self.palette["danger"])]:
            self.log.tag_configure(tag, foreground=color)

        work_row = tk.Frame(left, bg=self.palette["bg"])
        work_row.pack(fill="x", pady=(0, 10))
        tk.Label(work_row, text="Рабочая папка", fg=self.palette["muted"], bg=self.palette["bg"], font=("Segoe UI", 10)).pack(side="left")
        tk.Entry(work_row, textvariable=self.workdir, bg=self.palette["input"], fg=self.palette["text"], insertbackground=self.palette["text"], relief="flat", borderwidth=0, font=("Segoe UI", 10)).pack(side="left", fill="x", expand=True, padx=10, ipady=9)
        self._button(work_row, "Выбрать", self._pick_dir, secondary=True).pack(side="right")

        input_card = tk.Frame(left, bg=self.palette["panel"], highlightbackground=self.palette["line"], highlightthickness=1)
        input_card.pack(fill="x")
        row = tk.Frame(input_card, bg=self.palette["panel"])
        row.pack(fill="x", padx=16, pady=16)

        self.entry = tk.Entry(row, textvariable=self.cmd, bg=self.palette["input"], fg=self.palette["text"], insertbackground=self.palette["text"], relief="flat", borderwidth=0, font=("Segoe UI", 12))
        self.entry.pack(side="left", fill="x", expand=True, ipady=11)
        self.entry.bind("<Return>", self._submit)
        self._button(row, "Отправить", self._submit).pack(side="left", padx=(10, 0))
        self._button(row, "Сказать", self._start_single_voice, secondary=True).pack(side="left", padx=(10, 0))
        self.listen_btn = self._button(row, "Старт прослушивания" if not self.continuous_voice.get() else "Стоп прослушивания", self._toggle_continuous_voice, secondary=True)
        self.listen_btn.pack(side="left", padx=(10, 0))

        status_row = tk.Frame(input_card, bg=self.palette["panel"])
        status_row.pack(fill="x", padx=16, pady=(0, 16))
        tk.Label(status_row, textvariable=self.status, anchor="w", fg=self.palette["muted"], bg=self.palette["panel"], font=("Segoe UI", 10)).pack(fill="x")

        self._section(right, "Python")
        self._subtext(right, "Путь к `python.exe`. Если пусто, используется текущий интерпретатор.")
        tk.Entry(right, textvariable=self.py, bg=self.palette["input"], fg=self.palette["text"], insertbackground=self.palette["text"], relief="flat", borderwidth=0, font=("Segoe UI", 10)).pack(fill="x", padx=16, pady=(8, 8), ipady=8)
        py_row = tk.Frame(right, bg=self.palette["panel"])
        py_row.pack(fill="x", padx=16, pady=(0, 12))
        self._button(py_row, "Выбрать python.exe", self._pick_python, secondary=True).pack(side="left", fill="x", expand=True)
        self._button(py_row, "Проверить", lambda: threading.Thread(target=self._test_python, daemon=True).start()).pack(side="left", padx=(8, 0))

        self._button(right, "Установить голосовые пакеты", lambda: threading.Thread(target=self._install_voice_packages, daemon=True).start(), secondary=True).pack(fill="x", padx=16, pady=(0, 14))

        self._section(right, "Gemini")
        self._subtext(right, "API-ключ из Google AI Studio для ответов и расшифровки речи.")
        tk.Entry(right, textvariable=self.api, bg=self.palette["input"], fg=self.palette["text"], insertbackground=self.palette["text"], relief="flat", borderwidth=0, show="*", font=("Segoe UI", 10)).pack(fill="x", padx=16, pady=(8, 8), ipady=8)
        self._button(right, "Сохранить настройки", self._save_settings).pack(fill="x", padx=16, pady=3)
        self._button(right, "Проверить Gemini", lambda: threading.Thread(target=self._test_ai, daemon=True).start(), secondary=True).pack(fill="x", padx=16, pady=3)
        self._button(right, "Разовый голосовой ввод", self._start_single_voice, secondary=True).pack(fill="x", padx=16, pady=3)

        tk.Checkbutton(right, text="Озвучивать ответы", variable=self.voice, command=self._save_settings, bg=self.palette["panel"], fg=self.palette["text"], activebackground=self.palette["panel"], activeforeground=self.palette["text"], selectcolor=self.palette["panel"], font=("Segoe UI", 10)).pack(anchor="w", padx=12, pady=(10, 4))
        tk.Checkbutton(right, text="Включать постоянное прослушивание при запуске", variable=self.continuous_voice, command=self._on_autostart_toggle, bg=self.palette["panel"], fg=self.palette["text"], activebackground=self.palette["panel"], activeforeground=self.palette["text"], selectcolor=self.palette["panel"], font=("Segoe UI", 10), wraplength=290, justify="left").pack(anchor="w", padx=12, pady=(0, 14))

        self._section(right, "Примеры")
        for example in ["python --version", "python_pip install google-genai sounddevice pyautogui pillow", "python_run main.py", "спроси как улучшить мой ПК", "powershell Get-Process", "скриншот", "голос"]:
            self._button(right, example, lambda value=example: self.cmd.set(value), secondary=True, anchor="w").pack(fill="x", padx=16, pady=3)

    def _button(self, parent, text, command, secondary=False, anchor="center"):
        bg = self.palette["panel_alt"] if secondary else self.palette["accent"]
        fg = self.palette["text"] if secondary else "#f6f5f1"
        active_bg = "#e8dfcf" if secondary else "#184b3e"
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg, activebackground=active_bg, activeforeground=fg, relief="flat", borderwidth=0, font=("Segoe UI Semibold", 10), padx=12, pady=8, anchor=anchor, cursor="hand2")

    def _section(self, parent, title):
        tk.Label(parent, text=title, fg=self.palette["text"], bg=self.palette["panel"], font=("Segoe UI Semibold", 14)).pack(anchor="w", padx=16, pady=(16, 6))

    def _subtext(self, parent, text):
        tk.Label(parent, text=text, fg=self.palette["muted"], bg=self.palette["panel"], font=("Segoe UI", 9), wraplength=292, justify="left").pack(anchor="w", padx=16)

    def _load_cfg(self):
        if not CONFIG_PATH.exists():
            return {}
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self):
        self.cfg = {
            "google_ai_api_key": self.api.get().strip(),
            "python_path": self.py.get().strip(),
            "voice_output": bool(self.voice.get()),
            "continuous_voice": bool(self.continuous_voice.get()),
        }
        CONFIG_PATH.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        self.ai = None
        self._sys("Настройки сохранены.")

    def _on_autostart_toggle(self):
        self._save_settings()
        if self.continuous_voice.get() and not self.listening_event.is_set():
            self._sys("Автозапуск постоянного прослушивания включён. Нажми кнопку старта, если хочешь запустить прямо сейчас.")

    def _set_status(self, text):
        self.root.after(0, lambda: self.status.set(text))

    def _pick_dir(self):
        path = filedialog.askdirectory(initialdir=self.workdir.get() or str(BASE_DIR))
        if path:
            self.workdir.set(path)
            self._sys(f"Рабочая папка изменена: {path}")

    def _pick_python(self):
        path = filedialog.askopenfilename(title="Выбери python.exe", filetypes=[("EXE", "*.exe"), ("All", "*.*")])
        if path:
            self.py.set(path)
            self._save_settings()

    def _submit(self, event=None):
        command = self.cmd.get().strip()
        if not command:
            return
        self.cmd.set("")
        self._log(f"Вы: {command}", "user")
        self._set_status("Выполняю команду...")
        threading.Thread(target=self._process, args=(command,), daemon=True).start()

    def _process(self, command):
        try:
            result = self.execute_command(command)
            self.root.after(0, lambda: self._log(f"Егор: {result}", "assistant"))
        except Exception as exc:
            error_text = str(exc)
            self.root.after(0, lambda: self._log(f"Ошибка: {error_text}", "error"))
        finally:
            self._set_status("Готов к командам")

    def execute_command(self, command):
        lowered = command.lower().strip()

        if lowered.startswith(("спроси ", "ai ", "gemini ")):
            prompt = re.sub(r"^(спроси|ai|gemini)\s+", "", command, flags=re.I).strip()
            return self._ask_gemini(prompt)

        if lowered in {"голос", "voice"}:
            self._start_single_voice()
            return "Запускаю разовый голосовой ввод."

        if lowered in {"слушай", "слушай постоянно", "continuous voice", "listen"}:
            if not self.listening_event.is_set():
                self._toggle_continuous_voice()
            return "Постоянное прослушивание включено."

        if lowered in {"стоп голос", "стоп слушать", "stop listening"}:
            if self.listening_event.is_set():
                self._toggle_continuous_voice()
                return "Постоянное прослушивание остановлено."
            return "Прослушивание уже было выключено."

        if lowered.startswith("python_run "):
            return self._run_python_script(command[11:].strip())

        if lowered.startswith("python_pip "):
            return self._run_python_pip(command[11:].strip())

        if lowered.startswith("python "):
            return self._run_python_command(command[7:].strip())

        if lowered.startswith(("открой ", "open ", "запусти ")):
            target = re.sub(r"^(открой|open|запусти)\s+", "", lowered).strip()
            return self._open_target(target)

        if lowered.startswith(("сайт ", "site ")):
            target = re.sub(r"^(сайт|site)\s+", "", lowered).strip()
            return self._open_site(target)

        if lowered.startswith(("найди ", "search ")):
            query = re.sub(r"^(найди|search)\s+", "", command, flags=re.I).strip()
            return self._search_web(query)

        if lowered in {"ip", "мой ip", "ip адрес", "computer info", "инфо о пк"}:
            return self._system_info()

        if lowered.startswith(("список файлов", "list files")):
            return self._list_files()

        if lowered.startswith(("открой папку ", "open folder ")):
            target = re.sub(r"^(открой папку|open folder)\s+", "", command, flags=re.I).strip()
            return self._open_folder(target)

        if lowered.startswith(("создай заметку ", "note ")):
            text = re.sub(r"^(создай заметку|note)\s+", "", command, flags=re.I).strip()
            return self._create_note(text)

        if lowered.startswith(("прочитай файл ", "read file ")):
            target = re.sub(r"^(прочитай файл|read file)\s+", "", command, flags=re.I).strip()
            return self._read_file(target)

        if lowered.startswith(("powershell ", "ps ")):
            script = re.sub(r"^(powershell|ps)\s+", "", command, flags=re.I).strip()
            return self._run_powershell(script)

        if lowered.startswith(("выполни ", "run ")):
            program = re.sub(r"^(выполни|run)\s+", "", command, flags=re.I).strip()
            return self._run_program(program)

        if lowered.startswith(("напечатай ", "type ")):
            text = re.sub(r"^(напечатай|type)\s+", "", command, flags=re.I).strip()
            return self._type_text(text)

        if lowered in {"скриншот", "screenshot"}:
            return self._take_screenshot()

        if lowered in {"блокировка", "lock"}:
            return self._confirm("Заблокировать компьютер?", self._lock_pc)

        if lowered in {"перезагрузка", "restart"}:
            return self._confirm("Перезагрузить компьютер?", self._restart_pc)

        if lowered in {"выключи компьютер", "shutdown", "выключение"}:
            return self._confirm("Выключить компьютер?", self._shutdown_pc)

        if self.api.get().strip():
            return self._ask_gemini(command)

        return "Команда не распознана. Попробуй `python --version`, `python_run main.py` или добавь API-ключ для Gemini."

    def _python_exe(self):
        raw = self.py.get().strip()
        if not raw:
            current = Path(sys.executable)
            if current.exists():
                return str(current)
            raise RuntimeError("Сначала укажи путь к python.exe справа.")

        path = Path(raw).expanduser()
        if not path.exists():
            raise RuntimeError(f"Путь не найден: {path}")

        if path.name.lower() == "python.exe":
            return str(path)

        if path.suffix.lower() == ".exe" and path.name.lower().startswith("python-"):
            found = list(path.parent.rglob("python.exe"))
            if found:
                real_python = str(found[0])
                self.py.set(real_python)
                self._save_settings()
                return real_python
            raise RuntimeError("Сейчас выбран установщик Python. Нужен именно `python.exe`.")

        raise RuntimeError("Нужно выбрать именно `python.exe`, а не другой `.exe`.")

    def _run_python(self, args, timeout=60):
        return subprocess.run([self._python_exe(), *args], capture_output=True, text=True, cwd=str(self._workspace()), timeout=timeout)

    def _test_python(self):
        self._set_status("Проверяю путь к Python...")
        try:
            msg = self._run_python_command("--version")
            self.root.after(0, lambda: messagebox.showinfo("Егор", f"Python найден:\n\n{msg}"))
        except Exception as exc:
            error_text = str(exc)
            self.root.after(0, lambda: messagebox.showerror("Егор", f"Ошибка Python:\n{error_text}"))
        finally:
            self._set_status("Готов к командам")

    def _run_python_command(self, args_line):
        args = shlex.split(args_line, posix=False) if args_line else []
        cp = self._run_python(args)
        output = (cp.stdout or cp.stderr or "").strip()
        return (output or "Команда Python выполнена без вывода.")[:2000]

    def _run_python_pip(self, args_line):
        args = shlex.split(args_line, posix=False) if args_line else []
        cp = self._run_python(["-m", "pip", *args], timeout=300)
        self._refresh_optional_modules()
        output = (cp.stdout or cp.stderr or "").strip()
        return (output or "Команда pip выполнена без вывода.")[:3000]

    def _refresh_optional_modules(self):
        global genai, sd, pyautogui
        if genai is None:
            try:
                genai = importlib.import_module("google.genai")
            except Exception:
                pass
        if sd is None:
            try:
                sd = importlib.import_module("sounddevice")
            except Exception:
                pass
        if pyautogui is None:
            try:
                pyautogui = importlib.import_module("pyautogui")
            except Exception:
                pass

    def _install_voice_packages(self):
        self._set_status("Устанавливаю пакеты для голоса...")
        try:
            msg = self._run_python_pip("install " + " ".join(VOICE_PACKAGES))
            self.root.after(0, lambda: self._log(f"Егор: {msg}", "assistant"))
        except Exception as exc:
            error_text = str(exc)
            self.root.after(0, lambda: self._log(f"Ошибка: {error_text}", "error"))
        finally:
            self._set_status("Готов к командам")

    def _run_python_script(self, target):
        if not target:
            return "Укажи файл для запуска, например: `python_run main.py`."
        path = Path(target).expanduser()
        if not path.is_absolute():
            path = self._workspace() / path
        if not path.exists():
            return f"Файл не найден: {path}"
        subprocess.Popen([self._python_exe(), str(path)], cwd=str(path.parent))
        return f"Запустил через Python: {path}"

    def _ai_client(self):
        key = self.api.get().strip()
        if not key:
            raise RuntimeError("Сначала добавь API-ключ Google AI Studio.")
        self._refresh_optional_modules()
        if genai is None:
            raise RuntimeError("Пакет `google-genai` не установлен.")
        if self.ai is None:
            self.ai = genai.Client(api_key=key)
        return self.ai

    def _test_ai(self):
        self._set_status("Проверяю подключение к Gemini...")
        try:
            msg = self._ask_gemini("Ответь одной короткой фразой: подключение успешно.")
            self.root.after(0, lambda: messagebox.showinfo("Егор", f"Gemini отвечает:\n\n{msg}"))
        except Exception as exc:
            error_text = str(exc)
            self.root.after(0, lambda: messagebox.showerror("Егор", f"Ошибка подключения:\n{error_text}"))
        finally:
            self._set_status("Готов к командам")

    def _ask_gemini(self, prompt):
        response = self._ai_client().models.generate_content(
            model="gemini-2.5-flash",
            contents=["Ты ассистент Егор. Отвечай по-русски кратко и по делу.", *self.hist[-6:], f"Пользователь: {prompt}"],
        )
        answer = (getattr(response, "text", "") or "").strip() or "Gemini не вернул текстовый ответ."
        self.hist.extend([f"Пользователь: {prompt}", f"Егор: {answer}"])
        self.hist = self.hist[-12:]
        if self.voice.get() and not self.listening_event.is_set():
            threading.Thread(target=self._speak, args=(answer,), daemon=True).start()
        return answer

    def _start_single_voice(self):
        if self.voice_worker and self.voice_worker.is_alive():
            self._sys("Голосовой запрос уже выполняется.")
            return
        self.voice_worker = threading.Thread(target=self._voice_flow, daemon=True)
        self.voice_worker.start()

    def _voice_flow(self):
        with self.voice_lock:
            self._set_status("Слушаю тебя...")
            try:
                txt = self._transcribe()
                if not txt:
                    self.root.after(0, lambda: self._log("Ошибка: не удалось распознать речь.", "error"))
                    return
                self.root.after(0, lambda: self._log(f"Вы (голос): {txt}", "user"))
                ans = self._ask_gemini(txt)
                self.root.after(0, lambda: self._log(f"Егор: {ans}", "assistant"))
            except Exception as exc:
                error_text = str(exc)
                self.root.after(0, lambda: self._log(f"Ошибка: {error_text}", "error"))
            finally:
                self._set_status("Готов к командам")

    def _toggle_continuous_voice(self):
        if self.listening_event.is_set():
            self.listening_event.clear()
            self.listen_btn.config(text="Старт прослушивания")
            self.continuous_voice.set(False)
            self._save_settings()
            self._sys("Постоянное прослушивание выключено.")
            return

        self.listening_event.set()
        self.listen_btn.config(text="Стоп прослушивания")
        self.continuous_voice.set(True)
        self._save_settings()
        self._sys("Постоянное прослушивание включено. Ассистент будет циклически слушать короткими фрагментами.")
        self.continuous_voice_thread = threading.Thread(target=self._continuous_voice_loop, daemon=True)
        self.continuous_voice_thread.start()

    def _continuous_voice_loop(self):
        while self.listening_event.is_set():
            if self.speaking_event.is_set():
                time.sleep(0.4)
                continue
            try:
                self._set_status("Постоянно слушаю...")
                text = self._transcribe(seconds=4)
                normalized = " ".join(text.split()).strip()
                if normalized and len(normalized) > 1:
                    self.root.after(0, lambda value=normalized: self._log(f"Вы (постоянный режим): {value}", "user"))
                    answer = self._ask_gemini(normalized)
                    self.root.after(0, lambda value=answer: self._log(f"Егор: {value}", "assistant"))
            except Exception as exc:
                self.root.after(0, lambda value=str(exc): self._log(f"Ошибка: {value}", "error"))
                time.sleep(1.2)
            finally:
                if self.listening_event.is_set():
                    self._set_status("Постоянно слушаю...")
                else:
                    self._set_status("Готов к командам")
            time.sleep(0.35)

    def _transcribe(self, seconds=6):
        self._refresh_optional_modules()
        if sd is None:
            raise RuntimeError("Пакет `sounddevice` не установлен.")
        client = self._ai_client()
        rate = 16000
        recording = sd.rec(int(seconds * rate), samplerate=rate, channels=1, dtype="int16")
        sd.wait()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
            path = Path(tmp.name)
        try:
            with wave.open(str(path), "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(rate)
                wav_file.writeframes(recording.tobytes())
            uploaded = client.files.upload(file=str(path))
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=["Сделай точную расшифровку речи из этого аудио. Если речь неразборчива или тишина, верни пустую строку.", uploaded],
            )
            return (getattr(response, "text", "") or "").strip()
        finally:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass

    def _speak(self, text):
        spoken = text.strip()[:900].replace("'", "''")
        if not spoken:
            return
        ps = "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; " + f"$s.Speak('{spoken}')"
        self.speaking_event.set()
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=30)
        except Exception:
            pass
        finally:
            self.speaking_event.clear()

    def _open_target(self, target):
        if target in SITE:
            return self._open_site(target)
        if target in APP:
            subprocess.Popen(APP[target], shell=True)
            return f"Открыл: {target}."
        if target.startswith(("http://", "https://", "www.")):
            return self._open_site(target)
        subprocess.Popen(f'start "" "{target}"', shell=True)
        return f"Попытался открыть: {target}."

    def _open_site(self, target):
        url = SITE.get(target, target)
        if not re.match(r"^https?://", url):
            url = f"https://{url}"
        webbrowser.open(url)
        return f"Открыл сайт: {url}"

    def _search_web(self, query):
        if not query:
            return "Нужен поисковый запрос."
        webbrowser.open("https://www.google.com/search?q=" + query.replace(" ", "+"))
        return f"Открыл поиск Google по запросу: {query}"

    def _system_info(self):
        host = socket.gethostname()
        try:
            ip = socket.gethostbyname(host)
        except Exception:
            ip = "не определён"
        return f"Имя компьютера: {host}. Локальный IP: {ip}. Рабочая папка: {self.workdir.get()}"

    def _workspace(self):
        path = Path(self.workdir.get()).expanduser()
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _list_files(self):
        items = sorted(self._workspace().iterdir(), key=lambda item: (item.is_file(), item.name.lower()))
        if not items:
            return f"Папка {self._workspace()} пуста."
        body = "\n".join(f"{'[DIR]' if item.is_dir() else '[FILE]'} {item.name}" for item in items[:20])
        suffix = "" if len(items) <= 20 else f"\nПоказаны первые 20 из {len(items)}."
        return "Содержимое папки:\n" + body + suffix

    def _open_folder(self, target):
        aliases = {
            "desktop": Path.home() / "Desktop",
            "downloads": Path.home() / "Downloads",
            "documents": Path.home() / "Documents",
            "project": self._workspace(),
            "рабочий стол": Path.home() / "Desktop",
            "загрузки": Path.home() / "Downloads",
            "документы": Path.home() / "Documents",
            "проект": self._workspace(),
        }
        path = aliases.get(target.lower(), Path(target).expanduser())
        if not path.exists():
            return f"Папка не найдена: {path}"
        subprocess.Popen(f'explorer "{path}"')
        return f"Открыл папку: {path}"

    def _create_note(self, text):
        if not text:
            return "Текст заметки пуст."
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
        path = NOTES_DIR / f"note_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        path.write_text(text + "\n", encoding="utf-8")
        return f"Заметка сохранена: {path}"

    def _read_file(self, target):
        path = Path(target).expanduser()
        if not path.is_absolute():
            path = self._workspace() / path
        if not path.exists() or not path.is_file():
            return f"Файл не найден: {path}"
        text = path.read_text(encoding="utf-8", errors="replace")
        suffix = "\n... [обрезано]" if len(text) > 1500 else ""
        return f"Файл {path.name}:\n{text[:1500]}{suffix}"

    def _run_powershell(self, cmd):
        if not cmd:
            return "Команда PowerShell пустая."
        cp = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=30)
        output = (cp.stdout or cp.stderr or "").strip()
        return (output or "Команда выполнена без вывода.")[:2000]

    def _run_program(self, cmd):
        if not cmd:
            return "Команда запуска пустая."
        subprocess.Popen(shlex.split(cmd, posix=False), cwd=str(self._workspace()))
        return f"Запустил: {cmd}"

    def _type_text(self, text):
        self._refresh_optional_modules()
        if not text:
            return "Текст пуст."
        if pyautogui is None:
            return "Модуль `pyautogui` не установлен."
        self.root.after(0, lambda: messagebox.showinfo("Егор", "Через 3 секунды текст будет напечатан в активном окне."))
        threading.Event().wait(3)
        pyautogui.write(text, interval=0.02)
        return "Текст напечатан в активное окно."

    def _take_screenshot(self):
        self._refresh_optional_modules()
        if pyautogui is None:
            return "Модуль `pyautogui` не установлен."
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        image_path = SCREENSHOTS_DIR / f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        pyautogui.screenshot().save(image_path)
        return f"Скриншот сохранён: {image_path}"

    def _confirm(self, question, action):
        if not messagebox.askyesno("Подтверждение", question):
            return "Действие отменено."
        action()
        return "Команда отправлена системе."

    @staticmethod
    def _lock_pc():
        subprocess.Popen("rundll32.exe user32.dll,LockWorkStation", shell=True)

    @staticmethod
    def _restart_pc():
        subprocess.Popen("shutdown /r /t 0", shell=True)

    @staticmethod
    def _shutdown_pc():
        subprocess.Popen("shutdown /s /t 0", shell=True)

    def _log(self, text, tag):
        self.log.config(state="normal")
        self.log.insert("end", text + "\n\n", tag)
        self.log.see("end")
        self.log.config(state="disabled")

    def _sys(self, text):
        self._log(f"Система: {text}", "system")

    def _on_close(self):
        self.listening_event.clear()
        self.root.destroy()

    def run(self):
        self.entry.focus_set()
        self.root.mainloop()


if __name__ == "__main__":
    EgorAssistant().run()
