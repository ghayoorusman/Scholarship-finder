"""
Persistent JSON storage, student profile builder, CSV/JSON upload parser,
and weekly schedule date calculator.
"""
import csv
import datetime
import hashlib
import io
import json
import os
import threading
import uuid

DATA_DIR = "data"
STUDENTS_FILE = os.path.join(DATA_DIR, "students.json")
SCHEDULE_FILE = os.path.join(DATA_DIR, "schedule.json")
RESULTS_FILE = os.path.join(DATA_DIR, "results.json")
SEEN_FILE = os.path.join(DATA_DIR, "seen_by_student.json")

_LOCK = threading.RLock()

DAYS_OF_WEEK = [
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
]

SCHEDULE_MODES = ["minutes", "hours", "daily", "days", "weekly"]

DEFAULT_SCHEDULE = {
    "enabled": False,
    "mode": "weekly",        # minutes | hours | daily | days | weekly
    "interval": 1,           # used for minutes, hours, days
    "day_of_week": "monday", # used for weekly
    "time": "09:00",         # used for daily, days, weekly
    "send_email": True,
    "student_ids": [],
    "last_run_at": None,
    "next_run_at": None,
}


def _ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


def _read_json(path, default):
    with _LOCK:
        if not os.path.exists(path):
            return default
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default


def _write_json(path, data):
    with _LOCK:
        _ensure_data_dir()
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)


def normalize_url(url):
    return (url or "").strip().rstrip("/")


def hash_url(url):
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()


def _clean_bool(val, default=True):
    if isinstance(val, bool):
        return val
    if val is None or str(val).strip() == "":
        return default
    return str(val).strip().lower() in ("true", "1", "yes", "y", "active")


def sanitize_student(raw, existing_id=None):
    name = str(raw.get("name", "")).strip()
    if not name:
        raise ValueError("Student name is required.")

    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    return {
        "id": existing_id or raw.get("id") or uuid.uuid4().hex[:10],
        "name": name,
        "email": str(raw.get("email", "")).strip(),
        "nationality": str(raw.get("nationality", "")).strip() or "Pakistani",
        "university": str(raw.get("university", "")).strip(),
        "degree_level": str(raw.get("degree_level", "")).strip() or "Undergraduate",
        "semester": str(raw.get("semester", "")).strip() or "5th semester",
        "major": str(raw.get("major", "")).strip() or "Computer Science",
        "interests": str(raw.get("interests", "")).strip()
        or "AI/ML, Deep Learning, NLP, Software Engineering, Research",
        "seeking": str(raw.get("seeking", "")).strip()
        or "Research internships, software engineering internships, summer research programs, fellowships, scholarships, open-source programs",
        "notes": str(raw.get("notes", "")).strip(),
        "active": _clean_bool(raw.get("active", True), default=True),
        "updated_at": now_iso,
    }


def build_student_profile(student):
    """Formats a student dict into the LLM evaluation profile prompt."""
    university = student.get("university") or "Not specified"
    notes_block = f"\n- Additional background: {student['notes']}" if student.get("notes") else ""
    return f"""Candidate Profile:
- Name: {student.get('name', 'Student')}
- Degree & Level: {student.get('degree_level', 'Undergraduate')} in {student.get('major', 'Computer Science')}
- Current Semester / Year: {student.get('semester', 'Not specified')}
- University: {university}
- Nationality: {student.get('nationality', 'Not specified')}
- Primary & Secondary Interests: {student.get('interests', 'Computer Science')}{notes_block}

Seeking Opportunities:
- {student.get('seeking', 'Internships, research programs, fellowships, scholarships')}
- Legitimate, funded, or remote international opportunities useful for this student

Eligibility Requirements (CRITICAL):
The agent must determine whether an opportunity is genuinely open to:
- A {student.get('nationality', 'international')} national
- International students (if the program is abroad)
- {student.get('degree_level', 'Undergraduate')} students at the {student.get('semester', 'current')} stage
- Students majoring in {student.get('major', 'Computer Science')}

It should flag restrictions such as:
- citizenship or residency requirements that exclude this candidate
- enrollment at a specific university that excludes {university}
- wrong degree level (e.g., PhD-only or Master's-only when candidate is Undergraduate)
- work authorization requirements that exclude the candidate
- restricted geographic regions

IMPORTANT:
Primary interests are a preference, NOT a hard requirement.
A strong opportunity in the candidate's broader major/field should still be returned if eligible."""


