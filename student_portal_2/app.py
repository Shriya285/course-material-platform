import csv
import io
import os
import secrets
from datetime import datetime
from functools import wraps
from typing import Dict, List, Optional

import certifi
import mysql.connector
from dotenv import load_dotenv
from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, send_from_directory, session, url_for)
from mysql.connector import Error, IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Render sets RENDER=true and serves the site over HTTPS.
app.config["SESSION_COOKIE_SECURE"] = bool(os.environ.get("RENDER"))

MATERIAL_TYPES = {"pdf", "docx", "pptx"}
ASSIGNMENT_TYPES = {"pdf", "docx"}
MAX_GRADE = 10


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def connection_settings():
    settings = {
        "host": os.environ.get("DB_HOST", "localhost"),
        "port": int(os.environ.get("DB_PORT", 3306)),
        "user": os.environ.get("DB_USER", "root"),
        "password": os.environ.get("DB_PASSWORD", ""),
    }
    if os.environ.get("DB_SSL") == "1":  # hosted databases require an encrypted, verified connection
        settings.update(ssl_ca=certifi.where(), ssl_verify_cert=True, ssl_verify_identity=True)
    if os.environ.get("DB_TIMEZONE"):  # e.g. +05:30, so database timestamps match the app's clock
        settings["time_zone"] = os.environ["DB_TIMEZONE"]
    return settings


def get_db_connection():
    return mysql.connector.connect(database=os.environ.get("DB_NAME", "student_portal_db"),
                                   **connection_settings())


def db():
    """One connection per request, closed automatically."""
    if "db" not in g:
        g.db = get_db_connection()
    return g.db


@app.teardown_appcontext
def close_db(_error):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def query(sql, params=()):
    cursor = db().cursor(dictionary=True)
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    finally:
        cursor.close()


def query_one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(*statements):
    """Run (sql, params) pairs in a single transaction."""
    conn = db()
    cursor = conn.cursor()
    try:
        for sql, params in statements:
            cursor.execute(sql, params)
        conn.commit()
    except Error:
        conn.rollback()
        raise
    finally:
        cursor.close()


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
def hash_password(password):
    """Salted and deliberately slow. The result stores the method, salt and hash together."""
    return generate_password_hash(password, method="pbkdf2:sha256")


def authenticate_user(user_id, password):
    user = query_one("SELECT * FROM users WHERE user_id = %s", (user_id,))
    if user and check_password_hash(user["password"], password):
        return user
    return None


@app.before_request
def load_user_and_check_csrf():
    if request.endpoint == "static":
        return
    g.user = None
    if "user_id" in session:
        g.user = query_one("SELECT user_id, role, name, email FROM users WHERE user_id = %s",
                           (session["user_id"],))
    if request.method == "POST":
        token = session.get("csrf_token", "")
        sent = request.form.get("csrf_token", "")
        if not token or not secrets.compare_digest(token.encode(), sent.encode()):
            abort(400, "Your session expired. Go back, refresh the page and try again.")


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


def login_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            if roles and g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def has_allowed_type(filename, allowed):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in allowed


def save_upload(file, folder, prefix):
    """Save an upload without overwriting anything; returns the path stored in the database."""
    os.makedirs(os.path.join(BASE_DIR, folder), exist_ok=True)
    name = secure_filename(file.filename) or "file"
    stem, ext = os.path.splitext(name)
    stem = stem[:80]
    path = f"{folder}/{prefix}_{stem}{ext}"
    if os.path.exists(os.path.join(BASE_DIR, path)):
        path = f"{folder}/{prefix}_{stem}_{secrets.token_hex(3)}{ext}"
    file.save(os.path.join(BASE_DIR, path))
    return path


def remove_upload(path):
    if path:
        try:
            os.remove(os.path.join(BASE_DIR, path))
        except FileNotFoundError:
            pass


def send_upload(path, folder):
    if not path or os.path.dirname(path) != folder:
        abort(404)
    return send_from_directory(os.path.join(BASE_DIR, folder), os.path.basename(path),
                               as_attachment=True)


# ---------------------------------------------------------------------------
# Shared lookups
# ---------------------------------------------------------------------------
def get_all_students():
    return query("SELECT srn, name FROM students JOIN users ON students.srn = users.user_id ORDER BY name")


def get_all_courses():
    return query("SELECT course_id, course_name FROM courses ORDER BY course_name")


