"""Prepare a hosted database before the app starts. Safe to run on every start.

Creates the tables if they are missing, adds demo data when SEED_DEMO=1 and the
database is empty, and recreates demo files that the host has discarded.
"""
import os
import re

import mysql.connector

from app import BASE_DIR, app, connection_settings, query
import seed


def create_tables():
    name = os.environ.get("DB_NAME", "student_portal_db")
    conn = mysql.connector.connect(**connection_settings())
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = %s", (name,))
        if cursor.fetchone()[0]:
            return
        with open(os.path.join(BASE_DIR, "schema.sql")) as f:
            sql = re.sub(r"--.*", "", f.read()).replace("student_portal_db", name)
        for statement in filter(str.strip, sql.split(";")):
            cursor.execute(statement)
        conn.commit()
        print("Created the database tables.")
    finally:
        cursor.close()
        conn.close()


def restore_demo_files():
    rows = query("""
        SELECT file_path, title FROM course_materials
        UNION ALL SELECT file_path, title FROM assignments
        UNION ALL SELECT file_path, 'Demo submission' FROM assignment_submissions
    """)
    for row in rows:
        path = row["file_path"]
        if path and os.path.basename(path).startswith("demo_") and not os.path.exists(os.path.join(BASE_DIR, path)):
            seed.make_pdf(os.path.dirname(path), os.path.basename(path), row["title"])


def main():
    create_tables()
    if os.environ.get("SEED_DEMO") == "1":
        with app.app_context():
            empty = not query("SELECT 1 FROM users LIMIT 1")
        if empty:
            seed.main()
        with app.app_context():
            restore_demo_files()


if __name__ == "__main__":
    main()
