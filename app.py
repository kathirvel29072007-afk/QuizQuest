import getpass
import os
from datetime import datetime, timedelta, timezone
from functools import wraps

import psycopg
from dotenv import load_dotenv
from flask import Flask, jsonify, request, session, render_template, redirect
from psycopg import errors
from psycopg.rows import dict_row
from werkzeug.security import check_password_hash, generate_password_hash

# Load local environment variables before reading configuration.
load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL", "dbname=quizquest_db")
SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY is missing. Add it to your local .env file.")

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)


@app.get("/")
def home():
    if session.get("user_id"):
        if session.get("role") == "admin":
            return redirect("/admin")
        return redirect("/student")
    return render_template("login.html")


# ---------- Database and response helpers ----------

def get_db():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def error(message, status):
    return jsonify(error=message), status


def clean(row):
    return {
        key: value.isoformat() if isinstance(value, datetime) else value
        for key, value in row.items()
    }


def parse_time(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A valid timezone-aware time is required")
    try:
        result = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Invalid time format. Use ISO format with a timezone.") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Time must include a timezone, e.g. 2026-12-20T10:00:00+05:30")
    return result


def get_json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object")
    return data


def quiz_status(quiz, now):
    if now < quiz["start_time"]:
        return "upcoming"
    if now > quiz["end_time"]:
        return "closed"
    return "open"


def attempt_deadline(attempt, quiz):
    duration_end = attempt["started_at"] + timedelta(minutes=quiz["duration_minutes"])
    return min(duration_end, quiz["end_time"])


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return error("Please log in first", 401)
        return view(*args, **kwargs)
    return wrapper


def role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                return error("Please log in first", 401)
            if session.get("role") != role:
                return error(f"{role.capitalize()}s only", 403)
            return view(*args, **kwargs)
        return wrapper
    return decorator


def check_question(data):
    if not isinstance(data, dict):
        raise ValueError("Question data must be a JSON object")
    values = {}
    for field in ("question_text", "option_a", "option_b", "option_c", "option_d"):
        value = data.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} is required")
        values[field] = value.strip()

    correct = str(data.get("correct_option") or "").strip().lower()
    if correct not in ("a", "b", "c", "d"):
        raise ValueError("correct_option must be a, b, c or d")
    values["correct_option"] = correct

    try:
        points = int(data.get("points", 1))
    except (TypeError, ValueError) as exc:
        raise ValueError("points must be a whole number") from exc
    if points < 1:
        raise ValueError("points must be at least 1")
    values["points"] = points
    return values


def validate_complete_answers(raw_answers, questions):
    """Require exactly one valid answer for every current question."""
    if not isinstance(raw_answers, dict):
        raise ValueError("answers must be an object containing every question")
    expected = {str(question["id"]) for question in questions}
    received = set(raw_answers)
    missing = expected - received
    extra = received - expected
    if missing:
        raise ValueError("Every question must have an answer. Missing: " + ", ".join(sorted(missing)))
    if extra:
        raise ValueError("Answers contain question IDs that are not in this quiz: " + ", ".join(sorted(extra)))

    cleaned = {}
    for question_id, choice in raw_answers.items():
        choice = str(choice).strip().lower()
        if choice not in ("a", "b", "c", "d"):
            raise ValueError("Answers must be a, b, c or d")
        cleaned[question_id] = choice
    return cleaned


def score_answers(questions, answers):
    return sum(
        question["points"]
        for question in questions
        if answers.get(str(question["id"])) == question["correct_option"]
    )


def quiz_has_started(cur, quiz_id):
    cur.execute(
        "SELECT EXISTS (SELECT 1 FROM attempts WHERE quiz_id = %s) AS started",
        (quiz_id,),
    )
    return cur.fetchone()["started"]


def save_complete_answers(cur, attempt_id, questions, answers):
    cur.execute("DELETE FROM answers WHERE attempt_id = %s", (attempt_id,))
    for question in questions:
        question_id = str(question["id"])
        cur.execute(
            "INSERT INTO answers (attempt_id, question_id, chosen_option) VALUES (%s, %s, %s)",
            (attempt_id, question["id"], answers[question_id]),
        )