def get_all_faculty():
    return query("SELECT user_id, name FROM users WHERE role = 'faculty' ORDER BY name")


def get_faculty_courses(faculty_id):
    return query("""
        SELECT c.course_id, c.course_name
        FROM courses c
        JOIN course_faculty cf ON c.course_id = cf.course_id
        WHERE cf.faculty_id = %s
        ORDER BY c.course_name
    """, (faculty_id,))


def selected(rows, key, arg):
    """The row picked in the ?arg= dropdown, or the first one."""
    wanted = request.values.get(arg)
    return next((r for r in rows if str(r[key]) == wanted), rows[0] if rows else None)


# ---------------------------------------------------------------------------
# Login and navigation
# ---------------------------------------------------------------------------
NAVIGATION = {
    "admin": [
        ("register_user", "Register User"),
        ("manage_users", "Manage Users"),
        ("view_enrollments", "Enrollments"),
        ("enroll_student", "Enroll Students"),
        ("courses_and_faculty", "Courses and Faculty"),
    ],
    "student": [
        ("enrolled_courses", "Courses"),
        ("timetable", "Timetable"),
        ("assignments", "Assignments"),
        ("course_materials", "Course Materials"),
        ("chat", "Chat"),
        ("notifications", "Notifications"),
    ],
    "faculty": [
        ("upload_course_material", "Upload Material"),
        ("upload_assignment", "Upload Assignment"),
        ("view_enrolled_students", "View Students"),
        ("grade_assignments", "Grade Assignments"),
        ("view_all_submissions", "All Submissions"),
        ("chat", "Chat"),
    ],
}


@app.context_processor
def layout_context():
    user = g.get("user")
    unread = 0
    if user and user["role"] == "student":
        unread = query_one("SELECT COUNT(*) AS n FROM notifications WHERE user_id = %s AND is_read = FALSE",
                           (user["user_id"],))["n"]
    return {
        "user": user,
        "navigation": NAVIGATION.get(user["role"], []) if user else [],
        "unread_count": unread,
    }


app.jinja_env.globals["csrf_token"] = csrf_token  # global so imported macros can use it


@app.template_filter("datetime")
def format_datetime(value):
    return value.strftime("%d %b %Y, %I:%M %p") if value else ""


@app.template_filter("grade")
def format_grade(value):
    return "" if value is None else f"{float(value):g}"


@app.route("/")
def index():
    if g.user is None:
        return redirect(url_for("login"))
    return redirect(url_for(NAVIGATION[g.user["role"]][0][0]))


@app.route("/login", methods=["GET", "POST"])
def login():
    role = request.form.get("role", "student")
    if request.method == "POST":
        user = authenticate_user(request.form.get("user_id", "").strip(), request.form.get("password", ""))
        if user and user["role"] == role:
            session.clear()
            session["user_id"] = user["user_id"]
            return redirect(url_for("index"))
        flash("Invalid credentials or role mismatch.", "error")
    return render_template("login.html", role=role)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
def create_user(user_id: str, password: str, role: str, name: str, email: str,
                semester: Optional[int] = None, branch: Optional[str] = None,
                section: Optional[str] = None, courses: Optional[List[Dict[str, str]]] = None):
    statements = [("""
        INSERT INTO users (user_id, password, role, name, email)
        VALUES (%s, %s, %s, %s, %s)
    """, (user_id, hash_password(password), role, name, email))]

    if role == "student":
        statements.append(("""
            INSERT INTO students (srn, semester, branch, section)
            VALUES (%s, %s, %s, %s)
        """, (user_id, semester, branch, section)))
    elif role == "faculty":
        for course in courses or []:
            # A course that already exists is kept; the new faculty is just linked to it.
            statements.append(("""
                INSERT INTO courses (course_id, course_name, faculty_id)
                VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE faculty_id = COALESCE(faculty_id, %s)
            """, (course["course_id"], course["course_name"], user_id, user_id)))
            statements.append(("INSERT INTO course_faculty (course_id, faculty_id) VALUES (%s, %s)",
                               (course["course_id"], user_id)))
    execute(*statements)


