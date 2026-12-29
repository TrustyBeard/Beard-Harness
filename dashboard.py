"""Zero-dependency local web UI for beard-harness (ARCHITECTURE.md §5).

Stdlib only: ``http.server.ThreadingHTTPServer`` bound strictly to
``cfg.dashboard.host:port`` (default ``127.0.0.1:8090``).

Routes:
  * ``/``            single-page HTML/CSS/JS app, auto-refresh every 3 s
  * ``/api/state``   JSON: config view, state file, tasks board, GPU, queue, progress
  * ``/api/commits`` JSON: last N commits via ``git log`` (default 20)
  * ``/api/report``  rendered ``MORNING_REPORT.md`` as HTML, or 404 JSON
  * ``/api/runtime`` GET/POST: the ``.harness_runtime.json`` overlay (§10.1)
  * ``/api/logs``    GET: bounded tail of a named log file (§10.4)
  * ``/api/roles``   GET: role catalog for the Studio selectors (§11.4)
  * ``/api/schedule`` POST: cutoff / No-Cutoff overlay write (§11.4)
  * ``/api/queue/reorder`` POST: reorder ``projects_queue.json`` (§11.4)
  * ``/api/architect/chat``    POST: Architect Studio chat (§8.1, §11.4)
  * ``/api/architect/compile`` POST: Architect Studio compile (§8.1, §11.4)
  * ``/api/architect/queue``   POST: Architect Studio queue (§8.1)
 * ``/api/architect/detect-self`` POST: probe whether the target folder is
     beard-harness itself (§13.3, §13.5)
 * ``/api/architect/custom-architecture`` POST: read/write the per-project
     rules file inside the user-chosen target (§13.4)
 * ``/api/architect/scan-prompts`` POST: enumerate the target's prompts/
     folder into dependency-ordered batch prompt records (§35)
 * ``/api/architect/batch-prompts`` POST: turn selected prompts/ files into
     depends_on-chained TDD tickets + a path-deduped queue entry (§35)
  * ``/api/merge``          POST: merge a finished agent build branch into a
    queued project with an automatic backup (§12.4)
  * ``/api/merge/rollback`` POST: undo the last merge via git reset (§12.4)

Read-only except for the explicit Architect Studio compile target and
``projects_queue.json`` (§8.1), and the §12.4 merge endpoints' explicit
queued-project targets (protected by an automatic backup + rollback).
The §13.4 rules endpoint writes exactly ``CUSTOM_ARCHITECTURE.md`` inside
the user-chosen target folder. The §35 batch-prompts endpoint appends
tickets to the target project's ``tasks.json`` inside the user-chosen
folder and enqueues that folder through the path-deduped queue seam.
"""

from __future__ import annotations

import argparse
import atexit
import config
import copy
import fcntl
import html as _html
import inspect
import json
import os
import re
import server_ctl
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import visual_qa
import write_guard
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "DEFAULT_COMMITS",
    "MAX_COMMITS",
    "REPORT_FILENAME",
    "TASKS_FILENAME",
    "QUEUE_FILE",
    "DashboardHandler",
    "render_markdown",
    "markdown_to_html",
    "build_state",
    "get_state",
    "collect_state",
    "get_gpu_info",
    "gpu_info",
    "get_gpu_telemetry",
    "get_commits",
    "list_commits",
    "fetch_commits",
    "index_html",
    "create_server",
    "make_server",
    "build_server",
    "serve",
    "run_server",
    "run_dashboard",
    "main",
    "architect_chat_send",
    "architect_compile",
    "architect_enqueue",
    "architect_detect_self",
    "architect_custom_architecture",
    "roles_catalog",
    "reorder_projects",
    "spawn_queue_runner",
    "chat_completion",
    "ensure_server",
    "resolve_endpoint",
    "MERGE_STATE_FILE",
    "read_merge_state",
    "write_merge_state",
    "find_merge_ready_projects",
    "merge_completed_build",
    "rollback_last_merge",
    "visual_qa_start",
    "visual_qa_stop",
    "visual_qa_stop_requested",
]

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8090
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
DEFAULT_COMMITS = 20
MAX_COMMITS = 100
DEFAULT_STATE_FILE = ".harness_state.json"
REPORT_FILENAME = "MORNING_REPORT.md"
TASKS_FILENAME = "tasks.json"
QUEUE_FILE = "projects_queue.json"
_QUEUE_RUNNER_LOCK = Path(__file__).resolve().parent / ".queue_runner.lock"
_SHUTDOWN_GRACE_SEC = 0.3  # T81 (§31): flush grace before server.shutdown
_MAX_JSON_BODY_BYTES = 10 * 1024 * 1024
ANALYTICS_FILENAME = ".harness_analytics.json"
# T78 (§28): live build narration feed + preserved-chat approve divider.
_INACTIVE_BUILD_FEED = {"active": False, "completed_count": 0,
                        "total_count": 0, "current_step_plain": "",
                        "milestone_updates": [], "pacing_note": "",
                        "eta": None}
_APPROVE_DIVIDER = ("Plan approved — building your project now. "
                    "Scroll up anytime to review our discussion or ask "
                    "questions below.")
NEXT_STEP_HEADER = "## Next-Step Upgrade & Polish Prompt"

# §17.3: pure-stdlib localization catalog (en/de/es). Embedded as JSON in
# the single <script> block; every key below must exist in all three
# languages (tests/test_i18n_and_analytics.py pins the completeness).
I18N_CATALOG = {
    "en": {
        "lang_label": "Language",
        "reload_studio": "Reload Studio",
        "project_name": "Project Name",
        "tab_monitor": "Monitor",
        "tab_architect": "Architect Studio",
        "tab_visualqa": "GUI Tester",
        "purpose": "Builds and runs your coding projects for you. Describe an idea and it gets planned, built, tested, and run - while you sleep. Everything stays on your own machine.",
        "finished_builds": "Finished Builds",
        "finished_builds_sub": "Bring a completed build into your project",
        "morning_report": "Morning Report",
        "morning_report_sub": "What happened while you slept",
        "your_tasks": "Your Tasks",
        "gui_tester": "GUI Tester",
        "gui_tester_sub": "Watch a native live walkthrough of every tab and button, then copy the UX prompt for the Architect Studio.",
        "brainstorm": "1. Brainstorm With Systems Architect",
        "clear_chat": "Clear Chat",
        "studio_mode_plan": "Plan Mode",
        "studio_mode_act": "Act Mode",
        "generate_plan_summary": "Generate Plan Summary",
        "plan_card_title": "Your Approved Plan",
        "plan_card_goal": "What we are building",
        "plan_card_files": "Files and modules we will touch",
        "plan_card_tests": "Tests we will write first",
        "revise_plan": "Revise Plan",
        "approve_plan_reset": "Approve & Start Full Build →",
        "approval_banner": "Plan approved — conversational clutter cleared; compiling from distilled spec + live workspace files",
        "build_narration_title": "Live build progress",
        "inline_build_cta": "Start Building Now →",
        "auto_build_notice": "Explicit go-ahead detected — starting build automatically…",
        "run_now_btn": "Start / Resume Code Build",
        "queue_empty_hint": "No projects in the queue yet — add one from Architect Studio",
        "view_build_banner": "View Live Code Build in Monitor →",
        "remove_project": "Remove",
        "queue_remove_failed": "This project could not be removed from the queue — it may already be gone.",
        "stop_all_unload": "Stop All & Unload Model",
        "build_files": "2. Build Your Project Files",
        "build_files_sub": "We turn your idea into a project plan, a task list, and automatic tests. Your existing files are backed up first and kept safe.",
        "put_to_work": "3. Put It to Work",
        "expand_scope_title": "Expand Project Scope",
        "expand_scope_sub": "Describe new features or improvements. The architect plans the expansion, validates it, and merges it back safely.",
        "feature_ideas": "Feature ideas",
        "expand_scope_ph": "Describe the features or improvements you want added",
        "project_folder": "Project Folder",
        "project_mode": "Project Mode",
        "project_rules": "Project Rules (optional)",
        "custom_rules_ph": "Describe your project's stack, libraries, naming, and domain rules",
        "helper": "Helper",
        "queue_order": "Order (1 = first)",
        "start_now": "Start right away",
        "expand_scope_btn": "Expand Scope",
        "pre_release_audit_title": "Pre-Release Security & Readiness Check",
        "pre_release_audit_sub": "One-click audit of the target project: security, secrets, concurrency, resource leaks, licensing, privacy and cold-start resilience.",
        "pre_release_audit_btn": "Run Pre-Release Audit",
        "pre_release_audit_autofix_btn": "Auto-Fix Findings",
        "build_project_files": "Generate Plan & Tests",
        "publish_blueprints": "Publish Blueprints",
        "project_vision": "Project Vision",
        "vision_load": "Load Vision",
        "vision_save": "Save Vision",
        "add_to_queue": "Add to Queue",
        "send": "Send",
        "test_gui_live": "Test GUI Live",
        "stop_test": "Stop Test",
        "copy_prompt": "Copy Prompt",
        "send_studio": "Send to Architect Studio",
        "copy_next_step": "Copy Next-Step Prompt",
        "send_expand_scope": "Send to Expand Scope",
        "next_step_title": "Next-Step Upgrade & Polish Prompt",
        "next_step_ph": "The next-step prompt appears here after the run.",
        "ux_prompt_title": "UX Prompt Output",
        "ux_prompt_ph": "The CLINE_PROMPT-formatted UX/UI improvement prompt appears here after the live test.",
        "gui_idle": "Idle - press Test GUI Live to start the walkthrough.",
        "analytics_title": "Build Telemetry",
        "analytics_sub": "Cumulative tokens, speed, and GPU heat per task",
        "no_telemetry": "No telemetry yet - it appears here after the first run.",
        "yes_merge": "Yes, merge it",
        "cancel": "Cancel",
        "yes_undo": "Yes, undo it",
        "undo_merge": "Undo Last Merge",
        "restore_checkpoint_btn": "Restore Pre-Run Checkpoint",
        "restore_checkpoint_confirm_text": "Restore the project to the state saved before the last overnight run? Your current work is kept safe in a backup tag first.",
        "yes_restore_checkpoint": "Yes, restore it",
        "merge_confirm_text": "Merge the finished build into your project? A backup is made automatically, and you can undo it with Undo Last Merge afterwards.",
        "undo_confirm_text": "Undo the last merge? Your project goes back to how it was before the merge.",
        "clear_confirm_text": "Clear the whole conversation? This cannot be undone.",
        "guard_title": "Save blocked - your files are safe",
        "guard_text": "The built-in safety tests for overwriting files did not pass, so nothing was saved to your project. Fix the problem shown below the warning, then try saving again.",
        "guard_got_it": "Got it",
        "check_hygiene": "Check repo hygiene",
        "load_rules": "Load Rules",
        "save_rules": "Save Rules",
        "yes_clear": "Yes, clear it",
        "use_rules": "Use my project rules when building",
        "existing_project": "Continue an existing project",
        "new_project": "New project",
        "project_rules_label": "Project rules",
        "merge_test_cmd": "Test command that proves the build works",
        "search_ph": "Search tasks by name",
        "chat_ph": "Describe your idea, inputs, outputs, or constraints",
        "status_done": "Done",
        "status_blocked": "Blocked",
        "status_failed": "Needs Help",
        "status_pending": "Not Started",
        "status_skipped_dep": "Waiting on another task",
        "role_implementer": "Coding Helper",
        "role_planner_and_triage": "Planning Helper",
        "role_deep_audit": "Deep Review",
        "doctor_title": "System Setup",
        "doctor_sub": "Check this machine once; setup.sh fixes what is missing.",
        "doctor_btn": "Check System Setup",
        "doctor_running": "Running system checks...",
        "doctor_fail": "System check failed - run setup.sh or harness.py --doctor for details.",
        "adopt_btn": "Adopt Existing Project",
        "adopt_running": "Adopting project...",
        "adopt_fail": "Adoption failed - check the project folder and try again.",
        "readiness_title": "Project Readiness Score",
        "readiness_sub": "How build-ready the pointed project folder is",
        "readiness_refresh": "Refresh Score",
        "readiness_fail": "Score unavailable - the target folder could not be read.",
        "format_prompt_btn": "Format Strict TDD Prompt",
        "format_prompt_running": "Formatting strict TDD prompt...",
        "format_prompt_fail": "Prompt formatting failed - try again.",
        "user_profile_label": "Profile",
        "user_profile_save": "Save",
        "user_preferences_label": "My Preferences",
        "user_preferences_save": "Save",
        "thermal_badge": "GPU thermal pause",
        "batch_prompts_btn": "Batch prompts/ Folder",
        "batch_prompts_scan": "prompts/ folder preview",
        "batch_prompts_queue": "Queue Selected Prompts →",
        "batch_prompts_none": "No prompt files found in prompts/.",
        "batch_prompts_done": "Batch queued - tickets chained with depends_on.",
    },
    "de": {
        "lang_label": "Sprache",
        "reload_studio": "Studio neu laden",
        "project_name": "Projektname",
        "tab_monitor": "Übersicht",
        "tab_architect": "Architekt-Studio",
        "tab_visualqa": "GUI-Tester",
        "purpose": "Erstellt und startet deine Coding-Projekte für dich. Beschreibe eine Idee – sie wird geplant, gebaut, getestet und gestartet, während du schläfst. Alles bleibt auf deinem eigenen Rechner.",
        "finished_builds": "Fertige Builds",
        "finished_builds_sub": "Übernimm einen fertigen Build in dein Projekt",
        "morning_report": "Morgenbericht",
        "morning_report_sub": "Was in deiner Abwesenheit passiert ist",
        "your_tasks": "Deine Aufgaben",
        "gui_tester": "GUI-Tester",
        "gui_tester_sub": "Sieh dir eine native Live-Führung durch jeden Tab und jede Schaltfläche an und kopiere dann den UX-Prompt für das Architekt-Studio.",
        "brainstorm": "1. Brainstorming mit dem Systemarchitekten",
        "clear_chat": "Chat löschen",
        "studio_mode_plan": "Plan-Modus",
        "studio_mode_act": "Akt-Modus",
        "generate_plan_summary": "Plan-Zusammenfassung erstellen",
        "plan_card_title": "Dein genehmigter Plan",
        "plan_card_goal": "Was wir bauen",
        "plan_card_files": "Dateien und Module, die wir anfassen",
        "plan_card_tests": "Tests, die wir zuerst schreiben",
        "revise_plan": "Plan überarbeiten",
        "approve_plan_reset": "Genehmigen & Vollständigen Build starten →",
        "approval_banner": "Plan genehmigt - Konversationsdetails bereinigt; Build aus destillierter Spezifikation + Live-Dateien",
        "build_narration_title": "Live Build-Fortschritt",
        "inline_build_cta": "Jetzt bauen →",
        "auto_build_notice": "Explizite Freigabe erkannt — der Build startet automatisch…",
        "run_now_btn": "Code-Build starten / fortsetzen",
        "queue_empty_hint": "Noch keine Projekte in der Warteschlange — füge eines im Architect Studio hinzu",
        "view_build_banner": "Live-Code-Build im Monitor ansehen →",
        "remove_project": "Entfernen",
        "queue_remove_failed": "Dieses Projekt konnte nicht aus der Warteschlange entfernt werden — es ist möglicherweise schon entfernt.",
        "stop_all_unload": "Alle stoppen & Modell entladen",
        "build_files": "2. Projektdateien erstellen",
        "build_files_sub": "Wir machen aus deiner Idee einen Projektplan, eine Aufgabenliste und automatische Tests. Deine vorhandenen Dateien werden zuerst gesichert.",
        "put_to_work": "3. In Betrieb nehmen",
        "expand_scope_title": "Projektumfang erweitern",
        "expand_scope_sub": "Beschreibe neue Funktionen oder Verbesserungen. Der Architekt plant die Erweiterung, prüft sie und fügt sie sicher wieder ein.",
        "feature_ideas": "Funktionsideen",
        "expand_scope_ph": "Beschreibe die gewünschten Funktionen oder Verbesserungen",
        "project_folder": "Projektordner",
        "project_mode": "Projektmodus",
        "project_rules": "Projektregeln (optional)",
        "custom_rules_ph": "Beschreibe den Stack, die Bibliotheken, die Namensgebung und die Domänenregeln deines Projekts",
        "helper": "Helfer",
        "queue_order": "Reihenfolge (1 = zuerst)",
        "start_now": "Sofort starten",
        "expand_scope_btn": "Umfang erweitern",
        "pre_release_audit_title": "Pre-Release-Sicherheit & Bereitschaft",
        "pre_release_audit_sub": "Ein-Klick-Prüfung des Zielprojekts: Sicherheit, Secrets, Nebenläufigkeit, Ressourcen-Lecks, Lizenzen, Privatsphäre und Start-Robustheit.",
        "pre_release_audit_btn": "Pre-Release-Prüfung starten",
        "pre_release_audit_autofix_btn": "Befunde automatisch beheben",
        "build_project_files": "Plan & Tests erstellen",
        "publish_blueprints": "Blueprints veröffentlichen",
        "project_vision": "Projektvision",
        "vision_load": "Vision laden",
        "vision_save": "Vision speichern",
        "add_to_queue": "Zur Warteschlange hinzufügen",
        "send": "Senden",
        "test_gui_live": "GUI live testen",
        "stop_test": "Test stoppen",
        "copy_prompt": "Prompt kopieren",
        "send_studio": "An das Architekt-Studio senden",
        "copy_next_step": "Prompt für den nächsten Schritt kopieren",
        "send_expand_scope": "An die Umfangserweiterung senden",
        "next_step_title": "Prompt für den nächsten Ausbau und die Politur",
        "next_step_ph": "Der Prompt für den nächsten Schritt erscheint hier nach dem Lauf.",
        "ux_prompt_title": "UX-Prompt-Ausgabe",
        "ux_prompt_ph": "Der UX/UI-Verbesserungsprompt im CLINE_PROMPT-Format erscheint hier nach dem Live-Test.",
        "gui_idle": "Leerlauf – drücke GUI live testen, um die Führung zu starten.",
        "analytics_title": "Build-Telemetrie",
        "analytics_sub": "Kumulierte Tokens, Geschwindigkeit und GPU-Hitze pro Aufgabe",
        "no_telemetry": "Noch keine Telemetrie – sie erscheint hier nach dem ersten Lauf.",
        "yes_merge": "Ja, zusammenführen",
        "cancel": "Abbrechen",
        "yes_undo": "Ja, rückgängig machen",
        "undo_merge": "Letzten Merge rückgängig",
        "restore_checkpoint_btn": "Stand vor dem Lauf wiederherstellen",
        "restore_checkpoint_confirm_text": "Das Projekt auf den Zustand vor dem letzten nächtlichen Lauf zurücksetzen? Deine aktuelle Arbeit wird vorher als Sicherungstag gesichert.",
        "yes_restore_checkpoint": "Ja, wiederherstellen",
        "merge_confirm_text": "Den fertigen Build in dein Projekt zusammenführen? Ein Backup wird automatisch erstellt; du kannst es später rückgängig machen.",
        "undo_confirm_text": "Den letzten Merge rückgängig machen? Dein Projekt geht auf den Zustand vor dem Merge zurück.",
        "clear_confirm_text": "Die gesamte Unterhaltung löschen? Das kann nicht rückgängig gemacht werden.",
        "guard_title": "Speichern blockiert – deine Dateien sind sicher",
        "guard_text": "Die eingebauten Sicherheitstests für das Überschreiben von Dateien sind nicht durchgelaufen, daher wurde nichts gespeichert. Behebe das angezeigte Problem und versuche es erneut.",
        "guard_got_it": "Verstanden",
        "check_hygiene": "Repo-Hygiene prüfen",
        "load_rules": "Regeln laden",
        "save_rules": "Regeln speichern",
        "yes_clear": "Ja, löschen",
        "use_rules": "Meine Projektregeln beim Erstellen verwenden",
        "existing_project": "Bestehendes Projekt fortsetzen",
        "new_project": "Neues Projekt",
        "project_rules_label": "Projektregeln",
        "merge_test_cmd": "Testbefehl, der beweist, dass der Build funktioniert",
        "search_ph": "Aufgaben nach Name durchsuchen",
        "chat_ph": "Beschreibe deine Idee, Eingaben, Ausgaben oder Einschränkungen",
        "status_done": "Erledigt",
        "status_blocked": "Blockiert",
        "status_failed": "Hilfe benötigt",
        "status_pending": "Nicht gestartet",
        "status_skipped_dep": "Wartet auf eine andere Aufgabe",
        "role_implementer": "Coding-Helfer",
        "role_planner_and_triage": "Planungs-Helfer",
        "role_deep_audit": "Tiefenprüfung",
        "doctor_title": "Systemeinrichtung",
        "doctor_sub": "Prüfe diesen Rechner einmal; setup.sh behebt, was fehlt.",
        "doctor_btn": "Systemeinrichtung prüfen",
        "doctor_running": "Systemprüfungen laufen...",
        "doctor_fail": "Systemprüfung fehlgeschlagen - setup.sh oder harness.py --doctor ausführen.",
        "adopt_btn": "Bestehendes Projekt übernehmen",
        "adopt_running": "Projekt wird übernommen...",
        "adopt_fail": "Übernahme fehlgeschlagen - Projektordner prüfen und erneut versuchen.",
        "readiness_title": "Projektbereitschaft",
        "readiness_sub": "Wie build-bereit der gewählte Projektordner ist",
        "readiness_refresh": "Wert aktualisieren",
        "readiness_fail": "Wert nicht verfügbar - Projektordner nicht lesbar.",
        "format_prompt_btn": "Strengen TDD-Prompt formatieren",
        "format_prompt_running": "Strenger TDD-Prompt wird formatiert...",
        "format_prompt_fail": "Prompt-Formatierung fehlgeschlagen - erneut versuchen.",
        "user_profile_label": "Profil",
        "user_profile_save": "Speichern",
        "user_preferences_label": "Meine Einstellungen",
        "user_preferences_save": "Speichern",
        "thermal_badge": "GPU-Thermische Pause",
        "batch_prompts_btn": "Prompts-Ordner bündeln",
        "batch_prompts_scan": "Vorschau des prompts/-Ordners",
        "batch_prompts_queue": "Ausgewählte Prompts einreihen →",
        "batch_prompts_none": "Keine Prompt-Dateien in prompts/ gefunden.",
        "batch_prompts_done": "Batch eingereiht - Tickets mit depends_on verkettet.",
    },
    "es": {
        "lang_label": "Idioma",
        "reload_studio": "Recargar Studio",
        "project_name": "Nombre del proyecto",
        "tab_monitor": "Monitor",
        "tab_architect": "Estudio de Arquitecto",
        "tab_visualqa": "Probador GUI",
        "purpose": "Construye y ejecuta tus proyectos de programación por ti. Describe una idea y se planifica, construye, prueba y ejecuta mientras duermes. Todo permanece en tu propio ordenador.",
        "finished_builds": "Construcciones terminadas",
        "finished_builds_sub": "Introduce una construcción completa en tu proyecto",
        "morning_report": "Informe matutino",
        "morning_report_sub": "Lo que sucedió mientras dormías",
        "your_tasks": "Tus tareas",
        "gui_tester": "Probador GUI",
        "gui_tester_sub": "Observa un recorrido en vivo por cada pestaña y botón, y luego copia el prompt de UX para el Estudio de Arquitecto.",
        "brainstorm": "1. Lluvia de ideas con el Arquitecto de Sistemas",
        "clear_chat": "Borrar chat",
        "studio_mode_plan": "Modo de plan",
        "studio_mode_act": "Modo de acción",
        "generate_plan_summary": "Generar resumen del plan",
        "plan_card_title": "Tu plan aprobado",
        "plan_card_goal": "Lo que vamos a construir",
        "plan_card_files": "Archivos y módulos que tocaremos",
        "plan_card_tests": "Pruebas que escribiremos primero",
        "revise_plan": "Revisar el plan",
        "approve_plan_reset": "Aprobar e iniciar la compilación completa →",
        "approval_banner": "Plan aprobado - ruido de la conversación limpiado; compilación desde la especificación destilada + archivos del espacio de trabajo en vivo",
        "build_narration_title": "Progreso de la compilación en vivo",
        "inline_build_cta": "Construir ahora →",
        "auto_build_notice": "Autorización explícita detectada — la compilación comienza automáticamente…",
        "run_now_btn": "Iniciar / reanudar la compilación de código",
        "queue_empty_hint": "Aún no hay proyectos en la cola — añade uno desde Architect Studio",
        "view_build_banner": "Ver la compilación en vivo en el Monitor →",
        "remove_project": "Eliminar",
        "queue_remove_failed": "No se pudo eliminar este proyecto de la cola — es posible que ya no esté.",
        "stop_all_unload": "Detener todo y descargar el modelo",
        "build_files": "2. Crear los archivos del proyecto",
        "build_files_sub": "Convertimos tu idea en un plan, una lista de tareas y pruebas automáticas. Tus archivos existentes se respaldan primero.",
        "put_to_work": "3. Ponerlo en marcha",
        "expand_scope_title": "Ampliar el alcance del proyecto",
        "expand_scope_sub": "Describe nuevas funciones o mejoras. El arquitecto planifica la ampliación, la valida y la integra de forma segura.",
        "feature_ideas": "Ideas de funciones",
        "expand_scope_ph": "Describe las funciones o mejoras que quieres añadir",
        "project_folder": "Carpeta del proyecto",
        "project_mode": "Modo del proyecto",
        "project_rules": "Reglas del proyecto (opcional)",
        "custom_rules_ph": "Describe el stack, las bibliotecas, la nomenclatura y las reglas del dominio de tu proyecto",
        "helper": "Asistente",
        "queue_order": "Orden (1 = primero)",
        "start_now": "Empezar ahora",
        "expand_scope_btn": "Ampliar alcance",
        "pre_release_audit_title": "Seguridad y preparación previa al lanzamiento",
        "pre_release_audit_sub": "Audición de un clic del proyecto destino: seguridad, secretos, concurrencia, fugas de recursos, licencias, privacidad y resiliencia de arranque.",
        "pre_release_audit_btn": "Ejecutar revisión previa al lanzamiento",
        "pre_release_audit_autofix_btn": "Corrección automática de hallazgos",
        "build_project_files": "Generar plan y pruebas",
        "publish_blueprints": "Publicar blueprints",
        "project_vision": "Visión del proyecto",
        "vision_load": "Cargar visión",
        "vision_save": "Guardar visión",
        "add_to_queue": "Añadir a la cola",
        "send": "Enviar",
        "test_gui_live": "Probar GUI en vivo",
        "stop_test": "Detener prueba",
        "copy_prompt": "Copiar prompt",
        "send_studio": "Enviar al Estudio de Arquitecto",
        "copy_next_step": "Copiar prompt del siguiente paso",
        "send_expand_scope": "Enviar a ampliar alcance",
        "next_step_title": "Prompt de mejora y pulido del siguiente paso",
        "next_step_ph": "El prompt del siguiente paso aparece aquí después de la ejecución.",
        "ux_prompt_title": "Salida del prompt de UX",
        "ux_prompt_ph": "El prompt de mejora UX/UI en formato CLINE_PROMPT aparece aquí después de la prueba en vivo.",
        "gui_idle": "Inactivo: pulsa Probar GUI en vivo para iniciar el recorrido.",
        "analytics_title": "Telemetría de construcción",
        "analytics_sub": "Tokens acumulados, velocidad y calor de GPU por tarea",
        "no_telemetry": "Aún no hay telemetría: aparecerá aquí después de la primera ejecución.",
        "yes_merge": "Sí, fusionar",
        "cancel": "Cancelar",
        "yes_undo": "Sí, deshacer",
        "undo_merge": "Deshacer último merge",
        "restore_checkpoint_btn": "Restaurar punto previo a la ejecución",
        "restore_checkpoint_confirm_text": "¿Restaurar el proyecto al estado guardado antes de la última ejecución nocturna? Tu trabajo actual se guarda primero en una etiqueta de copia.",
        "yes_restore_checkpoint": "Sí, restaurar",
        "merge_confirm_text": "¿Fusionar la construcción terminada en tu proyecto? Se hace una copia de seguridad automática y puedes deshacerla después.",
        "undo_confirm_text": "¿Deshacer el último merge? Tu proyecto vuelve a como estaba antes de la fusión.",
        "clear_confirm_text": "¿Borrar toda la conversación? Esto no se puede deshacer.",
        "guard_title": "Guardado bloqueado: tus archivos están a salvo",
        "guard_text": "Las pruebas de seguridad integradas para sobrescribir archivos no pasaron, por lo que no se guardó nada. Corrige el problema mostrado y vuelve a intentarlo.",
        "guard_got_it": "Entendido",
        "check_hygiene": "Comprobar higiene del repo",
        "load_rules": "Cargar reglas",
        "save_rules": "Guardar reglas",
        "yes_clear": "Sí, bórralo",
        "use_rules": "Usar mis reglas del proyecto al construir",
        "existing_project": "Continuar un proyecto existente",
        "new_project": "Proyecto nuevo",
        "project_rules_label": "Reglas del proyecto",
        "merge_test_cmd": "Comando de prueba que demuestra que la construcción funciona",
        "search_ph": "Buscar tareas por nombre",
        "chat_ph": "Describe tu idea, entradas, salidas o restricciones",
        "status_done": "Hecho",
        "status_blocked": "Bloqueado",
        "status_failed": "Necesita ayuda",
        "status_pending": "Sin empezar",
        "status_skipped_dep": "Esperando a otra tarea",
        "role_implementer": "Ayuda de código",
        "role_planner_and_triage": "Ayuda de planificación",
        "role_deep_audit": "Revisión profunda",
        "doctor_title": "Configuración del sistema",
        "doctor_sub": "Comprueba este equipo una vez; setup.sh corrige lo que falta.",
        "doctor_btn": "Comprobar configuración del sistema",
        "doctor_running": "Ejecutando comprobaciones del sistema...",
        "doctor_fail": "La comprobación del sistema falló - ejecuta setup.sh o harness.py --doctor.",
        "adopt_btn": "Adoptar proyecto existente",
        "adopt_running": "Adoptando proyecto...",
        "adopt_fail": "Adopción fallida - revisa la carpeta del proyecto e inténtalo de nuevo.",
        "readiness_title": "Puntuación de preparación del proyecto",
        "readiness_sub": "Qué tan listo para compilar está la carpeta de proyecto",
        "readiness_refresh": "Actualizar puntuación",
        "readiness_fail": "Puntuación no disponible - la carpeta de destino no se pudo leer.",
        "format_prompt_btn": "Formatear prompt TDD estricto",
        "format_prompt_running": "Formateando prompt TDD estricto...",
        "format_prompt_fail": "Falló el formateo del prompt - inténtelo de nuevo.",
        "user_profile_label": "Perfil",
        "user_profile_save": "Guardar",
        "user_preferences_label": "Mis preferencias",
        "user_preferences_save": "Guardar",
        "thermal_badge": "Pausa térmica de GPU",
        "batch_prompts_btn": "Prompts/ por lotes",
        "batch_prompts_scan": "Vista previa de la carpeta prompts/",
        "batch_prompts_queue": "Encolar prompts seleccionados →",
        "batch_prompts_none": "No se encontraron archivos de prompts/.",
        "batch_prompts_done": "Lote encolado - tickets encadenados con depends_on.",
    },
}
GPU_TIMEOUT_SEC = 5
GIT_TIMEOUT_SEC = 30
MERGE_STATE_FILE = ".harness_merge_state.json"
_VQA_LOCK = threading.Lock()
_VQA_STOP_EVENT = None
_VQA_THREAD = None
_VQA_RUNNING = False
MERGE_BACKUP_ROOT = ".harness_backups"
_MERGE_BACKUP_FILES = ("ARCHITECTURE.md", "tasks.json")
MERGE_GATE_TIMEOUT_SEC = 600