def auto_submit_saved_answers(cur, attempt, quiz, questions, submitted_at):
    """Finalize an expired attempt using answers already saved by autosave."""
    cur.execute(
        "SELECT question_id, chosen_option FROM answers WHERE attempt_id = %s",
        (attempt["id"],),
    )
    saved = {str(row["question_id"]): row["chosen_option"] for row in cur.fetchall()}
    score = score_answers(questions, saved)
    cur.execute(
        "UPDATE attempts SET submitted_at = %s, score = %s, auto_submitted = TRUE "
        "WHERE id = %s AND submitted_at IS NULL",
        (submitted_at, score, attempt["id"]),
    )
    return score, saved


# ---------- Authentication ----------

@app.post("/login")
def login():
    try:
        data = get_json()
    except ValueError as exc:
        return error(str(exc), 400)

    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not isinstance(password, str):
        return error("username and password are required", 400)

    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE username = %s", (username.strip(),))
        user = cur.fetchone()

    if user is None or not check_password_hash(user["password_hash"], password):
        return error("Wrong username or password", 401)

    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["role"] = user["role"]
    return jsonify(id=user["id"], username=user["username"], role=user["role"])


@app.post("/logout")
def logout():
    session.clear()
    return jsonify(message="Logged out")


@app.get("/me")
@login_required
def me():
    return jsonify(id=session["user_id"], role=session["role"])


@app.get("/admin")
@role_required("admin")
def admin_page():
    return render_template("admin.html")


@app.get("/student")
@role_required("student")
def student_page():
    return render_template("student.html")

@app.get("/quiz/<int:quiz_id>")
@role_required("student")
def quiz_page(quiz_id):
    return render_template("quiz.html")


# ---------- Quizzes visible to logged-in users ----------

@app.get("/quizzes")
@login_required
def list_quizzes():
    now = datetime.now(timezone.utc)
    with get_db() as conn, conn.cursor() as cur:
        if session.get("role") == "admin":
            cur.execute("SELECT * FROM quizzes ORDER BY start_time")
        else:
            cur.execute(
                "SELECT * FROM quizzes WHERE is_published = TRUE ORDER BY start_time"
            )
        quizzes = cur.fetchall()

    result = []
    for quiz in quizzes:
        item = clean(quiz)
        item["status"] = quiz_status(quiz, now)
        result.append(item)
    return jsonify(result)


# ---------- Student: start, autosave, submit ----------

