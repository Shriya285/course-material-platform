"""Fill an empty database with demo data: python seed.py

Every name here is made up. Sample files are generated into the upload folders.
"""
import os
import secrets
import sys
from datetime import datetime, timedelta

from mysql.connector import IntegrityError

from app import BASE_DIR, app, execute, hash_password, query

DEMO_LOGINS = {"ADMIN001": "Admin@demo1", "FAC001": "Faculty@demo1", "STU001": "Student@demo1"}

FACULTY = [("FAC001", "Dr. Meera Iyer"), ("FAC002", "Prof. Arjun Rao"), ("FAC003", "Dr. Kavita Menon")]
STUDENTS = [  # id, name, section
    ("STU001", "Aanya Sharma", "A"), ("STU002", "Rohan Gupta", "A"), ("STU003", "Diya Nair", "A"),
    ("STU004", "Kabir Singh", "A"), ("STU005", "Ishaan Patel", "B"), ("STU006", "Sara Thomas", "B"),
    ("STU007", "Vivaan Reddy", "B"), ("STU008", "Nisha Verma", "B"),
]
COURSES = {  # id: (name, faculty teaching section A, faculty teaching section B)
    "CS301": ("Database Management Systems", "FAC001", "FAC002"),
    "CS302": ("Operating Systems", "FAC002", "FAC002"),
    "CS303": ("Computer Networks", "FAC003", "FAC003"),
    "CS304": ("Software Engineering", "FAC001", "FAC001"),
}
MATERIALS = [("CS301", "ER Modelling Notes"), ("CS301", "Normalisation Cheat Sheet"),
             ("CS302", "CPU Scheduling Slides"), ("CS303", "TCP and UDP Overview"),
             ("CS304", "Agile Process Guide")]
ASSIGNMENTS = [  # key, course, title, description, days until deadline
    ("er", "CS301", "ER Diagram for a Library", "Draw an ER diagram with at least five entities and mark cardinalities.", -10),
    ("sql", "CS301", "SQL Joins and Aggregates", "Write queries for the ten questions using JOIN and GROUP BY.", 6),
    ("sched", "CS302", "Scheduling Simulation", "Compare FCFS, SJF and Round Robin on the given process list.", -3),
    ("sock", "CS303", "Socket Programming", "Build a TCP echo server and client. Submit code and a short report.", 9),
    ("srs", "CS304", "Requirements Document", "Prepare an SRS for a hostel management system.", -1),
]
SUBMISSIONS = [  # assignment, student, days before deadline, grade, feedback
    ("er", "STU001", 2, 9.0, "Clear diagram. Check the cardinality between Member and Loan."),
    ("er", "STU002", 1, 7.5, "Good start, but two weak entities are missing."),
    ("er", "STU003", 3, 8.5, "Neat and complete."),
    ("er", "STU005", 1, 8.0, "Well structured."),
    ("er", "STU006", -1, 6.0, "Submitted late. Attributes need primary keys."),
    ("sched", "STU001", 1, None, None),
    ("sched", "STU002", 2, 8.0, "Good comparison. Add average waiting time."),
    ("srs", "STU004", 1, None, None),
    ("sql", "STU003", 7, None, None),
]
CHAT = [
    ("STU001", "FAC001", "Ma'am, can the ER diagram use Chen notation?"),
    ("FAC001", "STU001", "Yes, either notation is fine. Just be consistent."),
    ("STU001", "FAC001", "Thank you!"),
    ("STU002", "FAC001", "Could you share the last lecture's examples?"),
]


def make_pdf(folder, filename, title):
    """Write a small one-page PDF and return the path stored in the database."""
    os.makedirs(os.path.join(BASE_DIR, folder), exist_ok=True)
    text = title.replace("\\", "").replace("(", "").replace(")", "")
    stream = f"BT /F1 20 Tf 60 760 Td ({text}) Tj 0 -30 Td /F1 12 Tf (Demo file for the Student Portal.) Tj ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{number} 0 obj\n{body}\nendobj\n"
    start = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    pdf += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    pdf += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n"
    path = f"{folder}/{filename}"
    with open(os.path.join(BASE_DIR, path), "w", encoding="ascii") as f:
        f.write(pdf)
    return path