def _default_seed_student():
    default_email = (os.getenv("NOTIFY_EMAIL") or os.getenv("EMAIL_ADDRESS") or "").strip()
    return sanitize_student({
        "name": "Hamdan (Default Profile)",
        "email": default_email,
        "nationality": "Pakistani",
        "university": "FAST-NUCES, Pakistan",
        "degree_level": "Undergraduate",
        "semester": "5th semester (Fall 2026)",
        "major": "Computer Science",
        "interests": "AI/ML, Deep Learning, NLP, LLMs, Computer Vision, Software Engineering, Research, Data Science, Cybersecurity, Cloud, Systems, Open Source",
        "seeking": "Research internships (highest priority, especially funded), software engineering internships, summer research programs, fellowships, mentorship programs, open-source programs, CS scholarships, remote research opportunities",
        "notes": "Studied ML fundamentals, logistic regression, backpropagation and from-scratch implementations. Building AI/ML and software projects.",
        "active": True,
    }, existing_id="default-1")


# ---------------- Students ----------------

def list_students():
    with _LOCK:
        if not os.path.exists(STUDENTS_FILE):
            seeded = [_default_seed_student()]
            _write_json(STUDENTS_FILE, seeded)
            return seeded
        data = _read_json(STUDENTS_FILE, [])
        return data if isinstance(data, list) else []


def get_student(student_id):
    for s in list_students():
        if s.get("id") == student_id:
            return s
    return None


def add_student(raw):
    with _LOCK:
        students = list_students()
        student = sanitize_student(raw)
        students.append(student)
        _write_json(STUDENTS_FILE, students)
        return student


def update_student(student_id, raw):
    with _LOCK:
        students = list_students()
        for idx, existing in enumerate(students):
            if existing.get("id") == student_id:
                merged = existing.copy()
                merged.update(raw)
                updated = sanitize_student(merged, existing_id=student_id)
                students[idx] = updated
                _write_json(STUDENTS_FILE, students)
                return updated
        return None


def delete_student(student_id):
    with _LOCK:
        students = list_students()
        new_students = [s for s in students if s.get("id") != student_id]
        if len(new_students) == len(students):
            return False
        _write_json(STUDENTS_FILE, new_students)
        return True


def _normalize_key(key):
    return str(key or "").strip().lower().replace("-", "_").replace(" ", "_")


_FIELD_ALIASES = {
    "name": ["name", "full_name", "student_name", "student"],
    "email": ["email", "email_address", "mail"],
    "nationality": ["nationality", "country", "citizenship"],
    "university": ["university", "college", "school", "institution"],
    "degree_level": ["degree_level", "degree", "level", "program_level"],
    "semester": ["semester", "year", "stage", "current_semester"],
    "major": ["major", "field", "department", "discipline"],
    "interests": ["interests", "interest", "topics", "skills"],
    "seeking": ["seeking", "opportunities", "opportunity_types", "goals"],
    "notes": ["notes", "background", "bio", "extra", "summary"],
    "active": ["active", "enabled"],
}


def _map_row(row):
    normalized = {_normalize_key(k): v for k, v in row.items() if k is not None}
    mapped = {}
    for target, aliases in _FIELD_ALIASES.items():
        for alias in aliases:
            if alias in normalized and normalized[alias] is not None:
                mapped[target] = normalized[alias]
                break
    return mapped