@app.post("/quizzes/<int:quiz_id>/start")
@role_required("student")
def start_quiz(quiz_id):
    now = datetime.now(timezone.utc)
    try:
        with get_db() as conn, conn.cursor() as cur:
            # Lock the quiz while checking publication and creating the unique attempt.
            cur.execute("SELECT * FROM quizzes WHERE id = %s FOR SHARE", (quiz_id,))
            quiz = cur.fetchone()
            if quiz is None:
                return error("Quiz not found", 404)
            if not quiz["is_published"]:
                return error("This quiz is not published", 403)
            if quiz_status(quiz, now) != "open":
                return error(f"This quiz is {quiz_status(quiz, now)}", 400)

            cur.execute(
                "SELECT * FROM attempts WHERE quiz_id = %s AND user_id = %s FOR UPDATE",
                (quiz_id, session["user_id"]),
            )
            attempt = cur.fetchone()

            if attempt is None:
                cur.execute(
                    "INSERT INTO attempts (quiz_id, user_id, started_at) "
                    "VALUES (%s, %s, %s) RETURNING *",
                    (quiz_id, session["user_id"], now),
                )
                attempt = cur.fetchone()

            if attempt["submitted_at"] is not None:
                return error("You already submitted this quiz", 400)

            deadline = attempt_deadline(attempt, quiz)
            if now >= deadline:
                cur.execute(
                    "SELECT id, correct_option, points FROM questions WHERE quiz_id = %s ORDER BY id",
                    (quiz_id,),
                )
                questions = cur.fetchall()
                score, _ = auto_submit_saved_answers(cur, attempt, quiz, questions, now)
                return jsonify(message="Time is up; attempt was automatically submitted",
                               auto_submitted=True, score=score), 200

            cur.execute(
                "SELECT id, question_text, option_a, option_b, option_c, option_d, points "
                "FROM questions WHERE quiz_id = %s ORDER BY id",
                (quiz_id,),
            )
            questions = cur.fetchall()
            if not questions:
                return error("This quiz has no questions yet", 400)

        return jsonify(
            attempt_id=attempt["id"],
            deadline=deadline.isoformat(),
            seconds_left=max(0, int((deadline - now).total_seconds())),
            questions=questions,
        )
    except errors.UniqueViolation:
        # A concurrent start may have created the unique attempt first.
        with get_db() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM attempts WHERE quiz_id = %s AND user_id = %s",
                (quiz_id, session["user_id"]),
            )
            attempt = cur.fetchone()
            cur.execute("SELECT * FROM quizzes WHERE id = %s", (quiz_id,))
            quiz = cur.fetchone()
            cur.execute(
                "SELECT id, question_text, option_a, option_b, option_c, option_d, points "
                "FROM questions WHERE quiz_id = %s ORDER BY id",
                (quiz_id,),
            )
            questions = cur.fetchall()
        if attempt is None or quiz is None:
            return error("Could not start this quiz. Please try again.", 409)
        if attempt["submitted_at"] is not None:
            return error("You already submitted this quiz", 400)
        deadline = attempt_deadline(attempt, quiz)
        now = datetime.now(timezone.utc)
        if now >= deadline:
            return error("Your time for this quiz has run out", 400)
        return jsonify(
            attempt_id=attempt["id"], deadline=deadline.isoformat(),
            seconds_left=max(0, int((deadline - now).total_seconds())),
            questions=questions,
        )


@app.put("/quizzes/<int:quiz_id>/autosave")
@app.post("/quizzes/<int:quiz_id>/autosave")
@role_required("student")
def autosave_quiz(quiz_id):
    try:
        data = get_json()
        raw_answers = data.get("answers")
        with get_db() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM attempts WHERE quiz_id = %s AND user_id = %s FOR UPDATE",
                (quiz_id, session["user_id"]),
            )
            attempt = cur.fetchone()
            if attempt is None:
                return error("Start the quiz before saving answers", 400)
            if attempt["submitted_at"] is not None:
                return error("This quiz attempt is already submitted", 409)

            cur.execute("SELECT * FROM quizzes WHERE id = %s FOR SHARE", (quiz_id,))
            quiz = cur.fetchone()
            if quiz is None:
                return error("Quiz not found", 404)

            cur.execute(
                "SELECT id, correct_option, points FROM questions WHERE quiz_id = %s ORDER BY id",
                (quiz_id,),
            )
            questions = cur.fetchall()
            now = datetime.now(timezone.utc)
            deadline = attempt_deadline(attempt, quiz)
            if now >= deadline:
                score, saved = auto_submit_saved_answers(cur, attempt, quiz, questions, now)
                return jsonify(
                    message="Time is up; saved answers were automatically submitted",
                    auto_submitted=True, score=score, saved_answers=saved,
                ), 200

            answers = validate_complete_answers(raw_answers, questions)
            save_complete_answers(cur, attempt["id"], questions, answers)

        return jsonify(message="Answers saved", saved=True)
    except ValueError as exc:
        return error(str(exc), 400)