# ---------------------------------------------------------------------------
# Config helpers (config module is optional; fall back to sane defaults)
# ---------------------------------------------------------------------------

try:  # pragma: no cover - config may not exist in some test setups
    import config as _config_module
except Exception:  # pragma: no cover
    _config_module = None

# Import the harness / server seams into the dashboard namespace so they
# remain module-level monkeypatchable (T14 default wiring).
try:
    from harness import chat_completion, thermal_guard
except Exception:  # pragma: no cover
    chat_completion = None

try:
    from server_ctl import ensure_server
except Exception:  # pragma: no cover
    ensure_server = None

try:
    from config import resolve_endpoint
except Exception:  # pragma: no cover
    try:
        resolve_endpoint = (
            _config_module.resolve_endpoint
            if _config_module is not None and hasattr(_config_module, "resolve_endpoint")
            else None
        )
    except Exception:
        resolve_endpoint = None

try:
    import architect_compiler as _architect_compiler_module
except Exception:  # pragma: no cover
    _architect_compiler_module = None


def _default_config():
    return {
        "dashboard": {"host": DEFAULT_HOST, "port": DEFAULT_PORT},
        "state_file": DEFAULT_STATE_FILE,
    }


def _load_config_file(path=None):
    if _config_module is not None and hasattr(_config_module, "load_config"):
        try:
            cfg = _config_module.load_config(path or "harness_config.json")
            if isinstance(cfg, dict):
                return cfg
        except Exception:
            pass
    return _default_config()


def _resolve_state_file(cfg, root, state_file=None):
    root = Path(root)
    if state_file:
        p = Path(state_file)
        return p if p.is_absolute() else root / p
    if isinstance(cfg, dict) and cfg.get("state_file"):
        p = Path(cfg["state_file"])
        return p if p.is_absolute() else root / p
    return root / DEFAULT_STATE_FILE


def _load_json_file(path, default=None):
    try:
        p = Path(path)
        if not p.is_file():
            return default
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Markdown renderer (minimal, stdlib only)
# ---------------------------------------------------------------------------

def _inline_format(text):
    escaped = _html.escape(str(text), quote=False)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return escaped


def render_markdown(md):
    """Render a small markdown subset to HTML.

    Supports headings, bullets, ordered lists, bold, inline code,
    fenced code blocks, horizontal rules and paragraphs. HTML in the
    source is escaped.
    """
    if not md:
        return ""
    parts = []
    list_type = None

    def flush_list():
        nonlocal list_type
        if list_type == "ul":
            parts.append("</ul>")
        elif list_type == "ol":
            parts.append("</ol>")
        list_type = None

    def start_list(kind):
        nonlocal list_type
        if list_type != kind:
            flush_list()
            parts.append(f"<{kind}>")
            list_type = kind

    in_code = False
    code_lines = []
    for line in str(md).splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                parts.append("<pre><code>" + _html.escape("\n".join(code_lines)) + "</code></pre>")
                code_lines = []
                in_code = False
            else:
                flush_list()
                in_code = True
                code_lines = []
            continue
        if in_code:
            code_lines.append(line)
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            flush_list()
            level = len(heading.group(1))
            parts.append(f"<h{level}>{_inline_format(heading.group(2))}</h{level}>")
            continue
        bullet = re.match(r"^[-*+]\s+(.*)$", stripped)
        if bullet:
            start_list("ul")
            parts.append(f"<li>{_inline_format(bullet.group(1))}</li>")
            continue
        ordered = re.match(r"^\d+\.\s+(.*)$", stripped)
        if ordered:
            start_list("ol")
            parts.append(f"<li>{_inline_format(ordered.group(1))}</li>")
            continue
        if stripped in ("---", "***", "___"):
            flush_list()
            parts.append("<hr>")
            continue
        if not stripped:
            flush_list()
            continue
        flush_list()
        parts.append(f"<p>{_inline_format(stripped)}</p>")
    if in_code:
        parts.append("<pre><code>" + _html.escape("\n".join(code_lines)) + "</code></pre>")
    flush_list()
    return "\n".join(parts)


markdown_to_html = render_markdown


# ---------------------------------------------------------------------------
# GPU telemetry (injectable, graceful on failure)
# ---------------------------------------------------------------------------

def _gpu_unavailable(error=None):
    return {
        "available": False,
        "status": "unavailable",
        "temperature_c": None,
        "temperature": None,
        "memory_used_mb": None,
        "memory_used": None,
        "memory_total_mb": None,
        "memory_total": None,
        "error": str(error) if error else None,
    }


def _to_number(value):
    try:
        return int(value)
    except Exception:
        try:
            f = float(value)
            return int(f) if f.is_integer() else f
        except Exception:
            return None


def _call_runner(runner, cmd, timeout):
    try:
        return runner(cmd, timeout=timeout)
    except TypeError:
        return runner(cmd)


def _result_rc_out(result):
    if isinstance(result, tuple) and len(result) == 2:
        return result[0], result[1]
    return getattr(result, "returncode", 0), getattr(result, "stdout", "") or ""


# T61: short-lived TTL cache for the default (runner=None) nvidia-smi path.
# The dashboard auto-refreshes /api/state every 3 s; caching for 5 s cuts
# the subprocess churn in half without readings that age meaningfully.
# Injected runners are NEVER cached (frozen test seams rely on live calls).
_GPU_CACHE = {"ts": 0.0, "result": None}
_GPU_CACHE_TTL_SEC = 5.0


def _gpu_cache_fresh():
    """The cached GPU dict (a copy) when within the TTL, else None."""
    cached = _GPU_CACHE.get("result")
    if isinstance(cached, dict):
        try:
            age = time.monotonic() - float(_GPU_CACHE.get("ts", 0.0))
        except (TypeError, ValueError):
            return None
        if 0.0 <= age < _GPU_CACHE_TTL_SEC:
            return dict(cached)
    return None


def get_gpu_info(runner=None, timeout=GPU_TIMEOUT_SEC, cfg=None):
    """Query nvidia-smi; return a dict, never raising.

    ``runner`` is an injectable seam: a callable taking a command list
    (optionally with ``timeout=``) and returning either a
    ``CompletedProcess``-like object or a ``(rc, output)`` tuple.

    T61: the default path (``runner=None``) is memoized for
    ``_GPU_CACHE_TTL_SEC`` and hands back copies; injected runners always
    query live and are never cached. ``cfg`` is accepted for caller
    convenience and intentionally unused (frozen signature).
    """
    if runner is None:
        fresh = _gpu_cache_fresh()
        if fresh is not None:
            return fresh
        result = _query_gpu(None, timeout)
        _GPU_CACHE["ts"] = time.monotonic()
        _GPU_CACHE["result"] = result
        return dict(result)
    return _query_gpu(runner, timeout)


def _query_gpu(runner, timeout):
    """The uncached nvidia-smi query (the former get_gpu_info body)."""
    cmd = [
        "nvidia-smi",
        "--query-gpu=temperature.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    ]
    try:
        if runner is not None:
            result = _call_runner(runner, cmd, timeout)
        else:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout
            )
    except Exception as exc:
        return _gpu_unavailable(exc)
    rc, out = _result_rc_out(result)
    if rc != 0 or not str(out).strip():
        return _gpu_unavailable(str(out).strip() or "nvidia-smi failed")
    try:
        fields = str(out).strip().splitlines()[0].split(",")
        temp = _to_number(fields[0].strip()) if len(fields) >= 1 else None
        used = _to_number(fields[1].strip()) if len(fields) >= 2 else None
        total = _to_number(fields[2].strip()) if len(fields) >= 3 else None
    except Exception as exc:
        return _gpu_unavailable(exc)
    return {
        "available": True,
        "status": "ok",
        "temperature_c": temp,
        "temperature": temp,
        "memory_used_mb": used,
        "memory_used": used,
        "memory_total_mb": total,
        "memory_total": total,
        "error": None,
    }


gpu_info = get_gpu_info
get_gpu_telemetry = get_gpu_info


# ---------------------------------------------------------------------------
# Commits via git log (injectable)
# ---------------------------------------------------------------------------

def get_commits(n=DEFAULT_COMMITS, cwd=None, runner=None, timeout=GIT_TIMEOUT_SEC):
    """Return the last ``n`` commits as a list of dicts (never raises)."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 1 or n > MAX_COMMITS:
        raise ValueError("n must be an int between 1 and %d" % MAX_COMMITS)
    cmd = [
        "git",
        "log",
        "-n=%d" % n,
        "--no-pager",
        "--format=%H%x1f%h%x1f%s%x1f%ci%x1f%an",
    ]
    try:
        if runner is not None:
            result = _call_runner(runner, cmd, timeout)
        else:
            result = subprocess.run(
                cmd,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
    except Exception:
        return []
    rc, out = _result_rc_out(result)
    if rc != 0:
        return []
    commits = []
    for line in str(out).splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f")
        if len(parts) == 5:
            full, short, subject, date, author = parts
        elif len(parts) >= 1:
            full = parts[0]
            short = full[:7]
            subject = parts[1] if len(parts) > 1 else ""
            date = parts[2] if len(parts) > 2 else ""
            author = parts[3] if len(parts) > 3 else ""
        else:
            continue
        commits.append({
            "hash": full,
            "short_hash": short,
            "subject": subject,
            "date": date,
            "author": author,
            "message": subject,
            "commit": full,
        })
    return commits


list_commits = get_commits
fetch_commits = get_commits


# ---------------------------------------------------------------------------
# State / tasks board
# ---------------------------------------------------------------------------

def _load_manifest(root):
    path = Path(root) / TASKS_FILENAME
    if not path.is_file():
        return []
    data = _load_json_file(path, None)
    if isinstance(data, dict):
        tickets = data.get("tickets")
        return tickets if isinstance(tickets, list) else []
    if isinstance(data, list):
        return data
    return []


def _state_entry(state_data, ticket_id):
    if not isinstance(state_data, dict) or not ticket_id:
        return {}
    tickets = state_data.get("tickets")
    if isinstance(tickets, dict) and ticket_id in tickets and isinstance(tickets[ticket_id], dict):
        return tickets[ticket_id]
    if isinstance(tickets, list):
        for entry in tickets:
            if isinstance(entry, dict) and entry.get("id") == ticket_id:
                return entry
    entry = state_data.get(ticket_id)
    return entry if isinstance(entry, dict) else {}


def _ticket_view(ticket, state_data):
    if not isinstance(ticket, dict):
        return {"id": str(ticket), "title": str(ticket), "status": "pending",
                "high_water_mark": 0, "best_passed": 0, "failures": [],
                "failure_logs": [], "hints": [], "hint_logs": [],
                "notes": "", "result": "", "expandable": False}
    view = dict(ticket)
    ticket_id = view.get("id") or view.get("ticket_id") or ""
    entry = _state_entry(state_data, ticket_id)
    view["id"] = ticket_id
    view["title"] = view.get("title") or ticket_id
    view["status"] = view.get("status") or entry.get("status") or "pending"
    high = view.get("high_water_mark")
    if high is None:
        high = view.get("best_passed", entry.get("high_water_mark", entry.get("best_passed", 0)))
    view["high_water_mark"] = high
    view["best_passed"] = view.get("best_passed", high)
    failures = view.get("failures") or view.get("failure_logs") or view.get("failed_tests") or entry.get("failures") or []
    hints = view.get("hints") or view.get("hint_logs") or entry.get("hints") or []
    view["failures"] = failures
    view["failure_logs"] = failures
    view["hints"] = hints
    view["hint_logs"] = hints
    view["notes"] = view.get("notes") or entry.get("notes") or ""
    view["result"] = view.get("result") or entry.get("result") or ""
    view["expandable"] = bool(view["notes"] or view["result"] or failures or hints)
    return view


def weighted_progress(tasks):
    """Weighted progress: done 1, blocked 0.5, skipped 0.25, pending 0 (§10.4)."""
    if not tasks:
        return 0.0
    weights = {"done": 1.0, "blocked": 0.5, "skipped_dep": 0.25, "skipped": 0.25}
    return sum(weights.get((t.get("status") if isinstance(t, dict) else ""), 0.0) for t in tasks) / len(tasks)


def read_log_tail(root, name, lines=50):
    """Bounded log tail; returns (status, payload). Unsafe/absent -> 400/404."""
    if not name or "/" in name or "\\" in name or name.startswith(".") or ".." in name:
        return 400, {"error": "unsafe log name", "status": 400}
    root_resolved = Path(root).resolve()
    p = (root_resolved / name).resolve()
    if p.parent != root_resolved:
        return 400, {"error": "unsafe log name", "status": 400}
    if not p.is_file():
        return 404, {"error": "log not found", "status": 404}
    try:
        n = max(1, min(int(lines), 200))
        tail = p.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
    except Exception as exc:
        return 500, {"error": str(exc), "status": 500}
    return 200, {"name": name, "lines": tail}


def build_state(cfg=None, root=None, state_file=None, gpu_runner=None, config_path=None):
    """Build the /api/state payload."""
    if cfg is None:
        cfg = _load_config_file(config_path or "harness_config.json")
    if not isinstance(cfg, dict):
        cfg = _default_config()
    root_path = Path(root) if root else Path.cwd()
    resolved = _resolve_state_file(cfg, root_path, state_file)
    state_data = _load_json_file(resolved, {})
    if state_data is None:
        state_data = {}
    tasks = [_ticket_view(t, state_data) for t in _load_manifest(root_path)]
    return {
        "config": cfg,
        "state": state_data,
        "tasks": tasks,
        "gpu": get_gpu_info(runner=gpu_runner),
        "root": str(root_path),
        "state_file": str(resolved),
        "runtime": config.load_runtime_overlay(root_path / config.RUNTIME_FILE),
        "queue": _load_queue_projects(root_path),
        "progress": weighted_progress(tasks),
        "merge_ready": find_merge_ready_projects(root_path),
        "last_merge": _last_unrolled_merge(root_path),
    }


get_state = build_state
collect_state = build_state


# ---------------------------------------------------------------------------
# Architect Studio defaults (§8.1) - module-level monkeypatchable seams
# ---------------------------------------------------------------------------

def _role_temperature(cfg, role, default=0.35):
    try:
        if isinstance(cfg, dict):
            roles = cfg.get("roles")
            if isinstance(roles, dict):
                role_cfg = roles.get(role)
                if isinstance(role_cfg, dict) and isinstance(role_cfg.get("temperature"), (int, float)):
                    return role_cfg["temperature"]
    except Exception:
        pass
    return default


def _chat_timeout(cfg):
    try:
        if isinstance(cfg, dict):
            runtime = cfg.get("runtime")
            if isinstance(runtime, dict) and isinstance(runtime.get("chat_timeout_sec"), (int, float)):
                return runtime["chat_timeout_sec"]
    except Exception:
        pass
    return 1800


def _planner_chat_completion(cfg, messages, role="planner_and_triage"):
    # T64 (§14.17): every dashboard LLM call - Studio brainstorming,
    # read-request rounds, compile stages and retries - passes the §6.7
    # thermal guard before it leaves the process. The module-level
    # thermal_guard seam (imported from harness above) is monkeypatchable;
    # a missing harness import simply skips the guard.
    _guard = globals().get("thermal_guard")
    if callable(_guard):
        _guard(cfg)
    _ensure = globals().get("ensure_server")
    if callable(_ensure):
        _ensure(cfg, role)
    _resolve = globals().get("resolve_endpoint")
    if not callable(_resolve):
        raise RuntimeError("resolve_endpoint unavailable")
    url, model = _resolve(cfg, role)
    _chat = globals().get("chat_completion")
    if not callable(_chat):
        raise RuntimeError("chat_completion unavailable")
    default_temp = 0.35 if role == "planner_and_triage" else 0.7
    extra = {}
    try:  # T48 (§8.2): signature-checked max_tokens passthrough, same
        # tolerance pattern as _chat_send_with_role (§11.4); inert until the
        # chat seam grows a max_tokens parameter (harness follow-up).
        _params = inspect.signature(_chat).parameters
        if ("max_tokens" in _params or any(
                p.kind is p.VAR_KEYWORD for p in _params.values())):
            extra["max_tokens"] = config.get_stage1_max_tokens(cfg)
    except (TypeError, ValueError):
        pass
    return _chat(
        url,
        model,
        messages,
        temperature=_role_temperature(cfg, role, default_temp),
        timeout=_chat_timeout(cfg),
        **extra,
    )


def studio_guide_endpoint(cfg):
    """T70 (§20): the studio_guide sidekick endpoint for lightweight
    Studio chat (auto mode + a discovered/configured small model), else
    None so the frozen planner_and_triage path stays. Never raises."""
    try:
        return config.resolve_studio_guide(cfg)
    except Exception:
        return None


def _guide_chat_completion(cfg, guide, messages):
    """T70 (§20): route a chat through the resolved studio_guide
    endpoint (loopback, unmanaged, low temperature)."""
    _chat = globals().get("chat_completion")
    url = guide.get("url")
    model = guide.get("model")
    if not callable(_chat) or not url or not model:
        raise RuntimeError("studio guide endpoint unavailable")
    return _chat(url, model, messages, guide.get("temperature", 0.2))


def _override_chat_completion(cfg, override, messages, role_name):
    """T94 (§44): route a Studio chat through an explicitly selected
    discovered-model endpoint (payload-supplied url + model). The role's
    configured temperature/timeout still apply; the §6.7 thermal guard
    rides every dashboard LLM call, but no managed server is started
    for an external loopback endpoint."""
    _guard = globals().get("thermal_guard")
    if callable(_guard):
        _guard(cfg)
    _chat = globals().get("chat_completion")
    if not callable(_chat):
        raise RuntimeError("chat_completion unavailable")
    default_temp = 0.35 if role_name == "planner_and_triage" else 0.7
    return _chat(override.get("url"), override.get("model"), messages,
                 temperature=_role_temperature(cfg, role_name, default_temp),
                 timeout=_chat_timeout(cfg))


def _planner_context_window(cfg):
    """The planner role's optional ``context_window`` config (T54, §14.9):
    missing, non-dict, or garbage values yield None (baseline budget).
    Never raises."""
    try:
        roles = cfg.get("roles") if isinstance(cfg, dict) else None
        role = (roles.get("planner_and_triage")
                if isinstance(roles, dict) else None)
        return role.get("context_window") if isinstance(role, dict) else None
    except Exception:
        return None


def _studio_context_block(target_path, cfg=None):
    """Bounded workspace-context block for Studio chat (T47, §14.4).

    '' when target_path is empty or does not point at an existing
    directory; '~' expanded via os.path.expanduser (mirrors
    architect_compile, §14.1). T54 (§14.9): the block budget scales with
    the planner role's optional ``context_window`` config via
    ``compute_studio_context_budget``; without the key (or on any config
    problem) the frozen 9000 baseline applies and the block stays
    byte-identical. Never raises.
    """
    if not target_path:
        return ""
    expanded = os.path.expanduser(str(target_path).strip())
    try:
        if cfg is None:
            try:
                cfg = _load_config_file()
            except Exception:
                cfg = None
        budget_fn = getattr(_architect_compiler_module, "compute_studio_context_budget", None)
        max_chars = (budget_fn(_planner_context_window(cfg))
                     if callable(budget_fn) else _architect_compiler_module.STUDIO_CONTEXT_CLIP)
        return _architect_compiler_module.studio_context_block(expanded, max_chars=max_chars)
    except Exception:
        return ""


def _write_approved_plan_artifact(target_path, text):
    """Best-effort runtime handoff artifact (T50, §14.5): the distilled
    approved plan lands in the target's .harness_approved_plan.md (git
    ignored) so the build has an auditable on-disk spec. T65 (§14.18):
    the text is sanitized through sanitize_machine_facts first, so a raw
    machine path in the transcript can never block the §15.4 merge gate.
    Never raises."""
    try:
        root = os.path.expanduser(str(target_path).strip())
        os.makedirs(root, exist_ok=True)
        body = str(text)
        sanitize = getattr(_architect_compiler_module,
                           "sanitize_machine_facts", None)
        if callable(sanitize):
            try:
                body = sanitize(body)
            except Exception:
                pass
        with open(os.path.join(root, _architect_compiler_module.APPROVED_PLAN_FILE), "w",
                  encoding="utf-8") as fh:
            fh.write(body)
    except Exception:
        pass


def architect_approve_plan(payload):
    """Default approve-plan seam (T56, §14.10): record the user's plan
    approval server-side before the build starts. Distills the snapshot
    into the clean build spec and best-effort writes the
    .harness_approved_plan.md handoff artifact, so an approval survives
    a closed tab. Returns {ok, artifact_written, plan_chars}; raises
    ValueError on a bad-shape payload (mapped to HTTP 400 by the
    handler) - anything else propagates (mapped to HTTP 502)."""
    if (not isinstance(payload, dict)
            or not str(payload.get("target_path") or "").strip()
            or not payload.get("transcript")):
        raise ValueError("target_path and transcript are required")
    target_path = os.path.expanduser(str(payload.get("target_path")).strip())
    transcript = payload.get("transcript")
    distilled = _architect_compiler_module.distill_approved_plan(transcript)
    text = (distilled if isinstance(distilled, str) and distilled.strip()
            else transcript)
    _write_approved_plan_artifact(target_path, text)
    artifact_written = os.path.isfile(
        os.path.join(target_path, _architect_compiler_module.APPROVED_PLAN_FILE))
    return {"ok": True, "artifact_written": artifact_written,
            "plan_chars": len(str(text))}


def _file_tools_block(target_path):
    """Bounded file-inspection protocol block for Studio chat (T51, §14.6).

    '' when target_path is empty or does not point at an existing
    directory; '~' expanded (mirrors _studio_context_block, §14.4).
    Never raises.
    """
    if not target_path:
        return ""
    expanded = os.path.expanduser(str(target_path).strip())
    try:
        if not os.path.isdir(expanded):
            return ""
        return _architect_compiler_module.file_tools_prompt_block()
    except Exception:
        return ""


def _resolved_target_dir(target_path):
    """Expanded existing-directory target for the T51 read loop, else ''."""
    if not target_path:
        return ""
    expanded = os.path.expanduser(str(target_path).strip())
    return expanded if os.path.isdir(expanded) else ""


def _last_user_text(messages):
    """The content of the most recent user message, or '' (T73, §23)."""
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            content = m.get("content")
            return content if isinstance(content, str) else ""
    return ""


def _user_profile_context(target_path, goal_text=""):
    """T74 (§24): <user_profile> + <ecosystem_defaults> block for Studio
    chat; '' when no target folder is active (the frozen target_path=None
    prompt shape never sees it). Never raises."""
    if not target_path:
        return ""
    try:
        expanded = os.path.expanduser(str(target_path).strip())
        if not os.path.isdir(expanded):
            return ""
        return _architect_compiler_module.user_profile_context_block(
            expanded, goal_text=goal_text)
    except Exception:
        return ""


def _harness_root_dir():
    """T93 (§43): the harness root directory carrying user_preferences.md
    (the module's own directory - the same resolution as the T88 self-mode
    USER_GUIDE root). Pure path math; never raises."""
    return os.path.dirname(os.path.abspath(__file__))


def _preferences_file_name(cfg=None):
    """T93 (§43): the configured user_preferences_file document name from
    the effective config; None degrades to the compiler default.
    ``_load_config_file`` never raises (internal guards + default
    fallback), so no wrapper is needed here."""
    if cfg is None:
        cfg = _load_config_file()
    if isinstance(cfg, dict):
        cand = cfg.get("user_preferences_file")
        if isinstance(cand, str) and cand.strip():
            return cand.strip()
    return None


def _user_preferences_context(cfg=None):
    """T93 (§43): the cross-project [User Preferences] block for the
    Studio system prompt - it rides every chat regardless of target_path
    (cross-project by design); '' when user_preferences.md is missing,
    unreadable or whitespace-only, so the frozen target_path=None prompt
    shape never sees it without a document. Never raises."""
    try:
        return _architect_compiler_module.user_preferences_context_block(
            _harness_root_dir(), file_name=_preferences_file_name(cfg))
    except Exception:
        return ""


def _live_build_context(target_path):
    """T78 (§28): <live_build_status> block for Studio chat while a build
    is active on the target folder; '' when no target folder is active or
    nothing is being built (the frozen target_path=None prompt shape never
    sees it). Never raises."""
    if not target_path:
        return ""
    try:
        expanded = os.path.expanduser(str(target_path).strip())
        if not os.path.isdir(expanded):
            return ""
        return _architect_compiler_module.live_build_context_block(expanded)
    except Exception:
        return ""


def _user_guide_block(target_path, last_user_text="", guide_root=None):
    """T88 (§38): bounded USER_GUIDE.md excerpt for the Studio system
    prompt. Target mode: strictly ``target_dir / USER_GUIDE.md``.
    Self-mode (no target): question-gated - the block only rides the
    prompt when the user actually asks a question, so the frozen
    target_path=None prompt shape never sees it otherwise. Never raises."""
    try:
        target_dir = _resolved_target_dir(target_path)
        if target_dir:
            guide = os.path.join(target_dir, "USER_GUIDE.md")
        else:
            if "?" not in (last_user_text or ""):
                return ""
            base = str(guide_root
                       or os.path.dirname(os.path.abspath(__file__)))
            guide = os.path.join(base, "USER_GUIDE.md")
        if not os.path.isfile(guide):
            return ""
        with open(guide, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        excerpt = text[:6000]
        return ("<user_guide>\nThe project's USER_GUIDE.md (plain-English "
                "end-user guide) currently says:\n" + excerpt
                + "\n</user_guide>")
    except Exception:
        return ""


def restore_checkpoint(payload=None, root=None):
    """T88 (§38): one-click pre-run checkpoint restore seam for the
    Monitor's Restore button. Resolves the target folder (payload
    project override, else the server root) and the checkpoint tag
    (payload tag override, else the overlay's latest_checkpoint), then
    delegates to harness.restore_prerun_checkpoint. Never raises."""
    try:
        payload = payload if isinstance(payload, dict) else {}
        target = str(payload.get("project") or root or "").strip()
        if not target or not os.path.isdir(target):
            return {"ok": False,
                    "error": "no project folder to restore was given"}
        tag = str(payload.get("tag") or "").strip()
        if not tag:
            overlay = config.load_runtime_overlay(
                os.path.join(target, config.RUNTIME_FILE))
            tag = str(overlay.get("latest_checkpoint") or "").strip()
        if not tag:
            return {"ok": False,
                    "error": "no pre-run checkpoint has been recorded yet"}
        import harness as _harness
        result = _harness.restore_prerun_checkpoint(target, tag)
        if not isinstance(result, dict):
            result = {"ok": False, "error": "invalid restore result"}
        return result
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def architect_chat_send(messages, role=None, target_path=None,
                        model_override=None):
    """Default chat seam: prepend system prompt, route to ``role``.

    ``role`` defaults to planner_and_triage; the frozen one-arg call
    ``architect_chat_send(messages)`` keeps working (§11.4). An optional
    ``target_path`` (T47, §14.4) points the chat at an existing project
    folder: its bounded workspace context is appended to the system
    prompt; empty/missing paths keep the frozen exact-prompt shape.
    When the target is an existing directory, T51 (§14.6) also appends
    the read-only file-inspection protocol block and runs up to
    ``MAX_CHAT_READ_ROUNDS`` grounded inspection rounds before returning.
    T94 (§44): an optional ``model_override`` ({"url", "model"}) from
    the Studio discovered-models picker routes the chat through that
    explicit loopback endpoint instead of the configured role.
    """
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty list")
    if role is not None and (not isinstance(role, str)
                             or role not in config.REQUIRED_ROLES):
        raise ValueError("invalid role: %r" % (role,))
    # T94 (§44): the picker override must be a dict with non-empty
    # string url + model; anything else is a ValueError (the HTTP route
    # pre-validates to a 400, mirroring the role handling).
    if model_override is not None and not (
            isinstance(model_override, dict)
            and isinstance(model_override.get("url"), str)
            and model_override.get("url", "").strip()
            and isinstance(model_override.get("model"), str)
            and model_override.get("model", "").strip()):
        raise ValueError("invalid model_override: expected {'url': ..., "
                         "'model': ...}")
    try:
        cfg = _load_config_file()
    except Exception:
        cfg = _default_config()
    try:
        system_prompt = _architect_compiler_module.ARCHITECT_SYSTEM_PROMPT
    except Exception as exc:
        raise RuntimeError(str(exc))
    block = _studio_context_block(target_path, cfg)
    if block:
        system_prompt = system_prompt + "\n\n" + block
    tools_block = _file_tools_block(target_path)
    if tools_block:
        system_prompt = system_prompt + "\n\n" + tools_block
    # T74 (§24): communication memory + autonomous stack defaults ride the
    # Studio system prompt only when a target folder is active; the frozen
    # target_path=None prompt shape never sees them.
    profile_block = _user_profile_context(target_path,
                                          _last_user_text(messages))
    if profile_block:
        system_prompt = system_prompt + "\n\n" + profile_block
    # T78 (§28): live build narration rides the Studio system prompt only
    # when a build is active on the target folder; the frozen
    # target_path=None prompt shape never sees it.
    live_block = _live_build_context(target_path)
    if live_block:
        system_prompt = system_prompt + "\n\n" + live_block
    # T88 (§38): the living USER_GUIDE excerpt rides the Studio system
    # prompt for an active target folder; in self-mode it only rides when
    # the user actually asks a question (the frozen target_path=None
    # prompt shape never sees it otherwise).
    guide_block = _user_guide_block(target_path, _last_user_text(messages))
    if guide_block:
        system_prompt = system_prompt + "\n\n" + guide_block
    # T93 (§43): cross-project user preferences - a "remember that I
    # prefer ..." statement is stored before the dispatch so the fresh
    # preference rides the very same prompt, then the bounded [User
    # Preferences] block rides every Studio chat regardless of
    # target_path (a missing/empty document keeps the frozen shape
    # byte-identical).
    remember_clause = _architect_compiler_module.extract_preference_statement(
        _last_user_text(messages))
    if remember_clause:
        changed = False
        try:
            changed = _architect_compiler_module.remember_user_preference(
                _harness_root_dir(), remember_clause,
                file_name=_preferences_file_name(cfg))
        except Exception:
            changed = False
        if changed:
            pref_msg = "Remembered your preference: " + remember_clause
            print(pref_msg)
            import harness as _harness
            _harness.log_harness_event(pref_msg)
    prefs_block = _user_preferences_context(cfg)
    if prefs_block:
        system_prompt = system_prompt + "\n\n" + prefs_block
    # T73 (§23): decisive "just build it" fast-track - an actionable goal
    # with an active target folder locks discovery immediately; the frozen
    # target_path=None prompt shape never sees the clause.
    if (_resolved_target_dir(target_path)
            and _architect_compiler_module.is_actionable_goal(
                _last_user_text(messages))):
        system_prompt = (system_prompt
                         + _architect_compiler_module.JUST_BUILD_IT_CLAUSE)
    full = [{"role": "system", "content": system_prompt}] + list(messages)
    # T92 (§42): compact the Studio context before the first planner
    # dispatch so a long brainstorming transcript can never blow the
    # VRAM context budget; frozen short chats stay byte-identical.
    compacted = _architect_compiler_module.compact_studio_history(full)
    folded = (sum(1 for m in full
                  if not (isinstance(m, dict) and m.get("role") == "system"))
              - sum(1 for m in compacted
                    if not (isinstance(m, dict) and m.get("role") == "system")))
    if folded > 0:
        compact_msg = ("Compacted %d earlier Studio turns to keep VRAM "
                       "context fast" % folded)
        print(compact_msg)
        import harness as _harness
        _harness.log_harness_event(compact_msg)
    full = compacted
    role_name = role or "planner_and_triage"
    # T70 (§20): the studio_guide sidekick - lightweight chat routing
    # (auto mode + a discovered/configured small model) while no explicit
    # role was chosen; manual mode or garbage keep the frozen
    # planner_and_triage path. T94 (§44): an explicit model_override
    # from the Studio picker wins over the sidekick entirely.
    guide = studio_guide_endpoint(cfg) if role is None else None
    if model_override is not None:
        guide = None

    def _route_chat(msgs):
        if model_override is not None:
            return _override_chat_completion(cfg, model_override, msgs,
                                             role_name)
        if isinstance(guide, dict):
            return _guide_chat_completion(cfg, guide, msgs)
        return _planner_chat_completion(cfg, msgs, role_name)

    reply = _route_chat(full)
    # T51 (§14.6): bounded read-only inspection loop - purely reads, zero
    # mutations; the protocol block never reaches the user. T82 (§32):
    # <list_dir> rounds ride the same cap; <read_request> keeps precedence
    # when a reply carries both tags.
    target_dir = _resolved_target_dir(target_path)
    rounds = 0
    max_rounds = getattr(_architect_compiler_module, "MAX_CHAT_READ_ROUNDS", 3)
    while target_dir and rounds < max_rounds:
        request = _architect_compiler_module.extract_read_request(reply)
        list_path = None
        if not request:
            list_path = _architect_compiler_module.extract_list_dir_request(reply)
        if not request and list_path is None:
            break
        rounds += 1
        if request:
            result = _architect_compiler_module.format_read_result_block(request, target_dir)
        else:
            result = _architect_compiler_module.format_list_dir_result_block(list_path, target_dir)
        full = full + [{"role": "assistant", "content": reply},
                       {"role": "user", "content": result}]
        reply = _route_chat(full)
    if isinstance(reply, str):
        reply = _architect_compiler_module.strip_read_request(reply)
        # T53 (§14.8): conversational vision evolution - a <vision_update>
        # block is saved to the target's VISION.md (best effort; the guard
        # may refuse) and the tag is always stripped from the visible reply.
        if target_dir:
            try:
                update = _architect_compiler_module.extract_vision_update(reply)
                if update is not None:
                    try:
                        # T58 (§14.13): repair minor model formatting
                        # drift before saving; an unrepairable payload
                        # falls back to the raw text (frozen T53
                        # behavior - never refused, never crashed on).
                        _architect_compiler_module.write_vision_md(
                            target_dir,
                            _architect_compiler_module.normalize_vision_md(update) or update)
                    except Exception:
                        pass
                reply = _architect_compiler_module.strip_vision_update(reply)
            except Exception:
                pass
    return reply


def _chat_send_with_role(messages, role, target_path=None, model_override=None):
    """Call the architect_chat_send seam with an optional role, an
    optional target_path (T47) and an optional model_override (T94),
    tolerating the frozen one-arg signature (§11.4): signature-checked,
    never double-called; a seam without the override parameter simply
    drops it so the frozen degradations stay green.
    """
    fn = globals()["architect_chat_send"]
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    has_role = ("role" in params
                or any(p.kind == p.VAR_POSITIONAL for p in params.values()))
    has_tp = ("target_path" in params
              or any(p.kind == p.VAR_KEYWORD for p in params.values()))
    has_mo = ("model_override" in params
              or any(p.kind is p.VAR_KEYWORD for p in params.values()))
    if model_override and has_mo:
        if target_path and has_tp and has_role:
            return fn(messages, role, target_path=target_path,
                      model_override=model_override)
        if has_role:
            return fn(messages, role, model_override=model_override)
        return fn(messages, model_override=model_override)
    if target_path and has_tp:
        if has_role:
            return fn(messages, role, target_path=target_path)
        return fn(messages, target_path=target_path)
    if role is None:
        return fn(messages)
    if has_role:
        return fn(messages, role)
    return fn(messages)


def architect_adopt(payload):
    """T69 (§19) default adopt seam: zero-transcript adoption routed
    through adopt_existing_project (worktree + agent/compile-* branch,
    backup, stale-config guard, merge)."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(str(payload.get("target_path") or "").strip())
    if not target_path:
        raise ValueError("missing target_path")
    try:
        cfg = _load_config_file()
    except Exception:
        cfg = _default_config()

    def _chat(prompt, **kwargs):
        msgs = ([{"role": "user", "content": prompt}]
                if isinstance(prompt, str)
                else list(prompt) if isinstance(prompt, list)
                else [{"role": "user", "content": str(prompt)}])
        return _planner_chat_completion(cfg, msgs)

    adopt = getattr(_architect_compiler_module, "adopt_existing_project", None)
    run_cmd = getattr(_architect_compiler_module, "default_run_cmd", None)
    if not callable(adopt) or not callable(run_cmd):
        raise RuntimeError("adopt_existing_project unavailable")
    result = adopt(target_path, _chat, run_cmd=run_cmd)
    return result if isinstance(result, dict) else {"ok": False, "result": result}


def architect_format_prompt(payload):
    """T70 (§20) default format-prompt seam: the strict Two-Step TDD
    prompt from the user request + the target's rule layers."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    request = payload.get("request")
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request required")
    target = os.path.expanduser(str(payload.get("target_path") or "").strip())
    layers = {}
    if target and os.path.isdir(target):
        try:
            layers = (_architect_compiler_module._load_architecture_layers(
                target)) or {}
        except Exception:
            layers = {}
    prompt = _architect_compiler_module.build_strict_tdd_prompt(
        request.strip(), layers)
    return {"ok": True, "prompt": prompt}


def architect_compile(payload):
    """Default compile seam (§6.3/§11.4): always route through
    compile_project_continuation (prepare_target worktree isolation); never
    call compile_project directly. "mode" is advisory UI state only."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    transcript = payload.get("transcript")
    target_path = os.path.expanduser(str(payload.get("target_path") or "").strip())
    if transcript is None or not target_path:
        raise ValueError("missing transcript/target_path")
    try:
        cfg = _load_config_file()
    except Exception:
        cfg = _default_config()

    def _chat(prompt, **kwargs):
        if isinstance(prompt, str):
            msgs = [{"role": "user", "content": prompt}]
        elif isinstance(prompt, list):
            msgs = list(prompt)
        elif isinstance(prompt, dict):
            msgs = [prompt]
        else:
            msgs = [{"role": "user", "content": str(prompt)}]
        return _planner_chat_completion(cfg, msgs)

    run_cmd = getattr(_architect_compiler_module, "default_run_cmd", None)
    continuation = getattr(_architect_compiler_module, "compile_project_continuation", None)
    if not callable(continuation) or not callable(run_cmd):
        raise RuntimeError("compile_project_continuation unavailable")
    # T50 (§14.5): an approved-plan handoff distills the snapshot into a
    # clean build spec first; the raw-transcript path stays frozen.
    if bool(payload.get("approved_plan")):
        try:
            distilled = _architect_compiler_module.distill_approved_plan(transcript)
        except Exception:
            distilled = ""
        if isinstance(distilled, str) and distilled.strip():
            transcript = distilled
            _write_approved_plan_artifact(target_path, transcript)
    mode = payload.get("mode")
    if mode not in ("new", "existing"):
        mode = None  # advisory UI state only (§11.4); routing never changes
    # §13.4: the Studio rules checkbox maps to custom_rules; false routes
    # through the forced-off continuation branch, while the default call
    # keeps the frozen five-positional-argument shape intact.
    if payload.get("custom_rules") is False:
        result = continuation(cfg, transcript, target_path, _chat,
                              run_cmd=run_cmd, custom_rules=False)
    else:
        result = continuation(cfg, transcript, target_path, _chat, run_cmd=run_cmd)
    if isinstance(result, tuple):
        raise ValueError("unexpected compile result")
    if isinstance(result, dict):
        out = dict(result)
        # Surface continuation details even if the compiler only returned
        # target/mode: worktree_path (worktree dest), backup_dir, branch.
        if not out.get("worktree_path"):
            out["worktree_path"] = out.get("target") if out.get("mode") == "worktree" else None
        out.setdefault("backup_dir", None)
        out.setdefault("branch", None)
        if mode:
            out["requested_mode"] = mode
        return out
    raise ValueError("unexpected compile result")


def architect_publish_blueprints(payload):
    """Default publish seam (T52, §14.7): validates the payload shape
    and delegates to architect_compiler.publish_blueprints_to_branch.
    Local commits only - this seam never pushes (§14.7 no-push
    invariant). Out of __all__ per the architect_expand_scope
    precedent."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(
        str(payload.get("target_path") or "").strip())
    if not target_path:
        raise ValueError("target_path required")
    if not os.path.isdir(target_path):
        raise ValueError("target_path is not an existing directory")
    publish = getattr(_architect_compiler_module, "publish_blueprints_to_branch", None)
    if not callable(publish):
        raise RuntimeError("publish_blueprints_to_branch unavailable")
    return publish(target_path)


def architect_vision_read(target_path):
    """Default vision-read seam (T53, §14.8): the target's VISION.md
    contents plus existence, for the Studio drawer. Out of __all__ per the
    architect_publish_blueprints precedent."""
    target_path = os.path.expanduser(str(target_path or "").strip())
    if not target_path:
        raise ValueError("target_path required")
    if not os.path.isdir(target_path):
        raise ValueError("target_path is not an existing directory")
    content = _architect_compiler_module.load_vision_md(target_path)
    return {"ok": True, "exists": bool(content.strip()),
            "content": content, "target_path": target_path}


def architect_vision_write(payload):
    """Default vision-write seam (T53, §14.8): guarded atomic write of
    VISION.md inside the user-chosen target. Out of __all__ per the
    architect_publish_blueprints precedent."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(
        str(payload.get("target_path") or "").strip())
    if not target_path:
        raise ValueError("target_path required")
    if not os.path.isdir(target_path):
        raise ValueError("target_path is not an existing directory")
    content = payload.get("content")
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    _architect_compiler_module.write_vision_md(target_path, content)
    return {"ok": True, "written": _architect_compiler_module.VISION_FILE,
            "target_path": target_path}