@app.route("/admin/register", methods=["GET", "POST"])
@login_required("admin")
def register_user():
    if request.method == "POST":
        form = {key: value.strip() for key, value in request.form.items() if key != "password"}
        password = request.form.get("password", "")
        role = form.get("role")
        semester = branch = section = None
        courses = []
        required = [form.get("name"), form.get("email"), form.get("user_id"), password]
        if role == "student":
            semester = request.form.get("semester", type=int)
            branch, section = form.get("branch"), form.get("section")
            required += [semester and 1 <= semester <= 8, branch, section]
        elif role == "faculty":
            pairs = zip(request.form.getlist("course_id"), request.form.getlist("course_name"))
            unique = {cid.strip(): cname.strip() for cid, cname in pairs if cid.strip() and cname.strip()}
            courses = [{"course_id": cid, "course_name": cname} for cid, cname in unique.items()]

        if role not in NAVIGATION or not all(required):
            flash("Please fill in every required field.", "error")
        else:
            try:
                create_user(form["user_id"], password, role, form["name"], form["email"],
                            semester, branch, section, courses)
                flash(f"{form['name']} registered successfully.", "success")
                return redirect(url_for("register_user"))
            except IntegrityError:
                flash("That User ID or email is already registered.", "error")
            except Error as e:
                flash(f"Error creating user: {e.msg}", "error")
    return render_template("admin/register.html", form=request.form)


@app.route("/admin/users")
@login_required("admin")
def manage_users():
    users = query("SELECT user_id, role, name, email FROM users ORDER BY role, name")
    return render_template("admin/users.html", users=users)


@app.route("/admin/enrollments")
@login_required("admin")
def view_enrollments():
    enrollments = query("""
        SELECT s.srn, u.name AS student_name, c.course_id, c.course_name,
               f.name AS faculty_name, s.semester, s.branch, s.section
        FROM student_courses sc
        JOIN students s ON sc.srn = s.srn
        JOIN users u ON s.srn = u.user_id
        JOIN courses c ON sc.course_id = c.course_id
        LEFT JOIN users f ON sc.faculty_id = f.user_id
        ORDER BY c.course_name, f.name, u.name
    """)
    # One group per course and faculty, since a course can have several faculty.
    groups = {}
    for row in enrollments:
        groups.setdefault((row["course_id"], row["course_name"], row["faculty_name"]), []).append(row)
    return render_template("admin/enrollments.html", groups=groups)


def enroll_in_course(student_id, course_id, faculty_id):
    if query_one("SELECT 1 FROM student_courses WHERE srn = %s AND course_id = %s", (student_id, course_id)):
        flash("Student is already enrolled in this course.", "warning")
    elif not query_one("SELECT 1 FROM course_faculty WHERE course_id = %s AND faculty_id = %s",
                       (course_id, faculty_id)):
        flash("That faculty member does not teach this course.", "error")
    else:
        execute(("INSERT INTO student_courses (srn, course_id, faculty_id) VALUES (%s, %s, %s)",
                 (student_id, course_id, faculty_id)))
        flash("Student enrolled.", "success")


@app.route("/admin/enroll", methods=["GET", "POST"])
@login_required("admin")
def enroll_student():
    if request.method == "POST":
        student_id = request.form.get("student_id")
        course_id = request.form.get("course_id")
        faculty_id = request.form.get("faculty_id")
        if not (student_id and course_id and faculty_id):
            flash("Please select a student, course and faculty.", "error")
        else:
            try:
                enroll_in_course(student_id, course_id, faculty_id)
            except Error as e:
                flash(f"Error enrolling student: {e.msg}", "error")
        return redirect(url_for("enroll_student"))

    course_faculty = {}
    for row in query("""
        SELECT cf.course_id, u.user_id, u.name
        FROM course_faculty cf
        JOIN users u ON cf.faculty_id = u.user_id
        ORDER BY u.name
    """):
        course_faculty.setdefault(row["course_id"], []).append({"id": row["user_id"], "name": row["name"]})
    return render_template("admin/enroll.html", students=get_all_students(),
                           courses=get_all_courses(), course_faculty=course_faculty)