@app.post("/quizzes/<int:quiz_id>/submit")
@role_required("student")
def submit_quiz(quiz_id):
    try:
        data = get_json()
        raw_answers = data.get("answers")
        with get_db() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM attempts WHERE quiz_id = %s AND user_id = %s FOR UPDATE",
                (quiz_id, session["user_id"]),
            )
            attempt = cur.fetchone()
            if attempt is None:
                return error("Start the quiz before submitting", 400)
            if attempt["submitted_at"] is not None:
                return error("You already submitted this quiz", 409)

            cur.execute("SELECT * FROM quizzes WHERE id = %s FOR SHARE", (quiz_id,))
            quiz = cur.fetchone()
            if quiz is None:
                return error("Quiz not found", 404)

            cur.execute(
                "SELECT id, correct_option, points FROM questions WHERE quiz_id = %s ORDER BY id",
                (quiz_id,),
            )
            questions = cur.fetchall()
            now = datetime.now(timezone.utc)
            deadline = attempt_deadline(attempt, quiz)
            if now >= deadline:
                score, _ = auto_submit_saved_answers(cur, attempt, quiz, questions, now)
                return jsonify(message="Time is up; saved answers were automatically submitted",
                               auto_submitted=True, score=score), 200

            answers = validate_complete_answers(raw_answers, questions)
            save_complete_answers(cur, attempt["id"], questions, answers)
            score = score_answers(questions, answers)
            cur.execute(
                "UPDATE attempts SET submitted_at = %s, score = %s, auto_submitted = FALSE "
                "WHERE id = %s",
                (now, score, attempt["id"]),
            )

        total = sum(question["points"] for question in questions)
        return jsonify(score=score, total=total, auto_submitted=False)
    except ValueError as exc:
        return error(str(exc), 400)


# ---------- Admin: quiz management ----------

@app.post("/admin/quizzes")
@role_required("admin")
def create_quiz():
    try:
        data = get_json()
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("title is required")
        start = parse_time(data.get("start_time"))
        end = parse_time(data.get("end_time"))
        duration = int(data.get("duration_minutes", 0))
    except (ValueError, TypeError) as exc:
        return error(str(exc), 400)

    if end <= start:
        return error("end_time must be after start_time", 400)
    if duration < 1:
        return error("duration_minutes must be at least 1", 400)

    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO quizzes (title, start_time, end_time, duration_minutes, created_by) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING *",
            (title.strip(), start, end, duration, session["user_id"]),
        )
        quiz = cur.fetchone()
    return jsonify(clean(quiz)), 201


@app.get("/admin/quizzes/<int:quiz_id>")
@role_required("admin")
def admin_get_quiz(quiz_id):
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM quizzes WHERE id = %s", (quiz_id,))
        quiz = cur.fetchone()
        if quiz is None:
            return error("Quiz not found", 404)
        cur.execute("SELECT * FROM questions WHERE quiz_id = %s ORDER BY id", (quiz_id,))
        questions = cur.fetchall()
    return jsonify(quiz=clean(quiz), questions=[clean(question) for question in questions])


@app.put("/admin/quizzes/<int:quiz_id>")
def update_quiz(quiz_id):
    # Admin-only check is kept explicit because this route is a metadata update.
    if "user_id" not in session:
        return error("Please log in first", 401)
    if session.get("role") != "admin":
        return error("Admins only", 403)
    try:
        data = get_json()
        with get_db() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM quizzes WHERE id = %s FOR UPDATE", (quiz_id,))
            quiz = cur.fetchone()
            if quiz is None:
                return error("Quiz not found", 404)
            title = data.get("title", quiz["title"])
            start = parse_time(data["start_time"]) if "start_time" in data else quiz["start_time"]
            end = parse_time(data["end_time"]) if "end_time" in data else quiz["end_time"]
            duration = int(data.get("duration_minutes", quiz["duration_minutes"]))
            if not isinstance(title, str) or not title.strip():
                raise ValueError("title is required")
            if end <= start:
                raise ValueError("end_time must be after start_time")
            if duration < 1:
                raise ValueError("duration_minutes must be at least 1")
            cur.execute(
                "UPDATE quizzes SET title = %s, start_time = %s, end_time = %s, "
                "duration_minutes = %s WHERE id = %s RETURNING *",
                (title.strip(), start, end, duration, quiz_id),
            )
            updated = cur.fetchone()
        return jsonify(clean(updated))
    except (ValueError, TypeError) as exc:
        return error(str(exc), 400)