def architect_enqueue(payload):
    """Default queue seam: append_queue_entry on QUEUE_FILE, dedupe by path.

    Normalizes whatever ``append_queue_entry`` returns (dict with a
    ``projects`` list, int, list, tuple, ...) into the §8.1 shape
    ``{"queued": True, "projects": <int count>, "duplicate": <bool>}``.
    The authoritative count is re-read from the queue file after the
    append, so a ``projects`` list returned by the compiler is never
    leaked into the response.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    name = payload.get("name")
    path = payload.get("path")
    if not name or not path:
        raise ValueError("name and path required")
    priority = payload.get("priority", 1)
    allow_expansion = payload.get("allow_expansion", False)
    existing_data = _load_json_file(QUEUE_FILE, None)
    existing_projects = []
    if isinstance(existing_data, dict) and isinstance(existing_data.get("projects"), list):
        existing_projects = existing_data["projects"]
    elif isinstance(existing_data, list):
        existing_projects = existing_data
    duplicate = any(
        isinstance(p, dict) and p.get("path") == path for p in existing_projects
    )
    if duplicate:
        return {"queued": True, "projects": len(existing_projects), "duplicate": True}
    try:
        result = _architect_compiler_module.append_queue_entry(
            QUEUE_FILE, name, path, priority=priority, allow_expansion=allow_expansion
        )
    except TypeError:
        result = _architect_compiler_module.append_queue_entry(QUEUE_FILE, name, path, priority, allow_expansion)
    # T87 §37: read-back verification - the entry must be confirmable on
    # disk before the route reports success (a seam predating the verifier
    # keeps the legacy trust-the-append behavior).
    verify = getattr(_architect_compiler_module, "queue_entry_present", None)
    if callable(verify) and not verify(QUEUE_FILE, path):
        raise ValueError("the queue entry for " + str(path)
                         + " could not be confirmed in the queue file")
    # Extract duplicate flag, if the compiler reports one.
    result_duplicate = False
    if isinstance(result, dict) and "duplicate" in result:
        result_duplicate = bool(result["duplicate"])
    elif isinstance(result, tuple) and len(result) >= 2 and isinstance(result[1], bool):
        result_duplicate = result[1]
    # Authoritative count from the queue file on disk, reconciled
    # with any count reported by the compiler (e.g. a mock that
    # returns a list without writing the file).
    after_data = _load_json_file(QUEUE_FILE, None)
    after_count = None
    if isinstance(after_data, dict) and isinstance(after_data.get("projects"), list):
        after_count = len(after_data["projects"])
    elif isinstance(after_data, list):
        after_count = len(after_data)
    result_count = None
    if isinstance(result, dict) and isinstance(result.get("projects"), list):
        result_count = len(result["projects"])
    elif isinstance(result, dict) and isinstance(result.get("projects"), int):
        result_count = result["projects"]
    elif isinstance(result, list):
        result_count = len(result)
    elif isinstance(result, tuple) and len(result) >= 1 and isinstance(result[0], int):
        result_count = result[0]
    elif isinstance(result, int):
        result_count = result
    candidates = [c for c in (after_count, result_count) if isinstance(c, int)]
    if candidates:
        count = max(candidates)
        if count < len(existing_projects) + 1:
            count = len(existing_projects) + 1
    else:
        count = len(existing_projects) + 1
    return {"queued": True, "projects": count, "duplicate": result_duplicate}


def architect_detect_self(payload):
    """Default detect-self seam (§13.3/§13.5): probe whether the target
    folder is beard-harness itself."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    target = os.path.expanduser(target.strip())
    return {"self_target": bool(
        _architect_compiler_module.detect_harness_self_target(target))}


