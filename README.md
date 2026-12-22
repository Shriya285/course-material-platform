# Student Portal (course-material-platform)

A course management portal built as a Database Management Systems project, using Python (Flask), MySQL, HTML and CSS.

## Features

| Role | What they can do |
| --- | --- |
| Admin | Register users, view all users, add courses, assign faculty, enroll students |
| Faculty | Share course material, set assignments, see their students, grade with feedback, export submissions as CSV, chat |
| Student | See enrolled courses and timetable, download material, submit assignments, see grades, get notifications, chat |

## Database

`users` holds every account and its role. `students` extends it with semester, branch and section.
`course_faculty` links courses to the faculty teaching them, and `student_courses` records each enrollment with the chosen faculty.
`course_materials`, `assignments`, `assignment_submissions`, `notifications` and `chat_messages` hold the coursework.
The full definition is in [schema.sql](student_portal_2/schema.sql).

## Run it

Requires Python 3.9+ and MySQL 8+.

```bash
cd student_portal_2
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
mysql -u root -p < schema.sql
cp .env.example .env        # then set DB_PASSWORD
python seed.py              # demo data and logins
python app.py
```

Open http://localhost:5000. On macOS, AirPlay may occupy port 5000; use `PORT=5050 python app.py`.

### Demo logins

Created by `python seed.py`. Pick the matching role on the sign-in screen.

| Role | User ID | Password |
| --- | --- | --- |
| Admin | `ADMIN001` | `Admin@demo1` |
| Faculty | `FAC001` | `Faculty@demo1` |
| Student | `STU001` | `Student@demo1` |

The other seeded accounts get random passwords. These logins are public, so never use them on a server others can reach.

Passwords are stored as salted PBKDF2 hashes.

### Upgrading a database created with the earlier schema

```sql
ALTER TABLE courses MODIFY faculty_id VARCHAR(50) NULL;
ALTER TABLE assignment_submissions ADD UNIQUE (assignment_id, student_id);
```

The second statement fails if a student already has two submissions for one assignment; delete the extra row first.

Accounts created before passwords were salted can no longer sign in. Give each a new temporary password with:

```bash
python reset_passwords.py
```

It prints each temporary password once. There is no change-password screen, so note them down.