@app.post("/admin/quizzes/<int:quiz_id>/publish")
@role_required("admin")
def publish_quiz(quiz_id):
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM quizzes WHERE id = %s FOR UPDATE", (quiz_id,))
        quiz = cur.fetchone()
        if quiz is None:
            return error("Quiz not found", 404)
        if quiz["is_published"]:
            return jsonify(message="Quiz is already published", is_published=True)
        if quiz_has_started(cur, quiz_id):
            return error(
                "Students have already started this quiz, so it cannot be published again. "
                "Keep it unpublished or create a new quiz.",
                409,
            )
        cur.execute("SELECT COUNT(*) AS count FROM questions WHERE quiz_id = %s", (quiz_id,))
        count = cur.fetchone()["count"]
        if count < 1:
            return error("Add at least one question before publishing", 400)
        cur.execute(
            "UPDATE quizzes SET is_published = TRUE WHERE id = %s RETURNING *",
            (quiz_id,),
        )
        updated = cur.fetchone()
    return jsonify(message="Quiz published", quiz=clean(updated))


@app.post("/admin/quizzes/<int:quiz_id>/unpublish")
@role_required("admin")
def unpublish_quiz(quiz_id):
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM quizzes WHERE id = %s FOR UPDATE", (quiz_id,))
        quiz = cur.fetchone()
        if quiz is None:
            return error("Quiz not found", 404)
        cur.execute(
            "UPDATE quizzes SET is_published = FALSE WHERE id = %s RETURNING *",
            (quiz_id,),
        )
        updated = cur.fetchone()
    return jsonify(message="Quiz unpublished", quiz=clean(updated))


@app.post("/admin/quizzes/<int:quiz_id>/questions")
@role_required("admin")
def add_question(quiz_id):
    try:
        question = check_question(get_json())
    except ValueError as exc:
        return error(str(exc), 400)

    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM quizzes WHERE id = %s FOR UPDATE", (quiz_id,))
        quiz = cur.fetchone()
        if quiz is None:
            return error("Quiz not found", 404)
        if quiz["is_published"]:
            return error("Unpublish the quiz before editing its questions", 409)
        if quiz_has_started(cur, quiz_id):
            return error("Questions cannot be changed after a student has started this quiz", 409)
        cur.execute(
            "INSERT INTO questions (quiz_id, question_text, option_a, option_b, option_c, "
            "option_d, correct_option, points) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING *",
            (quiz_id, question["question_text"], question["option_a"], question["option_b"],
             question["option_c"], question["option_d"], question["correct_option"],
             question["points"]),
        )
        created = cur.fetchone()
    return jsonify(clean(created)), 201


@app.put("/admin/questions/<int:question_id>")
@role_required("admin")
def update_question(question_id):
    try:
        data = get_json()
        with get_db() as conn, conn.cursor() as cur:
            cur.execute("SELECT quiz_id FROM questions WHERE id = %s", (question_id,))
            link = cur.fetchone()
            if link is None:
                return error("Question not found", 404)
            cur.execute("SELECT * FROM quizzes WHERE id = %s FOR UPDATE", (link["quiz_id"],))
            quiz = cur.fetchone()
            if quiz is None:
                return error("Quiz not found", 404)
            if quiz["is_published"]:
                return error("Unpublish the quiz before editing its questions", 409)
            if quiz_has_started(cur, link["quiz_id"]):
                return error("Questions cannot be changed after a student has started this quiz", 409)
            cur.execute("SELECT * FROM questions WHERE id = %s FOR UPDATE", (question_id,))
            existing = cur.fetchone()
            if existing is None:
                return error("Question not found", 404)
            merged = {**existing, **data}
            question = check_question(merged)
            cur.execute(
                "UPDATE questions SET question_text = %s, option_a = %s, option_b = %s, "
                "option_c = %s, option_d = %s, correct_option = %s, points = %s "
                "WHERE id = %s RETURNING *",
                (question["question_text"], question["option_a"], question["option_b"],
                 question["option_c"], question["option_d"], question["correct_option"],
                 question["points"], question_id),
            )
            updated = cur.fetchone()
        return jsonify(clean(updated))
    except ValueError as exc:
        return error(str(exc), 400)