def architect_scan_prompts(payload):
    """T85 (§35): scan seam - enumerate the target's prompts/ folder into
    dependency-ordered batch prompt records. Raises only for payload
    validation; the compiler scanner itself is total and never raises."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    prompts = _architect_compiler_module.scan_prompts_folder(target.strip())
    return {"ok": True, "prompts": prompts}


def architect_batch_prompts(payload):
    """T85 (§35): batch seam - turn the selected prompts/ files into
    sequential depends_on-chained TDD tickets inside the target project's
    tasks.json (ids continue from the existing max; prompt files already
    covered are skipped via their notes marker) and enqueue the directory
    exactly once through the path-dedupe queue seam - never colliding
    duplicate queue entries for the same project directory."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    selected = payload.get("selected")
    if not isinstance(selected, list) or not selected:
        raise ValueError("select at least one prompt file")
    root = Path(os.path.expanduser(target.strip()))
    if not root.is_dir():
        raise ValueError("project folder not found")
    prompts = _architect_compiler_module.scan_prompts_folder(str(root))
    wanted = {str(s).strip() for s in selected if isinstance(s, str)}
    chosen = [p for p in prompts if p["file"] in wanted]
    tasks_path = root / "tasks.json"
    data = _load_json_file(str(tasks_path), None)
    if isinstance(data, dict) and isinstance(data.get("tickets"), list):
        manifest = data
        if not manifest.get("project_name"):
            manifest["project_name"] = root.name
    elif isinstance(data, list):
        manifest = {"project_name": root.name, "tickets": data}
    else:
        manifest = {"project_name": root.name, "tickets": []}
    tickets = manifest["tickets"]
    covered = set()
    max_num = 0
    for t in tickets:
        if not isinstance(t, dict):
            continue
        notes = t.get("notes") if isinstance(t.get("notes"), str) else ""
        for p in chosen:
            if ("prompts/%s" % p["file"]) in notes:
                covered.add(p["file"])
        tid = t.get("id")
        if isinstance(tid, str):
            m = re.fullmatch(r"T(\d+)", tid)
            if m:
                max_num = max(max_num, int(m.group(1)))
    file_to_ticket = {}
    new_tickets = []
    next_num = max_num + 1
    prev_id = None
    for p in chosen:
        if p["file"] in covered:
            continue
        tid = "T%d" % next_num
        next_num += 1
        deps = []
        if prev_id is not None:
            deps.append(prev_id)
        for d in p.get("depends_on") or []:
            mapped = file_to_ticket.get(d)
            if mapped and mapped not in deps:
                deps.append(mapped)
        stem = re.sub(r"[^a-z0-9]+", "_",
                      p["file"].rsplit(".", 1)[0].lower()).strip("_") or "prompt"
        test_path = "tests/test_%s.py" % stem
        new_tickets.append({
            "id": tid,
            "title": p.get("title") or p["file"],
            "status": "pending",
            "depends_on": deps,
            "scope_files": [test_path],
            "spec_refs": [],
            "verify_cmd": ".venv/bin/python -m pytest %s -q" % test_path,
            "notes": ("Batch prompt %s: %s (prompts/%s)"
                      % (p["file"], p.get("summary", ""), p["file"])),
        })
        file_to_ticket[p["file"]] = tid
        prev_id = tid
    if new_tickets:
        tickets.extend(new_tickets)
        _architect_compiler_module.atomic_write_text(
            tasks_path,
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    queue_result = architect_enqueue({
        "name": root.name or str(root),
        "path": str(root),
        "priority": 1,
        "allow_expansion": False,
    })
    return {"ok": True, "queued": True, "added": len(new_tickets),
            "tickets": [t["id"] for t in new_tickets],
            "duplicate": bool(queue_result.get("duplicate"))}


def _chat_batch_prompts_flag(messages, target_path):
    """T85 (§35): auto-trigger the full prompts/ batch when the user points
    Studio at a folder with prompt files and gives an explicit go-ahead.
    Pure; never raises; False keeps the frozen exact-body {"reply": ...}
    chat pins byte-green (the flag is only emitted when True)."""
    if not isinstance(target_path, str) or not target_path.strip():
        return False
    prompts = _architect_compiler_module.scan_prompts_folder(target_path.strip())
    if not prompts:
        return False
    return bool(_architect_compiler_module.has_explicit_build_approval(
        _last_user_text(messages)))


def architect_custom_architecture(payload):
    """Default per-project rules seam (§13.4): read or atomically write
    exactly <target>/CUSTOM_ARCHITECTURE.md inside the user-chosen folder.
    Read defaults to the project's file, or the seed template when the
    project has none yet; write requires a string content."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target = payload.get("target_path")
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target_path required")
    root = Path(os.path.expanduser(target.strip()))
    if not root.is_dir():
        raise ValueError("project folder not found")
    action = payload.get("action") or "read"
    if action not in ("read", "write"):
        raise ValueError("action must be read or write")
    rules_file = root / "CUSTOM_ARCHITECTURE.md"
    if action == "write":
        content = payload.get("content")
        if not isinstance(content, str):
            raise ValueError("content required for write")
        # §15.1: overwriting CUSTOM_ARCHITECTURE.md is a guarded write.
        write_guard.assert_write_guard_verified()
        _architect_compiler_module.atomic_write_text(rules_file, content)
        return {"ok": True, "written": "CUSTOM_ARCHITECTURE.md",
                "target_path": str(root)}
    if rules_file.is_file():
        try:
            content = rules_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
        return {"ok": True, "exists": True, "content": content,
                "seed": False, "target_path": str(root)}
    return {"ok": True, "exists": False, "content": _architect_compiler_module.load_custom_seed(),
            "seed": True, "target_path": str(root)}


def visual_qa_start(payload=None, root=None):
    """§15.2/§15.3: launch the native GUI walkthrough on a daemon thread.

    Ensures the visual_qa VLM server when the role is harness-managed, then
    runs visual_qa.run_visual_qa in the background with a stop event so the
    dashboard's Stop Test control cancels mid-walkthrough.
    """
    global _VQA_STOP_EVENT, _VQA_THREAD, _VQA_RUNNING
    root_path = root or str(Path.cwd())
    cfg = _load_config_file()
    with _VQA_LOCK:
        if _VQA_RUNNING:
            return {"ok": True, "started": False, "already_running": True}
        try:
            role = config.get_role(cfg, visual_qa.VLM_ROLE)
        except ValueError:
            role = None
        _VQA_STOP_EVENT = threading.Event()
        _VQA_RUNNING = True

        def _work():
            global _VQA_RUNNING
            backend = cfg.get("backend") if isinstance(cfg.get("backend"), dict) else {}
            url = str((payload or {}).get("url") or backend.get("url") or "")
            if isinstance(role, dict) and role.get("managed_by_harness"):
                try:
                    ensure_server(cfg, visual_qa.VLM_ROLE)
                except Exception:
                    pass  # the walkthrough surfaces VLM failures per step
            try:
                visual_qa.run_visual_qa(cfg=cfg, root=root_path, url=url,
                                        stop_event=_VQA_STOP_EVENT)
            except Exception:
                pass
            finally:
                with _VQA_LOCK:
                    _VQA_RUNNING = False

        _VQA_THREAD = threading.Thread(target=_work, daemon=True,
                                       name="visual-qa-walkthrough")
        _VQA_THREAD.start()
    return {"ok": True, "started": True}


def visual_qa_stop():
    """§15.3: request the live walkthrough to stop after its current step."""
    with _VQA_LOCK:
        event = _VQA_STOP_EVENT
    if event is not None:
        event.set()
    return {"ok": True, "stopping": True}


def visual_qa_stop_requested():
    """True once Stop Test has been pressed for the active walkthrough."""
    with _VQA_LOCK:
        event = _VQA_STOP_EVENT
    return bool(event is not None and event.is_set())


def spawn_queue_runner():
    """Detach a queue_runner process unless one is already resident (T75 §25,
    M-4). The lock file is held by the spawned child (pass_fds), so a second
    spawn while a runner is alive is refused and the lock self-releases when
    the runner exits. Returns True when a runner was spawned, False when one
    is already running or the spawn failed."""
    lock = open(_QUEUE_RUNNER_LOCK, "a+")
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return False
    try:
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        subprocess.Popen([sys.executable, "-m", "queue_runner"],
                         close_fds=True, pass_fds=(lock.fileno(),))
    except Exception:
        lock.close()
        return False
    lock.close()
    return True


# ---------------------------------------------------------------------------
# Roles catalog + queue reorder helpers (§11.4)
# ---------------------------------------------------------------------------

ROLE_ORDER = ("planner_and_triage", "implementer", "deep_audit")

# T94 (§44): display labels for the 1-click engine presets (Studio
# vocabulary); additive metadata only - the presets live in
# config.ENGINE_PRESETS.
PRESET_LABELS = {"colibri": "Colibri (VRAM + RAM + NVMe MoE)"}

# T94 (§44): hard cap for the live discovered-models picker payload -
# bounds the /api/roles response regardless of how many local models
# are reachable.
DISCOVERED_MODELS_CAP = 24


def _discover_local_models():
    """T94 seam: the live discovery call; monkeypatchable in tests."""
    return config.discover_local_models()


def _discovered_models_payload(discover_fn=None):
    """T94 (§44): the discovered-models list for the Studio picker.

    Endpoint-sourced models carry their loopback chat URL (parsed from
    the endpoint:<engine>:<port> source) so the frontend can route a
    model_override; directory-sourced models keep url None. Never
    raises - any discovery failure degrades to [].
    """
    fn = discover_fn if callable(discover_fn) else _discover_local_models
    try:
        models = fn()
    except Exception:
        models = []
    out = []
    for model in models if isinstance(models, list) else []:
        if not isinstance(model, dict):
            continue
        model_id = model.get("model_id")
        if not (isinstance(model_id, str) and model_id.strip()):
            continue
        source = (model.get("source")
                  if isinstance(model.get("source"), str) else "")
        url = None
        if source.startswith("endpoint:"):
            port = source.rsplit(":", 1)[-1]
            if port.isdigit():
                url = "http://127.0.0.1:%s/v1/chat/completions" % port
        engine = (model.get("engine")
                  if isinstance(model.get("engine"), str) else None)
        out.append({"model_id": model_id, "engine": engine,
                    "url": url, "source": source})
        if len(out) >= DISCOVERED_MODELS_CAP:
            break
    return out


def roles_catalog(cfg):
    """GET /api/roles payload (§11.4): role catalog for the Studio Model Role
    Selector dropdowns, plus the single_model_mode flag/model."""
    roles_out = []
    roles = cfg.get("roles") if isinstance(cfg, dict) else None
    for name in ROLE_ORDER:
        r = roles.get(name) if isinstance(roles, dict) else None
        if isinstance(r, dict):
            roles_out.append({"role": name, "model": r.get("model"),
                              "temperature": r.get("temperature")})
    sm = cfg.get("single_model") if isinstance(cfg, dict) else None
    return {
        "roles": roles_out,
        "single_model_mode": bool(cfg.get("single_model_mode")) if isinstance(cfg, dict) else False,
        "single_model": {"model": sm.get("model")} if isinstance(sm, dict) else {"model": None},
        # T94 (§44): additive keys - the frozen roles/single_model
        # pins above stay byte-identical.
        "discovered_models": _discovered_models_payload(),
        "preset_labels": dict(PRESET_LABELS),
    }


def _queue_projects_from(data):
    projects = []
    if isinstance(data, dict) and isinstance(data.get("projects"), list):
        projects = [p for p in data["projects"] if isinstance(p, dict)]
    elif isinstance(data, list):
        projects = [p for p in data if isinstance(p, dict)]
    return projects


def _priority_of(p):
    v = p.get("priority")
    return v if isinstance(v, int) and not isinstance(v, bool) else 999


def _load_queue_projects(root):
    """Priority-sorted queue view for build_state (QUEUE_FILE may be absolute
    in tests; pathlib lets an absolute name win over the root)."""
    data = _load_json_file(Path(root) / QUEUE_FILE, None)
    return sorted(_queue_projects_from(data),
                  key=lambda p: (_priority_of(p), str(p.get("name", ""))))


def reorder_projects(order):
    """Rewrite QUEUE_FILE in the given name order; priorities reassigned 1..N.

    Returns {"ok": True, "projects": count, "order": [...]} or
    {"ok": False, "error": ...} for unknown/missing/duplicate names (§11.4).
    """
    if not isinstance(order, list) or not order \
            or not all(isinstance(x, str) and x for x in order):
        return {"ok": False, "error": "order must be a non-empty list of names"}
    data = _load_json_file(QUEUE_FILE, None)
    projects = _queue_projects_from(data)
    by_name = {}
    for p in projects:
        n = p.get("name")
        if isinstance(n, str) and n and n not in by_name:
            by_name[n] = p
    unknown = [n for n in order if n not in by_name]
    missing = sorted(n for n in by_name if n not in set(order))
    dupes = len(set(order)) != len(order)
    if unknown or missing or dupes:
        errs = []
        if unknown:
            errs.append("unknown names: " + ", ".join(unknown))
        if missing:
            errs.append("missing names: " + ", ".join(missing))
        if dupes:
            errs.append("duplicate names in order")
        return {"ok": False, "error": "; ".join(errs)}
    new_projects = []
    for i, name in enumerate(order, 1):
        p = dict(by_name[name])
        p["priority"] = i
        new_projects.append(p)
    try:
        p = Path(QUEUE_FILE)
        fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".",
                                        suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"projects": new_projects}, indent=2))
        os.replace(tmp_name, p)
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "projects": len(new_projects), "order": list(order)}


# ---------------------------------------------------------------------------
# Merge loop (§12.4) - finished agent build branches into queued projects
# ---------------------------------------------------------------------------

def _merge_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _merge_default_run_cmd(cmd, cwd, timeout=180):
    proc = subprocess.run([str(c) for c in cmd], cwd=str(cwd),
                          capture_output=True, text=True, timeout=timeout)
    out = proc.stdout or ""
    if proc.returncode != 0 and proc.stderr:
        out = (out + "\n" + proc.stderr).strip()
    return proc.returncode, out


def read_merge_state(root=None):
    """The .harness_merge_state.json merge journal (§12.4)."""
    path = Path(root) / MERGE_STATE_FILE if root else Path(MERGE_STATE_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"merges": []}
    if not isinstance(data, dict) or not isinstance(data.get("merges"), list):
        return {"merges": []}
    return data


def write_merge_state(state, root=None):
    path = Path(root) / MERGE_STATE_FILE if root else Path(MERGE_STATE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent),
                                    prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(state, indent=2))
    os.replace(tmp_name, path)


def _last_unrolled_merge(root=None):
    for entry in reversed(read_merge_state(root).get("merges", [])):
        if isinstance(entry, dict) and not entry.get("rolled_back"):
            return entry
    return None


def _pick_build_branch(branches):
    """T65 (§14.18): prefer the newest green ``agent/overnight-*``
    implementation branch; fall back to the newest ``agent/compile-*``
    blueprint branch (frozen compatibility) or any other ``agent/*``
    branch. Blueprint branches are already merged back into the source
    checkout by compile_project_continuation, so they only surface as
    merge-ready when no real overnight build exists."""
    ordered = ([b for b in branches if b.startswith("agent/overnight-")]
               + [b for b in branches if b.startswith("agent/compile-")]
               + [b for b in branches
                  if not b.startswith(("agent/overnight-", "agent/compile-"))])
    return ordered[0] if ordered else None


def _sanitize_approved_plan_artifact(project):
    """Best-effort in-place sanitize of the target's approved-plan
    artifact (T65, §14.18): a legacy raw-machine-literal file (git
    ignored, but hygiene-scanned) must never block the §15.4 merge gate.
    Returns True when the file was rewritten; never raises."""
    try:
        artifact = Path(project) / _architect_compiler_module.APPROVED_PLAN_FILE
        if not artifact.is_file():
            return False
        sanitize = getattr(_architect_compiler_module,
                           "sanitize_machine_facts", None)
        if not callable(sanitize):
            return False
        text = artifact.read_text(encoding="utf-8", errors="replace")
        cleaned = sanitize(text)
        if cleaned != text:
            artifact.write_text(cleaned, encoding="utf-8")
            return True
        return False
    except Exception:
        return False


def find_merge_ready_projects(root=None, run_cmd=None):
    """Queued projects that own at least one agent/* build branch (§12.4)."""
    run = run_cmd or _merge_default_run_cmd
    root_path = Path(root) if root else Path.cwd()
    ready = []
    for proj in _load_queue_projects(root_path):
        name = proj.get("name")
        raw = proj.get("path")
        if not isinstance(name, str) or not isinstance(raw, str) or not raw.strip():
            continue
        try:
            target = Path(os.path.expanduser(raw.strip()))
        except Exception:
            continue
        if not target.is_dir():
            continue
        try:
            rc, out = run(["git", "for-each-ref", "--sort=-committerdate",
                           "--format=%(refname:short)", "refs/heads/agent/"],
                          cwd=str(target), timeout=GIT_TIMEOUT_SEC)
        except Exception:
            continue
        if rc != 0:
            continue
        branches = [ln.strip() for ln in out.splitlines() if ln.strip()]
        pick = _pick_build_branch(branches)
        if pick:
            ready.append({"name": name, "path": raw.strip(),
                          "branch": pick})
    return ready


def _backup_project_for_merge(project, stamp):
    backup_dir = project / MERGE_BACKUP_ROOT / ("merge-" + stamp)
    sources = [rel for rel in _MERGE_BACKUP_FILES if (project / rel).is_file()]
    tests_dir = project / "tests"
    if tests_dir.is_dir():
        sources.extend(str(p.relative_to(project))
                       for p in sorted(tests_dir.rglob("*.py")) if p.is_file())
    if not sources:
        return None
    try:
        for rel in sources:
            dest = backup_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(project / rel, dest)
    except OSError:
        pass
    return str(backup_dir) if backup_dir.is_dir() else None


def merge_completed_build(payload, run_cmd=None, root=None):
    """Merge a finished agent/* build branch into a queued project (§12.4).

    Validates the target, refuses a dirty tracked tree, resolves the branch
    (payload or newest agent/*), optionally gates on test_cmd inside an
    isolated worktree, backs the project up automatically, records the
    merge journal entry, then merges with --no-ff (aborting on conflict).
    """
    # §15.1: the runtime overwrite-protection safety lock must pass
    # before any merge byte touches disk (write_guard gate).
    write_guard.assert_write_guard_verified()
    run = run_cmd or _merge_default_run_cmd
    if not isinstance(payload, dict):
        return {"ok": False, "error": "The merge request was malformed."}
    raw_path = payload.get("project_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False, "error": "Choose a project folder first."}
    try:
        project = Path(os.path.expanduser(raw_path.strip()))
    except Exception as exc:
        return {"ok": False,
                "error": "That project folder path could not be read: " + str(exc)}
    if not project.is_dir():
        return {"ok": False, "error": "That project folder does not exist."}
    # T65 (§14.18): a legacy raw-machine-literal approved-plan artifact
    # (git-ignored, but hygiene-scanned) must never block the merge -
    # sanitize its machine names/secrets in place, best effort.
    _sanitize_approved_plan_artifact(project)
    # §15.4 (T45): refuse the merge while the target repo carries raw
    # machine-fact literals (secrets / non-generic home paths), so a
    # hygiene violation can never ride an agent branch into a project.
    hygiene = write_guard.check_repo_hygiene(project)
    if hygiene:
        first = hygiene[0]
        raise write_guard.WriteGuardError(
            "Repository hygiene check failed: %d raw machine-fact "
            "literal(s) found (first: %s:%s %s %s). Remove them or build "
            "fixtures synthetically (string concatenation), then try "
            "again." % (len(hygiene), first[0], first[1], first[2],
                        first[3]))
    rc, out = run(["git", "rev-parse", "--is-inside-work-tree"],
                  cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0 or out.strip() != "true":
        return {"ok": False, "error": "That folder is not a git project yet."}
    rc, out = run(["git", "status", "--porcelain", "--untracked-files=no"],
                  cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False, "error": "The project state could not be checked."}
    if out.strip():
        return {"ok": False,
                "error": "Your project has unsaved changes. Commit or stash them before merging."}
    branch = payload.get("branch")
    if isinstance(branch, str) and branch.strip():
        branch = branch.strip()
    else:
        rc, out = run(["git", "for-each-ref", "--sort=-committerdate",
                       "--format=%(refname:short)", "refs/heads/agent/"],
                      cwd=str(project), timeout=GIT_TIMEOUT_SEC)
        lines = [ln.strip() for ln in out.splitlines()
                 if ln.strip()] if rc == 0 else []
        # T65 (§14.18): prefer the green overnight build branch over a
        # stale agent/compile-* blueprint branch.
        branch = _pick_build_branch(lines)
        if not branch:
            return {"ok": False,
                    "error": "No finished build was found for this project."}
    rc, _out = run(["git", "rev-parse", "--verify", "--quiet", branch],
                   cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False, "error": "That build branch no longer exists."}
    gate = "skipped"
    test_cmd = payload.get("test_cmd")
    # T70 (§20): the blueprint bypass is strictly opt-in - only an
    # explicit blueprint_bypass True records gate "bypassed" and skips
    # the Stage-3 test gate (the seamless handoff's intentionally red
    # tests must never block the blueprint merge). Frozen default: no
    # bypass - the gate runs exactly as before.
    if payload.get("blueprint_bypass") is True:
        gate = "bypassed"
    elif isinstance(test_cmd, str) and test_cmd.strip():
        try:
            worktree = tempfile.mkdtemp(prefix="harness-merge-gate-")
            os.rmdir(worktree)
        except OSError:
            worktree = None
        if not worktree:
            return {"ok": False,
                    "error": "The build could not be prepared for its final test check."}
        rc, _out = run(["git", "worktree", "add", "--detach", worktree, branch],
                       cwd=str(project), timeout=GIT_TIMEOUT_SEC)
        if rc != 0:
            return {"ok": False,
                    "error": "The build could not be prepared for its final test check."}
        try:
            grc, _gout = run(shlex.split(test_cmd.strip()), cwd=worktree,
                             timeout=MERGE_GATE_TIMEOUT_SEC)
        finally:
            try:
                run(["git", "worktree", "remove", "--force", worktree],
                    cwd=str(project), timeout=GIT_TIMEOUT_SEC)
            except Exception:
                pass
        if grc != 0:
            return {"ok": False,
                    "error": "The finished build is not passing its tests yet - nothing was changed."}
        gate = "passed"
    rc, out = run(["git", "rev-parse", "HEAD"], cwd=str(project),
                  timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False, "error": "The project history could not be read."}
    pre_merge_head = out.strip()
    stamp = _merge_stamp()
    backup_dir = _backup_project_for_merge(project, stamp)
    rc, _out = run(["git", "merge", "--no-ff", branch,
                    "-m", "Merge finished build " + branch],
                   cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        try:
            run(["git", "merge", "--abort"], cwd=str(project),
                timeout=GIT_TIMEOUT_SEC)
        except Exception:
            pass
        return {"ok": False,
                "error": "The build could not be merged cleanly - your project is unchanged."}
    rc, out = run(["git", "rev-parse", "HEAD"], cwd=str(project),
                  timeout=GIT_TIMEOUT_SEC)
    merge_head = out.strip() if rc == 0 else ""
    state = read_merge_state(root)
    state.setdefault("merges", []).append({
        "project_path": raw_path.strip(), "branch": branch,
        "pre_merge_head": pre_merge_head, "merge_head": merge_head,
        "backup_dir": backup_dir, "merged_at": stamp, "rolled_back": False,
    })
    write_merge_state(state, root)
    return {"ok": True, "merged": True, "project_path": raw_path.strip(),
            "branch": branch, "pre_merge_head": pre_merge_head,
            "merge_head": merge_head, "backup_dir": backup_dir,
            "gate": gate,
            "message": "Merged the finished build into your project. A backup was made and you can undo this with Undo Last Merge."}


def handoff_compiled_blueprint(payload, run_cmd=None, root=None):
    """T70 (§20): the seamless blueprint handoff after a compile.

    Sanitizes machine facts in the worktree's blueprint artifacts
    (approved plan + ARCHITECTURE.md, committing on the agent branch),
    merges with the strictly opt-in blueprint bypass (the intentionally
    red Stage-3 tests never block), removes the compile worktree,
    appends the queue entry, reads it back through the compiler seam
    and only then spawns the queue runner (T87 §37). The merge
    backup stays intact. Never raises on bad payloads."""
    run = run_cmd or _merge_default_run_cmd
    if not isinstance(payload, dict):
        return {"ok": False, "error": "The handoff request was malformed."}
    raw_path = payload.get("project_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False, "error": "Choose a project folder first."}
    try:
        project = Path(os.path.expanduser(raw_path.strip()))
    except Exception:
        return {"ok": False,
                "error": "That project folder path could not be read."}
    if not project.is_dir():
        return {"ok": False, "error": "That project folder does not exist."}
    worktree_raw = payload.get("worktree_path")
    worktree_path = (os.path.expanduser(str(worktree_raw).strip())
                     if isinstance(worktree_raw, str)
                     and worktree_raw.strip() else None)
    # 1) sanitize the blueprint artifacts on the agent branch (worktree)
    sanitized = []
    if worktree_path and Path(worktree_path).is_dir():
        sanitize = getattr(_architect_compiler_module,
                           "sanitize_machine_facts", None)
        for rel in (_architect_compiler_module.APPROVED_PLAN_FILE,
                    "ARCHITECTURE.md"):
            path = Path(worktree_path) / rel
            if not (callable(sanitize) and path.is_file()):
                continue
            try:
                original = path.read_text(encoding="utf-8", errors="replace")
                cleaned = sanitize(original)
                if cleaned != original:
                    path.write_text(cleaned, encoding="utf-8")
                    run(["git", "add", "--", rel], cwd=worktree_path,
                        timeout=GIT_TIMEOUT_SEC)
                    run(["git", "commit", "-m",
                         "architect: sanitize blueprint artifacts"],
                        cwd=worktree_path, timeout=GIT_TIMEOUT_SEC)
                    sanitized.append(rel)
            except Exception:
                pass  # best effort - the bypass merge still proceeds
    # 2) merge with the strictly opt-in blueprint bypass (the red
    #    Stage-3 tests of a blueprint must never block the handoff)
    merge_payload = {"project_path": raw_path.strip(),
                     "blueprint_bypass": True}
    branch = payload.get("branch")
    if isinstance(branch, str) and branch.strip():
        merge_payload["branch"] = branch.strip()
    test_cmd = payload.get("test_cmd")
    if isinstance(test_cmd, str) and test_cmd.strip():
        merge_payload["test_cmd"] = test_cmd
    try:
        merge_result = merge_completed_build(merge_payload, run_cmd=run,
                                             root=root)
    except write_guard.WriteGuardError as exc:
        return {"ok": False, "write_guard_blocked": True,
                "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    if not (isinstance(merge_result, dict) and merge_result.get("ok")):
        return (merge_result if isinstance(merge_result, dict)
                else {"ok": False, "error": "The merge failed."})
    # 3) remove the compile worktree (recorded through run_cmd)
    worktree_removed = False
    if worktree_path:
        try:
            rc, _out = run(["git", "worktree", "remove", "--force",
                            worktree_path], cwd=str(project),
                           timeout=GIT_TIMEOUT_SEC)
            worktree_removed = (rc == 0)
        except Exception:
            pass
    # 4) queue the project (T87 §37: the write is read back through the
    #    compiler seam; the runner only starts once the entry is confirmed)
    queued = False
    queue_verified = False
    try:
        name = payload.get("name")
        if not (isinstance(name, str) and name.strip()):
            name = project.name
        queue_path = (str(Path(root) / QUEUE_FILE) if root else QUEUE_FILE)
        _architect_compiler_module.append_queue_entry(
            queue_path, name, str(project), priority=1,
            allow_expansion=False)
        queued = True
        verify = getattr(_architect_compiler_module, "queue_entry_present",
                         None)
        if callable(verify):
            queue_verified = bool(verify(queue_path, str(project)))
        else:
            queue_verified = True  # seam predates T87: trust the append
    except Exception:
        pass
    runner_started = False
    if queue_verified:
        runner_started = bool(spawn_queue_runner())
    result = dict(merge_result)
    result["handoff"] = True
    result["sanitized"] = sanitized
    result["worktree_removed"] = worktree_removed
    result["queued"] = queued
    result["queue_verified"] = queue_verified
    result["runner_started"] = runner_started
    if not queue_verified:
        result["handoff_warning"] = (
            "The blueprint merge completed, but the queue entry for "
            + str(project) + " could not be confirmed in the queue file - "
            "the runner was not started. Retry the handoff or add the "
            "project from the Monitor queue.")
    return result


def rollback_last_merge(payload=None, run_cmd=None, root=None):
    """Undo the most recent merge via git reset to the pre-merge head (§12.4).

    Refuses when there is no un-rolled-back entry, the tracked tree is
    dirty, or HEAD has moved past the recorded merge commit (protecting
    later work). On success the entry is marked rolled_back.
    """
    # §15.1: undoing a merge overwrites disk - guard first.
    write_guard.assert_write_guard_verified()
    run = run_cmd or _merge_default_run_cmd
    state = read_merge_state(root)
    merges = state.get("merges", [])
    entry = None
    for i in range(len(merges) - 1, -1, -1):
        m = merges[i]
        if isinstance(m, dict) and not m.get("rolled_back"):
            entry = m
            break
    if entry is None:
        return {"ok": False, "error": "There is no merge to undo yet."}
    raw_path = entry.get("project_path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return {"ok": False,
                "error": "The merged project folder could not be found."}
    try:
        project = Path(os.path.expanduser(raw_path.strip()))
    except Exception:
        project = None
    if project is None or not project.is_dir():
        return {"ok": False,
                "error": "The merged project folder could not be found."}
    rc, out = run(["git", "status", "--porcelain", "--untracked-files=no"],
                  cwd=str(project), timeout=GIT_TIMEOUT_SEC)
    if rc != 0 or out.strip():
        return {"ok": False,
                "error": "Your project has unsaved changes. Commit or stash them before undoing the merge."}
    rc, out = run(["git", "rev-parse", "HEAD"], cwd=str(project),
                  timeout=GIT_TIMEOUT_SEC)
    head = out.strip() if rc == 0 else ""
    if head != entry.get("merge_head"):
        return {"ok": False,
                "error": "Other changes were made after that merge - undo is only available right after it."}
    pre = entry.get("pre_merge_head")
    rc, _out = run(["git", "reset", "--hard", str(pre)], cwd=str(project),
                   timeout=GIT_TIMEOUT_SEC)
    if rc != 0:
        return {"ok": False,
                "error": "The undo could not be completed. Your backup is still available."}
    entry["rolled_back"] = True
    entry["rolled_back_at"] = _merge_stamp()
    write_merge_state(state, root)
    return {"ok": True, "rolled_back": True, "project_path": raw_path.strip(),
            "restored_to": pre,
            "message": "Undid the last merge - your project is back the way it was."}


# ---------------------------------------------------------------------------
# Index page
# ---------------------------------------------------------------------------

def read_analytics(root):
    """Read the telemetry ledger written by harness.record_ticket_telemetry
    (§17.4); missing/corrupt file -> {}."""
    p = Path(root) / ANALYTICS_FILENAME
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def extract_next_step_prompt(md):
    """Pure (§17.2): the Next-Step Upgrade & Polish Prompt section of a
    morning report; "" when the report or the section is missing. Stops at
    the next level-2 heading so embedded ### category headers survive."""
    if not isinstance(md, str) or NEXT_STEP_HEADER not in md:
        return ""
    start = md.index(NEXT_STEP_HEADER)
    rest = md[start + len(NEXT_STEP_HEADER):]
    nxt = re.search(r"^##\s", rest, re.MULTILINE)
    body = rest[:nxt.start()] if nxt else rest
    return body.strip()


def architect_expand_scope(payload):
    """Default scope-expansion seam (§17.1): route through
    architect_compiler.expand_architecture_scope with the planner chat
    seam; the source checkout is only ever touched by the guarded merge."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")
    target_path = os.path.expanduser(str(payload.get("target_path") or "").strip())
    ideas = payload.get("ideas")
    if ideas is None:
        ideas = payload.get("feature_ideas")
    if isinstance(ideas, list):
        ideas = "\n".join(str(x) for x in ideas)
    ideas = str(ideas or "").strip()
    if not target_path or not ideas:
        raise ValueError("target_path and ideas required")
    try:
        cfg = _load_config_file()
    except Exception:
        cfg = _default_config()

    def _chat(prompt, **kwargs):
        return _planner_chat_completion(
            cfg, [{"role": "user", "content": str(prompt)}])

    force = bool(payload.get("force_override"))
    if force:
        return _architect_compiler_module.expand_architecture_scope(target_path, ideas, _chat,
                                             run_cmd=_architect_compiler_module.default_run_cmd,
                                             force_override=True)
    return _architect_compiler_module.expand_architecture_scope(target_path, ideas, _chat,
                                         run_cmd=_architect_compiler_module.default_run_cmd)


# T61: the page template is static per process; rebuilding ~200 KB of HTML
# plus the I18N catalog JSON on every GET / (3 s auto-refresh) is pure
# waste. The memo hands back the exact same bytes every time.
_INDEX_HTML_CACHE = {"html": None}


def _doctor_report(root):
    """T68 (§18): harness doctor seam (lazy import, monkeypatch-friendly).

    The Monitor System Setup card POSTs /api/doctor; this indirection keeps
    the dashboard -> harness dependency to the single run_doctor call (§1
    charter amendment: dashboard reaches harness through injected seams).
    """
    import harness
    return harness.run_doctor(root=root)


def architect_pre_release_audit(target_path):
    """T77 (§27): pre-release audit seam (lazy import, monkeypatch-friendly).

    The Studio Pre-Release Audit card POSTs /api/pre-release-audit; this
    indirection keeps the dashboard -> write_guard dependency to the
    single audit call (§1 charter: modules reach each other through
    injected seams).
    """
    import write_guard
    return write_guard.run_pre_release_audit(target_path)


def architect_build_feed(target_path):
    """T78 (§28): live build narration seam (monkeypatch-friendly, never
    raises).

    The Studio narration poll GETs the build-feed route; this indirection
    keeps the dashboard -> architect_compiler narration dependency to a
    single call (§1 charter: modules reach each other through injected
    seams).
    """
    try:
        expanded = os.path.expanduser(str(target_path).strip()) \
            if target_path else ""
        if not expanded or not os.path.isdir(expanded):
            return dict(_INACTIVE_BUILD_FEED)
        return _architect_compiler_module.narrate_build_progress(expanded)
    except Exception:
        return dict(_INACTIVE_BUILD_FEED)


def index_html():
    """The single-page Monitor + Architect Studio app (§5, §8.1, §10.4, §11.4).

    One raw-string page: exactly one <script> block, inline assets only, no
    external URLs. Every DOM id referenced from JS exists in the markup and
    every onclick handler is defined in the script (enforced by
    tests/test_dashboard_ui_integrity.py, §11.5). Since §17.3 the page also
    carries the pure-stdlib I18N_CATALOG (embedded as JSON below) and the
    §17.1/§17.2/§17.4 scope-expansion, morning-prompt and telemetry UI.
    """
    cached = _INDEX_HTML_CACHE.get("html")
    if isinstance(cached, str) and cached:
        return cached
    html = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>beard-harness dashboard</title>
<style>
:root {
  --bg: #0d1117;
  --panel: #161b22;
  --panel-2: #1c222b;
  --border: #30363d;
  --text: #e6edf3;
  --muted: #8b949e;
  --accent: #58a6ff;
  --accent-hover: #79c0ff;
  --green: #3fb950;
  --green-bg: rgba(63, 185, 80, 0.14);
  --red: #f85149;
  --red-bg: rgba(248, 81, 73, 0.14);
  --yellow: #d29922;
  --yellow-bg: rgba(210, 153, 34, 0.14);
  --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: var(--sans);
  line-height: 1.5;
}
header {
  background: var(--panel);
  border-bottom: 1px solid var(--border);
  padding: 14px 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}
.brand { display: flex; align-items: center; gap: 10px; }
.brand h1 { margin: 0; font-size: 1.15rem; font-weight: 700; letter-spacing: -0.01em; }
.brand .tag {
  font-family: var(--mono);
  font-size: 0.75rem;
  color: var(--accent);
  background: rgba(88, 166, 255, 0.12);
  border: 1px solid rgba(88, 166, 255, 0.3);
  padding: 2px 8px;
  border-radius: 999px;
}
.tabs { display: flex; gap: 8px; }
.tabs button {
  background: var(--panel-2);
  color: var(--muted);
  border: 1px solid var(--border);
  padding: 8px 16px;
  border-radius: 8px;
  font-size: 0.9rem;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s ease;
}
.tabs button:hover { color: var(--text); border-color: var(--accent); }
.tabs button.active {
  background: var(--accent);
  color: #0d1117;
  border-color: var(--accent);
}
.header-actions { display: flex; align-items: center; margin-left: auto; }
.header-actions button {
  background: var(--panel-2);
  color: var(--muted);
  border: 1px solid var(--border);
  padding: 8px 14px;
  border-radius: 8px;
  font-size: 0.9rem;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s ease;
}
.header-actions button:hover { color: var(--text); border-color: var(--accent); }
.header-actions button:disabled { opacity: 0.55; cursor: default; }
.header-actions details { position: relative; }
.header-actions details summary { cursor: pointer; font-size: 0.9rem; color: var(--muted); font-weight: 600; }
.header-actions details[open] { position: absolute; right: 0; top: 100%; z-index: 60; background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 10px; display: flex; flex-direction: column; gap: 8px; min-width: 280px; }
#user-profile-view { width: 100%; min-height: 120px; font: inherit; font-size: 0.8rem; color: var(--text); background: var(--panel-2); border: 1px solid var(--border); border-radius: 8px; padding: 8px; }
main { max-width: 1240px; margin: 0 auto; padding: 20px 24px 48px; }
.banner {
  background: var(--panel);
  border: 1px solid var(--border);
  border-left: 3px solid var(--accent);
  border-radius: 8px;
  padding: 10px 16px;
  margin-bottom: 18px;
  font-family: var(--mono);
  font-size: 0.82rem;
  color: var(--muted);
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 14px;
  margin-bottom: 20px;
}
.card {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 18px;
}
.kpi-card { margin-bottom: 0; }
.thermal-paused-badge { display: inline-block; margin-top: 6px; padding: 2px 10px; border-radius: 10px; background: #7c2d12; color: #fdba74; font-size: 0.8rem; font-weight: 600; }
.kpi-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); margin-bottom: 6px; }
.kpi-value { font-size: 1.35rem; font-weight: 700; font-family: var(--mono); }
.kpi-sub { font-size: 0.8rem; color: var(--muted); margin-top: 4px; font-family: var(--mono); }
.bar-bg { height: 6px; background: var(--panel-2); border-radius: 999px; overflow: hidden; margin-top: 8px; }
.bar-fill { height: 100%; background: var(--accent); border-radius: 999px; transition: width 0.3s ease; }
h2 { margin: 0 0 12px; font-size: 1.05rem; font-weight: 600; display: flex; align-items: center; justify-content: space-between; }
h3 { margin: 0 0 10px; font-size: 0.95rem; color: var(--accent); }
table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
th {
  text-align: left;
  color: var(--muted);
  font-weight: 600;
  font-size: 0.78rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
td { padding: 10px 12px; border-bottom: 1px solid var(--border); vertical-align: top; }
tr:last-child td { border-bottom: none; }
.mono { font-family: var(--mono); font-size: 0.84rem; }
.pill {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 999px;
  font-family: var(--mono);
  font-size: 0.75rem;
  font-weight: 600;
  text-transform: uppercase;
}
.pill-done { color: var(--green); background: var(--green-bg); border: 1px solid rgba(63,185,80,0.35); }
.pill-blocked, .pill-failed { color: var(--red); background: var(--red-bg); border: 1px solid rgba(248,81,73,0.35); }
.pill-pending, .pill-skipped_dep { color: var(--yellow); background: var(--yellow-bg); border: 1px solid rgba(210,153,34,0.35); }
details summary { cursor: pointer; color: var(--accent); font-size: 0.84rem; font-weight: 500; }
pre {
  background: #0b0e14;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  overflow-x: auto;
  font-family: var(--mono);
  font-size: 0.82rem;
  color: #c9d1d9;
  white-space: pre-wrap;
  margin: 8px 0 0;
}
.controls-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; margin-bottom: 12px; }
.toggle-line { display: flex; align-items: center; gap: 8px; font-size: 0.85rem; cursor: pointer; margin-top: 22px; }
.toggle-line input { width: auto; }
select {
  width: 100%;
  background: #0b0e14;
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 12px;
  font-family: var(--sans);
  font-size: 0.9rem;
}
.queue-item {
  display: flex;
  align-items: center;
  gap: 12px;
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 12px;
  margin-bottom: 8px;
  cursor: grab;
}
.queue-item .qbtns { margin-left: auto; display: flex; gap: 6px; }
.queue-item .qbtns button { padding: 2px 10px; }
.studio-grid { display: grid; grid-template-columns: 1.45fr 1fr; gap: 18px; }
@media (max-width: 900px) { .studio-grid { grid-template-columns: 1fr; } }
.chat-box {
  height: 420px;
  overflow-y: auto;
  background: #0b0e14;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
}
.msg {
  padding: 10px 14px;
  border-radius: 8px;
  max-width: 90%;
  font-size: 0.9rem;
  white-space: pre-wrap;
  word-break: break-word;
}
.msg-user { align-self: flex-end; background: rgba(88, 166, 255, 0.16); border: 1px solid rgba(88, 166, 255, 0.35); }
.msg-assistant { align-self: flex-start; background: var(--panel-2); border: 1px solid var(--border); }
.msg-role { font-size: 0.75rem; font-family: var(--mono); color: var(--muted); margin-bottom: 4px; text-transform: uppercase; }
.row { display: flex; gap: 8px; align-items: center; }
input[type="text"], textarea {
  width: 100%;
  background: #0b0e14;
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 12px;
  font-family: var(--sans);
  font-size: 0.9rem;
}
input[type="text"]:focus, textarea:focus { outline: none; border-color: var(--accent); }
button.primary {
  background: var(--accent);
  color: #0d1117;
  border: none;
  border-radius: 8px;
  padding: 9px 16px;
  font-weight: 600;
  font-size: 0.88rem;
  cursor: pointer;
  white-space: nowrap;
}
button.primary:hover { background: var(--accent-hover); }
button.primary:disabled { opacity: 0.55; cursor: wait; }
button.secondary {
  background: var(--panel-2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 12px;
  font-size: 0.82rem;
  cursor: pointer;
}
.field { margin-bottom: 10px; }
.field label { display: block; font-size: 0.78rem; color: var(--muted); margin-bottom: 4px; }
.status-box { margin-top: 10px; font-family: var(--mono); font-size: 0.82rem; }
.ok-text { color: var(--green); }
.err-text { color: var(--red); }
.muted { color: var(--muted); font-size: 0.86rem; }
.purpose { color: var(--muted); font-size: 0.9rem; margin: -4px 0 16px; }
.confirm-panel {
  background: var(--panel-2);
  border: 1px solid var(--border);
  border-left: 3px solid var(--yellow);
  border-radius: 8px;
  padding: 10px 14px;
  margin: 10px 0;
}
button.secondary.danger { color: var(--red); border-color: rgba(248, 81, 73, 0.5); }
.tech-details { margin-top: 10px; }
button:focus-visible, input:focus-visible, select:focus-visible, summary:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
#visual-qa-viewport { position: relative; margin-top: 12px; }
#visual-qa-screenshot { width: 100%; display: block; border-radius: 10px; border: 1px solid rgba(240, 246, 252, 0.1); background: rgba(1, 4, 9, 0.6); min-height: 120px; }
#visual-qa-cursor { position: absolute; width: 18px; height: 18px; border-radius: 50%; background: #0a84ff; border: 3px solid #fff; box-shadow: 0 0 0 4px rgba(10, 132, 255, 0.35); transform: translate(-50%, -50%); transition: left 0.45s ease, top 0.45s ease; pointer-events: none; }
#visual-qa-caption { margin-top: 10px; font-size: 0.95rem; }
#visual-qa-prompt-box { width: 100%; min-height: 220px; resize: vertical; font-family: ui-monospace, monospace; font-size: 0.85rem; line-height: 1.45; }
.write-guard-overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.55); display: flex; align-items: center; justify-content: center; z-index: 1000; }
.write-guard-overlay[hidden] { display: none !important; }
.write-guard-card { max-width: 560px; background: #161b22; border: 1px solid rgba(240, 246, 252, 0.1); border-radius: 14px; padding: 22px 26px; }
.write-guard-card h3 { margin-top: 0; color: #d29922; }
.typing-dots { display: inline-block; margin-right: 6px; vertical-align: middle; }
.typing-dots span { display: inline-block; width: 5px; height: 5px; margin-right: 3px; background: currentColor; border-radius: 50%; animation: typing-bounce 1.2s infinite ease-in-out; }
.typing-dots span:nth-child(2) { animation-delay: 0.2s; }
.typing-dots span:nth-child(3) { animation-delay: 0.4s; }
@keyframes typing-bounce { 0%, 80%, 100% { transform: scale(0.6); opacity: 0.5; } 40% { transform: scale(1); opacity: 1; } }
#build-narration-banner .narration-status { font-weight: 600; }
#build-narration-banner .narration-milestones .msg { margin-top: 4px; }
@media (prefers-reduced-motion: reduce) { .typing-dots span { animation: none; } }
.inline-build-cta-wrap { margin-top: 10px; }
.inline-build-cta { display: inline-block; padding: 8px 18px; border-radius: 10px; border: 1px solid rgba(63, 185, 80, 0.55); background: rgba(46, 160, 67, 0.18); color: #3fb950; font-weight: 700; font-size: 0.95rem; cursor: pointer; }
.inline-build-cta:hover { background: rgba(46, 160, 67, 0.30); }
.auto-build-note { margin-top: 8px; padding: 8px 12px; border-left: 3px solid #58a6ff; background: rgba(56, 139, 253, 0.10); border-radius: 6px; font-size: 0.92rem; }
.build-handoff-banner { margin-top: 12px; padding: 10px 12px; border: 1px solid rgba(63, 185, 80, 0.45); border-radius: 10px; background: rgba(46, 160, 67, 0.08); }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>beard-harness dashboard</h1>
    <span class="tag">private &middot; runs on your machine</span>
  </div>
  <nav class="tabs">
    <button id="btn-monitor" class="active" data-i18n="tab_monitor" onclick="switchTab('monitor')">Monitor</button>
    <button id="btn-architect" data-i18n="tab_architect" onclick="switchTab('architect')">Architect Studio</button>
    <button id="btn-visual-qa" data-i18n="tab_visualqa" onclick="switchTab('visualqa')">GUI Tester</button>
    <select id="lang-select" title="Language" aria-label="Language" onchange="applyLanguage(this.value)">
      <option value="en">English</option>
      <option value="de">Deutsch</option>
      <option value="es">Español</option>
    </select>
  </nav>
  <div class="header-actions">
    <details id="user-profile-details">
      <summary data-i18n="user_profile_label" aria-label="Communication profile">Profile</summary>
      <select id="user-profile-select" title="Communication profile" aria-label="Communication profile" onchange="loadUserProfile(this.value)">
        <option value="default">default</option>
        <option value="family">family</option>
        <option value="guest">guest</option>
      </select>
      <textarea id="user-profile-view" rows="8" spellcheck="false" aria-label="Profile content"></textarea>
      <button id="user-profile-save" data-i18n="user_profile_save" aria-label="Save profile" onclick="saveUserProfile()">Save</button>
    </details>
    <details id="user-preferences-details" ontoggle="loadUserPreferences()">
      <summary data-i18n="user_preferences_label" aria-label="User preferences">My Preferences</summary>
      <textarea id="user-preferences-view" rows="8" spellcheck="false" aria-label="User preferences content"></textarea>
      <button id="user-preferences-save" data-i18n="user_preferences_save" aria-label="Save preferences" onclick="saveUserPreferences()">Save</button>
    </details>
    <button id="reload-studio-btn" data-i18n="reload_studio" aria-label="Reload Studio server" onclick="reloadStudio()">Reload Studio</button>
  </div>
</header>

<main>
  <div class="purpose" data-i18n="purpose">Builds and runs your coding projects for you. Describe an idea and it gets planned, built, tested, and run - while you sleep. Everything stays on your own machine.</div>
  <div id="status-banner" class="banner" role="status" aria-live="polite">status banner</div>

  <div id="tab-monitor">
    <section id="gpu" class="kpi-grid"></section>

    <section id="merge-card" class="card">
      <h2>
        <span data-i18n="finished_builds">Finished Builds</span>
        <span class="muted" data-i18n="finished_builds_sub">Bring a completed build into your project</span>
      </h2>
      <div id="merge-list"></div>
      <div id="merge-confirm" class="confirm-panel" style="display:none">
        <p id="merge-confirm-text" class="muted" style="margin:0 0 8px;" data-i18n="merge_confirm_text">Merge the finished build into your project? A backup is made automatically, and you can undo it with Undo Last Merge afterwards.</p>
        <div class="row">
          <button class="primary" data-i18n="yes_merge" onclick="doMerge()">Yes, merge it</button>
          <button class="secondary" data-i18n="cancel" onclick="cancelMergeConfirm()">Cancel</button>
        </div>
      </div>
      <div id="undo-wrap" style="display:none;margin-top:8px;">
        <button id="undo-merge-btn" class="secondary" data-i18n="undo_merge" onclick="askUndoMergeConfirm()">Undo Last Merge</button>
      </div>
      <div id="checkpoint-wrap" style="margin-top:8px;">
        <button id="restore-checkpoint-btn" class="secondary" data-i18n="restore_checkpoint_btn" onclick="askRestoreCheckpointConfirm()">Restore Pre-Run Checkpoint</button>
      </div>
      <div id="checkpoint-confirm" class="confirm-panel" style="display:none">
        <p class="muted" style="margin:0 0 8px;" data-i18n="restore_checkpoint_confirm_text">Restore the project to the state saved before the last overnight run? Your current work is kept safe in a backup tag first.</p>
        <div class="row">
          <button class="secondary" data-i18n="yes_restore_checkpoint" onclick="doRestoreCheckpoint()">Yes, restore it</button>
          <button class="secondary" data-i18n="cancel" onclick="cancelRestoreCheckpointConfirm()">Cancel</button>
        </div>
      </div>
      <div id="undo-confirm" class="confirm-panel" style="display:none">
        <p class="muted" style="margin:0 0 8px;" data-i18n="undo_confirm_text">Undo the last merge? Your project goes back to how it was before the merge.</p>
        <div class="row">
          <button class="secondary" data-i18n="yes_undo" onclick="doUndoMerge()">Yes, undo it</button>
          <button class="secondary" data-i18n="cancel" onclick="cancelUndoMergeConfirm()">Cancel</button>
        </div>
      </div>
      <div id="merge-output" class="status-box"></div>
      <div class="row" style="margin-top:8px;">
        <button class="secondary" data-i18n="check_hygiene" onclick="checkRepoHygiene()">Check repo hygiene</button>
      </div>
      <div id="hygiene-output" class="status-box"></div>
      <details class="tech-details">
        <summary>Technical details</summary>
        <div class="field" style="margin-top:8px;">
          <label for="merge-test-cmd" data-i18n="merge_test_cmd">Test command that proves the build works</label>
          <input id="merge-test-cmd" type="text" value=".venv/bin/python -m pytest -q">
        </div>
      </details>
    </section>

    <section id="report-card" class="card">
      <h2>
        <span data-i18n="morning_report">Morning Report</span>
        <span class="muted" data-i18n="morning_report_sub">What happened while you slept</span>
      </h2>
      <div id="report"></div>
      <h3 data-i18n="next_step_title">Next-Step Upgrade &amp; Polish Prompt</h3>
      <textarea id="morning-prompt-box" readonly data-i18n-ph="next_step_ph" placeholder="The next-step prompt appears here after the run."></textarea>
      <div class="row" style="margin-top:12px;">
        <button data-i18n="copy_next_step" onclick="copyMorningPrompt()">Copy Next-Step Prompt</button>
        <button data-i18n="send_expand_scope" onclick="sendToExpandScope('morning')">Send to Expand Scope</button>
      </div>
    </section>

    <section id="analytics-card" class="card">
      <h2>
        <span data-i18n="analytics_title">Build Telemetry</span>
        <span class="muted" data-i18n="analytics_sub">Cumulative tokens, speed, and GPU heat per task</span>
      </h2>
      <div id="analytics-grid" class="kpi-grid"></div>
    </section>

    <section id="readiness-card" class="card">
      <h2>
        <span data-i18n="readiness_title">Project Readiness Score</span>
        <span class="muted" data-i18n="readiness_sub">How build-ready the pointed project folder is</span>
      </h2>
      <div id="readiness-score" class="kpi-grid"></div>
      <div class="row" style="margin-top:8px;">
        <button class="secondary" data-i18n="readiness_refresh" onclick="refreshHealthScore()">Refresh Score</button>
      </div>
    </section>

    <section class="card">
      <h2>
        <span data-i18n="your_tasks">Your Tasks</span>
        <span id="ticket-summary" class="muted mono"></span>
      </h2>
      <div class="row" style="margin-bottom:10px;">
        <button id="show-completed" class="secondary" onclick="toggleShowCompleted()">Show Completed (0)</button>
        <input id="ticket-search" type="text" data-i18n-ph="search_ph" placeholder="Search tasks by name" oninput="filterTickets()">
      </div>
      <div id="tasks"></div>
    </section>

    <section class="card">
      <h2>
        <span>Project Queue</span>
        <button class="secondary" id="runner-btn" data-i18n="run_now_btn" onclick="startQueueRunner()" title="Start queue runner - Start the Run">Start / Resume Code Build</button>
      </h2>
      <div id="queue-list"></div>
    </section>

    <section class="card">
      <h2>Recent Changes</h2>
      <div id="commits"></div>
    </section>

    <details id="advanced" class="card">
      <summary>Advanced settings</summary>
      <p class="muted">Careful here - these settings change how the run behaves. Overlay file: .harness_runtime.json - configuration file: harness_config.json.</p>
      <section class="card">
        <h2>
          <span>Run Settings</span>
        </h2>
        <div class="controls-grid">
          <div class="field">
            <label for="cutoff-time">Stop working at</label>
            <input id="cutoff-time" type="text" placeholder="14:30">
          </div>
          <label class="toggle-line" title="No cutoff - the run continues until the project is complete">
            <input id="no-cutoff-toggle" type="checkbox" onclick="toggleNoCutoff()">
            Run until finished
          </label>
          <div class="field">
            <label for="tries-per-temp" title="tries_per_temp">How many times to retry</label>
            <input id="tries-per-temp" type="text" placeholder="3">
          </div>
          <div class="field">
            <label for="rounds-max" title="expansion.rounds_max (0-12)">Auto-improve rounds (max)</label>
            <input id="rounds-max" type="text" placeholder="4">
          </div>
          <label class="toggle-line" title="expansion settings">
            <input id="expansion-enabled" type="checkbox" onclick="saveExpansion()"> Auto-improve enabled
          </label>
          <label class="toggle-line" title="Polish Only mode">
            <input id="polish-only-toggle" type="checkbox" onclick="togglePolish()"> Tidy up only (no new features)
          </label>
        </div>
        <div class="row" style="flex-wrap:wrap;">
          <button class="secondary" onclick="saveSchedule()">Save Stop Time</button>
          <button class="secondary" onclick="saveTries()">Save Retry Settings</button>
          <button class="secondary" onclick="saveExpansion()">Save Auto-Improve</button>
          <button class="secondary danger" id="stop-btn" onclick="askStopConfirm()">Stop After Current Attempt</button>
          <button class="secondary danger" id="stop-all-btn" data-i18n="stop_all_unload" onclick="stopAllAndUnload()">Stop All &amp; Unload Model</button>
        </div>
        <div id="stop-confirm" class="confirm-panel" style="display:none">
          <p class="muted" style="margin:0 0 8px;">Stop after current attempt? The run pauses once the current task finishes. You can start it again from the queue.</p>
          <div class="row">
            <button class="secondary danger" onclick="doStopAfterCurrent()">Yes, stop after this task</button>
            <button class="secondary" onclick="cancelStopConfirm()">Cancel</button>
          </div>
        </div>
        <div id="runtime-output" class="status-box"></div>
      </section>
      <section class="card">
        <h2 data-i18n="doctor_title">System Setup</h2>
        <p class="muted" data-i18n="doctor_sub">Check this machine once; setup.sh fixes what is missing.</p>
        <div class="row">
          <button id="doctor-btn" type="button" onclick="checkSystemSetup()" data-i18n="doctor_btn">Check System Setup</button>
        </div>
        <pre id="doctor-output" aria-live="polite"></pre>
      </section>
      <details id="logs-panel">
        <summary>Recent activity log</summary>
        <div class="row" style="margin-top:8px;">
          <input id="log-name" type="text" placeholder="app.log" style="max-width:220px;">
          <input id="log-lines" type="text" value="50" style="max-width:80px;">
          <button class="secondary" onclick="loadLogs()">Show recent log lines</button>
        </div>
        <pre id="log-tail"></pre>
      </details>
      <section id="config" class="card"></section>
    </details>
  </div>
  <div id="tab-architect" style="display:none">
    <div class="studio-grid">
      <div class="card">
        <h2>
          <span data-i18n="brainstorm">1. Brainstorm With Systems Architect</span>
          <button id="studio-mode-toggle" class="secondary" data-i18n="studio_mode_plan" onclick="toggleStudioMode()">Plan Mode</button>
          <button id="generate-plan-btn" class="secondary" data-i18n="generate_plan_summary" onclick="generatePlanSummary()">Generate Plan Summary</button>
          <button class="secondary" data-i18n="clear_chat" onclick="askClearChatConfirm()">Clear Chat</button>
          <button id="batch-prompts-btn" class="secondary" data-i18n="batch_prompts_btn" onclick="openBatchPrompts()">Batch prompts/ Folder</button>
        </h2>
        <div id="chat-confirm" class="confirm-panel" style="display:none">
          <p class="muted" style="margin:0 0 8px;" data-i18n="clear_confirm_text">Clear the whole conversation? This cannot be undone.</p>
          <div class="row">
            <button class="secondary danger" data-i18n="yes_clear" onclick="doClearChat()">Yes, clear it</button>
            <button class="secondary" data-i18n="cancel" onclick="cancelClearChat()">Cancel</button>
          </div>
        </div>
        <div id="chat-messages" class="chat-box">
          <div class="msg msg-assistant">
            <div class="msg-role">Systems Architect</div>
            Describe the project or feature you want to build. Once we refine the requirements, compile it into verified ARCHITECTURE.md, tasks.json, and pytest suites.
          </div>
        </div>
        <div id="consensus-notice" class="status-box" style="display:none">Your architect wrote up the plan. Click Build Project Files to build it, or ask for a plain-language breakdown first.</div>
        <div id="studio-approval-banner" class="status-box" role="status" aria-live="polite" style="display:none" data-i18n="approval_banner">Plan approved — conversational clutter cleared; compiling from distilled spec + live workspace files</div>
        <div id="build-narration-banner" class="status-box" role="status" aria-live="polite" style="display:none"></div>
        <div id="studio-plan-card" class="status-box" style="display:none">
          <h4 data-i18n="plan_card_title">Your Approved Plan</h4>
          <p class="muted" data-i18n="plan_card_goal">What we are building</p>
          <div id="plan-goal" class="mono"></div>
          <p class="muted" data-i18n="plan_card_files">Files and modules we will touch</p>
          <div id="plan-files" class="mono"></div>
          <p class="muted" data-i18n="plan_card_tests">Tests we will write first</p>
          <div id="plan-tests" class="mono"></div>
          <div class="row">
            <span id="plan-badge-folder" class="muted"></span>
            <span id="plan-badge-mode" class="muted"></span>
            <span id="plan-badge-tasks" class="muted"></span>
          </div>
          <div class="row">
            <button id="revise-plan-btn" class="secondary" data-i18n="revise_plan" onclick="revisePlan()">Revise Plan</button>
            <button id="approve-plan-btn" class="primary" data-i18n="approve_plan_reset" onclick="approvePlan()">Approve &amp; Start Full Build →</button>
          </div>
        </div>
        <div id="batch-prompts-panel" class="status-box" style="display:none">
          <h4 data-i18n="batch_prompts_scan">prompts/ folder preview</h4>
          <div id="batch-prompts-list" class="mono"></div>
          <pre id="batch-prompts-output" class="muted" aria-live="polite"></pre>
          <div class="row">
            <button id="batch-prompts-queue-btn" class="primary" data-i18n="batch_prompts_queue" onclick="queueBatchPrompts()">Queue Selected Prompts →</button>
          </div>
        </div>
        <div id="chat-thinking" class="muted" role="status" aria-live="polite" style="display:none"><span class="typing-dots" aria-hidden="true"><span></span><span></span><span></span></span>Thinking...</div>
        <div class="field">
          <label for="chat-role">Helper</label>
          <select id="chat-role" title="Model Role routing"></select>
        </div>
        <div class="row">
          <textarea id="chat-input" rows="2" data-i18n-ph="chat_ph" placeholder="Describe your idea, inputs, outputs, or constraints" onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();sendChat();}"></textarea>
          <button id="chat-send" class="primary" data-i18n="send" onclick="sendChat()">Send</button>
        </div>
      </div>

      <div>
        <details id="vision-drawer" class="card">
          <summary data-i18n="project_vision">Project Vision</summary>
          <div class="field">
            <label for="vision-text">VISION.md</label>
            <textarea id="vision-text" rows="6" placeholder="Load the project's living vision document to inspect or edit it."></textarea>
          </div>
          <div class="row">
            <button id="vision-load-btn" class="secondary" data-i18n="vision_load" onclick="loadVision()">Load Vision</button>
            <button id="vision-save-btn" class="secondary" data-i18n="vision_save" onclick="saveVision()">Save Vision</button>
          </div>
          <div id="vision-output" class="status-box"></div>
        </details>

        <div class="card">
          <h3 data-i18n="build_files">2. Build Your Project Files</h3>
          <p class="muted" data-i18n="build_files_sub">We turn your idea into a project plan, a task list, and automatic tests. Your existing files are backed up first and kept safe.</p>
          <div class="field">
            <label for="compile-mode" data-i18n="project_mode">Project Mode</label>
            <select id="compile-mode">
              <option value="existing" data-i18n="existing_project">Continue an existing project</option>
              <option value="new" data-i18n="new_project">New project</option>
            </select>
          </div>
          <div class="field">
            <label for="compile-target" data-i18n="project_folder">Project Folder</label>
            <input id="compile-target" type="text" placeholder="/home/user/projects/my-new-app" onchange="detectSelfTarget()" onblur="detectSelfTarget()">
          </div>
          <div id="self-badge" class="status-box" style="display:none">Self-upgrade detected — beard-harness strict rules active</div>
          <button id="compile-btn" class="primary" data-i18n="build_project_files" onclick="compileProject()">Generate Plan &amp; Tests</button>
          <button id="publish-blueprints-btn" class="secondary" data-i18n="publish_blueprints" onclick="publishBlueprints()">Publish Blueprints</button>
          <div id="compile-output" class="status-box"></div>
          <button id="adopt-btn" class="secondary" data-i18n="adopt_btn" onclick="adoptProject()">Adopt Existing Project</button>
          <div id="adopt-output" class="status-box"></div>
          <button id="format-prompt-btn" class="secondary" data-i18n="format_prompt_btn" onclick="formatPrompt()">Format Strict TDD Prompt</button>
          <div id="format-prompt-output" class="status-box"></div>
          <details id="custom-arch-block">
            <summary data-i18n="project_rules">Project Rules (optional)</summary>
            <div class="field">
              <label for="custom-arch" data-i18n="project_rules_label">Project rules</label>
              <textarea id="custom-arch" rows="4" data-i18n-ph="custom_rules_ph" placeholder="Describe your project's stack, libraries, naming, and domain rules"></textarea>
            </div>
            <div class="row">
              <button class="secondary" data-i18n="load_rules" onclick="loadCustomRules()">Load Rules</button>
              <button class="secondary" data-i18n="save_rules" onclick="saveCustomRules()">Save Rules</button>
              <label style="display:flex;align-items:center;gap:6px;font-size:0.85rem;cursor:pointer;margin:0;">
                <input id="custom-arch-apply" type="checkbox" checked> <span data-i18n="use_rules">Use my project rules when building</span>
              </label>
            </div>
            <div id="custom-arch-output" class="status-box"></div>
          </details>
        </div>

        <div class="card">
          <h3 data-i18n="expand_scope_title">Expand Project Scope</h3>
          <p class="muted" data-i18n="expand_scope_sub">Describe new features or improvements. The architect plans the expansion, validates it, and merges it back safely.</p>
          <div class="field">
            <label for="expand-scope-input" data-i18n="feature_ideas">Feature ideas</label>
            <textarea id="expand-scope-input" rows="3" data-i18n-ph="expand_scope_ph" placeholder="Describe the features or improvements you want added"></textarea>
          </div>
          <div class="field">
            <label for="expand-scope-target" data-i18n="project_folder">Project Folder</label>
            <input id="expand-scope-target" type="text" placeholder="/home/user/projects/my-app">
          </div>
          <button id="expand-scope-btn" class="primary" data-i18n="expand_scope_btn" onclick="expandProjectScope()">Expand Scope</button>
          <div id="expand-scope-output" class="status-box"></div>
        </div>

        <div class="card">
          <h3 data-i18n="pre_release_audit_title">Pre-Release Security & Readiness Check</h3>
          <p class="muted" data-i18n="pre_release_audit_sub">One-click audit of the target project: security, secrets, concurrency, resource leaks, licensing, privacy and cold-start resilience.</p>
          <div class="field">
            <label for="pre-release-audit-target" data-i18n="project_folder">Project Folder</label>
            <input id="pre-release-audit-target" type="text" placeholder="/home/user/projects/my-app">
          </div>
          <button id="pre-release-audit-btn" class="primary" data-i18n="pre_release_audit_btn" onclick="runPreReleaseAudit()">Run Pre-Release Audit</button>
          <button id="pre-release-audit-autofix-btn" data-i18n="pre_release_audit_autofix_btn" onclick="preReleaseAuditAutoFix()">Auto-Fix Findings</button>
          <div id="pre-release-audit-output" class="status-box"></div>
        </div>

        <div class="card">
          <h3 data-i18n="put_to_work">3. Put It to Work</h3>
          <div class="field">
            <label for="queue-name" data-i18n="project_name">Project Name</label>
            <input id="queue-name" type="text" placeholder="my-new-app">
          </div>
          <div class="field">
            <label for="queue-path" data-i18n="project_folder">Project Folder</label>
            <input id="queue-path" type="text" placeholder="/home/user/projects/my-new-app">
          </div>
          <div class="row" style="margin-bottom:12px;">
            <div style="flex:1;">
              <label for="queue-priority" style="display:block;font-size:0.78rem;color:var(--muted);margin-bottom:4px;" data-i18n="queue_order">Order (1 = first)</label>
              <input id="queue-priority" type="text" value="1" placeholder="priority">
            </div>
            <label style="display:flex;align-items:center;gap:6px;font-size:0.85rem;margin-top:18px;cursor:pointer;">
              <input id="queue-run-now" type="checkbox"> <span data-i18n="start_now">Start right away</span>
            </label>
          </div>
          <button id="queue-btn" class="primary" data-i18n="add_to_queue" onclick="enqueueProject()">Add to Queue</button>
          <div id="queue-output" class="status-box"></div>
        </div>
      </div>
    </div>
  </div>
  <div id="tab-visualqa" style="display:none">
    <div class="card">
      <h2 data-i18n="gui_tester">GUI Tester</h2>
      <p class="muted" data-i18n="gui_tester_sub">Watch a native live walkthrough of every tab and button, then copy the UX prompt for the Architect Studio.</p>
      <div class="row" style="margin-bottom:12px;">
        <button id="visual-qa-run" class="primary" data-i18n="test_gui_live" onclick="runVisualQa()">Test GUI Live</button>
        <button id="visual-qa-stop" data-i18n="stop_test" onclick="stopVisualQa()">Stop Test</button>
      </div>
      <div id="visual-qa-status" class="muted" data-i18n="gui_idle">Idle - press Test GUI Live to start the walkthrough.</div>
      <div id="visual-qa-viewport">
        <img id="visual-qa-screenshot" alt="Live GUI walkthrough screenshot" src="">
        <div id="visual-qa-cursor" hidden></div>
        <div id="visual-qa-caption">Waiting for the first live screenshot...</div>
      </div>
      <h3 data-i18n="ux_prompt_title">UX Prompt Output</h3>
      <textarea id="visual-qa-prompt-box" readonly data-i18n-ph="ux_prompt_ph" placeholder="The CLINE_PROMPT-formatted UX/UI improvement prompt appears here after the live test."></textarea>
      <div class="row" style="margin-top:12px;">
        <button data-i18n="copy_prompt" onclick="copyVisualQaPrompt()">Copy Prompt</button>
        <button data-i18n="send_studio" onclick="sendVisualQaToStudio()">Send to Architect Studio</button>
        <button data-i18n="send_expand_scope" onclick="sendToExpandScope('visualqa')">Send to Expand Scope</button>
      </div>
    </div>
  </div>
</main>

<div id="write-guard-modal" class="write-guard-overlay" role="alertdialog" aria-modal="true" hidden>
  <div class="write-guard-card">
    <h3 data-i18n="guard_title">Save blocked - your files are safe</h3>
    <p id="write-guard-modal-text" data-i18n="guard_text">The built-in safety tests for overwriting files did not pass, so nothing was saved to your project. Fix the problem shown below the warning, then try saving again.</p>
    <div class="row"><button class="primary" data-i18n="guard_got_it" onclick="dismissWriteGuard()">Got it</button></div>
  </div>
</div>

<script>
const I18N = __I18N_CATALOG__;
let chatHistory = [];
let openTicketDetails = new Set();
let configDetailsOpen = false;
let showCompleted = false;
let dragging = false;
let typing = false;
let queueOrder = [];
let queuePaths = [];
let dragName = null;
let lastState = null;
let currentLang = "en";

// §17.3: built-in localization core (en/de/es). I18N is embedded from
// dashboard.I18N_CATALOG; every data-i18n / data-i18n-ph attribute below
// resolves through uiText() with an English fallback.
function uiText(key) {
  const table = I18N[currentLang] || I18N["en"];
  return table[key] || I18N["en"][key] || key;
}

function applyLanguage(lang) {
  currentLang = I18N[lang] ? lang : "en";
  document.querySelectorAll("[data-i18n]").forEach(function (el) {
    el.textContent = uiText(el.getAttribute("data-i18n"));
  });
  document.querySelectorAll("[data-i18n-ph]").forEach(function (el) {
    el.setAttribute("placeholder", uiText(el.getAttribute("data-i18n-ph")));
  });
  // the Helper label keeps its frozen markup; translate it by selector
  const helperLabel = document.querySelector('label[for="chat-role"]');
  if (helperLabel) helperLabel.textContent = uiText("helper");
  const sel = document.getElementById("lang-select");
  if (sel && sel.value !== currentLang) sel.value = currentLang;
  try { localStorage.setItem("harness_lang", currentLang); } catch (e) { /* private mode */ }
}