def import_students_from_bytes(filename, content_bytes, replace=False):
    """
    Parse a CSV or JSON upload of students and persist them.
    Returns dict with added/updated students and any row errors.
    """
    ext = os.path.splitext(filename or "")[1].lower()
    text = content_bytes.decode("utf-8-sig", errors="replace").strip()
    if not text:
        raise ValueError("Uploaded file is empty.")

    rows = []
    if ext == ".json" or text.startswith("[") or text.startswith("{"):
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            parsed = parsed.get("students") or [parsed]
        if not isinstance(parsed, list):
            raise ValueError("JSON must be a list of student objects.")
        rows = parsed
    else:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise ValueError("CSV file is missing a header row.")
        rows = list(reader)

    if not rows:
        raise ValueError("No student rows found in file.")

    imported = []
    errors = []

    with _LOCK:
        current = [] if replace else list_students()
        by_email = {s.get("email", "").lower(): i for i, s in enumerate(current) if s.get("email")}
        by_name = {s.get("name", "").lower(): i for i, s in enumerate(current)}

        for idx, raw_row in enumerate(rows, 1):
            if not isinstance(raw_row, dict):
                errors.append(f"Row {idx}: invalid record format")
                continue
            mapped = _map_row(raw_row)
            try:
                email_key = str(mapped.get("email", "")).strip().lower()
                name_key = str(mapped.get("name", "")).strip().lower()
                match_idx = None
                if not replace:
                    if email_key and email_key in by_email:
                        match_idx = by_email[email_key]
                    elif name_key and name_key in by_name:
                        match_idx = by_name[name_key]

                if match_idx is not None:
                    merged = current[match_idx].copy()
                    merged.update({k: v for k, v in mapped.items() if str(v).strip() != ""})
                    student = sanitize_student(merged, existing_id=current[match_idx]["id"])
                    current[match_idx] = student
                else:
                    student = sanitize_student(mapped)
                    new_idx = len(current)
                    current.append(student)
                    if student.get("email"):
                        by_email[student["email"].lower()] = new_idx
                    by_name[student["name"].lower()] = new_idx

                imported.append(student)
            except Exception as exc:
                errors.append(f"Row {idx}: {exc}")

        _write_json(STUDENTS_FILE, current)

    return {
        "imported_count": len(imported),
        "students": imported,
        "errors": errors,
        "total_students": len(list_students()),
    }


# ---------------- Per-student Seen Memory ----------------

def filter_new_for_student(student_id, opportunities):
    """Deduplicates opportunities per student by normalized URL and saves new hashes."""
    with _LOCK:
        all_seen = _read_json(SEEN_FILE, {})
        if not isinstance(all_seen, dict):
            all_seen = {}
        seen_set = set(all_seen.get(student_id, []))

        new_opps = []
        already_seen = 0
        for opp in opportunities:
            h = hash_url(opp.get("url", ""))
            if h in seen_set:
                already_seen += 1
            else:
                seen_set.add(h)
                opp_copy = opp.copy()
                opp_copy["is_new"] = True
                new_opps.append(opp_copy)

        all_seen[student_id] = sorted(seen_set)
        _write_json(SEEN_FILE, all_seen)
        return new_opps, already_seen


def reset_seen_for_student(student_id):
    with _LOCK:
        all_seen = _read_json(SEEN_FILE, {})
        if isinstance(all_seen, dict) and student_id in all_seen:
            del all_seen[student_id]
            _write_json(SEEN_FILE, all_seen)
        return True


def get_seen_counts():
    all_seen = _read_json(SEEN_FILE, {})
    if not isinstance(all_seen, dict):
        return {}
    return {sid: len(hashes) for sid, hashes in all_seen.items() if isinstance(hashes, list)}


# ---------------- Results History ----------------

def list_results():
    data = _read_json(RESULTS_FILE, [])
    return data if isinstance(data, list) else []


def save_run_result(record, max_runs=30):
    with _LOCK:
        results = list_results()
        results.insert(0, record)
        results = results[:max_runs]
        _write_json(RESULTS_FILE, results)
        return record


# ---------------- Weekly Schedule ----------------