@app.delete("/admin/questions/<int:question_id>")
@role_required("admin")
def delete_question(question_id):
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT quiz_id FROM questions WHERE id = %s", (question_id,))
        link = cur.fetchone()
        if link is None:
            return error("Question not found", 404)
        cur.execute("SELECT * FROM quizzes WHERE id = %s FOR UPDATE", (link["quiz_id"],))
        quiz = cur.fetchone()
        if quiz is None:
            return error("Quiz not found", 404)
        if quiz["is_published"]:
            return error("Unpublish the quiz before editing its questions", 409)
        if quiz_has_started(cur, link["quiz_id"]):
            return error("Questions cannot be changed after a student has started this quiz", 409)
        cur.execute("DELETE FROM questions WHERE id = %s", (question_id,))
    return jsonify(message="Question deleted")


@app.get("/admin/quizzes/<int:quiz_id>/results")
@role_required("admin")
def quiz_results(quiz_id):
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM quizzes WHERE id = %s", (quiz_id,))
        if cur.fetchone() is None:
            return error("Quiz not found", 404)
        cur.execute(
            "SELECT u.username, a.score, a.started_at, a.submitted_at, a.auto_submitted "
            "FROM attempts a JOIN users u ON u.id = a.user_id "
            "WHERE a.quiz_id = %s ORDER BY u.username",
            (quiz_id,),
        )
        rows = cur.fetchall()
    return jsonify([clean(row) for row in rows])


# ---------- Admin: student accounts ----------

@app.post("/admin/students")
@role_required("admin")
def create_student():
    try:
        data = get_json()
    except ValueError as exc:
        return error(str(exc), 400)
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not username.strip():
        return error("username is required", 400)
    if not isinstance(password, str) or len(password) < 8:
        return error("password must be at least 8 characters", 400)

    try:
        with get_db() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES (%s, %s, 'student') RETURNING id, username, role, created_at",
                (username.strip(), generate_password_hash(password)),
            )
            student = cur.fetchone()
    except errors.UniqueViolation:
        return error("Username already exists", 409)
    return jsonify(clean(student)), 201


@app.get("/admin/students")
@role_required("admin")
def list_students():
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, username, created_at FROM users "
            "WHERE role = 'student' ORDER BY username"
        )
        students = cur.fetchall()
    return jsonify([clean(student) for student in students])


@app.post("/admin/students/<int:student_id>/reset-password")
@role_required("admin")
def reset_password(student_id):
    try:
        data = get_json()
    except ValueError as exc:
        return error(str(exc), 400)
    password = data.get("password")
    if not isinstance(password, str) or len(password) < 8:
        return error("password must be at least 8 characters", 400)

    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s AND role = 'student'",
            (generate_password_hash(password), student_id),
        )
        if cur.rowcount == 0:
            return error("Student not found", 404)
    return jsonify(message="Password reset")


# ---------- Command-line helpers ----------

@app.cli.command("init-db")
def init_db():
    """Create tables from schema.sql for a brand-new database."""
    path = os.path.join(os.path.dirname(__file__), "schema.sql")
    with open(path, encoding="utf-8") as schema_file:
        sql = schema_file.read()
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(sql)
    print("Tables created or already exist.")


@app.cli.command("create-admin")
def create_admin():
    """Create the first admin account."""
    username = input("Admin username: ").strip()
    password = getpass.getpass("Admin password: ")
    if not username:
        print("Username is required.")
        return
    if len(password) < 8:
        print("Password must be at least 8 characters.")
        return

    try:
        with get_db() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (username, password_hash, role) "
                "VALUES (%s, %s, 'admin') ON CONFLICT (username) DO NOTHING "
                "RETURNING id",
                (username, generate_password_hash(password)),
            )
            created = cur.fetchone()
    except psycopg.Error as exc:
        print(f"Could not create admin: {exc}")
        raise
    if created is None:
        print("That username is already taken.")
    else:
        print("Admin created.")


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true", port=5001)