@app.route("/admin/courses", methods=["GET", "POST"])
@login_required("admin")
def courses_and_faculty():
    if request.method == "POST":
        course_id = request.form.get("course_id", "").strip()
        try:
            if request.form.get("action") == "add":
                course_name = request.form.get("course_name", "").strip()
                if course_id and course_name:
                    execute(("INSERT INTO courses (course_id, course_name) VALUES (%s, %s)",
                             (course_id, course_name)))
                    flash(f"Course {course_name} added.", "success")
                else:
                    flash("Please provide both Course ID and Course Name.", "error")
            else:
                faculty_id = request.form.get("faculty_id", "")
                if not query_one("SELECT 1 FROM users WHERE user_id = %s AND role = 'faculty'", (faculty_id,)):
                    flash("Please select a faculty member.", "error")
                else:
                    execute(
                        ("INSERT INTO course_faculty (faculty_id, course_id) VALUES (%s, %s)",
                         (faculty_id, course_id)),
                        ("UPDATE courses SET faculty_id = COALESCE(faculty_id, %s) WHERE course_id = %s",
                         (faculty_id, course_id)),
                    )
                    flash("Faculty assigned to course.", "success")
        except IntegrityError:
            flash("That course ID already exists, or the faculty is already assigned to it.", "error")
        except Error as e:
            flash(f"An error occurred: {e.msg}", "error")
        return redirect(url_for("courses_and_faculty"))

    courses = query("""
        SELECT c.course_id, c.course_name, GROUP_CONCAT(u.name ORDER BY u.name SEPARATOR ', ') AS faculty_names
        FROM courses c
        LEFT JOIN course_faculty cf ON c.course_id = cf.course_id
        LEFT JOIN users u ON cf.faculty_id = u.user_id
        GROUP BY c.course_id, c.course_name
        ORDER BY c.course_name
    """)
    return render_template("admin/courses.html", courses=courses, faculty=get_all_faculty())


# ---------------------------------------------------------------------------
# Student
# ---------------------------------------------------------------------------
@app.route("/student/courses")
@login_required("student")
def enrolled_courses():
    courses = query("""
        SELECT c.course_id, c.course_name, u.name AS faculty_name
        FROM student_courses sc
        JOIN courses c ON sc.course_id = c.course_id
        LEFT JOIN users u ON sc.faculty_id = u.user_id
        WHERE sc.srn = %s
        ORDER BY c.course_name
    """, (g.user["user_id"],))
    return render_template("student/courses.html", courses=courses)


@app.route("/student/timetable")
@login_required("student")
def timetable():
    return render_template("student/timetable.html",
                           calendar_url=os.environ.get("TIMETABLE_CALENDAR_URL"))


@app.route("/student/assignments")
@login_required("student")
def assignments():
    rows = query("""
        SELECT a.assignment_id, a.title, a.description, a.deadline, c.course_name, a.file_path,
               s.submission_id, s.submission_date, s.grade, s.feedback
        FROM assignments a
        JOIN courses c ON a.course_id = c.course_id
        JOIN student_courses sc ON c.course_id = sc.course_id
        LEFT JOIN assignment_submissions s ON a.assignment_id = s.assignment_id AND s.student_id = sc.srn
        WHERE sc.srn = %s
        ORDER BY a.deadline
    """, (g.user["user_id"],))
    return render_template("student/assignments.html", assignments=rows, now=datetime.now())


def get_student_assignment(assignment_id):
    """An assignment, only if the logged-in student is enrolled in its course."""
    row = query_one("""
        SELECT a.assignment_id, a.file_path
        FROM assignments a
        JOIN student_courses sc ON a.course_id = sc.course_id
        WHERE a.assignment_id = %s AND sc.srn = %s
    """, (assignment_id, g.user["user_id"]))
    return row or abort(404)


@app.post("/student/assignments/<int:assignment_id>/submit")
@login_required("student")
def submit_assignment(assignment_id):
    get_student_assignment(assignment_id)
    file = request.files.get("file")
    if not file or not file.filename:
        flash("Choose a file to submit.", "error")
        return redirect(url_for("assignments"))

    file_path = save_upload(file, "submissions", f"{secure_filename(g.user['user_id'])}_{assignment_id}")
    try:
        execute(("""
            INSERT INTO assignment_submissions (assignment_id, student_id, file_path)
            VALUES (%s, %s, %s)
        """, (assignment_id, g.user["user_id"], file_path)))
        flash("Assignment submitted.", "success")
    except IntegrityError:
        remove_upload(file_path)
        flash("You have already submitted this assignment.", "warning")
    except Error as e:
        remove_upload(file_path)
        flash(f"Error submitting assignment: {e.msg}", "error")
    return redirect(url_for("assignments"))