function initLanguage() {
  let lang = "en";
  try { lang = localStorage.getItem("harness_lang") || "en"; } catch (e) { /* private mode */ }
  applyLanguage(I18N[lang] ? lang : "en");
}

// render guard: pause DOM writes while dragging or typing
function renderGuard() { return dragging || typing; }

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function switchTab(name) {
  document.getElementById("tab-monitor").style.display = name === "monitor" ? "" : "none";
  document.getElementById("tab-architect").style.display = name === "architect" ? "" : "none";
  document.getElementById("tab-visualqa").style.display = name === "visualqa" ? "" : "none";
  document.getElementById("btn-monitor").classList.toggle("active", name === "monitor");
  document.getElementById("btn-architect").classList.toggle("active", name === "architect");
  document.getElementById("btn-visual-qa").classList.toggle("active", name === "visualqa");
}

function pillClass(status) {
  const s = String(status || "").toLowerCase();
  if (s === "done") return "pill pill-done";
  if (s === "blocked" || s === "failed") return "pill pill-blocked";
  return "pill pill-pending";
}

function statusLabel(s) {
  const v = String(s || "");
  const table = I18N[currentLang] || I18N["en"];
  return table["status_" + v] || v;
}

function handleToggle(el) {
  const tid = el.getAttribute("data-tid");
  if (!tid) return;
  if (el.open) openTicketDetails.add(tid);
  else openTicketDetails.delete(tid);
}
async function loadUserProfile(name) {
  const view = document.getElementById("user-profile-view");
  if (!view) return;
  try {
    const resp = await fetch("/api/user-profile?profile=" + encodeURIComponent(name || "default"));
    if (!resp.ok) throw new Error("profile load failed");
    const data = await resp.json();
    view.value = data.content || "";
  } catch (e) { /* keep the previously shown profile */ }
}

async function saveUserProfile() {
  const sel = document.getElementById("user-profile-select");
  const view = document.getElementById("user-profile-view");
  if (!sel || !view) return;
  try {
    const resp = await fetch("/api/user-profile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile: sel.value, content: view.value })
    });
    if (!resp.ok) throw new Error("profile save failed");
  } catch (e) { /* the status banner surfaces save failures */ }
}

async function loadUserPreferences() {
  const view = document.getElementById("user-preferences-view");
  if (!view) return;
  try {
    const resp = await fetch("/api/user-preferences");
    if (!resp.ok) throw new Error("preferences load failed");
    const data = await resp.json();
    view.value = data.content || "";
  } catch (e) { /* keep the previously shown preferences */ }
}

async function saveUserPreferences() {
  const view = document.getElementById("user-preferences-view");
  if (!view) return;
  try {
    const resp = await fetch("/api/user-preferences", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: view.value })
    });
    if (!resp.ok) throw new Error("preferences save failed");
  } catch (e) { /* the status banner surfaces save failures */ }
}