def _parse_time_hhmm(time_str):
    try:
        hour_s, min_s = str(time_str or "09:00").strip().split(":")
        return max(0, min(23, int(hour_s))), max(0, min(59, int(min_s)))
    except Exception:
        return 9, 0


def compute_next_run(schedule, now=None):
    if not schedule.get("enabled"):
        return None
    now = now or datetime.datetime.now()
    mode = str(schedule.get("mode", "weekly")).strip().lower()
    try:
        interval = max(1, int(schedule.get("interval", 1)))
    except Exception:
        interval = 1

    if mode == "minutes":
        candidate = now + datetime.timedelta(minutes=interval)
        return candidate.replace(microsecond=0).isoformat(timespec="seconds")

    if mode == "hours":
        candidate = now + datetime.timedelta(hours=interval)
        return candidate.replace(microsecond=0).isoformat(timespec="seconds")

    hour, minute = _parse_time_hhmm(schedule.get("time", "09:00"))

    if mode == "daily":
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate += datetime.timedelta(days=1)
        return candidate.isoformat(timespec="seconds")

    if mode == "days":
        candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate <= now:
            candidate += datetime.timedelta(days=interval)
        return candidate.isoformat(timespec="seconds")

    # default: weekly
    day_name = str(schedule.get("day_of_week", "monday")).strip().lower()
    if day_name not in DAYS_OF_WEEK:
        day_name = "monday"
    target_weekday = DAYS_OF_WEEK.index(day_name)
    days_ahead = (target_weekday - now.weekday()) % 7
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0) + datetime.timedelta(days=days_ahead)
    if candidate <= now:
        candidate += datetime.timedelta(days=7)
    return candidate.isoformat(timespec="seconds")


def get_schedule():
    raw = _read_json(SCHEDULE_FILE, DEFAULT_SCHEDULE.copy())
    sched = DEFAULT_SCHEDULE.copy()
    if isinstance(raw, dict):
        sched.update(raw)
    if sched.get("mode") not in SCHEDULE_MODES:
        sched["mode"] = "weekly"
    if sched.get("enabled") and not sched.get("next_run_at"):
        sched["next_run_at"] = compute_next_run(sched)
    return sched


def update_schedule(updates):
    with _LOCK:
        sched = get_schedule()
        if "enabled" in updates:
            sched["enabled"] = bool(updates["enabled"])
        if "mode" in updates:
            mode = str(updates["mode"]).strip().lower()
            if mode not in SCHEDULE_MODES:
                raise ValueError(f"Invalid mode: {mode}. Use one of {', '.join(SCHEDULE_MODES)}.")
            sched["mode"] = mode
        if "interval" in updates:
            interval = int(updates["interval"])
            if interval < 1 or interval > 365:
                raise ValueError("Interval must be between 1 and 365.")
            sched["interval"] = interval
        if "day_of_week" in updates:
            day = str(updates["day_of_week"]).strip().lower()
            if day not in DAYS_OF_WEEK:
                raise ValueError(f"Invalid day_of_week: {day}")
            sched["day_of_week"] = day
        if "time" in updates:
            t = str(updates["time"]).strip()
            parts = t.split(":")
            if len(parts) != 2:
                raise ValueError("Time must be HH:MM (24-hour format).")
            h, m = int(parts[0]), int(parts[1])
            if not (0 <= h <= 23 and 0 <= m <= 59):
                raise ValueError("Time must be between 00:00 and 23:59.")
            sched["time"] = f"{h:02d}:{m:02d}"
        if "send_email" in updates:
            sched["send_email"] = bool(updates["send_email"])
        if "student_ids" in updates and isinstance(updates["student_ids"], list):
            sched["student_ids"] = [str(sid) for sid in updates["student_ids"]]
        if "last_run_at" in updates:
            sched["last_run_at"] = updates["last_run_at"]

        sched["next_run_at"] = compute_next_run(sched) if sched["enabled"] else None
        _write_json(SCHEDULE_FILE, sched)
        return sched