@app.route("/student/materials")
@login_required("student")
def course_materials():
    materials = query("""
        SELECT cm.material_id, cm.title, c.course_name, cm.upload_date
        FROM course_materials cm
        JOIN courses c ON cm.course_id = c.course_id
        JOIN student_courses sc ON c.course_id = sc.course_id
        WHERE sc.srn = %s
        ORDER BY cm.upload_date DESC
    """, (g.user["user_id"],))
    return render_template("student/materials.html", materials=materials)


@app.route("/student/notifications")
@login_required("student")
def notifications():
    rows = query("""
        SELECT notification_id, message, created_at, is_read
        FROM notifications
        WHERE user_id = %s
        ORDER BY created_at DESC, notification_id DESC
    """, (g.user["user_id"],))
    return render_template("student/notifications.html", notifications=rows)


@app.post("/student/notifications/<int:notification_id>/read")
@login_required("student")
def mark_notification_as_read(notification_id):
    execute(("UPDATE notifications SET is_read = TRUE WHERE notification_id = %s AND user_id = %s",
             (notification_id, g.user["user_id"])))
    return redirect(url_for("notifications"))


# ---------------------------------------------------------------------------
# Faculty
# ---------------------------------------------------------------------------
@app.route("/faculty/materials", methods=["GET", "POST"])
@login_required("faculty")
def upload_course_material():
    courses = get_faculty_courses(g.user["user_id"])
    if request.method == "POST":
        course = next((c for c in courses if c["course_id"] == request.form.get("course_id")), None)
        title = request.form.get("title", "").strip()
        file = request.files.get("file")
        if not (course and title and file and file.filename):
            flash("Select a course, enter a title and choose a file.", "error")
        elif not has_allowed_type(file.filename, MATERIAL_TYPES):
            flash("Course materials must be PDF, DOCX or PPTX files.", "error")
        else:
            file_path = save_upload(file, "course_materials", secure_filename(course["course_id"]))
            try:
                execute(("""
                    INSERT INTO course_materials (course_id, title, file_path, upload_date)
                    VALUES (%s, %s, %s, %s)
                """, (course["course_id"], title, file_path, datetime.now())))
                flash("Material uploaded.", "success")
            except Error as e:
                remove_upload(file_path)
                flash(f"Error uploading material: {e.msg}", "error")
        return redirect(url_for("upload_course_material"))

    materials = query("""
        SELECT cm.material_id, cm.title, c.course_name, cm.upload_date
        FROM course_materials cm
        JOIN courses c ON cm.course_id = c.course_id
        JOIN course_faculty cf ON c.course_id = cf.course_id
        WHERE cf.faculty_id = %s
        ORDER BY cm.upload_date DESC
    """, (g.user["user_id"],))
    return render_template("faculty/materials.html", courses=courses, materials=materials)


@app.route("/faculty/assignments", methods=["GET", "POST"])
@login_required("faculty")
def upload_assignment():
    courses = get_faculty_courses(g.user["user_id"])
    if request.method == "POST":
        course = next((c for c in courses if c["course_id"] == request.form.get("course_id")), None)
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        file = request.files.get("file")
        try:
            deadline = datetime.fromisoformat(request.form.get("deadline", ""))
        except ValueError:
            deadline = None

        if not (course and title and description and deadline):
            flash("Select a course and enter a title, description and deadline.", "error")
        elif file and file.filename and not has_allowed_type(file.filename, ASSIGNMENT_TYPES):
            flash("Assignment files must be PDF or DOCX.", "error")
        else:
            file_path = None
            if file and file.filename:
                file_path = save_upload(file, "assignments", secure_filename(course["course_id"]))
            message = (f"New assignment '{title}' has been uploaded for {course['course_name']}. "
                       f"Deadline: {format_datetime(deadline)}")
            try:
                # Assignments belong to the course, so everyone enrolled in it is notified.
                execute(
                    ("""
                        INSERT INTO assignments (course_id, title, description, deadline, file_path)
                        VALUES (%s, %s, %s, %s, %s)
                    """, (course["course_id"], title, description, deadline, file_path)),
                    ("""
                        INSERT INTO notifications (user_id, message)
                        SELECT sc.srn, %s FROM student_courses sc WHERE sc.course_id = %s
                    """, (message, course["course_id"])),
                )
                flash("Assignment uploaded and students notified.", "success")
            except Error as e:
                remove_upload(file_path)
                flash(f"Error uploading assignment: {e.msg}", "error")
        return redirect(url_for("upload_assignment"))

    return render_template("faculty/assignments.html", courses=courses)