async function reloadStudio() {
  const btn = document.getElementById("reload-studio-btn");
  if (btn) { btn.disabled = true; }
  document.getElementById("status-banner").textContent = "Reloading Studio...";
  try {
    await fetch("/api/server/restart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    });
  } catch (e) { /* the server may already be restarting - keep polling */ }
  let tries = 0;
  const poll = setInterval(async function () {
    tries += 1;
    try {
      const resp = await fetch("/api/state");
      if (resp.ok) {
        clearInterval(poll);
        window.location.reload();
        return;
      }
    } catch (e) { /* not back up yet */ }
    if (tries > 100) {
      clearInterval(poll);
      if (btn) { btn.disabled = false; }
      document.getElementById("status-banner").textContent =
        "Reload timed out - the server did not come back.";
    }
  }, 300);
}

async function loadState() {
  if (renderGuard()) return;
  try {
    const resp = await fetch("/api/state");
    const data = await resp.json();
    lastState = data;
    const gpu = data.gpu || {};
    const thermalPaused = !!(data.runtime && data.runtime.thermal_paused);
    const cfg = data.config || {};
    const tasks = data.tasks || [];
    const roles = cfg.roles || {};
    const implModel = (roles.implementer && roles.implementer.model) || "n/a";
    const planModel = (roles.planner_and_triage && roles.planner_and_triage.model) || "n/a";
    const doneCount = tasks.filter(function (t) { return t.status === "done"; }).length;
    const progress = typeof data.progress === "number" ? data.progress : 0;
    const pct = Math.round(progress * 100);
    const vramUsed = gpu.memory_used_mb || 0;
    const vramTotal = gpu.memory_total_mb || 0;
    const vramPct = vramTotal > 0 ? Math.min(100, Math.round((vramUsed / vramTotal) * 100)) : 0;
    const cutoff = (cfg.schedule && cfg.schedule.cutoff) || "";

    document.getElementById("gpu").innerHTML =
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Graphics Card</div>" +
        "<div class=\"kpi-value\">" + (gpu.available ? esc(gpu.temperature_c) + "&deg;C" : "Unavailable") + "</div>" +
        "<div class=\"kpi-sub\">" + (gpu.available ? "Memory used: " + esc(vramUsed) + " of " + esc(vramTotal) + " MB (" + vramPct + "%)" : "Not available on this machine") + "</div>" +
        (thermalPaused ? "<div class=\"thermal-paused-badge\">" + esc(uiText("thermal_badge")) + "</div>" : "") +
        "<div class=\"bar-bg\"><div class=\"bar-fill\" style=\"width:" + vramPct + "%\"></div></div>" +
      "</div>" +
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Project Progress</div>" +
        "<div class=\"kpi-value\">" + pct + "%</div>" +
        "<div class=\"kpi-sub\">" + doneCount + " of " + tasks.length + " tasks finished</div>" +
        "<div class=\"bar-bg\"><div class=\"bar-fill\" style=\"width:" + pct + "%\"></div></div>" +
      "</div>" +
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Coding Helper</div>" +
        "<div class=\"kpi-value\" style=\"font-size:0.95rem;\">" + esc(implModel) + "</div>" +
        "<div class=\"kpi-sub\">Writes your code</div>" +
      "</div>" +
      "<div class=\"card kpi-card\">" +
        "<div class=\"kpi-label\">Planning Helper</div>" +
        "<div class=\"kpi-value\" style=\"font-size:0.95rem;\">" + esc(planModel) + "</div>" +
        "<div class=\"kpi-sub\">Plans and reviews</div>" +
      "</div>";

    document.getElementById("status-banner").textContent =
      "Running - " + doneCount + " of " + tasks.length + " tasks done - " +
      (cutoff ? "stops at " + cutoff : "no stop time") +
      (gpu.available ? " - Graphics " + gpu.temperature_c + "C" : "");

    renderTickets(tasks);
    renderQueue(data.queue || []);
    renderMerge(data);
    loadRuntimeState(data);

    const cfgDet = document.querySelector("#config details");
    if (cfgDet) configDetailsOpen = cfgDet.open;
    document.getElementById("config").innerHTML =
      "<details" + (configDetailsOpen ? " open" : "") + " ontoggle=\"configDetailsOpen=this.open\">" +
      "<summary>Technical configuration</summary><pre>" +
      esc(JSON.stringify(cfg, null, 2)) +
      "</pre></details>";
  } catch (e) {
    document.getElementById("tasks").textContent = String(e);
  }
}
function renderTickets(tasks) {
  document.querySelectorAll("#tasks details[data-tid]").forEach(function (d) {
    if (d.open) openTicketDetails.add(d.getAttribute("data-tid"));
    else openTicketDetails.delete(d.getAttribute("data-tid"));
  });
  const doneCount = tasks.filter(function (t) { return t.status === "done"; }).length;
  document.getElementById("show-completed").textContent = "Show Completed (" + doneCount + ")";
  document.getElementById("ticket-summary").textContent =
    doneCount + " done / " + (tasks.length - doneCount) + " remaining";
  const q = (document.getElementById("ticket-search").value || "").trim().toLowerCase();
  let visible = tasks;
  if (!showCompleted) {
    visible = visible.filter(function (t) { return t.status !== "done"; });
  }
  if (q) {
    visible = visible.filter(function (t) {
      return (String(t.id || "") + " " + String(t.title || "")).toLowerCase().indexOf(q) >= 0;
    });
  }
  let html = "<table><tr><th>#</th><th>Task</th><th>Status</th><th>Tests Passing</th></tr>";
  visible.forEach(function (t) {
    const tid = String(t.id || "");
    const isOpen = openTicketDetails.has(tid) ? " open" : "";
    html += "<tr>" +
      "<td class=\"mono\"><strong>" + esc(tid) + "</strong></td>" +
      "<td>" + esc(t.title || "") + "</td>" +
      "<td><span class=\"" + pillClass(t.status) + "\">" + esc(statusLabel(t.status)) + "</span></td>" +
      "<td class=\"mono\">" + esc(t.high_water_mark) + "</td>" +
      "</tr>";
    if (t.expandable) {
      html += "<tr><td colspan=\"4\" style=\"padding-top:0;\"><details data-tid=\"" + esc(tid) + "\"" +
        isOpen + " ontoggle=\"handleToggle(this)\"><summary>What happened (details)</summary><pre>" +
        esc((t.notes || "") + (t.result ? "\n\nResult:\n" + t.result : "")) +
        "</pre></details></td></tr>";
    }
  });
  html += "</table>";
  document.getElementById("tasks").innerHTML = html;
}

function renderQueue(projects) {
  queueOrder = projects.map(function (p) { return String(p.name || ""); });
  queuePaths = projects.map(function (p) { return String(p.path || ""); });
  const runnerBtn = document.getElementById("runner-btn");
  if (runnerBtn) runnerBtn.disabled = !projects.length;
  const box = document.getElementById("queue-list");
  if (!projects.length) {
    box.innerHTML = "<p class=\"muted\">Nothing queued yet - describe an idea in the Architect Studio.</p>" +
      "<button class=\"secondary\" onclick=\"switchTab('architect')\">Open the Architect Studio</button>" +
      "<p class=\"muted\">" + esc(uiText("queue_empty_hint")) + "</p>";
    return;
  }
  let html = "";
  projects.forEach(function (p, i) {
    const name = String(p.name || "");
    html += "<div class=\"queue-item\" draggable=\"true\" data-qname=\"" + esc(name) + "\">" +
      "<span class=\"mono\">" + (i + 1) + ". " + esc(name) + "</span>" +
      "<span class=\"muted mono\">position " + esc(p.priority) + "</span>" +
      "<span class=\"qbtns\">" +
      "<button class=\"secondary\" aria-label=\"Move up\" onclick=\"moveQueue('" + esc(name) + "', -1)\">&#8593;</button>" +
      "<button class=\"secondary\" aria-label=\"Move down\" onclick=\"moveQueue('" + esc(name) + "', 1)\">&#8595;</button>" +
      "<button class=\"secondary danger\" aria-label=\"" + esc(uiText("remove_project")) + "\" title=\"" + esc(uiText("remove_project")) + "\" onclick=\"removeQueueProject(" + i + ")\">&#10005;</button>" +
      "</span></div>";
  });
  box.innerHTML = html;
}
async function loadCommits() {
  try {
    const resp = await fetch("/api/commits?n=20");
    const data = await resp.json();
    const list = Array.isArray(data) ? data : (data.commits || []);
    if (!list.length) {
      document.getElementById("commits").innerHTML = "<p class=\"muted\">No changes recorded yet.</p>";
      return;
    }
    let html = "<table><tr><th>Ref</th><th>Change</th><th>By</th><th>When</th></tr>";
    list.forEach(function (c) {
      html += "<tr>" +
        "<td class=\"mono\" style=\"color:var(--accent);\">" + esc(c.short_hash || String(c.hash || "").slice(0, 7)) + "</td>" +
        "<td>" + esc(c.subject || c.message || "") + "</td>" +
        "<td class=\"muted\">" + esc(c.author || "") + "</td>" +
        "<td class=\"mono muted\">" + esc(c.date || "") + "</td>" +
        "</tr>";
    });
    html += "</table>";
    document.getElementById("commits").innerHTML = html;
  } catch (e) {
    document.getElementById("commits").textContent = String(e);
  }
}

async function loadReport() {
  const box = document.getElementById("report");
  try {
    const resp = await fetch("/api/report");
    if (resp.ok) {
      box.innerHTML = await resp.text();
    } else {
      box.innerHTML = "<p class=\"muted\">No report yet - it appears here after the run.</p>";
    }
  } catch (e) {
    box.textContent = String(e);
  }
}

let mergeReady = [];
let pendingMerge = -1;

function roleLabel(r) {
  const table = I18N[currentLang] || I18N["en"];
  return table["role_" + r] || r;
}

function renderMerge(data) {
  const box = document.getElementById("merge-list");
  const undoWrap = document.getElementById("undo-wrap");
  mergeReady = (data && data.merge_ready) || [];
  if (!mergeReady.length) {
    box.innerHTML = "<p class=\"muted\">No finished builds waiting - queued projects show up here once their build branch is ready.</p>";
  } else {
    let html = "";
    mergeReady.forEach(function (m, i) {
      html += "<div class=\"queue-item\">" +
        "<span class=\"mono\">" + esc(m.name) + "</span>" +
        "<span class=\"muted mono\">" + esc(m.branch) + "</span>" +
        "<span class=\"qbtns\"><button class=\"primary\" onclick=\"askMergeConfirm(" + i + ")\">Merge Finished Build Into Project</button></span>" +
        "</div>";
    });
    box.innerHTML = html;
  }
  undoWrap.style.display = (data && data.last_merge) ? "" : "none";
}

function askMergeConfirm(i) {
  pendingMerge = i;
  const m = mergeReady[i];
  if (!m) return;
  document.getElementById("merge-confirm-text").textContent =
    "Merge the finished build from " + m.branch + " into " + m.name +
    "? A backup is made automatically, and you can undo it with Undo Last Merge afterwards.";
  document.getElementById("merge-confirm").style.display = "";
}

function cancelMergeConfirm() {
  pendingMerge = -1;
  document.getElementById("merge-confirm").style.display = "none";
}

function doMerge() {
  const m = mergeReady[pendingMerge];
  cancelMergeConfirm();
  if (!m) return;
  const out = document.getElementById("merge-output");
  const testCmd = document.getElementById("merge-test-cmd").value.trim();
  const body = {project_path: m.path};
  if (testCmd) body.test_cmd = testCmd;
  out.innerHTML = "<span class=\"muted\">Merging the finished build into your project...</span>";
  fetch("/api/merge", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.write_guard_blocked) {
        showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
        out.innerHTML = '<span class="err-text">' + esc(data.error || 'Save blocked by the safety lock.') + '</span>';
        loadState();
        return;
      }
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(data.message || "Merged.") + "</span>";
      } else {
        out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The merge could not be completed.") + "</span>";
      }
      loadState();
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

function askUndoMergeConfirm() {
  document.getElementById("undo-confirm").style.display = "";
}

function cancelUndoMergeConfirm() {
  document.getElementById("undo-confirm").style.display = "none";
}

function doUndoMerge() {
  cancelUndoMergeConfirm();
  const out = document.getElementById("merge-output");
  out.innerHTML = "<span class=\"muted\">Undoing the last merge...</span>";
  fetch("/api/merge/rollback", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({})
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.write_guard_blocked) {
        showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
        out.innerHTML = '<span class="err-text">' + esc(data.error || 'Save blocked by the safety lock.') + '</span>';
        loadState();
        return;
      }
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(data.message || "Merge undone.") + "</span>";
      } else {
        out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The merge could not be undone.") + "</span>";
      }
      loadState();
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

function askRestoreCheckpointConfirm() {
  document.getElementById("checkpoint-confirm").style.display = "";
}

function cancelRestoreCheckpointConfirm() {
  document.getElementById("checkpoint-confirm").style.display = "none";
}

function doRestoreCheckpoint() {
  cancelRestoreCheckpointConfirm();
  const out = document.getElementById("merge-output");
  out.innerHTML = "<span class=\"muted\">Restoring the pre-run checkpoint...</span>";
  fetch("/api/checkpoint/restore", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({})
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(data.message || "Checkpoint restored.") + "</span>";
      } else {
        out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The checkpoint could not be restored.") + "</span>";
      }
      loadState();
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

async function adoptProject() {
  const out = document.getElementById("adopt-output");
  const btn = document.getElementById("adopt-btn");
  const targetInput = document.getElementById("compile-target");
  const target = targetInput ? targetInput.value : "";
  if (btn) btn.disabled = true;
  if (out) out.textContent = t("adopt_running");
  try {
    const resp = await fetch("/api/architect/adopt", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({target_path: target})});
    const data = await resp.json();
    if (out) out.textContent = data.ok ? "Adopted: " + (data.mode || "") + (data.merged ? " (merged)" : "") : (data.error || t("adopt_fail"));
  } catch (err) {
    if (out) out.textContent = t("adopt_fail");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function refreshHealthScore() {
  const grid = document.getElementById("readiness-score");
  if (grid) grid.textContent = "...";
  try {
    const resp = await fetch("/api/health-score");
    const data = await resp.json();
    if (grid) grid.textContent = data.ok ? "Score: " + data.score + " / 100" : t("readiness_fail");
  } catch (err) {
    if (grid) grid.textContent = t("readiness_fail");
  }
}

async function formatPrompt() {
  const out = document.getElementById("format-prompt-output");
  const btn = document.getElementById("format-prompt-btn");
  const targetInput = document.getElementById("compile-target");
  const chatBox = document.getElementById("chat-messages");
  const request = (chatBox ? chatBox.textContent : "").trim();
  if (btn) btn.disabled = true;
  if (out) out.textContent = t("format_prompt_running");
  try {
    const resp = await fetch("/api/architect/format-prompt", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({request: request, target_path: targetInput ? targetInput.value : ""})});
    const data = await resp.json();
    if (out) out.textContent = data.ok ? (data.prompt || "") : t("format_prompt_fail");
  } catch (err) {
    if (out) out.textContent = t("format_prompt_fail");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function checkSystemSetup() {
  const out = document.getElementById("doctor-output");
  const btn = document.getElementById("doctor-btn");
  if (btn) btn.disabled = true;
  if (out) out.textContent = t("doctor_running");
  try {
    const resp = await fetch("/api/doctor", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({})});
    const data = await resp.json();
    if (out) out.textContent = (data.lines || []).join("\n");
  } catch (err) {
    if (out) out.textContent = t("doctor_fail");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function checkRepoHygiene() {
  const out = document.getElementById("hygiene-output");
  if (out) { out.textContent = "Checking the repository for raw secrets and home-path literals..."; out.className = "status-box"; }
  try {
    const resp = await fetch("/api/hygiene");
    const data = await resp.json();
    if (!out) return;
    if (data.ok) {
      out.textContent = "Repository is clean - no raw machine-fact literals found.";
      out.className = "status-box ok";
    } else {
      const rows = (data.findings || []).map(function (f) {
        return f.file + ":" + f.line + " " + f.kind + " " + f.text;
      });
      out.textContent = "Found " + (data.count || 0) + " hygiene issue(s): " + rows.slice(0, 3).join("; ");
      out.className = "status-box warn";
    }
  } catch (e) {
    if (out) { out.textContent = "Hygiene check failed: " + String(e); out.className = "status-box bad"; }
  }
}

async function loadRoles() {
  try {
    const resp = await fetch("/api/roles");
    const data = await resp.json();
    const sel = document.getElementById("chat-role");
    let html = "";
    (data.roles || []).forEach(function (r) {
      html += "<option value=\"" + esc(r.role) + "\">" + esc(roleLabel(r.role)) +
        " - " + esc(r.model || "default model") + "</option>";
    });
    if (data.single_model_mode) {
      const sm = data.single_model || {};
      html += "<option value=\"\">" + esc(sm.model || "single model") + "</option>";
    }
    // T94 (§44): live discovered local models - each entry routes the
    // chat through an explicit model_override endpoint.
    const discovered = data.discovered_models || [];
    let discoveredHtml = "";
    discovered.forEach(function (m) {
      if (!m || !m.url || !m.model_id) return;
      discoveredHtml += "<option value=\"discovered::\"" + esc(m.model_id) +
        "\" data-url=\"" + esc(m.url) + \">\"" + esc(m.model_id) +
        " - " + esc(m.engine || "local") + "</option>";
    });
    if (discoveredHtml) {
      html += "<optgroup label=\"Discovered Models\">" + discoveredHtml +
        "</optgroup>";
    }
    sel.innerHTML = html;
  } catch (e) {
    // keep the default planner routing when the catalog is unavailable
  }
}

function loadRuntimeState(data) {
  const cfg = (data && data.config) || {};
  const rt = (data && data.runtime) || {};
  const cfgSched = cfg.schedule || {};
  const rtSched = (rt.schedule && rt.schedule.cutoff !== undefined) ? rt.schedule : cfgSched;
  const cutoffVal = rtSched.cutoff;
  document.getElementById("cutoff-time").value = (typeof cutoffVal === "string") ? cutoffVal : "";
  document.getElementById("no-cutoff-toggle").checked = (cutoffVal === null);
  const cfgEsc = cfg.escalation || {};
  const rtEsc = rt.escalation || {};
  let tries = rtEsc.tries_per_temp;
  if (tries === undefined || tries === null) tries = cfgEsc.tries_per_temp;
  if (tries === undefined || tries === null) tries = 3;
  document.getElementById("tries-per-temp").value = tries;
  const cfgExp = cfg.expansion || {};
  const rtExp = rt.expansion || {};
  let expOn = rtExp.enabled;
  if (expOn === undefined || expOn === null) expOn = cfgExp.enabled;
  if (expOn === undefined || expOn === null) expOn = true;
  document.getElementById("expansion-enabled").checked = !!expOn;
  let rounds = rtExp.rounds_max;
  if (rounds === undefined || rounds === null) rounds = cfgExp.rounds_max;
  if (rounds === undefined || rounds === null) rounds = 4;
  document.getElementById("rounds-max").value = rounds;
  let polish = rt.polish_only;
  if (polish === undefined || polish === null) polish = cfg.polish_only;
  document.getElementById("polish-only-toggle").checked = !!polish;
}
function postRuntime(url, payload, okMsg) {
  const out = document.getElementById("runtime-output");
  fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  }).then(function (resp) { return resp.json(); })
    .then(function (data) {
      if (data && data.ok) {
        out.innerHTML = "<span class=\"ok-text\">" + esc(okMsg) + "</span>";
        loadState();
      } else {
        out.innerHTML = "<span class=\"err-text\">" +
          esc((data && data.error) || "update failed") + "</span>";
      }
    })
    .catch(function (e) {
      out.innerHTML = "<span class=\"err-text\">" + esc(String(e)) + "</span>";
    });
}

function saveSchedule() {
  const noCut = document.getElementById("no-cutoff-toggle").checked;
  const cutoff = document.getElementById("cutoff-time").value.trim();
  const payload = noCut ? {no_cutoff: true} : {cutoff: cutoff};
  postRuntime("/api/schedule", payload, "Stop time saved.");
}

function toggleNoCutoff() {
  saveSchedule();
}

function saveTries() {
  const out = document.getElementById("runtime-output");
  const n = parseInt(document.getElementById("tries-per-temp").value, 10);
  if (isNaN(n) || n < 1 || n > 10) {
    out.innerHTML = "<span class=\"err-text\">How many times to retry must be a whole number from 1 to 10.</span>";
    return;
  }
  postRuntime("/api/runtime", {escalation: {tries_per_temp: n}}, "Retry settings saved.");
}

function saveExpansion() {
  const payload = {expansion: {enabled: document.getElementById("expansion-enabled").checked}};
  const rounds = parseInt(document.getElementById("rounds-max").value, 10);
  if (!isNaN(rounds)) {
    if (rounds < 0 || rounds > 12) {
      document.getElementById("runtime-output").innerHTML = "<span class=\"err-text\">Auto-improve rounds must be a whole number from 0 to 12.</span>";
      return;
    }
    payload.expansion.rounds_max = rounds;
  }
  postRuntime("/api/runtime", payload, "Auto-improve settings saved.");
}

function togglePolish() {
  postRuntime("/api/runtime",
    {polish_only: document.getElementById("polish-only-toggle").checked},
    "Tidy-up settings saved.");
}

function askStopConfirm() {
  document.getElementById("stop-confirm").style.display = "";
}

function cancelStopConfirm() {
  document.getElementById("stop-confirm").style.display = "none";
}

function doStopAfterCurrent() {
  cancelStopConfirm();
  postRuntime("/api/runtime", {stop_requested: true},
    "Stopping after the current attempt.");
}

function stopAllAndUnload() {
  const out = document.getElementById("runtime-output");
  out.textContent = "Stopping the run and unloading the model...";
  fetch("/api/shutdown", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({confirm: true})
  }).then(function () {
    out.textContent = "Run stopped - the dashboard is shutting down.";
  }).catch(function (e) {
    out.textContent = String(e);
  });
}

function toggleShowCompleted() {
  showCompleted = !showCompleted;
  if (lastState) renderTickets(lastState.tasks || []);
}

function filterTickets() {
  if (lastState) renderTickets(lastState.tasks || []);
}

function moveQueue(name, dir) {
  const i = queueOrder.indexOf(name);
  const j = i + dir;
  if (i < 0 || j < 0 || j >= queueOrder.length) return;
  queueOrder.splice(i, 1);
  queueOrder.splice(j, 0, name);
  submitQueueOrder(false);
}

function submitQueueOrder(runNow) {
  const body = {order: queueOrder};
  if (runNow) body.run_now = true;
  fetch("/api/queue/reorder", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  }).then(function (resp) { return resp.json(); })
    .then(function () { loadState(); })
    .catch(function (e) {
      document.getElementById("runtime-output").textContent = String(e);
    });
}

function removeQueueProject(i) {
  const path = queuePaths[i];
  if (!path) return;
  fetch("/api/queue/remove", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({path: path})
  }).then(function (resp) {
    return resp.json().then(function (data) {
      return {ok: resp.ok, data: data};
    });
  }).then(function (result) {
    const out = document.getElementById("runtime-output");
    if (result.ok && result.data && result.data.removed === true) {
      loadState();
      return;
    }
    out.innerHTML = "<span class=\"err-text\">" + esc(uiText("queue_remove_failed")) + "</span>";
  }).catch(function (e) {
    document.getElementById("runtime-output").innerHTML =
      "<span class=\"err-text\">" + esc(String(e)) + "</span>";
  });
}

function startQueueRunner() {
  if (!queueOrder.length) {
    document.getElementById("runtime-output").textContent =
      "Queue is empty - nothing to run.";
    return;
  }
  submitQueueOrder(true);
}

function loadLogs() {
  const name = document.getElementById("log-name").value.trim() || "app.log";
  const lines = parseInt(document.getElementById("log-lines").value, 10) || 50;
  const pre = document.getElementById("log-tail");
  fetch("/api/logs?name=" + encodeURIComponent(name) + "&lines=" + lines)
    .then(function (resp) { return resp.json(); })
    .then(function (data) {
      pre.textContent = (data.lines || []).join("\n");
    })
    .catch(function (e) {
      pre.textContent = String(e);
    });
}
document.addEventListener("dragstart", function (e) {
  const item = e.target && e.target.closest ? e.target.closest(".queue-item") : null;
  if (item) {
    dragging = true;
    dragName = item.getAttribute("data-qname");
  }
});
document.addEventListener("dragend", function () {
  dragging = false;
  dragName = null;
});
document.addEventListener("dragover", function (e) { e.preventDefault(); });
document.addEventListener("drop", function (e) {
  const item = e.target && e.target.closest ? e.target.closest(".queue-item") : null;
  if (item && dragName) {
    const targetName = item.getAttribute("data-qname");
    if (targetName && targetName !== dragName) {
      queueOrder = queueOrder.filter(function (n) { return n !== dragName; });
      const idx = queueOrder.indexOf(targetName);
      queueOrder.splice(idx < 0 ? queueOrder.length : idx, 0, dragName);
      submitQueueOrder(false);
    }
  }
  dragName = null;
});
document.addEventListener("keydown", function (e) {
  const t = e.target;
  typing = !!(t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT"));
});
document.addEventListener("keyup", function () { typing = false; });

var studioMode = "plan";
var approvedPlanMessages = [];
var selfTargetDetected = false;

function setStudioMode(mode) {
  studioMode = (mode === "act") ? "act" : "plan";
  var btn = document.getElementById("studio-mode-toggle");
  if (btn) {
    btn.textContent = (studioMode === "act") ? "Act Mode" : "Plan Mode";
    btn.setAttribute("data-i18n", (studioMode === "act") ? "studio_mode_act" : "studio_mode_plan");
  }
}

function toggleStudioMode() {
  setStudioMode(studioMode === "plan" ? "act" : "plan");
}

function generatePlanSummary() {
  renderPlanCard();
}

function estimatePlanTaskCount() {
  var n = 0;
  for (var i = 0; i < chatHistory.length; i++) {
    if (chatHistory[i].role !== "assistant") continue;
    var lines = String(chatHistory[i].content).split("\n");
    for (var j = 0; j < lines.length; j++) {
      if (/^\s*([-*]|\d+[.)])\s+/.test(lines[j])) n++;
    }
  }
  return Math.max(1, Math.min(n, 12));
}

function renderPlanCard() {
  var card = document.getElementById("studio-plan-card");
  if (!card || !chatHistory.length) return;
  var goal = "";
  for (var i = 0; i < chatHistory.length; i++) {
    if (chatHistory[i].role === "user" && String(chatHistory[i].content).trim()) {
      goal = String(chatHistory[i].content).trim();
      break;
    }
  }
  if (goal.length > 220) goal = goal.slice(0, 220) + "...";
  var files = [];
  var tests = [];
  var fileRe = /\b[\w.-]+\.(py|md|json|ya?ml|txt|js|html|css|toml|ini)\b/g;
  var testRe = /\b(tests\/test_\w+\.py|test_\w+\.py)\b/g;
  for (var i = 0; i < chatHistory.length; i++) {
    var content = String(chatHistory[i].content);
    var m;
    while ((m = fileRe.exec(content)) !== null) {
      if (files.length < 12 && files.indexOf(m[0]) < 0) files.push(m[0]);
    }
    while ((m = testRe.exec(content)) !== null) {
      if (tests.length < 8 && tests.indexOf(m[0]) < 0) tests.push(m[0]);
    }
  }
  var target = "";
  var targetEl = document.getElementById("compile-target");
  if (targetEl) target = targetEl.value.trim();
  var goalEl = document.getElementById("plan-goal");
  if (goalEl) goalEl.textContent = goal || "-";
  var filesEl = document.getElementById("plan-files");
  if (filesEl) filesEl.textContent = files.length ? files.join(", ") : "-";
  var testsEl = document.getElementById("plan-tests");
  if (testsEl) testsEl.textContent = tests.length ? tests.join(", ") : "-";
  var folderBadge = document.getElementById("plan-badge-folder");
  if (folderBadge) folderBadge.textContent = "Project Folder: " + (target || "not chosen");
  var modeBadge = document.getElementById("plan-badge-mode");
  if (modeBadge) modeBadge.textContent = selfTargetDetected ? "Self-upgrade build" : "Standard build";
  var tasksBadge = document.getElementById("plan-badge-tasks");
  if (tasksBadge) tasksBadge.textContent = "About " + estimatePlanTaskCount() + " tasks";
  card.style.display = "";
}

var CONSENSUS_OPENING = "Here's the prompt that we're going to use at this time. Don't worry if it looks a bit technical, I can break it down for you if you like.";

function updateConsensusNotice() {
  var notice = document.getElementById("consensus-notice");
  if (!notice) return;
  var on = false;
  for (var i = chatHistory.length - 1; i >= 0; i--) {
    if (chatHistory[i].role === "assistant") {
      on = chatHistory[i].content.indexOf(CONSENSUS_OPENING) >= 0;
      break;
    }
  }
  notice.style.display = on ? "" : "none";
  if (on) renderPlanCard();
}

async function detectSelfTarget() {
  var target = document.getElementById("compile-target").value.trim();
  var badge = document.getElementById("self-badge");
  if (!badge) return;
  if (!target) { badge.style.display = "none"; return; }
  try {
    var resp = await fetch("/api/architect/detect-self", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target})
    });
    var data = await resp.json();
    selfTargetDetected = !!(data && data.self_target);
    badge.style.display = (data && data.self_target) ? "" : "none";
  } catch (e) {
    selfTargetDetected = false;
    badge.style.display = "none";
  }
}

async function loadCustomRules() {
  var out = document.getElementById("custom-arch-output");
  var target = document.getElementById("compile-target").value.trim();
  if (!target) {
    out.innerHTML = "<span class=\"err-text\">Choose a project folder first.</span>";
    return;
  }
  try {
    var resp = await fetch("/api/architect/custom-architecture", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, action: "read"})
    });
    var data = await resp.json();
    if (data && data.ok) {
      document.getElementById("custom-arch").value = data.content || "";
      out.innerHTML = data.exists
        ? "<span class=\"ok-text\">Loaded your project rules.</span>"
        : "<span class=\"muted\">No rules file yet - the starter template is loaded below. Save Rules to create it.</span>";
    } else {
      out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "Could not load the rules file.") + "</span>";
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">Could not load the rules file.</span>";
  }
}

async function saveCustomRules() {
  var out = document.getElementById("custom-arch-output");
  var target = document.getElementById("compile-target").value.trim();
  var content = document.getElementById("custom-arch").value;
  if (!target) {
    out.innerHTML = "<span class=\"err-text\">Choose a project folder first.</span>";
    return;
  }
  try {
    var resp = await fetch("/api/architect/custom-architecture", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, action: "write", content: content})
    });
    var data = await resp.json();
    if (data && data.ok) {
      out.innerHTML = "<span class=\"ok-text\">Project rules saved.</span>";
    } else {
      out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The rules could not be saved.") + "</span>";
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">The rules could not be saved.</span>";
  }
}

function renderChat() {
  updateConsensusNotice();
  const box = document.getElementById("chat-messages");
  if (!chatHistory.length) return;
  let html = "";
  chatHistory.forEach(function (m) {
    const cls = m.role === "user" ? "msg msg-user" : "msg msg-assistant";
    const label = m.role === "user" ? "You" : "Systems Architect";
    let cta = "";
    if (m.role !== "user" && m.content && m.content.indexOf("<spec>") !== -1) {
      cta = "<div class=\"inline-build-cta-wrap\"><button class=\"inline-build-cta\" onclick=\"approvePlan()\">" +
        esc(uiText("inline_build_cta")) + "</button></div>";
    }
    html += "<div class=\"" + cls + "\"><div class=\"msg-role\">" + label +
      "</div>" + esc(m.content) + cta + "</div>";
  });
  box.innerHTML = html;
  box.scrollTop = box.scrollHeight;
}

function clearChat() {
  chatHistory = [];
  approvedPlanMessages = [];
  setStudioMode("plan");
  var banner = document.getElementById("studio-approval-banner");
  if (banner) banner.style.display = "none";
  var card = document.getElementById("studio-plan-card");
  if (card) card.style.display = "none";
  document.getElementById("chat-messages").innerHTML =
    "<div class=\"msg msg-assistant\"><div class=\"msg-role\">Systems Architect</div>" +
    "Conversation cleared. Describe what you want to build next.</div>";
}

