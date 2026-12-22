# Student Portal

A role-based course management portal for admins, faculty and students, built with Flask, MySQL, HTML and CSS. It began as a Database Management Systems course project.

**[Live demo](https://student-portal-wmjy.onrender.com)**: sign in with a [demo login](#demo-logins). It runs on a free plan, so the first visit after a quiet spell takes about a minute.

![Student assignments page with grades, feedback and submission status](docs/screenshots/student-assignments.png)

| Sign in | Faculty: all submissions | Admin: enrollments |
| --- | --- | --- |
| ![Sign-in page](docs/screenshots/login.png) | ![Submission statistics and table](docs/screenshots/faculty-submissions.png) | ![Enrollments by course](docs/screenshots/admin-enrollments.png) |

## Features

| Role | What they can do |
| --- | --- |
| Admin | Register users, view all users, add courses, assign faculty, enroll students |
| Faculty | Share course material, set assignments, see their students, grade with feedback, export submissions as CSV, chat |
| Student | See enrolled courses and timetable, download material, submit assignments, see grades, get notifications, chat |

## Highlights

- **Data integrity:** primary, foreign and unique keys; junction tables for many-to-many links; transactions for multi-step writes.
- **Access control:** every page checks the role, and downloads and grading also check ownership.
- **Security:** salted PBKDF2 password hashes, CSRF tokens, parameterised SQL and secrets kept in `.env`.

## Database

| Table | Holds |
| --- | --- |
| `users` | Every account and its role |
| `students` | Semester, branch and section for student accounts |
| `courses` | The course catalogue |
| `course_faculty` | Which faculty teach which course |
| `student_courses` | Each enrollment and the faculty member teaching that student |
| `course_materials` | Files shared with a course |
| `assignments` | Work set for a course, with deadlines |
| `assignment_submissions` | One submission per student per assignment, with grade and feedback |
| `notifications` | Messages to users |
| `chat_messages` | Direct messages between students and faculty |

The full definition is in [schema.sql](student_portal_2/schema.sql).

## Project layout

```
student_portal_2/
  app.py               routes, queries and access checks
  schema.sql           database definition
  seed.py              demo data
  init_db.py           first-start setup for hosted deployments
  reset_passwords.py   upgrade for older accounts
  templates/           HTML pages
  static/style.css     styling
```

## Deploy on Render

[render.yaml](render.yaml) describes the web service. Render has no free MySQL, so the database is hosted separately, for example on [TiDB Cloud Starter](https://www.pingcap.com/tidb-cloud-starter/).

1. Create a database cluster and note its host, port, user and password.
2. In Render, choose **New > Blueprint**, connect this repository and enter those four values.
3. On first start, [init_db.py](student_portal_2/init_db.py) creates the tables and adds the demo data.

On Render's free plan the service sleeps after 15 idle minutes, so the next visit takes about a minute. Uploaded files are lost on every restart; the demo files are recreated.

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

The other seeded accounts get random passwords. These logins are public: anyone who can reach the site can sign in with them, so keep only made-up data on a public demo.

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