def get_course_students(course_id, faculty_id):
    return query("""
        SELECT u.name, s.srn, s.semester, s.branch, s.section
        FROM student_courses sc
        JOIN students s ON sc.srn = s.srn
        JOIN users u ON s.srn = u.user_id
        WHERE sc.course_id = %s AND sc.faculty_id = %s
        ORDER BY u.name
    """, (course_id, faculty_id))


def get_course_assignments(course_id):
    return query("""
        SELECT assignment_id, title, deadline
        FROM assignments
        WHERE course_id = %s
        ORDER BY deadline DESC
    """, (course_id,))


@app.route("/faculty/students")
@login_required("faculty")
def view_enrolled_students():
    courses = get_faculty_courses(g.user["user_id"])
    course = selected(courses, "course_id", "course_id")
    students = get_course_students(course["course_id"], g.user["user_id"]) if course else []
    return render_template("faculty/students.html", courses=courses, course=course, students=students)


@app.route("/faculty/grade")
@login_required("faculty")
def grade_assignments():
    courses = get_faculty_courses(g.user["user_id"])
    course = selected(courses, "course_id", "course_id")
    assignment_list = get_course_assignments(course["course_id"]) if course else []
    assignment = selected(assignment_list, "assignment_id", "assignment_id")
    submissions = []
    if assignment:
        submissions = query("""
            SELECT ass.submission_id, ass.student_id, u.name AS student_name,
                   ass.submission_date, ass.file_path, ass.grade, ass.feedback
            FROM assignment_submissions ass
            JOIN users u ON ass.student_id = u.user_id
            JOIN student_courses sc ON ass.student_id = sc.srn AND sc.course_id = %s
            WHERE ass.assignment_id = %s AND sc.faculty_id = %s
            ORDER BY ass.submission_date DESC
        """, (course["course_id"], assignment["assignment_id"], g.user["user_id"]))
    return render_template("faculty/grade.html", courses=courses, course=course,
                           assignments=assignment_list, assignment=assignment,
                           submissions=submissions, max_grade=MAX_GRADE)


def get_faculty_submission(submission_id):
    """A submission, only if it comes from one of the logged-in faculty's students."""
    row = query_one("""
        SELECT ass.submission_id, ass.file_path, a.course_id, a.assignment_id
        FROM assignment_submissions ass
        JOIN assignments a ON ass.assignment_id = a.assignment_id
        JOIN student_courses sc ON sc.srn = ass.student_id AND sc.course_id = a.course_id
        WHERE ass.submission_id = %s AND sc.faculty_id = %s
    """, (submission_id, g.user["user_id"]))
    return row or abort(404)


@app.post("/faculty/grade/<int:submission_id>")
@login_required("faculty")
def update_grade_and_feedback(submission_id):
    submission = get_faculty_submission(submission_id)
    grade = request.form.get("grade", type=float)
    feedback = request.form.get("feedback", "").strip()
    if grade is None or not 0 <= grade <= MAX_GRADE:
        flash(f"Grade must be a number from 0 to {MAX_GRADE}.", "error")
    else:
        execute(("UPDATE assignment_submissions SET grade = %s, feedback = %s WHERE submission_id = %s",
                 (grade, feedback, submission_id)))
        flash("Grade and feedback saved.", "success")
    return redirect(url_for("grade_assignments", course_id=submission["course_id"],
                            assignment_id=submission["assignment_id"]))


def get_course_submissions(course_id, faculty_id):
    """Every (assignment, student) pair for this faculty's students, submitted or not."""
    return query("""
        SELECT a.title AS assignment_title, a.deadline, u.name AS student_name, sc.srn,
               ass.submission_date, ass.grade, ass.feedback
        FROM assignments a
        JOIN student_courses sc ON sc.course_id = a.course_id
        JOIN users u ON sc.srn = u.user_id
        LEFT JOIN assignment_submissions ass
               ON ass.assignment_id = a.assignment_id AND ass.student_id = sc.srn
        WHERE a.course_id = %s AND sc.faculty_id = %s
        ORDER BY a.deadline DESC, u.name
    """, (course_id, faculty_id))