function askClearChatConfirm() {
  document.getElementById("chat-confirm").style.display = "";
}

function cancelClearChat() {
  document.getElementById("chat-confirm").style.display = "none";
}

function doClearChat() {
  cancelClearChat();
  clearChat();
}

function approvePlan() {
  if (!chatHistory.length) return;
  approvedPlanMessages = chatHistory.slice();
  chatHistory.push({role: "assistant", content: "Plan approved — building your project now. Scroll up anytime to review our discussion or ask questions below."});
  setStudioMode("act");
  var banner = document.getElementById("studio-approval-banner");
  if (banner) banner.style.display = "";
  var card = document.getElementById("studio-plan-card");
  if (card) card.style.display = "none";
  updateConsensusNotice();
  renderChat();
  approveAndBuild();
}

async function approveAndBuild() {
  var out = document.getElementById("compile-output");
  var target = document.getElementById("compile-target").value.trim();
  var msgs = approvedPlanMessages.length ? approvedPlanMessages : chatHistory;
  if (!msgs.length) return;
  if (!target) {
    if (out) out.innerHTML = "<span class=\"err-text\">Add a project folder first so the build knows where to write.</span>";
    return;
  }
  var transcript = msgs.map(function (m) {
    return m.role + ": " + m.content;
  }).join("\n");
  try {
    const resp = await fetch("/api/architect/approve-plan", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, transcript: transcript})
    });
    const data = await resp.json();
    if (!data || !data.ok) {
      if (out) out.innerHTML = "<span class=\"err-text\">" + esc((data && data.error) || "The plan could not be approved.") + "</span>";
      return;
    }
  } catch (e) {
    if (out) out.innerHTML = "<span class=\"err-text\">The plan could not be approved (connection problem): " + esc(String(e)) + "</span>";
    return;
  }
  var banner = document.getElementById("studio-approval-banner");
  if (banner) banner.textContent = "Plan approved — conversational clutter cleared; building project files in isolated worktree...";
  compileProject();
}

function revisePlan() {
  var card = document.getElementById("studio-plan-card");
  if (card) card.style.display = "none";
  setStudioMode("plan");
  var input = document.getElementById("chat-input");
  if (input) input.focus();
}

let narrationSeenKeys = {};
let narrationPollTimer = null;
async function refreshBuildNarration() {
  const targetInput = document.getElementById("compile-target");
  const banner = document.getElementById("build-narration-banner");
  if (!targetInput || !banner) return;
  const target = targetInput.value.trim();
  if (!target) { banner.style.display = "none"; return; }
  let data;
  try {
    const resp = await fetch("/api/architect/build-feed?target_path=" + encodeURIComponent(target));
    if (!resp.ok) return;
    data = await resp.json();
  } catch (e) { return; }
  if (!data || !data.active) { banner.style.display = "none"; return; }
  banner.style.display = "";
  let status = banner.querySelector(".narration-status");
  if (!status) {
    status = document.createElement("div");
    status.className = "narration-status";
    banner.appendChild(status);
  }
  const eta = data.eta || {};
  const etaText = eta.eta_label ? " (" + eta.eta_label + ")" : "";
  status.textContent = uiText("build_narration_title") + ": " + String(data.current_step_plain || "") + etaText;
  let list = banner.querySelector(".narration-milestones");
  if (!list) {
    list = document.createElement("div");
    list.className = "narration-milestones";
    banner.appendChild(list);
  }
  const updates = data.milestone_updates || [];
  for (let i = 0; i < updates.length; i++) {
    const key = String(updates[i]);
    if (narrationSeenKeys[key]) continue;
    narrationSeenKeys[key] = true;
    const row = document.createElement("div");
    row.className = "msg msg-assistant";
    row.textContent = key;
    list.appendChild(row);
  }
  let note = banner.querySelector(".narration-note");
  if (eta.step_away_recommended && eta.step_away_note) {
    if (!note) {
      note = document.createElement("div");
      note.className = "narration-note muted";
      banner.appendChild(note);
    }
    note.textContent = eta.step_away_note;
  } else if (note) {
    note.textContent = "";
  }
}
function startBuildNarrationPoll() {
  if (narrationPollTimer) return;
  narrationPollTimer = setInterval(refreshBuildNarration, 3000);
}

async function sendChat() {
  const input = document.getElementById("chat-input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  chatHistory.push({role: "user", content: text});
  renderChat();
  const btn = document.getElementById("chat-send");
  const thinking = document.getElementById("chat-thinking");
  btn.disabled = true;
  if (thinking) thinking.style.display = "block";
  const roleSel = document.getElementById("chat-role");
  const body = {messages: chatHistory};
  // T94 (§44): a Discovered Models selection routes through an explicit
  // model_override endpoint instead of the configured role.
  const roleOpt = roleSel && roleSel.selectedIndex >= 0
    ? roleSel.options[roleSel.selectedIndex] : null;
  if (roleOpt && roleOpt.value && roleOpt.value.indexOf("discovered::") === 0) {
    body.model_override = {
      url: roleOpt.getAttribute("data-url") || "",
      model: roleOpt.value.slice("discovered::".length)
    };
  } else if (roleSel && roleSel.value) {
    body.role = roleSel.value;
  }
  const targetEl = document.getElementById("compile-target");
  if (targetEl && targetEl.value.trim()) body.target_path = targetEl.value.trim();
  try {
    const resp = await fetch("/api/architect/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    const data = await resp.json();
    const reply = (data && (data.reply !== undefined ? data.reply : data.error)) ||
      "No reply received.";
    chatHistory.push({role: "assistant", content: String(reply)});
    renderChat();
    if (data && data.auto_build === true) {
      approvePlan();
      showAutoBuildNote();
    }
    if (data && data.batch_prompts === true) {
      queueBatchPrompts(true);
      if (!(data && data.auto_build === true)) showAutoBuildNote();
    }
  } catch (e) {
    chatHistory.push({role: "assistant", content: "Chat transport error: " + String(e)});
    renderChat();
  } finally {
    btn.disabled = false;
    if (thinking) thinking.style.display = "none";
    input.focus();
  }
}
function showAutoBuildNote() {
  var box = document.getElementById("chat-messages");
  if (!box) return;
  var note = document.createElement("div");
  note.className = "auto-build-note";
  note.textContent = uiText("auto_build_notice");
  box.appendChild(note);
  box.scrollTop = box.scrollHeight;
}
async function openBatchPrompts() {
  const panel = document.getElementById("batch-prompts-panel");
  const list = document.getElementById("batch-prompts-list");
  if (!panel || !list) return;
  panel.style.display = "block";
  list.innerHTML = "";
  const targetEl = document.getElementById("compile-target");
  const target = targetEl && targetEl.value.trim() ? targetEl.value.trim() : "";
  if (!target) {
    list.textContent = uiText("batch_prompts_none");
    return;
  }
  let data = null;
  try {
    const resp = await fetch("/api/architect/scan-prompts", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target})
    });
    data = await resp.json();
  } catch (e) {
    data = null;
  }
  const prompts = (data && Array.isArray(data.prompts)) ? data.prompts : [];
  if (!prompts.length) {
    list.textContent = uiText("batch_prompts_none");
    return;
  }
  prompts.forEach(function (p) {
    const row = document.createElement("label");
    row.className = "row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = true;
    cb.value = String(p.file || "");
    const span = document.createElement("span");
    let label = p.file + " - " + p.title;
    if (p.depends_on && p.depends_on.length) {
      label += " (after " + p.depends_on.join(", ") + ")";
    }
    span.textContent = label;
    row.appendChild(cb);
    row.appendChild(span);
    list.appendChild(row);
  });
}
function _batchPromptsChecked() {
  const list = document.getElementById("batch-prompts-list");
  const files = [];
  if (list) {
    list.querySelectorAll("input[type=checkbox]").forEach(function (cb) {
      if (cb.checked && cb.value) files.push(cb.value);
    });
  }
  return files;
}
async function queueBatchPrompts(fullMode) {
  const out = document.getElementById("batch-prompts-output");
  const targetEl = document.getElementById("compile-target");
  const target = targetEl && targetEl.value.trim() ? targetEl.value.trim() : "";
  if (!target) {
    if (out) out.textContent = uiText("batch_prompts_none");
    return;
  }
  let files = _batchPromptsChecked();
  if (!files.length && fullMode) {
    await openBatchPrompts();
    files = _batchPromptsChecked();
  }
  if (!files.length) {
    if (out) out.textContent = uiText("batch_prompts_none");
    return;
  }
  let data = null;
  try {
    const resp = await fetch("/api/architect/batch-prompts", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target, selected: files})
    });
    data = await resp.json();
  } catch (e) {
    data = null;
  }
  if (out) {
    out.textContent = (data && data.ok) ? uiText("batch_prompts_done")
      : uiText("batch_prompts_none");
  }
}

async function publishBlueprints() {
  const out = document.getElementById("compile-output");
  const target = document.getElementById("compile-target").value.trim();
  if (!target) {
    out.innerHTML = '<span class="err-text">Choose a project folder first.</span>';
    return;
  }
  const btn = document.getElementById("publish-blueprints-btn");
  btn.disabled = true;
  out.innerHTML = '<span class="muted">Publishing blueprints to a local commit (nothing is pushed)...</span>';
  try {
    const resp = await fetch("/api/architect/publish-blueprints", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: target})
    });
    const data = await resp.json();
    if (data && data.write_guard_blocked) {
      showWriteGuardModal(data.error || "The safety checks did not pass, so nothing was committed.");
      out.innerHTML = '<span class="err-text">' + esc(data.error || "Commit blocked by the safety checks.") + '</span>';
      return;
    }
    if (data && data.ok) {
      if (data.committed) {
        out.innerHTML = '<span class="ok-text">Blueprints committed locally on your current branch. Nothing was pushed - merging into main stays your decision.</span>';
      } else {
        out.innerHTML = '<span class="muted">' + esc(data.reason || "No blueprint changes to commit.") + '</span>';
      }
    } else {
      out.innerHTML = '<span class="err-text">' + esc((data && data.error) || "The publish could not be completed.") + '</span>';
    }
  } catch (e) {
    out.innerHTML = '<span class="err-text">Publish transport error: ' + esc(String(e)) + '</span>';
  } finally {
    btn.disabled = false;
  }
}
async function handoffCompiledBlueprint(data, target) {
  try {
    const resp = await fetch("/api/architect/handoff", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({project_path: target, branch: (data && data.branch) || null, worktree_path: (data && data.worktree_path) || null})
    });
    const res = await resp.json();
    if (res && res.ok) {
      const box = document.getElementById("compile-output");
      if (box) box.innerHTML += "<br><span class=\"ok-text\">Blueprint handoff complete - sanitized, merged with the red-test bypass, queued; the overnight runner takes it from here.</span>";
    } else if (res && res.error) {
      const box = document.getElementById("compile-output");
      if (box) box.innerHTML += "<br><span class=\"err-text\">" + esc(res.error) + "</span>";
    }
  } catch (e) {
    // best effort: the enqueue below still covers the queue handoff
  }
}
async function compileProject() {
  const out = document.getElementById("compile-output");
  const target = document.getElementById("compile-target").value.trim();
  if (!target) {
    out.innerHTML = "<span class=\"err-text\">Choose a project folder first.</span>";
    return;
  }
  if (!chatHistory.length && !approvedPlanMessages.length) {
    out.innerHTML = "<span class=\"err-text\">Describe your idea in the chat first so there is something to build from.</span>";
    return;
  }
  if (studioMode === "plan" && !approvedPlanMessages.length) {
    out.innerHTML = "<span class=\"err-text\">Plan Mode is on: review the plan card and press Approve Plan first, or switch to Act Mode.</span>";
    return;
  }
  let approved_plan = false;
  let transcript;
  if (approvedPlanMessages.length) {
    approved_plan = true;
    transcript = approvedPlanMessages.map(function (m) {
      return m.role + ": " + m.content;
    }).join("\n");
  } else {
    transcript = chatHistory.map(function (m) {
      return m.role + ": " + m.content;
    }).join("\n");
  }
  const mode = document.getElementById("compile-mode").value;
  const btn = document.getElementById("compile-btn");
  btn.disabled = true;
  var stageList = [
    "Stage 1 - Architecture (ARCHITECTURE.md)",
    "Stage 2 - Task Plan (tasks.json)",
    "Stage 3 - Red Tests (tests/)"
  ];
  var progressHtml =
    "<span class=\"muted\">Building project files in an isolated worktree...</span><br>";
  for (var s = 0; s < stageList.length; s++) {
    progressHtml += "<span class=\"muted\">[ ... ] " + stageList[s] +
      " - running</span><br>";
  }
  out.innerHTML = progressHtml;
  try {
    const resp = await fetch("/api/architect/compile", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({transcript: transcript, target_path: target, mode: mode, approved_plan: approved_plan, custom_rules: document.getElementById("custom-arch-apply").checked})
    });
    const data = await resp.json();
      if (data && data.write_guard_blocked) {
        showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
        out.innerHTML = '<span class="err-text">' + esc(data.error || 'Save blocked by the safety lock.') + '</span>';
        return;
      }
    if (data && data.ok) {
      let html = "<span class=\"ok-text\">Project files created. Written: " +
        esc((data.written || []).join(", ") || "none") + "</span>";
      html += "<br><span class=\"muted\">[ OK ] Stage 1 - Architecture " +
        "(ARCHITECTURE.md) | [ OK ] Stage 2 - Task Plan (tasks.json) | " +
        "[ OK ] Stage 3 - Red Tests (tests/)</span>";
      let tech = "";
      if (data.worktree_path) {
        tech += "<div class=\"mono muted\">worktree_path: " + esc(data.worktree_path) + "</div>";
      }
      if (data.backup_dir) {
        tech += "<div class=\"mono muted\">backup_dir: " + esc(data.backup_dir) + "</div>";
      }
      if (data.branch) {
        tech += "<div class=\"mono muted\">branch: " + esc(data.branch) + "</div>";
      }
      if (data.requested_mode) {
        tech += "<div class=\"muted\">requested mode: " + esc(data.requested_mode) +
          " (advisory - routing stayed on the continuation path, audited with git diff)</div>";
      }
      const errs = data.errors || [];
      if (errs.length) {
        tech += "<div class=\"err-text mono\">" + esc(errs.join("; ")) + "</div>";
      }
      tech += "<div class=\"mono muted\">Backups are kept for rollback; cleanup is manual.</div>";
      if (tech) {
        html += "<details class=\"tech-details\"><summary>Technical details</summary>" + tech + "</details>";
      }
      html += "<br><span class=\"ok-text\">Project queued for queue_runner - the overnight build takes it from here; no manual merge needed.</span>";
      out.innerHTML = html;
      document.getElementById("queue-path").value = target;
      const parts = target.split("/").filter(function (s) { return s; });
      if (parts.length) {
        document.getElementById("queue-name").value = parts[parts.length - 1];
      }
      // T70 (§20): seamless blueprint handoff - sanitize + bypass merge
      // + queue + spawn the runner in one click; the red Stage-3 tests
      // never block. Happens before the (dedupe-safe) enqueue.
      if (data.branch && data.branch.indexOf("agent/compile-") === 0) {
        await handoffCompiledBlueprint(data, target);
      }
      // T65 (§14.18): seamless handoff - queue the project for
      // queue_runner right away; no manual merge or second click.
      enqueueProject();
      out.innerHTML += "<br><div class=\"build-handoff-banner\"><button class=\"primary\" onclick=\"switchTab('monitor')\">" + esc(uiText("view_build_banner")) + "</button></div>";
    } else {
      const errMsg = (data && data.error) || "";
      const errList = (data && Array.isArray(data.errors)) ? data.errors.join("; ") : "";
      const stageHints = {
        "stage 1": "Recovery: build again, simplify the idea in chat, or name the six sections explicitly.",
        "stage 2": "Recovery: make the scope concrete in chat (files, tickets, verify commands), then build again.",
        "stage 3": "Recovery: review the planned test paths and signatures in chat, then build again."
      };
      const stageHit = (errMsg + " " + errList).match(/stage [123]/);
      let failHtml = "<span class=\"err-text\">The build could not be completed.";
      if (stageHit) {
        failHtml += " " + stageHit[0] + " failed.";
      }
      failHtml += "</span>";
      if (stageHit && stageHints[stageHit[0]]) {
        failHtml += "<br><span class=\"muted\">" + stageHints[stageHit[0]] + "</span>";
      }
      failHtml += "<details class=\"tech-details\"><summary>Technical details</summary>" +
        "<div class=\"err-text mono\">" + esc(errMsg || errList || "unknown error") + "</div>" +
        "</details>";
      out.innerHTML = failHtml;
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">The build could not be completed (connection problem): " + esc(String(e)) + "</span>";
  } finally {
    btn.disabled = false;
  }
}

async function enqueueProject() {
  const out = document.getElementById("queue-output");
  const name = document.getElementById("queue-name").value.trim();
  const path = document.getElementById("queue-path").value.trim();
  if (!name || !path) {
    out.innerHTML = "<span class=\"err-text\">Enter a project name and project folder.</span>";
    return;
  }
  const priority = parseInt(document.getElementById("queue-priority").value, 10);
  const body = {
    name: name,
    path: path,
    priority: (isNaN(priority) ? 1 : priority),
    run_now: document.getElementById("queue-run-now").checked
  };
  const btn = document.getElementById("queue-btn");
  btn.disabled = true;
  try {
    const resp = await fetch("/api/architect/queue", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    });
    const data = await resp.json();
    if (data && data.queued) {
      out.innerHTML = "<span class=\"ok-text\">" +
        (data.duplicate ? "Already in the queue" : "Added to the queue") + " - " +
        esc(data.projects) + " project(s) total.</span>";
      loadState();
    } else {
      out.innerHTML = "<span class=\"err-text\">Could not add to the queue: " +
        esc((data && data.error) || "unknown") + "</span>";
    }
  } catch (e) {
    out.innerHTML = "<span class=\"err-text\">Could not add to the queue (connection problem).</span>";
  } finally {
    btn.disabled = false;
  }
}
async function loadAll() {
  await loadState();
  loadCommits();
  loadReport();
  loadRoles();
  loadMorningPrompt();
  loadAnalytics();
}

// state poll every 5 seconds; the dashboard default port is 3000;
// backup dirs and compile worktrees are kept for rollback - cleanup stays manual
initLanguage();
loadAll();
setInterval(function () { loadState(); }, 5000);
startBuildNarrationPoll();

// ---- GUI Tester (visual QA) + write-guard warning modal (section 15) ----
let visualQaTimer = null;

function showWriteGuardModal(message) {
  const text = document.getElementById('write-guard-modal-text');
  if (text && message) text.textContent = message;
  document.getElementById('write-guard-modal').hidden = false;
}

function dismissWriteGuard() {
  document.getElementById('write-guard-modal').hidden = true;
}

function renderVisualQaState(state) {
  if (!state) return;
  const status = document.getElementById('visual-qa-status');
  const caption = document.getElementById('visual-qa-caption');
  const shot = document.getElementById('visual-qa-screenshot');
  const cursor = document.getElementById('visual-qa-cursor');
  const box = document.getElementById('visual-qa-prompt-box');
  if (status) {
    status.textContent = state.running ? 'Live walkthrough running...'
      : (state.stopped ? 'Stopped.'
        : (state.step ? 'Finished - ' + state.step + ' of ' + state.total + ' step(s) reviewed.'
          : 'Idle - press Test GUI Live to start the walkthrough.'));
  }
  if (caption) caption.textContent = state.caption || '';
  if (shot && state.screenshot) shot.src = state.screenshot;
  if (cursor) {
    if (state.running && state.cursor && shot && shot.naturalWidth && shot.naturalHeight) {
      cursor.hidden = false;
      cursor.style.left = (100 * state.cursor.x / shot.naturalWidth) + '%';
      cursor.style.top = (100 * state.cursor.y / shot.naturalHeight) + '%';
    } else {
      cursor.hidden = true;
    }
  }
  if (box && state.prompt) box.value = state.prompt;
}

async function pollVisualQaState() {
  try {
    const resp = await fetch('/api/visual-qa/state');
    const state = await resp.json();
    renderVisualQaState(state);
    if (!state.running && visualQaTimer) {
      clearInterval(visualQaTimer);
      visualQaTimer = null;
    }
  } catch (e) { /* keep the last known state on a transient miss */ }
}

async function runVisualQa() {
  const status = document.getElementById('visual-qa-status');
  if (status) status.textContent = 'Starting the live walkthrough...';
  try {
    const resp = await fetch('/api/visual-qa/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
    const data = await resp.json();
    if (data && data.write_guard_blocked) {
      showWriteGuardModal(data.error || 'The built-in safety tests did not pass, so nothing was saved.');
    }
  } catch (e) {
    if (status) status.textContent = 'The live test could not start: ' + String(e);
  }
  if (visualQaTimer) clearInterval(visualQaTimer);
  visualQaTimer = setInterval(pollVisualQaState, 1000);
  pollVisualQaState();
}

async function stopVisualQa() {
  const status = document.getElementById('visual-qa-status');
  if (status) status.textContent = 'Stopping after the current step...';
  try {
    await fetch('/api/visual-qa/stop', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({})
    });
  } catch (e) { /* the poll loop will surface the final state */ }
}

function copyVisualQaPrompt() {
  const box = document.getElementById('visual-qa-prompt-box');
  const text = box ? box.value : '';
  if (!text) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text);
  }
}

function sendVisualQaToStudio() {
  const box = document.getElementById('visual-qa-prompt-box');
  const input = document.getElementById('chat-input');
  if (box && input && box.value) input.value = box.value;
  switchTab('architect');
  if (input) input.focus();
}

// ---- §17.1/§17.2 scope-expansion handoff + §17.4 telemetry ----

function copyMorningPrompt() {
  const box = document.getElementById("morning-prompt-box");
  if (!box || !box.value) return;
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(box.value);
  }
}

function sendToExpandScope(source) {
  let text = "";
  if (source === "visualqa") {
    const qa = document.getElementById("visual-qa-prompt-box");
    text = qa ? qa.value : "";
  } else {
    const box = document.getElementById("morning-prompt-box");
    text = box ? box.value : "";
  }
  if (!text) return;
  switchTab("architect");
  const input = document.getElementById("expand-scope-input");
  const target = document.getElementById("expand-scope-target");
  if (input) input.value = text;
  if (target && !target.value) {
    const src = document.getElementById("compile-target");
    if (src) target.value = src.value || "";
  }
  expandProjectScope();
}

let preReleaseAuditLast = null;

