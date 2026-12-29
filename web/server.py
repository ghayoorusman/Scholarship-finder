"""
Scholarship Finder Web Dashboard Server.

Zero external web dependencies — uses Python's built-in ThreadingHTTPServer,
plus a background daemon thread for weekly automatic runs.

Run with:
    python -m web.server
"""
import argparse
import base64
import datetime
import json
import mimetypes
import os
import re
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()

from agent.config import SOURCES
from agent.filter import filter_candidates_detailed
from agent.notify import send_notification
from agent.search import run_searches
from web import store

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class AgentRunner:
    """Manages a single background opportunity-finding run with live progress."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread = None
        self._state = {
            "status": "idle",  # idle | running | completed | cancelled | error
            "phase": "idle",
            "current": 0,
            "total": 0,
            "student_index": 0,
            "student_total": 0,
            "current_student": None,
            "message": "Ready to run.",
            "trigger": None,
            "started_at": None,
            "finished_at": None,
            "last_run_id": None,
            "error": None,
            "logs": [],
        }

    def _log(self, text):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {text}"
        with self._lock:
            self._state["logs"].append(line)
            if len(self._state["logs"]) > 150:
                self._state["logs"] = self._state["logs"][-150:]
        print(line, flush=True)

    def _update(self, **kwargs):
        with self._lock:
            self._state.update(kwargs)

    def is_running(self):
        with self._lock:
            return self._state["status"] == "running"

    def get_status(self):
        with self._lock:
            data = dict(self._state)
            data["logs"] = list(self._state["logs"])
            return data

    def stop(self):
        with self._lock:
            if self._state["status"] != "running":
                return False
            self._cancel_event.set()
            self._state["message"] = "Cancelling run after current step..."
        self._log("Stop requested by user.")
        return True

    def start_run(self, student_ids=None, send_email=True, trigger="manual"):
        with self._lock:
            if self._state["status"] == "running":
                return False, "A run is already in progress."

            all_students = store.list_students()
            if student_ids:
                id_set = set(student_ids)
                targets = [s for s in all_students if s.get("id") in id_set]
            else:
                targets = [s for s in all_students if s.get("active", True)]

            if not targets:
                return False, "No active students selected. Add or enable at least one student first."

            self._cancel_event = threading.Event()
            run_id = uuid.uuid4().hex[:10]
            now_iso = datetime.datetime.now().isoformat(timespec="seconds")
            self._state = {
                "status": "running",
                "phase": "starting",
                "current": 0,
                "total": len(SOURCES),
                "student_index": 0,
                "student_total": len(targets),
                "current_student": None,
                "message": f"Starting {trigger} run for {len(targets)} student(s)...",
                "trigger": trigger,
                "started_at": now_iso,
                "finished_at": None,
                "last_run_id": run_id,
                "error": None,
                "logs": [],
            }

            self._thread = threading.Thread(
                target=self._execute,
                args=(run_id, targets, send_email, trigger, now_iso),
                daemon=True,
            )
            self._thread.start()
            return True, run_id

    def _strip_raw(self, opp):
        clean = {k: v for k, v in opp.items() if k != "raw_text"}
        return clean

    def _execute(self, run_id, targets, send_email, trigger, started_at):
        try:
            self._log(f"Started {trigger} run ({run_id}) for {len(targets)} student(s). Send email: {send_email}")
            self._log(f"Step 1/2: Fetching {len(SOURCES)} configured sources (shared across all students)...")

            def on_search_progress(info):
                self._update(
                    phase="search",
                    current=info.get("current", 0),
                    total=info.get("total", 0),
                    message=info.get("message", "Searching..."),
                )
                self._log(info.get("message", ""))

            candidates = run_searches(
                SOURCES,
                progress_cb=on_search_progress,
                cancel_event=self._cancel_event,
            )

            if self._cancel_event.is_set():
                self._finish_cancelled(run_id, started_at, trigger, send_email, len(candidates), [])
                return

            self._log(f"Scraping complete: found {len(candidates)} unique candidate pages.")

            student_results = []
            for s_idx, student in enumerate(targets, 1):
                if self._cancel_event.is_set():
                    break

                s_name = student.get("name", "Student")
                s_id = student.get("id")
                s_email = (student.get("email") or "").strip()

                self._update(
                    phase="filter",
                    student_index=s_idx,
                    student_total=len(targets),
                    current_student=s_name,
                    current=0,
                    total=len(candidates),
                    message=f"Evaluating opportunities for {s_name} ({s_idx}/{len(targets)})...",
                )
                self._log(f"Step 2/2 [{s_idx}/{len(targets)}]: Evaluating {len(candidates)} candidates for {s_name}...")

                profile_text = store.build_student_profile(student)

                def on_filter_progress(info, _s_name=s_name):
                    self._update(
                        phase="filter",
                        current=info.get("current", 0),
                        total=info.get("total", 0),
                        message=info.get("message", f"Evaluating for {_s_name}..."),
                    )

                passed, rejected = filter_candidates_detailed(
                    candidates,
                    profile=profile_text,
                    progress_cb=on_filter_progress,
                    cancel_event=self._cancel_event,
                    student_label=s_name,
                )

                if self._cancel_event.is_set():
                    break

                new_opps, already_seen_count = store.filter_new_for_student(s_id, passed)
                new_urls = {store.normalize_url(o.get("url", "")) for o in new_opps}

                saved_opps = []
                for opp in passed:
                    clean = self._strip_raw(opp)
                    clean["is_new"] = store.normalize_url(opp.get("url", "")) in new_urls
                    saved_opps.append(clean)

                email_status = "skipped"
                email_sent = False
                if send_email:
                    if not new_opps:
                        email_status = "no_new_items"
                    elif not s_email:
                        email_status = "no_email"
                        self._log(f"  No email address configured for {s_name}; skipping email.")
                    else:
                        self._update(phase="notify", message=f"Sending email digest to {s_email}...")
                        self._log(f"  Sending {len(new_opps)} new opportunities to {s_email}...")
                        email_sent = bool(send_notification(new_opps, to_email=s_email, student_name=s_name))
                        email_status = "sent" if email_sent else "failed"
                        self._log(f"  Email delivery status for {s_name}: {email_status}")

                student_results.append({
                    "student_id": s_id,
                    "student_name": s_name,
                    "student_email": s_email,
                    "passed_count": len(passed),
                    "new_count": len(new_opps),
                    "already_seen_count": already_seen_count,
                    "rejected_count": len(rejected),
                    "email_sent": email_sent,
                    "email_status": email_status,
                    "opportunities": saved_opps,
                    "rejected": rejected,
                })
                self._log(
                    f"  Done for {s_name}: {len(passed)} eligible ({len(new_opps)} new, {already_seen_count} seen, {len(rejected)} rejected)."
                )

            if self._cancel_event.is_set():
                self._finish_cancelled(run_id, started_at, trigger, send_email, len(candidates), student_results)
                return

            finished_at = datetime.datetime.now().isoformat(timespec="seconds")
            record = {
                "id": run_id,
                "trigger": trigger,
                "status": "completed",
                "started_at": started_at,
                "finished_at": finished_at,
                "scraped_count": len(candidates),
                "send_email": send_email,
                "student_results": student_results,
            }
            store.save_run_result(record)
            self._update(
                status="completed",
                phase="done",
                finished_at=finished_at,
                current_student=None,
                message=f"Completed! Checked {len(targets)} student(s) against {len(candidates)} pages.",
            )
            self._log(f"Run {run_id} completed successfully.")

        except Exception as exc:
            tb = traceback.format_exc()
            finished_at = datetime.datetime.now().isoformat(timespec="seconds")
            self._log(f"ERROR: {exc}")
            print(tb, flush=True)
            self._update(
                status="error",
                phase="error",
                finished_at=finished_at,
                error=str(exc),
                message=f"Run failed: {exc}",
            )

    def _finish_cancelled(self, run_id, started_at, trigger, send_email, scraped_count, student_results):
        finished_at = datetime.datetime.now().isoformat(timespec="seconds")
        record = {
            "id": run_id,
            "trigger": trigger,
            "status": "cancelled",
            "started_at": started_at,
            "finished_at": finished_at,
            "scraped_count": scraped_count,
            "send_email": send_email,
            "student_results": student_results,
        }
        store.save_run_result(record)
        self._update(
            status="cancelled",
            phase="cancelled",
            finished_at=finished_at,
            current_student=None,
            message="Run cancelled by user.",
        )
        self._log(f"Run {run_id} was cancelled.")


class WeeklyScheduler(threading.Thread):
    """Checks every 20 seconds if a scheduled weekly run is due."""

    def __init__(self, runner):
        super().__init__(daemon=True)
        self.runner = runner
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        while not self._stop_event.is_set():
            try:
                sched = store.get_schedule()
                if sched.get("enabled") and sched.get("next_run_at") and not self.runner.is_running():
                    next_dt = datetime.datetime.fromisoformat(sched["next_run_at"])
                    now = datetime.datetime.now()
                    if now >= next_dt:
                        student_ids = sched.get("student_ids") or None
                        send_email = bool(sched.get("send_email", True))
                        started, _ = self.runner.start_run(
                            student_ids=student_ids,
                            send_email=send_email,
                            trigger="scheduled",
                        )
                        if started:
                            store.update_schedule({
                                "last_run_at": now.isoformat(timespec="seconds"),
                            })
            except Exception as exc:
                print(f"[Scheduler] Error: {exc}", flush=True)
            self._stop_event.wait(20)


RUNNER = AgentRunner()
SCHEDULER = WeeklyScheduler(RUNNER)

SAMPLE_CSV = """name,email,nationality,university,degree_level,semester,major,interests,seeking,notes
Ayesha Khan,ayesha@example.com,Pakistani,FAST-NUCES Islamabad,Undergraduate,5th semester,Computer Science,"AI/ML, NLP, Computer Vision","Research internships, SWE internships, funded summer programs","Interested in LLM safety and applied ML projects"
Bilal Ahmed,bilal@example.com,Pakistani,NUST,Undergraduate,7th semester,Software Engineering,"Backend, Cloud, Cybersecurity, Open Source","SWE internships, open-source programs, remote internships","Strong in Python, Docker, and distributed systems"
"""


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress noisy per-poll GET logs
        if "/api/run/status" in (args[0] if args else ""):
            return
        print(f"[HTTP] {format % args}", flush=True)

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, text, content_type="text/plain; charset=utf-8", status=200, extra_headers=None):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0:
            return {}
        if length > 5 * 1024 * 1024:
            raise ValueError("Payload too large (max 5 MB).")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, req_path):
        rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
        safe_path = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not safe_path.startswith(os.path.normpath(STATIC_DIR)):
            self._send_json({"error": "Forbidden"}, status=403)
            return
        if not os.path.isfile(safe_path):
            # SPA fallback
            safe_path = os.path.join(STATIC_DIR, "index.html")
            if not os.path.isfile(safe_path):
                self._send_json({"error": "Not found"}, status=404)
                return
        mime, _ = mimetypes.guess_type(safe_path)
        with open(safe_path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8" if (mime or "").startswith(("text/", "application/javascript", "application/json")) else (mime or "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path

        if path == "/api/students":
            students = store.list_students()
            seen_counts = store.get_seen_counts()
            for s in students:
                s["seen_count"] = seen_counts.get(s["id"], 0)
            return self._send_json({"students": students})

        if path == "/api/students/template":
            return self._send_text(
                SAMPLE_CSV,
                content_type="text/csv; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="students_template.csv"'},
            )

        if path == "/api/run/status":
            return self._send_json(RUNNER.get_status())

        if path == "/api/results":
            return self._send_json({"runs": store.list_results()})

        if path == "/api/schedule":
            return self._send_json(store.get_schedule())

        if path == "/api/settings":
            email_method = (os.getenv("EMAIL_METHOD", "") or "brevo").strip().lower()
            email_ready = False
            if email_method == "smtp":
                email_ready = bool(os.getenv("EMAIL_ADDRESS") and os.getenv("EMAIL_PASSWORD"))
            elif email_method == "resend":
                email_ready = bool(os.getenv("RESEND_API_KEY"))
            else:
                email_ready = bool(os.getenv("BREVO_API_KEY"))
            return self._send_json({
                "gemini_configured": bool(os.getenv("GEMINI_API_KEY")),
                "serper_configured": bool(os.getenv("SERPER_API_KEY")),
                "email_method": email_method,
                "email_configured": email_ready,
                "sender_email": os.getenv("EMAIL_ADDRESS", ""),
                "source_count": len(SOURCES),
                "fixed_source_count": sum(1 for s in SOURCES if s.get("type") == "fixed_page"),
                "search_source_count": sum(1 for s in SOURCES if s.get("type") == "search_query"),
            })

        return self._serve_static(path)

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
        except Exception as exc:
            return self._send_json({"error": str(exc)}, status=400)

        if path == "/api/students":
            try:
                student = store.add_student(body)
                return self._send_json({"student": student}, status=201)
            except Exception as exc:
                return self._send_json({"error": str(exc)}, status=400)

        if path == "/api/students/upload":
            try:
                filename = body.get("filename", "students.csv")
                replace = bool(body.get("replace", False))
                if body.get("content_base64"):
                    content_bytes = base64.b64decode(body["content_base64"])
                elif body.get("content_text") is not None:
                    content_bytes = str(body["content_text"]).encode("utf-8")
                else:
                    return self._send_json({"error": "Missing file content."}, status=400)
                result = store.import_students_from_bytes(filename, content_bytes, replace=replace)
                return self._send_json(result)
            except Exception as exc:
                return self._send_json({"error": str(exc)}, status=400)

        m = re.fullmatch(r"/api/students/([^/]+)/reset-seen", path)
        if m:
            store.reset_seen_for_student(m.group(1))
            return self._send_json({"ok": True})

        if path == "/api/run":
            student_ids = body.get("student_ids")
            send_email = bool(body.get("send_email", True))
            ok, info = RUNNER.start_run(student_ids=student_ids, send_email=send_email, trigger="manual")
            if not ok:
                return self._send_json({"error": info}, status=409)
            return self._send_json({"ok": True, "run_id": info}, status=202)

        if path == "/api/run/stop":
            stopped = RUNNER.stop()
            return self._send_json({"ok": stopped})

        return self._send_json({"error": "Not found"}, status=404)

    def do_PUT(self):
        path = urlparse(self.path).path
        try:
            body = self._read_json_body()
        except Exception as exc:
            return self._send_json({"error": str(exc)}, status=400)

        m = re.fullmatch(r"/api/students/([^/]+)", path)
        if m:
            try:
                updated = store.update_student(m.group(1), body)
                if not updated:
                    return self._send_json({"error": "Student not found."}, status=404)
                return self._send_json({"student": updated})
            except Exception as exc:
                return self._send_json({"error": str(exc)}, status=400)

        if path == "/api/schedule":
            try:
                sched = store.update_schedule(body)
                return self._send_json(sched)
            except Exception as exc:
                return self._send_json({"error": str(exc)}, status=400)

        return self._send_json({"error": "Not found"}, status=404)

    def do_DELETE(self):
        path = urlparse(self.path).path
        m = re.fullmatch(r"/api/students/([^/]+)", path)
        if m:
            deleted = store.delete_student(m.group(1))
            if not deleted:
                return self._send_json({"error": "Student not found."}, status=404)
            return self._send_json({"ok": True})

        return self._send_json({"error": "Not found"}, status=404)


def main():
    parser = argparse.ArgumentParser(description="Scholarship Finder Web Dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    # Ensure initial seed files exist
    store.list_students()
    store.get_schedule()

    SCHEDULER.start()
    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"Scholarship Finder Dashboard running at http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...", flush=True)
    finally:
        SCHEDULER.stop()
        server.server_close()


if __name__ == "__main__":
    main()