@app.route("/faculty/submissions")
@login_required("faculty")
def view_all_submissions():
    courses = get_faculty_courses(g.user["user_id"])
    course = selected(courses, "course_id", "course_id")
    rows = get_course_submissions(course["course_id"], g.user["user_id"]) if course else []
    grades = [float(r["grade"]) for r in rows if r["grade"] is not None]
    stats = {
        "assignments": len(get_course_assignments(course["course_id"])) if course else 0,
        "submissions": sum(1 for r in rows if r["submission_date"]),
        "average": f"{sum(grades) / len(grades):.2f}" if grades else "–",
    }
    return render_template("faculty/submissions.html", courses=courses, course=course,
                           rows=rows, stats=stats)


def csv_safe(value):
    """Stop spreadsheet programs from running user-entered text as a formula."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@app.route("/faculty/submissions.csv")
@login_required("faculty")
def download_submissions_csv():
    course = selected(get_faculty_courses(g.user["user_id"]), "course_id", "course_id") or abort(404)
    columns = ["assignment_title", "deadline", "student_name", "srn", "submission_date", "grade", "feedback"]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(columns)
    for row in get_course_submissions(course["course_id"], g.user["user_id"]):
        writer.writerow([csv_safe(row[c]) for c in columns])
    filename = secure_filename(f"{course['course_name']}_submissions.csv")
    return Response(output.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# ---------------------------------------------------------------------------
# Chat (between students and the faculty they are enrolled with)
# ---------------------------------------------------------------------------
def get_chat_contacts():
    if g.user["role"] == "student":
        sql = """SELECT DISTINCT u.user_id, u.name FROM student_courses sc
                 JOIN users u ON sc.faculty_id = u.user_id
                 WHERE sc.srn = %s ORDER BY u.name"""
    else:
        sql = """SELECT DISTINCT u.user_id, u.name FROM student_courses sc
                 JOIN users u ON sc.srn = u.user_id
                 WHERE sc.faculty_id = %s ORDER BY u.name"""
    return query(sql, (g.user["user_id"],))


@app.route("/chat", methods=["GET", "POST"])
@login_required("student", "faculty")
def chat():
    me = g.user["user_id"]
    contacts = get_chat_contacts()
    contact = selected(contacts, "user_id", "with")
    if request.method == "POST":
        message = request.form.get("message", "").strip()
        if not contact or contact["user_id"] != request.form.get("with"):
            abort(403)
        if message:
            execute(("INSERT INTO chat_messages (sender_id, receiver_id, message) VALUES (%s, %s, %s)",
                     (me, contact["user_id"], message[:2000])))
        return redirect(url_for("chat", **{"with": contact["user_id"]}))

    messages = []
    if contact:
        messages = query("""
            SELECT sender_id, message, sent_at FROM chat_messages
            WHERE (sender_id = %s AND receiver_id = %s) OR (sender_id = %s AND receiver_id = %s)
            ORDER BY message_id
        """, (me, contact["user_id"], contact["user_id"], me))
    return render_template("chat.html", contacts=contacts, contact=contact, messages=messages)


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------
@app.route("/download/material/<int:material_id>")
@login_required("student", "faculty")
def download_material(material_id):
    if g.user["role"] == "student":
        access = "JOIN student_courses x ON x.course_id = cm.course_id AND x.srn = %s"
    else:
        access = "JOIN course_faculty x ON x.course_id = cm.course_id AND x.faculty_id = %s"
    row = query_one(f"SELECT cm.file_path FROM course_materials cm {access} WHERE cm.material_id = %s",
                    (g.user["user_id"], material_id)) or abort(404)
    return send_upload(row["file_path"], "course_materials")


@app.route("/download/assignment/<int:assignment_id>")
@login_required("student")
def download_assignment(assignment_id):
    return send_upload(get_student_assignment(assignment_id)["file_path"], "assignments")


@app.route("/download/submission/<int:submission_id>")
@login_required("faculty")
def download_submission(submission_id):
    return send_upload(get_faculty_submission(submission_id)["file_path"], "submissions")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
def handle_http_error(error):
    return render_template("error.html", code=error.code, message=error.description), error.code


@app.errorhandler(Error)
def handle_database_error(error):
    app.logger.error("Database error: %s", error)
    # Rendered without base.html, which itself needs the database.
    return render_template("db_error.html"), 500


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5000)), debug=os.environ.get("FLASK_DEBUG") == "1")