async function runPreReleaseAudit() {
  const target = document.getElementById("pre-release-audit-target");
  const output = document.getElementById("pre-release-audit-output");
  const btn = document.getElementById("pre-release-audit-btn");
  const folder = target ? target.value.trim() : "";
  if (!folder) {
    if (output) { output.textContent = "Project folder is required."; output.className = "status-box warn"; }
    return;
  }
  if (btn) btn.disabled = true;
  if (output) { output.textContent = "Auditing..."; output.className = "status-box"; }
  try {
    const resp = await fetch("/api/pre-release-audit", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_path: folder})
    });
    const data = await resp.json();
    preReleaseAuditLast = data;
    const cls = data.status === "ready" ? "ok" : (data.status === "blocked" ? "bad" : "warn");
    if (output) { output.textContent = (data.status || "unknown") + ": " + (data.summary || ""); output.className = "status-box " + cls; }
  } catch (err) {
    if (output) { output.textContent = "Audit failed - see the console."; output.className = "status-box bad"; }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function preReleaseAuditAutoFix() {
  const data = preReleaseAuditLast;
  const input = document.getElementById("expand-scope-input");
  if (!data || !data.fix_prompt) return;
  if (input) input.value = data.fix_prompt;
}

async function expandProjectScope(force) {
  const input = document.getElementById("expand-scope-input");
  const target = document.getElementById("expand-scope-target");
  const output = document.getElementById("expand-scope-output");
  const btn = document.getElementById("expand-scope-btn");
  const ideas = input ? input.value.trim() : "";
  const folder = target ? target.value.trim() : "";
  if (!ideas || !folder) {
    if (output) { output.textContent = "Feature ideas and a project folder are required."; output.className = "status-box warn"; }
    return;
  }
  if (btn) btn.disabled = true;
  if (output) { output.textContent = "Expanding scope..."; output.className = "status-box"; }
  try {
    const bodyObj = {target_path: folder, ideas: ideas};
    if (force) bodyObj.force_override = true;
    const res = await fetch("/api/architect/expand-scope", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(bodyObj)
    });
    if (res.status === 423) {
      showWriteGuardModal("Save blocked: the write guard failed.");
      if (output) { output.textContent = "Blocked by the write guard - nothing was changed."; output.className = "status-box bad"; }
      return;
    }
    const data = await res.json();
    if (data.ok) {
      if (output) { output.textContent = "Scope expanded: " + (data.written || []).join(", "); output.className = "status-box ok"; }
      if (input) input.value = "";
      loadAll();
    } else if (data.scope_blocked) {
      if (output) {
        output.innerHTML = esc(data.warning || "This request goes beyond the project's vision.")
          + '<div class="muted">Leaner alternative: ' + esc(data.lean_alternative || "Stick to the listed v1.0 ship criteria.") + "</div>"
          + '<button class="secondary" onclick="overrideVisionExpand()">Override Vision & Build Anyway</button>';
        output.className = "status-box warn";
      }
    } else {
      if (output) { output.textContent = (data.error || "Expansion failed") + ": " + ((data.errors || []).join("; ")); output.className = "status-box bad"; }
    }
  } catch (err) {
    if (output) { output.textContent = "Expansion request failed: " + err; output.className = "status-box bad"; }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function loadVision() {
  const out = document.getElementById("vision-output");
  const box = document.getElementById("vision-text");
  const target = document.getElementById("compile-target");
  const folder = target ? target.value.trim() : "";
  if (!folder) {
    if (out) { out.textContent = "Choose a project folder first."; out.className = "status-box warn"; }
    return;
  }
  if (out) { out.textContent = "Loading vision..."; out.className = "status-box"; }
  fetch("/api/architect/vision?target_path=" + encodeURIComponent(folder))
    .then(function (res) { return res.json(); })
    .then(function (data) {
      if (data && data.exists && box) {
        box.value = data.content || "";
        if (out) { out.textContent = "Vision loaded."; out.className = "status-box ok"; }
      } else {
        if (box) box.value = "";
        if (out) { out.textContent = "No VISION.md yet - describe the project's core purpose and MVP goal in the chat, or type it here and press Save Vision."; out.className = "status-box"; }
      }
    })
    .catch(function (e) {
      if (out) { out.textContent = "Vision load failed: " + e; out.className = "status-box bad"; }
    });
}

function saveVision() {
  const out = document.getElementById("vision-output");
  const box = document.getElementById("vision-text");
  const target = document.getElementById("compile-target");
  const folder = target ? target.value.trim() : "";
  if (!folder) {
    if (out) { out.textContent = "Choose a project folder first."; out.className = "status-box warn"; }
    return;
  }
  if (out) { out.textContent = "Saving vision..."; out.className = "status-box"; }
  fetch("/api/architect/vision", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({target_path: folder, content: box ? box.value : ""})
  })
    .then(function (res) { return res.json(); })
    .then(function (data) {
      if (data && data.ok) {
        if (out) { out.textContent = "Vision saved to VISION.md."; out.className = "status-box ok"; }
      } else {
        if (out) { out.textContent = (data && data.error) || "The vision could not be saved."; out.className = "status-box bad"; }
      }
    })
    .catch(function (e) {
      if (out) { out.textContent = "Vision save failed: " + e; out.className = "status-box bad"; }
    });
}

function overrideVisionExpand() {
  expandProjectScope(true);
}

async function loadMorningPrompt() {
  try {
    const res = await fetch("/api/morning-prompt");
    const data = await res.json();
    const box = document.getElementById("morning-prompt-box");
    if (box) box.value = data.prompt || "";
  } catch (e) { /* keep the previous prompt */ }
}

async function loadAnalytics() {
  const grid = document.getElementById("analytics-grid");
  if (!grid) return;
  try {
    const res = await fetch("/api/analytics");
    const data = await res.json();
    const entries = Object.entries(data.analytics || {});
    if (!entries.length) {
      grid.innerHTML = '<div class="kpi"><div class="k" data-i18n="no_telemetry">No telemetry yet</div></div>';
      applyLanguage(currentLang);
      return;
    }
    grid.innerHTML = entries.map(function (pair) {
      const tid = pair[0], e = pair[1];
      const temp = (e.peak_gpu_temp_c === null || e.peak_gpu_temp_c === undefined) ? "-" : e.peak_gpu_temp_c + "°C";
      return '<div class="kpi"><div class="k">' + esc(tid) + '</div>' +
        '<div class="v">' + esc(String(e.runs || 0)) + ' run(s)</div>' +
        '<div class="v" style="font-size:0.8rem;">' + esc(String(e.prompt_tokens || 0)) + ' in / ' +
        esc(String(e.completion_tokens || 0)) + ' out tokens · ' + esc(String(e.tokens_per_sec || 0)) + ' tok/s · ' +
        esc(String(e.elapsed_sec || 0)) + 's · peak ' + esc(temp) + '</div></div>';
    }).join("");
  } catch (e) { /* keep the previous grid */ }
}
</script>
</body>
</html>
"""
    out = html.replace("__I18N_CATALOG__",
                       json.dumps(I18N_CATALOG, ensure_ascii=False))
    _INDEX_HTML_CACHE["html"] = out
    return out


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "beard-harness/1.0"

    def log_message(self, format, *args):  # keep test output quiet
        return

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_html(self, status, text):
        body = str(text).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _path(self):
        parsed = urlparse(self.path)
        path = parsed.path or "/"
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/") or "/"
        return parsed, path

    def _read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0:
            return None
        try:
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return None

    def do_GET(self):
        parsed, path = self._path()
        if path in ("/api/architect/chat", "/api/architect/compile",
                    "/api/architect/approve-plan",
                    "/api/architect/queue", "/api/architect/detect-self",
                    "/api/architect/custom-architecture",
                    "/api/architect/expand-scope", "/api/schedule",
                    "/api/queue/reorder", "/api/queue/remove",
                    "/api/shutdown", "/api/merge", "/api/merge/rollback",
                    "/api/visual-qa/run", "/api/visual-qa/stop",
                    "/api/doctor", "/api/models/discover",
                    "/api/models/apply-preset",
                    "/api/architect/adopt",
                    "/api/architect/format-prompt",
                    "/api/architect/handoff",
                    "/api/architect/scan-prompts",
                    "/api/architect/batch-prompts",
                    "/api/checkpoint/restore",
                    "/api/pre-release-audit"):
            self._send_json(405, {
                "error": "method not allowed",
                "method": self.command,
                "path": path,
                "status": 405,
            })
            return
        root = getattr(self.server, "root_dir", Path.cwd())
        if path == "/api/architect/build-feed":
            qs = parse_qs(parsed.query)
            raw_target = (qs.get("target_path") or [""])[0].strip()
            self._send_json(200, architect_build_feed(raw_target or str(root)))
            return
        if path == "/api/health-score":
            qs = parse_qs(parsed.query)
            raw_target = (qs.get("target") or [str(root)])[0]
            import harness
            self._send_json(200,
                            harness.score_project_health(
                                os.path.expanduser(str(raw_target))))
            return
        if path == "/":
            self._send_html(200, index_html())
        elif path == "/api/state":
            try:
                payload = build_state(
                    getattr(self.server, "config", None),
                    root=root,
                    state_file=getattr(self.server, "state_file", None),
                    gpu_runner=getattr(self.server, "gpu_runner", None),
                )
            except Exception as exc:
                self._send_json(500, {"error": str(exc), "status": 500})
                return
            self._send_json(200, payload)
        elif path == "/api/commits":
            raw = parse_qs(parsed.query).get("n", ["20"])[0]
            try:
                n = int(raw)
            except Exception:
                self._send_json(400, {"error": "invalid n", "status": 400})
                return
            if n < 1 or n > MAX_COMMITS:
                self._send_json(400, {"error": "n out of bounds", "status": 400})
                return
            try:
                commits = get_commits(n, cwd=root, runner=getattr(self.server, "git_runner", None))
            except Exception as exc:
                self._send_json(500, {"error": str(exc), "status": 500})
                return
            self._send_json(200, {"commits": commits, "count": len(commits), "n": n})
        elif path == "/api/logs":
            qs = parse_qs(parsed.query)
            name = qs.get("name", [None])[0]
            try:
                n = int(qs.get("lines", ["50"])[0])
            except Exception:
                n = 50
            status, payload = read_log_tail(root, name, n)
            self._send_json(status, payload)
        elif path == "/api/runtime":
            self._send_json(200, config.load_runtime_overlay(root / config.RUNTIME_FILE))
        elif path == "/api/roles":
            cfg = getattr(self.server, "config", None)
            if not isinstance(cfg, dict):
                cfg = _load_config_file()
            self._send_json(200, roles_catalog(cfg))
        elif path == "/api/report":
            report_path = Path(root) / REPORT_FILENAME
            if not report_path.is_file():
                self._send_json(404, {"error": "report not found", "status": 404})
                return
            try:
                text = report_path.read_text(encoding="utf-8", errors="replace")
            except Exception as exc:
                self._send_json(500, {"error": str(exc), "status": 500})
                return
            self._send_html(200, render_markdown(text))
        elif path == "/api/visual-qa/state":
            self._send_json(200, visual_qa.read_state(root))
        elif path == "/api/morning-prompt":
            report_path = Path(root) / REPORT_FILENAME
            prompt = ""
            if report_path.is_file():
                try:
                    prompt = extract_next_step_prompt(
                        report_path.read_text(encoding="utf-8",
                                              errors="replace"))
                except OSError:
                    prompt = ""
            self._send_json(200, {"prompt": prompt})
        elif path == "/api/architect/vision":
            qs = parse_qs(parsed.query)
            target_path = (qs.get("target_path") or [""])[0]
            try:
                result = architect_vision_read(target_path)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
        elif path == "/api/analytics":
            self._send_json(200, {"analytics": read_analytics(root)})
        elif path == "/api/hygiene":
            findings = write_guard.check_repo_hygiene(root)
            self._send_json(200, {
                "ok": not findings,
                "count": len(findings),
                "findings": [{"file": file_, "line": line_no,
                              "kind": kind, "text": text}
                             for file_, line_no, kind, text
                             in findings[:50]],
            })
        elif path == "/api/user-profile":
            # T74 (§24): household communication profile read endpoint.
            qs = parse_qs(parsed.query)
            raw_profile = (qs.get("profile") or ["default"])[0]
            name = _architect_compiler_module.normalize_profile_name(
                raw_profile)
            if name is None:
                self._send_json(400, {"error": "invalid profile name",
                                      "status": 400})
                return
            root = getattr(self.server, "root_dir", Path.cwd())
            profile_file = _architect_compiler_module.user_profile_path(
                root, name)
            content = _architect_compiler_module.load_user_profile(
                root, name)
            self._send_json(200, {"ok": True, "profile": name,
                                  "exists": profile_file.is_file(),
                                  "content": content})
        elif path == "/api/user-preferences":
            # T93 (§43): cross-project user preferences read endpoint.
            root = getattr(self.server, "root_dir", Path.cwd())
            file_name = _preferences_file_name()
            pref_file = _architect_compiler_module.user_preferences_path(
                root, file_name)
            content = _architect_compiler_module.load_user_preferences(
                root, file_name)
            self._send_json(200, {"ok": True,
                                  "exists": pref_file.is_file(),
                                  "content": content})
        else:
            self._send_json(404, {"error": "not found", "path": path, "status": 404})

    def _body_too_large(self):
        """T75 (§25, L-1): Content-Length guard shared by every POST route."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return False
        return length > _MAX_JSON_BODY_BYTES

    def do_POST(self):
        if self._body_too_large():
            self._send_json(413, {"error": "request body too large",
                                  "status": 413})
            self.close_connection = True
            return
        parsed, path = self._path()
        if path == "/api/pre-release-audit":
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "invalid JSON body",
                                      "status": 400})
                return
            target = payload.get("target_path")
            if not isinstance(target, str) or not target.strip():
                self._send_json(400, {"error": "target_path must be a "
                                               "non-empty string",
                                      "status": 400})
                return
            self._send_json(200, architect_pre_release_audit(
                target.strip()))
            return
        if path == "/api/architect/build-feed":
            self._send_json(405, {"error": "method not allowed",
                                  "method": self.command,
                                  "path": path,
                                  "status": 405})
            return
        if path == "/api/runtime":
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if not isinstance(payload, dict) or config.validate_runtime_overlay(payload):
                self._send_json(400, {"error": "invalid runtime overlay", "status": 400})
                return
            try:
                merged = config.write_runtime_overlay(root / config.RUNTIME_FILE, payload)
            except ValueError:
                self._send_json(400, {"error": "invalid runtime overlay", "status": 400})
                return
            self._send_json(200, {"ok": True, "runtime": merged})
            return
        if path == "/api/schedule":
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "cutoff or no_cutoff required",
                                      "status": 400})
                return
            if payload.get("no_cutoff") is True:
                overlay = {"schedule": {"cutoff": None}}
            elif "cutoff" in payload and (isinstance(payload["cutoff"], str)
                                          or payload["cutoff"] is None):
                overlay = {"schedule": {"cutoff": payload["cutoff"]}}
            else:
                self._send_json(400, {"error": "cutoff must be HH:MM or no_cutoff true",
                                      "status": 400})
                return
            try:
                merged = config.write_runtime_overlay(root / config.RUNTIME_FILE, overlay)
            except ValueError:
                self._send_json(400, {"error": "invalid schedule payload", "status": 400})
                return
            self._send_json(200, {"ok": True, "runtime": merged})
            return
        if path == "/api/queue/reorder":
            payload = self._read_json_body()
            order = payload.get("order") if isinstance(payload, dict) else None
            result = reorder_projects(order)
            if not result.get("ok"):
                self._send_json(400, {"error": result.get("error", "invalid order"),
                                      "status": 400})
                return
            if isinstance(payload, dict) and payload.get("run_now"):
                try:
                    spawn_queue_runner()
                except Exception as exc:
                    self._send_json(502, {"error": str(exc), "status": 502})
                    return
            self._send_json(200, {"ok": True, "projects": result["projects"],
                                  "order": result["order"]})
            return
        if path == "/api/queue/remove":
            payload = self._read_json_body()
            target = payload.get("path") if isinstance(payload, dict) else None
            if not isinstance(target, str) or not target.strip():
                self._send_json(400, {"error": "path must be a "
                                      "non-empty string",
                                      "status": 400})
                return
            removed = _remove_queue_project(target.strip())
            remaining = len(_queue_projects_from(
                _load_json_file(QUEUE_FILE, None)))
            self._send_json(200, {"ok": True, "removed": removed,
                                  "projects": remaining})
            return
        if path == "/api/shutdown":
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or payload.get("confirm") is not True):
                self._send_json(400, {"error": "confirm must be true",
                                      "status": 400})
                return
            self._send_json(200, {"ok": True, "stopping": True})
            shutdown_hook(self.server)
            return
        if path == "/api/architect/chat":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list) or not payload.get("messages"):
                self._send_json(400, {"error": "messages list required", "status": 400})
                return
            for m in payload["messages"]:
                if not isinstance(m, dict) or "role" not in m or "content" not in m:
                    self._send_json(400, {"error": "invalid message", "status": 400})
                    return
            role = payload.get("role")
            if role is not None and (not isinstance(role, str)
                                     or role not in config.REQUIRED_ROLES):
                self._send_json(400, {"error": "invalid role", "status": 400})
                return
            target_path = payload.get("target_path")
            # T94 (§44): the live discovered-models picker sends an
            # explicit {url, model} override; omitted keeps the frozen
            # role routing, malformed shapes are a 400 (never a 502).
            model_override = payload.get("model_override")
            if model_override is not None and not (
                    isinstance(model_override, dict)
                    and isinstance(model_override.get("url"), str)
                    and model_override.get("url", "").strip()
                    and isinstance(model_override.get("model"), str)
                    and model_override.get("model", "").strip()):
                self._send_json(400, {"error": "model_override must carry "
                                              "non-empty url and model",
                                      "status": 400})
                return
            extra = ({"model_override": model_override}
                     if model_override is not None else {})
            try:
                reply = _chat_send_with_role(payload["messages"], role,
                                             target_path, **extra)
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            reply_text = reply.get("reply") if isinstance(reply, dict) else reply
            # T80 (§30): the explicit go-ahead auto-build flag. Emitted
            # only when True so the frozen exact-body {"reply": ...} pins
            # stay byte-green; the Studio UI triggers approvePlan()
            # deterministically on data.auto_build === true.
            auto_build = bool(isinstance(target_path, str)
                              and target_path.strip()
                              and isinstance(reply_text, str)
                              and "<spec>" in reply_text
                              and _architect_compiler_module
                              .has_explicit_build_approval(
                                  _last_user_text(payload["messages"])))
            # T85 (§35): the batch prompts/ auto-trigger flag - emitted
            # only when True (same frozen-body discipline as auto_build);
            # the Studio UI queues the full prompts/ batch on
            # data.batch_prompts === true.
            batch_prompts = _chat_batch_prompts_flag(
                payload["messages"], target_path)
            if isinstance(target_path, str) and target_path.strip():
                _architect_compiler_module.save_chat_transcript(
                    target_path.strip(),
                    list(payload["messages"])
                    + [{"role": "assistant", "content": str(reply_text)}])
            if isinstance(reply, dict) and "reply" in reply:
                if auto_build or batch_prompts:
                    reply = dict(reply)
                    if auto_build:
                        reply["auto_build"] = True
                    if batch_prompts:
                        reply["batch_prompts"] = True
                self._send_json(200, reply)
            else:
                body = {"reply": reply}
                if auto_build:
                    body["auto_build"] = True
                if batch_prompts:
                    body["batch_prompts"] = True
                self._send_json(200, body)
            return
        if path == "/api/architect/adopt":
            payload = self._read_json_body()
            target = (payload.get("target_path")
                      if isinstance(payload, dict) else None)
            if not isinstance(target, str) or not target.strip():
                self._send_json(400, {"error": "target_path required",
                                      "status": 400})
                return
            try:
                result = architect_adopt(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/format-prompt":
            payload = self._read_json_body()
            request = (payload.get("request")
                       if isinstance(payload, dict) else None)
            if not isinstance(request, str) or not request.strip():
                self._send_json(400, {"error": "request required",
                                      "status": 400})
                return
            try:
                result = architect_format_prompt(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/handoff":
            payload = self._read_json_body()
            project_path = (payload.get("project_path")
                            if isinstance(payload, dict) else None)
            if not isinstance(project_path, str) or not project_path.strip():
                self._send_json(400, {"error": "project_path required",
                                      "status": 400})
                return
            try:
                result = handoff_compiled_blueprint(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if (isinstance(result, dict)
                    and result.get("queue_verified") is False):
                self._send_json(409, dict(result, ok=False,
                                          error=(result.get("handoff_warning")
                                                 or "The queue handoff failed."),
                                          status=409))
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/compile":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not payload.get("transcript") or not payload.get("target_path"):
                self._send_json(400, {"error": "transcript and target_path required", "status": 400})
                return
            try:
                result = architect_compile(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(result, tuple):
                if len(result) == 4:
                    ok, manifest, errors, written = result
                    out = {"ok": bool(ok), "errors": errors or [], "written": written or []}
                    if manifest is not None:
                        out["manifest"] = manifest
                    self._send_json(200, out)
                elif len(result) == 3:
                    ok, errors, written = result
                    self._send_json(200, {"ok": bool(ok), "errors": errors or [], "written": written or []})
                else:
                    self._send_json(502, {"error": "invalid compile result", "status": 502})
                return
            if isinstance(result, dict):
                self._send_json(200, result)
            else:
                self._send_json(502, {"error": "invalid compile result", "status": 502})
            return
        if path == "/api/architect/approve-plan":
            payload = self._read_json_body()
            try:
                result = architect_approve_plan(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            _approve_target = str(
                payload.get("target_path") or "").strip() \
                if isinstance(payload, dict) else ""
            if _approve_target:
                _architect_compiler_module.save_chat_transcript(
                    _approve_target,
                    _architect_compiler_module.load_chat_transcript(
                        _approve_target)
                    + [{"role": "assistant", "content": _APPROVE_DIVIDER}])
            self._send_json(200, result)
            return
        if path == "/api/architect/publish-blueprints":
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not str(payload.get("target_path") or "").strip()):
                self._send_json(400, {"error": "target_path required",
                                      "status": 400})
                return
            try:
                result = architect_publish_blueprints(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(result, dict):
                self._send_json(200, result)
            else:
                self._send_json(502, {"error": "invalid publish result",
                                      "status": 502})
            return
        if path == "/api/architect/vision":
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not str(payload.get("target_path") or "").strip()
                    or not isinstance(payload.get("content"), str)):
                self._send_json(400, {"error": "target_path and content required",
                                      "status": 400})
                return
            try:
                result = architect_vision_write(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if isinstance(result, dict):
                self._send_json(200, result)
            else:
                self._send_json(502, {"error": "invalid vision result",
                                      "status": 502})
            return
        if path == "/api/architect/expand-scope":
            payload = self._read_json_body()
            ideas = payload.get("ideas") if isinstance(payload, dict) else None
            if ideas is None and isinstance(payload, dict):
                ideas = payload.get("feature_ideas")
            if (not isinstance(payload, dict)
                    or not str(payload.get("target_path") or "").strip()
                    or not str(ideas or "").strip()):
                self._send_json(400, {"error": "target_path and ideas required",
                                      "status": 400})
                return
            try:
                result = architect_expand_scope(payload)
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result if isinstance(result, dict)
                            else {"ok": bool(result)})
            return
        if path == "/api/architect/queue":
            payload = self._read_json_body()
            if not isinstance(payload, dict) or not payload.get("name") or not payload.get("path"):
                self._send_json(400, {"error": "name and path required", "status": 400})
                return
            try:
                result = architect_enqueue(payload)
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if not isinstance(result, dict):
                self._send_json(502, {"error": "invalid queue result", "status": 502})
                return
            if payload.get("run_now"):
                try:
                    spawn_queue_runner()
                except Exception as exc:
                    self._send_json(502, {"error": str(exc), "status": 502})
                    return
            self._send_json(200, result)
            return
        if path == "/api/architect/detect-self":
            payload = self._read_json_body()
            try:
                result = architect_detect_self(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/scan-prompts":
            payload = self._read_json_body()
            try:
                result = architect_scan_prompts(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/batch-prompts":
            payload = self._read_json_body()
            try:
                result = architect_batch_prompts(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/architect/custom-architecture":
            payload = self._read_json_body()
            try:
                result = architect_custom_architecture(payload)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc), "status": 400})
                return
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/merge":
            payload = self._read_json_body()
            pp = payload.get("project_path") if isinstance(payload, dict) else None
            if not isinstance(pp, str) or not pp.strip():
                self._send_json(400, {
                    "error": "project_path required (non-empty string)",
                    "status": 400,
                })
                return
            try:
                result = merge_completed_build(
                    payload, root=getattr(self.server, "root_dir", None))
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if not isinstance(result, dict):
                self._send_json(502, {"error": "invalid merge result", "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/merge/rollback":
            try:
                result = rollback_last_merge(
                    root=getattr(self.server, "root_dir", None))
            except write_guard.WriteGuardError as exc:
                self._send_json(423, {"ok": False,
                                      "write_guard_blocked": True,
                                      "error": str(exc), "status": 423})
                return
            except Exception as exc:
                self._send_json(502, {"error": str(exc), "status": 502})
                return
            if not isinstance(result, dict):
                self._send_json(502, {"error": "invalid rollback result", "status": 502})
                return
            self._send_json(200, result)
            return
        if path == "/api/checkpoint/restore":
            # T88 (§38): one-click pre-run checkpoint restore from the
            # Monitor; 409 carries the plain-English refusal.
            result = restore_checkpoint(
                self._read_json_body(),
                root=getattr(self.server, "root_dir", None))
            if result.get("ok"):
                self._send_json(200, result)
            else:
                self._send_json(409, {"ok": False,
                                      "error": result.get("error",
                                                          "restore failed"),
                                      "status": 409})
            return
        if path == "/api/visual-qa/run":
            self._send_json(200, visual_qa_start(self._read_json_body()))
            return
        if path == "/api/visual-qa/stop":
            self._send_json(200, visual_qa_stop())
            return
        if path == "/api/server/restart":
            seam = _restart_server_fn
            if seam is not None:
                seam()
                self._send_json(200, {"ok": True, "restarting": True})
                return
            if not _restart_target_ok(self.server):
                self._send_json(403, {"ok": False, "restarting": False,
                                      "error": "restart allowed only for the harness server root",
                                      "status": 403})
                return
            _arm_restart_timer()
            self._send_json(200, {"ok": True, "restarting": True})
            return
        if path == "/api/doctor":
            root = getattr(self.server, "root_dir", Path.cwd())
            try:
                report = _doctor_report(root)
            except Exception:
                self._send_json(502, {"error": "doctor failed", "status": 502})
                return
            self._send_json(200, report)
            return
        if path == "/api/models/discover":
            payload = self._read_json_body()
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "invalid payload", "status": 400})
                return
            search_dirs = payload.get("search_dirs")
            if search_dirs is not None and (
                    not isinstance(search_dirs, list)
                    or not all(isinstance(item, str) for item in search_dirs)):
                self._send_json(400, {"error": "search_dirs must be a list of strings",
                                      "status": 400})
                return
            models = config.discover_local_models(search_dirs=search_dirs)
            self._send_json(200, {"ok": True, "models": models})
            return
        if path == "/api/models/apply-preset":
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            preset = payload.get("preset") if isinstance(payload, dict) else None
            if not isinstance(preset, str) or preset not in config.ENGINE_PRESETS:
                self._send_json(400, {"error": "unknown engine preset",
                                      "status": 400})
                return
            cfg_path = root / "harness_config.json"
            try:
                current = json.loads(cfg_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                current = None
            if not isinstance(current, dict):
                current = copy.deepcopy(config.DEFAULT_CONFIG)
            merged = config.apply_engine_preset(preset, cfg=current)
            cfg_path.write_text(json.dumps(merged, indent=2) + "\n",
                                encoding="utf-8")
            self._send_json(200, {"ok": True, "preset": preset,
                                  "roles_mode": merged.get("roles_mode")})
            return
        if path == "/api/user-profile":
            # T74 (§24): household communication profile save endpoint.
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not isinstance(payload.get("content"), str)):
                self._send_json(400, {"error": "content string required",
                                      "status": 400})
                return
            raw_profile = payload.get("profile", "default")
            if not isinstance(raw_profile, str):
                self._send_json(400, {"error": "profile must be a string",
                                      "status": 400})
                return
            name = _architect_compiler_module.normalize_profile_name(
                raw_profile)
            if name is None:
                self._send_json(400, {"error": "invalid profile name",
                                      "status": 400})
                return
            if not _architect_compiler_module.save_user_profile(
                    root, payload["content"], name):
                self._send_json(502, {"error": "profile save failed",
                                      "status": 502})
                return
            self._send_json(200, {"ok": True, "profile": name})
            return
        if path == "/api/user-preferences":
            # T93 (§43): cross-project user preferences save endpoint.
            root = getattr(self.server, "root_dir", Path.cwd())
            payload = self._read_json_body()
            if (not isinstance(payload, dict)
                    or not isinstance(payload.get("content"), str)):
                self._send_json(400, {"error": "content string required",
                                      "status": 400})
                return
            if not _architect_compiler_module.save_user_preferences(
                    root, payload["content"], _preferences_file_name()):
                self._send_json(502, {"error": "preferences save failed",
                                      "status": 502})
                return
            self._send_json(200, {"ok": True})
            return
        self._send_json(405, {
            "error": "method not allowed",
            "method": self.command,
            "path": path,
            "status": 405,
        })

    def _non_get(self):
        _, path = self._path()
        self._send_json(405, {
            "error": "method not allowed",
            "method": self.command,
            "path": path,
            "status": 405,
        })

    do_PUT = _non_get
    do_DELETE = _non_get
    do_PATCH = _non_get
    do_HEAD = _non_get
    do_OPTIONS = _non_get


# ---------------------------------------------------------------------------
# T62: Reload Studio - in-place process restart
# ---------------------------------------------------------------------------
# A self-upgraded beard-harness instance reloads its Python process with one
# click: the route answers 200 first, then a 0.25 s daemon timer replaces the
# process via os.execv so the JSON response flushes cleanly to the browser.
# The root guard refuses to arm the timer for foreign fixture/test servers
# (the frozen loopback probe serves tmp_path roots), and tests inject
# _restart_server_fn to observe the seam without ever exec-ing.

_restart_server_fn = None   # test seam: synchronous callable replaces the timer path
_RESTART_DELAY_SEC = 0.25   # seconds between the 200 response and the exec
_RESTART_TIMER = None       # the armed timer (tests inspect it)
_HARNESS_ROOT = Path(__file__).resolve().parent


def _restart_target_ok(server):
    """True only when this server serves the harness repo root itself."""
    root = getattr(server, "root_dir", None)
    return root is not None and Path(root).resolve() == _HARNESS_ROOT


def _exec_self():
    """Replace the process in-place with the same interpreter + argv."""
    os.execv(sys.executable, [sys.executable, *sys.argv])


def _arm_restart_timer():
    timer = threading.Timer(_RESTART_DELAY_SEC, _exec_self)
    timer.daemon = True
    timer.start()
    # Traced assignment: a bare `global _RESTART_TIMER` statement emits no
    # bytecode and so never fires a trace line event (the T61 coverage gate
    # would count it as an uncovered executable line).
    globals()["_RESTART_TIMER"] = timer
    return timer


# ---------------------------------------------------------------------------
# Server construction / entry points
# ---------------------------------------------------------------------------

def _parse_server_args(args, kwargs):
    """Parse flexible create_server/serve arguments.

    Supports, among others:
      * create_server(cfg, host=..., port=..., root=...)
      * create_server(host, port, cfg, root)
      * create_server(cfg, host, port, root)
      * create_server(host=..., port=..., cfg=..., root=...)
      * create_server(cfg)
    """
    kw = dict(kwargs)
    host = kw.pop("host", None)
    port = kw.pop("port", None)
    cfg = kw.pop("cfg", None)
    if cfg is None and "config" in kw:
        cfg = kw.pop("config")
    root = kw.pop("root", None)
    config_path = kw.pop("config_path", None)
    state_file = kw.pop("state_file", None)
    gpu_runner = kw.pop("gpu_runner", None)
    git_runner = kw.pop("git_runner", None)

    pos_host = pos_port = pos_cfg = pos_root = None
    if args:
        if isinstance(args[0], dict):
            mapping = ["cfg", "host", "port", "root"]
            for idx, val in enumerate(args):
                if idx >= len(mapping):
                    break
                field = mapping[idx]
                if field == "cfg":
                    pos_cfg = val
                elif field == "host":
                    if isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    else:
                        pos_host = val
                elif field == "port":
                    if isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    elif isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, dict):
                        pos_cfg = val
                    else:
                        pos_host = val
                elif field == "root":
                    pos_root = val
        else:
            mapping = ["host", "port", "cfg", "root"]
            for idx, val in enumerate(args):
                if idx >= len(mapping):
                    break
                field = mapping[idx]
                if field == "host":
                    if isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    else:
                        pos_host = val
                elif field == "port":
                    if isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    elif isinstance(val, dict):
                        pos_cfg = val
                    elif isinstance(val, Path):
                        pos_root = val
                    else:
                        pos_port = val
                elif field == "cfg":
                    if isinstance(val, dict):
                        pos_cfg = val
                    elif isinstance(val, Path):
                        pos_root = val
                    elif isinstance(val, int) and not isinstance(val, bool):
                        pos_port = val
                    else:
                        pos_host = val
                elif field == "root":
                    pos_root = val
    if host is None:
        host = pos_host
    if port is None:
        port = pos_port
    if cfg is None:
        cfg = pos_cfg
    if root is None:
        root = pos_root
    return {
        "host": host,
        "port": port,
        "cfg": cfg,
        "root": root,
        "config_path": config_path,
        "state_file": state_file,
        "gpu_runner": gpu_runner,
        "git_runner": git_runner,
    }


def validate_bind_host(host, allow_non_loopback=False):
    """T75 (§25, M-5): the dashboard binds loopback-only unless the config
    explicitly opts in. Returns None when binding is allowed, else the
    plain-English refusal reason."""
    if host in LOOPBACK_HOSTS or allow_non_loopback:
        return None
    return (f"dashboard host {host!r} is not loopback; set "
            "dashboard.allow_non_loopback=true to opt in explicitly")


def _remove_queue_project(path_str):
    """T81 (§31): remove one queued project by path via the compiler seam.

    Returns True when an entry was removed, False when the path is not
    queued, the queue file is unreadable, or the compiler module is
    unavailable. Never raises.
    """
    if _architect_compiler_module is None:
        return False
    try:
        return bool(_architect_compiler_module.remove_queue_entry(
            QUEUE_FILE, path_str))
    except Exception:
        return False


def shutdown_hook(server, _timer=threading.Timer):
    """T81 (§31): stop the run, unload the resident model, shut down.

    Writes ``stop_requested`` into the runtime overlay (the queue runner
    halts at the next ticket boundary), stops any resident model server
    via ``server_ctl.stop_active_server`` so VRAM is never orphaned, and
    schedules a clean ``server.shutdown`` after the HTTP response has
    been sent. Module-level seam: tests monkeypatch this (or inject
    ``_timer``) instead of letting a real shutdown end the test runner.
    """
    cfg = getattr(server, "config", None)
    root = Path(getattr(server, "root_dir", None) or Path.cwd())
    try:
        config.write_runtime_overlay(
            root / config.RUNTIME_FILE, {"stop_requested": True})
    except Exception:
        pass
    try:
        server_ctl.stop_active_server(cfg if isinstance(cfg, dict) else {})
    except Exception:
        pass
    _timer(_SHUTDOWN_GRACE_SEC, server.shutdown).start()


def _atexit_cleanup(cfg):
    """T81 (§31): atexit guard - never orphan a resident model server."""
    try:
        server_ctl.stop_active_server(cfg if isinstance(cfg, dict) else {})
    except Exception:
        pass


def create_server(*args, **kwargs):
    """Create (but do not start) a ThreadingHTTPServer bound to host:port.

    Accepts both ``create_server(host, port, cfg=...)`` and the legacy
    ``create_server(cfg, host, port, root)`` / ``create_server(cfg, host=..., port=...)``
    positional forms.
    """
    params = _parse_server_args(args, kwargs)
    host = params["host"]
    port = params["port"]
    cfg = params["cfg"]
    root = params["root"]
    config_path = params["config_path"]
    state_file = params["state_file"]
    gpu_runner = params["gpu_runner"]
    git_runner = params["git_runner"]
    if cfg is not None and not isinstance(cfg, dict):
        if isinstance(cfg, int) and port is None:
            port = cfg
        cfg = None
    if cfg is None:
        cfg = _load_config_file(config_path or "harness_config.json")
    if not isinstance(cfg, dict):
        cfg = _default_config()
    dashboard_cfg = cfg.get("dashboard") if isinstance(cfg.get("dashboard"), dict) else {}
    if host is None:
        host = dashboard_cfg.get("host") or DEFAULT_HOST
    if port is None:
        port = dashboard_cfg.get("port", DEFAULT_PORT)
    host_err = validate_bind_host(
        host, bool(dashboard_cfg.get("allow_non_loopback")))
    if host_err:
        raise ValueError(host_err)
    root_path = Path(root) if root else Path.cwd()
    resolved_state = _resolve_state_file(cfg, root_path, state_file)
    atexit.register(_atexit_cleanup, cfg)
    server = ThreadingHTTPServer((host, int(port)), DashboardHandler)
    server.config = cfg
    server.root_dir = root_path
    server.state_file = resolved_state
    server.gpu_runner = gpu_runner
    server.git_runner = git_runner
    server.config_path = config_path
    server.host = host
    server.port = server.server_address[1]
    return server


make_server = create_server
build_server = create_server


def serve(*args, **kwargs):
    """Serve forever; KeyboardInterrupt shuts down cleanly."""
    params = _parse_server_args(args, kwargs)
    server = create_server(
        host=params["host"],
        port=params["port"],
        cfg=params["cfg"],
        root=params["root"],
        config_path=params["config_path"],
        state_file=params["state_file"],
        gpu_runner=params["gpu_runner"],
        git_runner=params["git_runner"],
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server


run_server = serve
run_dashboard = serve


def main(argv=None):
    parser = argparse.ArgumentParser(description="beard-harness dashboard")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--root", default=None)
    parser.add_argument("--config", default=None)
    args = parser.parse_args(argv)
    serve(host=args.host, port=args.port, root=args.root, config_path=args.config)
    return 0


if __name__ == "__main__":
    main()