def build_statements():
    now = datetime.now().replace(second=0, microsecond=0)
    statements = []

    def add(sql, *params):
        statements.append((sql, params))

    def add_user(user_id, role, name):
        password = DEMO_LOGINS.get(user_id) or secrets.token_urlsafe(12)
        add("INSERT INTO users (user_id, password, role, name, email) VALUES (%s, %s, %s, %s, %s)",
            user_id, hash_password(password), role, name, f"{user_id.lower()}@example.com")

    add_user("ADMIN001", "admin", "Portal Admin")
    for user_id, name in FACULTY:
        add_user(user_id, "faculty", name)
    for user_id, name, section in STUDENTS:
        add_user(user_id, "student", name)
        add("INSERT INTO students (srn, semester, branch, section) VALUES (%s, %s, %s, %s)",
            user_id, 5, "CSE", section)

    for course_id, (name, faculty_a, faculty_b) in COURSES.items():
        add("INSERT INTO courses (course_id, course_name, faculty_id) VALUES (%s, %s, %s)",
            course_id, name, faculty_a)
        for faculty_id in sorted({faculty_a, faculty_b}):
            add("INSERT INTO course_faculty (course_id, faculty_id) VALUES (%s, %s)", course_id, faculty_id)
        for user_id, _, section in STUDENTS:
            add("INSERT INTO student_courses (srn, course_id, faculty_id) VALUES (%s, %s, %s)",
                user_id, course_id, faculty_a if section == "A" else faculty_b)

    for number, (course_id, title) in enumerate(MATERIALS, 1):
        path = make_pdf("course_materials", f"demo_{course_id}_{number}.pdf", title)
        add("INSERT INTO course_materials (course_id, title, file_path, upload_date) VALUES (%s, %s, %s, %s)",
            course_id, title, path, now - timedelta(days=20 - number * 3))

    deadlines = {}
    for key, course_id, title, description, days in ASSIGNMENTS:
        deadlines[key] = (now + timedelta(days=days)).replace(hour=23, minute=59)
        path = make_pdf("assignments", f"demo_{key}.pdf", title)
        add("INSERT INTO assignments (course_id, title, description, deadline, file_path) VALUES (%s, %s, %s, %s, %s)",
            course_id, title, description, deadlines[key], path)
        add(f"SET @{key} = LAST_INSERT_ID()")  # remember the generated id for the submissions
        message = (f"New assignment '{title}' has been uploaded for {COURSES[course_id][0]}. "
                   f"Deadline: {deadlines[key]:%d %b %Y, %I:%M %p}")
        add("""INSERT INTO notifications (user_id, message, created_at, is_read)
               SELECT srn, %s, %s, %s FROM student_courses WHERE course_id = %s""",
            message, min(now, deadlines[key] - timedelta(days=7)), days < 0, course_id)

    for key, user_id, days_early, grade, feedback in SUBMISSIONS:
        path = make_pdf("submissions", f"demo_{user_id}_{key}.pdf", f"{key} submission by {user_id}")
        add(f"""INSERT INTO assignment_submissions
                (assignment_id, student_id, submission_date, file_path, grade, feedback)
                VALUES (@{key}, %s, %s, %s, %s, %s)""",
            user_id, min(now, deadlines[key] - timedelta(days=days_early)), path, grade, feedback)

    for number, (sender, receiver, message) in enumerate(CHAT):
        add("INSERT INTO chat_messages (sender_id, receiver_id, message, sent_at) VALUES (%s, %s, %s, %s)",
            sender, receiver, message, now - timedelta(hours=5) + timedelta(minutes=number * 7))
    return statements


def main():
    with app.app_context():
        if query("SELECT 1 FROM users LIMIT 1"):
            sys.exit("This database already has users, so no demo data was added. Seed an empty database.")
        try:
            execute(*build_statements())  # one transaction: all of the demo data or none of it
        except IntegrityError as e:
            sys.exit(f"Could not add demo data, nothing was changed: {e.msg}")
    print("Demo data added. Sign in with:")
    for user_id, password in DEMO_LOGINS.items():
        print(f"  {user_id:10} {password}")


if __name__ == "__main__":
    main()
