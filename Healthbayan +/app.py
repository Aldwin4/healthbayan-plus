from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
import base64
import calendar
import csv
import hashlib
import json
import mimetypes
import os
import re
import smtplib
from email.mime.text import MIMEText
from pathlib import Path
from urllib import error as urlerror
from urllib import request as urlrequest
from flask import Flask, Response, jsonify, redirect, request, send_file, send_from_directory, session, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
import sqlite3

Error = sqlite3.Error
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
TEMPLATES_DIR = PROJECT_ROOT / 'templates'
STATIC_DIR = PROJECT_ROOT / 'static'


def _load_env_file():
    """Load simple KEY=VALUE pairs from .env files if present."""
    candidates = (
        BASE_DIR / '.env',
        PROJECT_ROOT / '.env',
    )
    for env_path in candidates:
        if not env_path.exists():
            continue
        try:
            for raw in env_path.read_text(encoding='utf-8').splitlines():
                line = raw.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                key, value = line.split('=', 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and (key not in os.environ or not (os.environ.get(key) or '').strip()):
                    os.environ[key] = value
        except Exception as e:
            print(f'Warning: could not read env file {env_path}: {e!s}')


_load_env_file()


app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path='/static')
app.secret_key = 'healthbayan-dev-key-change-me'

PAGE_REGISTRY = {
    'landing': {
        'title': 'HealthBayan+ — Landing',
        'template': 'landingpage.html',
        'route': '/',
        'description': 'Public landing: hero, about, contact.',
    },
    'index': {
        'title': 'HealthBayan+ — Index',
        'template': 'index.html',
        'route': '/index',
        'description': 'Site index / quick links.',
    },
    'homepage': {
        'title': 'HealthBayan+ — Home (signed in)',
        'template': 'homepage.html',
        'route': '/homepage',
        'description': 'Post-login user home / dashboard.',
        'api_read': 'GET /api/auth/status, GET /api/user/me',
    },
    'user_profile': {
        'title': 'User profile',
        'template': 'users/user-profile.html',
        'route': '/user/profile',
        'description': 'Signed-in user profile from database.',
        'api_read': 'GET /api/user/me',
    },
    'user_login': {
        'title': 'User login',
        'template': 'users/user-login.html',
        'route': '/user/login',
        'description': 'Clinic / BHW user login form.',
        'api_write': 'POST /api/user/login',
    },
    'user_register': {
        'title': 'User register',
        'template': 'users/user-register.html',
        'route': '/user/register',
        'description': 'User registration form.',
        'api_write': 'POST /api/user/register',
    },
    'admin_login': {
        'title': 'Admin login',
        'template': 'admin/admin-login.html',
        'route': '/admin/login',
        'description': 'Administrator login form.',
        'api_write': 'POST /api/admin/login',
    },
    'admin_register': {
        'title': 'Admin register',
        'template': 'admin/admin-register.html',
        'route': '/admin/register',
        'description': 'Administrator registration form.',
        'api_write': 'POST /api/admin/register',
    },
    'admin_homepage': {
        'title': 'Admin home',
        'template': 'admin/admin-homepage.html',
        'route': '/admin/homepage',
        'description': 'Post-login administrator dashboard.',
        'api_read': 'GET /api/admin/health-stats',
    },
    'admin_announcements': {
        'title': 'Admin — Announcements',
        'template': 'admin/admin-announcements.html',
        'route': '/admin/announcements',
        'description': 'Create and manage announcements for users.',
        'api_read': 'GET /api/admin/announcements',
        'api_write': 'POST/PUT/DELETE /api/admin/announcements',
    },
    'admin_patients': {
        'title': 'Admin — Patients',
        'template': 'admin/admin-patients.html',
        'route': '/admin/patients',
        'description': 'Search and manage patient records.',
        'api_read': 'GET /api/admin/patients',
        'api_write': 'POST /api/admin/patients; PUT /api/admin/patients/<id>',
        'api_visits': 'GET/POST /api/admin/patients/<id>/visits; PUT/DELETE .../visits/<visit_id>',
    },
    'admin_patient_new': {
        'title': 'Admin — Add patient',
        'template': 'admin/admin-patient-new.html',
        'route': '/admin/patients/new',
        'description': 'Create a new patient record.',
    },
    'admin_patient_visits': {
        'title': 'Admin — Patient visits',
        'template': 'admin/admin-patient-visits.html',
        'route': '/admin/patients/<id>/visits',
        'description': 'View and edit patient visit logs.',
    },
    'admin_child_monitoring': {
        'title': 'Admin — Child monitoring',
        'template': 'admin/admin-child-monitoring.html',
        'route': '/admin/patients/<id>/monitoring/child',
        'description': 'Anthropometric monitoring form and quick log entry.',
    },
    'admin_maternal_monitoring': {
        'title': 'Admin — Maternal monitoring',
        'template': 'admin/admin-maternal-monitoring.html',
        'route': '/admin/patients/<id>/monitoring/maternal',
        'description': 'Maternal vitals and pregnancy timeline monitoring form.',
    },
    'admin_elderly_monitoring': {
        'title': 'Admin — Elderly monitoring',
        'template': 'admin/admin-elderly-monitoring.html',
        'route': '/admin/patients/<id>/monitoring/elderly',
        'description': 'Elderly BP, heart rate, and glucose monitoring form.',
    },
}


class _MutableRow(dict):
    """Dict-like row that also supports positional access (row[0])."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _row_to_mutable(row):
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return _MutableRow({key: row[key] for key in row.keys()})
    if isinstance(row, dict):
        return _MutableRow(row)
    if isinstance(row, (tuple, list)):
        return _MutableRow({str(i): value for i, value in enumerate(row)})
    return row


class _CompatCursor:
    """Wrap sqlite3 cursors so legacy fetch() calls return mutable dict rows."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=()):
        return self._cursor.execute(sql, params)

    def executemany(self, sql, seq_of_params):
        return self._cursor.executemany(sql, seq_of_params)

    def fetchone(self):
        return _row_to_mutable(self._cursor.fetchone())

    def fetchall(self):
        return [_row_to_mutable(row) for row in self._cursor.fetchall()]

    def __iter__(self):
        return iter([_row_to_mutable(row) for row in self._cursor])

    def close(self):
        return self._cursor.close()

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _CompatConnection(sqlite3.Connection):
    """SQLite connection that tolerates the legacy dictionary cursor API."""

    def cursor(self, *args, **kwargs):
        kwargs.pop('dictionary', None)
        return _CompatCursor(super().cursor(*args, **kwargs))


DATA_DIR = Path(os.environ.get('HEALTHBAYAN_DATA_DIR') or (BASE_DIR / 'instance'))
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    import tempfile
    DATA_DIR = Path(tempfile.gettempdir()) / 'healthbayan'
    DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / 'healthbayan.db'


def _ensure_column(conn, table, column, definition):
    cursor = conn.cursor()
    try:
        cursor.execute(f'PRAGMA table_info({table})')
        columns = {row['name'] for row in cursor.fetchall()}
        if column not in columns:
            cursor.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    finally:
        cursor.close()


def _ensure_app_tables(conn):
    """Create every table the app needs when the SQLite database is fresh."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              role TEXT NOT NULL DEFAULT 'BHW',
              first_name TEXT NOT NULL,
              last_name TEXT NOT NULL,
              email TEXT NOT NULL UNIQUE,
              password_hash TEXT NOT NULL,
              age INTEGER DEFAULT NULL,
              clinic_id TEXT DEFAULT NULL,
              is_active INTEGER NOT NULL DEFAULT 1,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS patients (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              first_name TEXT NOT NULL,
              last_name TEXT NOT NULL,
              date_of_birth DATE DEFAULT NULL,
              age INTEGER DEFAULT NULL,
              sex TEXT NOT NULL DEFAULT 'unknown',
              patient_category TEXT NOT NULL DEFAULT 'adult',
              phone TEXT DEFAULT NULL,
              email TEXT DEFAULT NULL,
              address_line TEXT DEFAULT NULL,
              barangay TEXT DEFAULT NULL,
              notes TEXT,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS patient_visit_logs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              patient_id INTEGER NOT NULL,
              visited_at TIMESTAMP NOT NULL,
              visit_type TEXT DEFAULT NULL,
              chief_complaint TEXT DEFAULT NULL,
              notes TEXT,
              ai_screening_questions TEXT DEFAULT NULL,
              ai_recommendations TEXT DEFAULT NULL,
              recorded_by TEXT DEFAULT NULL,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS child_immunizations (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              patient_id INTEGER NOT NULL,
              vaccine_code TEXT NOT NULL,
              vaccine_name TEXT NOT NULL,
              dose_label TEXT NOT NULL,
              due_date DATE DEFAULT NULL,
              administered_date DATE DEFAULT NULL,
              notes TEXT DEFAULT NULL,
              recorded_by TEXT DEFAULT NULL,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
              UNIQUE (patient_id, vaccine_code),
              FOREIGN KEY (patient_id) REFERENCES patients (id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS announcements (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              message TEXT NOT NULL,
              created_by TEXT DEFAULT NULL,
              created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS user_notification_settings (
              user_id INTEGER PRIMARY KEY,
              alert_high_risk INTEGER NOT NULL DEFAULT 1,
              alert_follow_up INTEGER NOT NULL DEFAULT 1,
              alert_announcements INTEGER NOT NULL DEFAULT 1,
              preferred_channel TEXT NOT NULL DEFAULT 'in_app',
              quiet_hours_start TEXT DEFAULT NULL,
              quiet_hours_end TEXT DEFAULT NULL,
              updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_patients_name ON patients (last_name, first_name)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_patients_category ON patients (patient_category)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pvl_patient ON patient_visit_logs (patient_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pvl_visited ON patient_visit_logs (visited_at)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_child_imm_patient ON child_immunizations (patient_id)')
        for table in ('users', 'patients', 'patient_visit_logs', 'child_immunizations',
                      'user_notification_settings'):
            cursor.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS trg_{table}_updated_at
                AFTER UPDATE ON {table}
                FOR EACH ROW
                BEGIN
                  UPDATE {table} SET updated_at = CURRENT_TIMESTAMP WHERE rowid = OLD.rowid;
                END
                """
            )
        conn.commit()
    finally:
        cursor.close()
    _ensure_column(conn, 'users', 'age', 'INTEGER DEFAULT NULL')
    _ensure_column(conn, 'patients', 'age', 'INTEGER DEFAULT NULL')
    _ensure_column(conn, 'patient_visit_logs', 'ai_screening_questions', 'TEXT DEFAULT NULL')
    _ensure_column(conn, 'patient_visit_logs', 'ai_recommendations', 'TEXT DEFAULT NULL')
    conn.commit()


def _seed_demo_data(conn):
    """Insert safe demo rows once, only when the matching table is empty."""
    cursor = conn.cursor()
    try:
        cursor.execute('SELECT COUNT(*) AS c FROM users')
        if cursor.fetchone()['c'] == 0:
            cursor.executemany(
                """
                INSERT INTO users (role, first_name, last_name, email, password_hash, age)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    ('BHW', 'Demo', 'BHW', 'demo@healthbayan.local',
                     generate_password_hash('demo1234'), 30),
                    ('LGU', 'Demo', 'LGU', 'lgu@healthbayan.local',
                     generate_password_hash('demo1234'), 35),
                ],
            )

        patient_seed = [
            ('Maria', 'Santos', '1988-03-15', 38, 'female', 'maternal', '09171234567',
             'maria.santos@example.com', 'Sampaguita St.', 'Barangay Casuntingan',
             'Prenatal checkups ongoing.'),
            ('Jose', 'Reyes', '1955-07-22', 70, 'male', 'elderly', '09181234567',
             None, 'Mabini St.', 'Barangay Casuntingan', 'Hypertension monitoring.'),
            ('Ana', 'Cruz', '1995-11-02', 30, 'female', 'adult', '09191234567',
             'ana.cruz@example.com', 'Rizal Ave.', 'Barangay Casuntingan',
             'General consultation.'),
            ('Liam', 'Garcia', '2022-01-10', 4, 'male', 'child', '09201234567',
             None, 'Bonifacio St.', 'Barangay Casuntingan', 'Routine immunizations.'),
            ('Sofia', 'Mendoza', '2023-06-05', 2, 'female', 'child', '09211234567',
             None, 'Del Pilar St.', 'Barangay Casuntingan', 'Routine immunizations.'),
            ('Pedro', 'Bautista', '1968-04-18', 57, 'male', 'adult', '09221234567',
             None, 'Luna St.', 'Barangay Casuntingan', 'Diabetes follow-up.'),
            ('Rosa', 'Dela Cruz', '1990-08-21', 35, 'female', 'maternal', '09231234567',
             'rosa.delacruz@example.com', 'Katipunan St.', 'Barangay Casuntingan',
             'Second trimester prenatal visit.'),
            ('Carlos', 'Villanueva', '1960-02-14', 66, 'male', 'elderly', '09241234567',
             None, 'Quezon Blvd.', 'Barangay Casuntingan', 'Arthritis and BP monitoring.'),
            ('Elena', 'Ramos', '1998-05-30', 27, 'female', 'adult', '09251234567',
             'elena.ramos@example.com', 'Cedar St.', 'Barangay Casuntingan',
             'Seasonal allergy consultation.'),
            ('Noah', 'Aquino', '2021-12-03', 4, 'male', 'child', '09261234567',
             None, 'Narra St.', 'Barangay Casuntingan', 'Growth and nutrition monitoring.'),
            ('Isabella', 'Torres', '2024-01-19', 2, 'female', 'child', '09271234567',
             None, 'Acacia St.', 'Barangay Casuntingan', 'Well-baby checkup.'),
            ('Ramon', 'Gonzales', '1952-09-08', 73, 'male', 'elderly', '09281234567',
             None, 'Molave St.', 'Barangay Casuntingan', 'Diabetes and hypertension.'),
            ('Liza', 'Fernandez', '1985-06-12', 40, 'female', 'adult', '09291234567',
             'liza.fernandez@example.com', 'Mango St.', 'Barangay Casuntingan',
             'Annual physical exam.'),
            ('Miguel', 'Castillo', '1978-11-25', 47, 'male', 'adult', '09301234567',
             'miguel.castillo@example.com', 'Camia St.', 'Barangay Casuntingan',
             'Respiratory complaint follow-up.'),
            ('Andrea', 'Flores', '1993-04-07', 33, 'female', 'maternal', '09311234567',
             'andrea.flores@example.com', 'Rosal St.', 'Barangay Casuntingan',
             'Postpartum checkup.'),
            ('Gabriel', 'Navarro', '2019-10-16', 6, 'male', 'child', '09321234567',
             None, 'Ilang-Ilang St.', 'Barangay Casuntingan', 'Deworming and immunization.'),
            ('Carmen', 'Rivera', '1948-03-03', 78, 'female', 'elderly', '09331234567',
             None, 'Sampaguita St.', 'Barangay Casuntingan', 'Regular elderly wellness visit.'),
            ('Daniel', 'Lim', '2001-07-14', 24, 'male', 'adult', '09341234567',
             'daniel.lim@example.com', 'Rizal Ave.', 'Barangay Casuntingan',
             'Pre-employment medical checkup.'),
            ('Patricia', 'Ong', '1987-12-29', 38, 'female', 'adult', '09351234567',
             'patricia.ong@example.com', 'Jasmine St.', 'Barangay Casuntingan',
             'Thyroid monitoring.'),
            ('Rafael', 'Salazar', '1965-01-11', 61, 'male', 'elderly', '09361234567',
             None, 'Mabini St.', 'Barangay Casuntingan', 'Prostate and BP monitoring.'),
            ('Jasmine', 'Padilla', '1996-09-23', 29, 'female', 'maternal', '09371234567',
             'jasmine.padilla@example.com', 'Gumamela St.', 'Barangay Casuntingan',
             'First trimester prenatal visit.'),
            ('Ethan', 'Soriano', '2020-04-02', 6, 'male', 'child', '09381234567',
             None, 'Banaba St.', 'Barangay Casuntingan', 'Speech and growth assessment.'),
            ('Gloria', 'Mercado', '1970-10-18', 55, 'female', 'adult', '09391234567',
             None, 'Rizal Ave.', 'Barangay Casuntingan', 'Menopause consultation.'),
            ('Vincent', 'Arellano', '1958-05-06', 68, 'male', 'elderly', '09401234567',
             None, 'Luna St.', 'Barangay Casuntingan', 'Cardiac follow-up.'),
        ]
        for row in patient_seed:
            cursor.execute(
                """
                INSERT INTO patients
                  (first_name, last_name, date_of_birth, age, sex, patient_category,
                   phone, email, address_line, barangay, notes)
                SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (
                    SELECT 1 FROM patients
                    WHERE first_name = ? AND last_name = ? AND date_of_birth = ?
                )
                """,
                row + (row[0], row[1], row[2]),
            )
            cursor.execute(
                """
                UPDATE patients SET barangay = ?
                WHERE first_name = ? AND last_name = ? AND date_of_birth = ?
                """,
                ('Barangay Casuntingan', row[0], row[1], row[2]),
            )

        cursor.execute('SELECT COUNT(*) AS c FROM announcements')
        if cursor.fetchone()['c'] == 0:
            cursor.executemany(
                'INSERT INTO announcements (message, created_by) VALUES (?, ?)',
                [
                    ('Welcome to HealthBayan+! Barangay health services are available '
                     'Monday to Friday, 8:00 AM - 5:00 PM.', 'demo@healthbayan.local'),
                    ('Reminder: Bring your health record booklet during your next clinic visit.',
                     'demo@healthbayan.local'),
                ],
            )

        cursor.execute('SELECT COUNT(*) AS c FROM child_immunizations')
        if cursor.fetchone()['c'] == 0:
            cursor.execute(
                "SELECT id, date_of_birth FROM patients WHERE patient_category = 'child'"
            )
            children = cursor.fetchall()
            schedule = (
                ('BCG', 'BCG', 'Birth dose', 0),
                ('HEPB_BIRTH', 'Hepatitis B', 'Birth dose', 0),
                ('PENTA_1', 'Pentavalent (DTP-HepB-Hib)', 'Dose 1', 42),
                ('PENTA_2', 'Pentavalent (DTP-HepB-Hib)', 'Dose 2', 70),
                ('OPV_1', 'Oral Polio Vaccine (OPV)', 'Dose 1', 42),
                ('PCV_1', 'Pneumococcal Conjugate Vaccine (PCV)', 'Dose 1', 42),
                ('MMR_1', 'Measles, Mumps, Rubella (MMR)', 'Dose 1', 270),
            )
            immunization_rows = []
            for child in children:
                dob = child['date_of_birth']
                for code, name, dose, offset in schedule:
                    due = (dob + timedelta(days=offset)) if dob else None
                    immunization_rows.append((child['id'], code, name, dose, due))
            if immunization_rows:
                cursor.executemany(
                    """
                    INSERT OR IGNORE INTO child_immunizations
                      (patient_id, vaccine_code, vaccine_name, dose_label, due_date)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    immunization_rows,
                )

        monitoring_seed = [
            ('Maria', 'Santos', 3, 'Maternal monitoring',
             'Prenatal checkup and fundal height measurement.', 'Status: normal'),
            ('Jose', 'Reyes', 5, 'Elderly monitoring',
             'Elevated blood pressure reading.', 'Status: high_risk'),
            ('Ana', 'Cruz', 8, 'Adult monitoring',
             'Fever and dry cough for three days.', 'Status: at_risk'),
            ('Liam', 'Garcia', 12, 'Child monitoring',
             'Routine growth and weight monitoring.', 'Status: normal'),
            ('Sofia', 'Mendoza', 15, 'Child monitoring',
             'Immunization follow-up and weight check.', 'Status: normal'),
            ('Pedro', 'Bautista', 9, 'Adult monitoring',
             'Fasting blood sugar monitoring.', 'Status: at_risk'),
            ('Rosa', 'Dela Cruz', 4, 'Maternal monitoring',
             'Second trimester prenatal assessment.', 'Status: normal'),
            ('Carlos', 'Villanueva', 6, 'Elderly monitoring',
             'Joint pain and BP monitoring.', 'Status: at_risk'),
            ('Elena', 'Ramos', 11, 'Adult monitoring',
             'Seasonal allergy complaint.', 'Status: normal'),
            ('Noah', 'Aquino', 14, 'Child monitoring',
             'Nutrition and growth monitoring.', 'Status: at_risk'),
            ('Isabella', 'Torres', 7, 'Child monitoring',
             'Well-baby checkup and vaccination.', 'Status: normal'),
            ('Ramon', 'Gonzales', 10, 'Elderly monitoring',
             'Diabetes and hypertension follow-up.', 'Status: high_risk'),
            ('Liza', 'Fernandez', 18, 'Adult monitoring',
             'Annual physical examination.', 'Status: normal'),
            ('Miguel', 'Castillo', 13, 'Adult monitoring',
             'Respiratory complaint follow-up.', 'Status: at_risk'),
            ('Andrea', 'Flores', 2, 'Maternal monitoring',
             'Postpartum health assessment.', 'Status: normal'),
            ('Gabriel', 'Navarro', 16, 'Child monitoring',
             'Deworming and immunization visit.', 'Status: normal'),
            ('Carmen', 'Rivera', 20, 'Elderly monitoring',
             'Elderly wellness and mobility check.', 'Status: at_risk'),
            ('Daniel', 'Lim', 21, 'Adult monitoring',
             'Pre-employment medical checkup.', 'Status: normal'),
            ('Patricia', 'Ong', 17, 'Adult monitoring',
             'Thyroid function monitoring.', 'Status: at_risk'),
            ('Rafael', 'Salazar', 22, 'Elderly monitoring',
             'Prostate and BP monitoring.', 'Status: at_risk'),
            ('Jasmine', 'Padilla', 1, 'Maternal monitoring',
             'First trimester prenatal consultation.', 'Status: normal'),
            ('Ethan', 'Soriano', 19, 'Child monitoring',
             'Speech and growth assessment.', 'Status: at_risk'),
            ('Gloria', 'Mercado', 23, 'Adult monitoring',
             'Menopause consultation.', 'Status: normal'),
            ('Vincent', 'Arellano', 24, 'Elderly monitoring',
             'Cardiac follow-up and BP check.', 'Status: high_risk'),
            ('Jose', 'Reyes', 26, 'Elderly monitoring',
             'Routine hypertension refill visit.', 'Status: normal'),
            ('Maria', 'Santos', 28, 'Maternal monitoring',
             'Routine prenatal follow-up.', 'Status: normal'),
        ]
        for first, last, days_ago, visit_type, complaint, note in monitoring_seed:
            cursor.execute(
                'SELECT id FROM patients WHERE first_name = ? AND last_name = ? '
                'ORDER BY id LIMIT 1',
                (first, last),
            )
            patient = cursor.fetchone()
            if not patient:
                continue
            visited = datetime.now() - timedelta(days=days_ago)
            cursor.execute(
                """
                INSERT INTO patient_visit_logs
                  (patient_id, visited_at, visit_type, chief_complaint, notes, recorded_by)
                SELECT ?, ?, ?, ?, ?, ?
                WHERE NOT EXISTS (
                    SELECT 1 FROM patient_visit_logs
                    WHERE patient_id = ? AND visit_type = ? AND chief_complaint = ?
                )
                """,
                (
                    patient['id'], visited, visit_type, complaint, note,
                    'demo@healthbayan.local',
                    patient['id'], visit_type, complaint,
                ),
            )
        conn.commit()
    except sqlite3.Error as error:
        conn.rollback()
        print('DB seed warning:', error)
    finally:
        cursor.close()


def create_db_connection():
    """Open (and initialise) the local SQLite database."""
    try:
        conn = sqlite3.connect(
            str(DB_PATH),
            timeout=30,
            check_same_thread=False,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
            factory=_CompatConnection,
        )
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('PRAGMA journal_mode = WAL')
        conn.execute('PRAGMA busy_timeout = 5000')
        _ensure_app_tables(conn)
        _seed_demo_data(conn)
        return conn
    except sqlite3.Error as error:
        print('DB connection error:', error)
        return None


db = create_db_connection()
_db_pid = os.getpid()


def get_db():
    """Return a live SQLite connection; reconnect if the handle is invalid."""
    global db, _db_pid
    if db is not None and _db_pid != os.getpid():
        # Gunicorn may preload the app before forking, so never reuse the
        # parent process's SQLite handle in a worker.
        try:
            db.close()
        except sqlite3.Error:
            pass
        db = None
    try:
        if db is not None:
            db.execute('SELECT 1')
            return db
    except sqlite3.Error:
        pass
    if db is not None:
        try:
            db.close()
        except sqlite3.Error:
            pass
    db = create_db_connection()
    _db_pid = os.getpid()
    return db


PATIENT_CATEGORIES = ('child', 'maternal', 'adult', 'elderly')
PATIENT_CARE_GROUP_ALIASES = {'senior': 'elderly'}
CHILD_IMMUNIZATION_SCHEDULE = (
    {'code': 'BCG', 'name': 'BCG', 'dose': 'Birth dose', 'age_label': 'At birth', 'age_days': 0},
    {'code': 'HEPB_BIRTH', 'name': 'Hepatitis B', 'dose': 'Birth dose', 'age_label': 'At birth', 'age_days': 0},
    {'code': 'PENTA_1', 'name': 'Pentavalent (DTP-HepB-Hib)', 'dose': 'Dose 1', 'age_label': '6 weeks', 'age_days': 42},
    {'code': 'PENTA_2', 'name': 'Pentavalent (DTP-HepB-Hib)', 'dose': 'Dose 2', 'age_label': '10 weeks', 'age_days': 70},
    {'code': 'PENTA_3', 'name': 'Pentavalent (DTP-HepB-Hib)', 'dose': 'Dose 3', 'age_label': '14 weeks', 'age_days': 98},
    {'code': 'OPV_1', 'name': 'Oral Polio Vaccine (OPV)', 'dose': 'Dose 1', 'age_label': '6 weeks', 'age_days': 42},
    {'code': 'OPV_2', 'name': 'Oral Polio Vaccine (OPV)', 'dose': 'Dose 2', 'age_label': '10 weeks', 'age_days': 70},
    {'code': 'OPV_3', 'name': 'Oral Polio Vaccine (OPV)', 'dose': 'Dose 3', 'age_label': '14 weeks', 'age_days': 98},
    {'code': 'IPV', 'name': 'Inactivated Polio Vaccine (IPV)', 'dose': 'Dose 1', 'age_label': '14 weeks', 'age_days': 98},
    {'code': 'PCV_1', 'name': 'Pneumococcal Conjugate Vaccine (PCV)', 'dose': 'Dose 1', 'age_label': '6 weeks', 'age_days': 42},
    {'code': 'PCV_2', 'name': 'Pneumococcal Conjugate Vaccine (PCV)', 'dose': 'Dose 2', 'age_label': '10 weeks', 'age_days': 70},
    {'code': 'PCV_3', 'name': 'Pneumococcal Conjugate Vaccine (PCV)', 'dose': 'Dose 3', 'age_label': '14 weeks', 'age_days': 98},
    {'code': 'ROTA_1', 'name': 'Rotavirus', 'dose': 'Dose 1', 'age_label': '6 weeks', 'age_days': 42},
    {'code': 'ROTA_2', 'name': 'Rotavirus', 'dose': 'Dose 2', 'age_label': '10 weeks', 'age_days': 70},
    {'code': 'ROTA_3', 'name': 'Rotavirus', 'dose': 'Dose 3', 'age_label': '14 weeks', 'age_days': 98},
    {'code': 'MMR_1', 'name': 'Measles, Mumps, Rubella (MMR)', 'dose': 'Dose 1', 'age_label': '9 months', 'age_months': 9},
    {'code': 'MMR_2', 'name': 'Measles, Mumps, Rubella (MMR)', 'dose': 'Dose 2 (booster)', 'age_label': '12 months', 'age_months': 12},
    {'code': 'DTP_BOOSTER', 'name': 'DTP booster', 'dose': 'Booster', 'age_label': '18 months', 'age_months': 18},
)
_MONTH_SHORT = (
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
)
MEDICAL_KEYWORDS = (
    'health', 'medical', 'medicine', 'symptom', 'symptoms', 'disease', 'illness',
    'diagnosis', 'treatment', 'drug', 'medication', 'vaccine', 'vaccination',
    'fever', 'cough', 'pain', 'blood pressure', 'sugar', 'diabetes', 'hypertension',
    'pregnant', 'pregnancy', 'maternal', 'child', 'nutrition', 'clinic', 'patient',
    'infection', 'wound', 'headache', 'asthma', 'tb', 'dengue', 'checkup',
)
GREETING_WORDS = (
    'hi', 'hello', 'hey', 'good morning', 'good afternoon', 'good evening',
)
GEMINI_MODEL = (os.environ.get('GEMINI_MODEL') or '').strip() or 'gemini-3.8-flash'
GEMINI_MODEL_CANDIDATES = tuple(dict.fromkeys(
    model if model.startswith('models/') else f'models/{model}'
    for model in (GEMINI_MODEL, 'gemini-3.8-flash', 'gemini-3.5-flash-lite')
))
GEMINI_API_VERSIONS = ('v1beta', 'v1')
AI_UPLOAD_MAX_BYTES = 10 * 1024 * 1024
AI_TEXT_MAX_CHARS = 20000
AI_IMAGE_MIME_TYPES = (
    'image/jpeg',
    'image/png',
    'image/webp',
    'image/heic',
    'image/heif',
)
AI_DOCUMENT_MIME_TYPES = ('application/pdf',)
AI_TEXT_MIME_TYPES = (
    'application/json',
    'application/xml',
    'application/x-yaml',
)
AI_TEXT_EXTENSIONS = (
    '.txt', '.md', '.csv', '.tsv', '.json', '.xml', '.yaml', '.yml',
    '.log', '.html', '.htm', '.ini', '.cfg',
)
SUPERVISED_CHAT_SYSTEM_PROMPT = (
    'You are the HealthBayan+ Supervised AI Chatbot, a screening assistant for '
    'Barangay Health Workers (BHWs) and administrators. A human BHW remains fully '
    'responsible for all clinical decisions; you support, never replace, their judgment.\n'
    'Goals:\n'
    '1. Ask targeted follow-up screening questions to complete data collection '
    '(onset, duration, severity, associated symptoms, red flags, medications, '
    'allergies, and relevant history).\n'
    '2. Use the selected patient context (age, category, and latest monitoring '
    'vitals) to make every question and alert specific to that patient.\n'
    '3. Provide concise risk alerts (Normal, At risk, or High risk) with a short '
    'reason, and practical low-cost health recommendations appropriate for barangay care.\n'
    'Rules:\n'
    '- Do not give a definitive diagnosis or prescribe medicines or dosages.\n'
    '- If you detect emergency red flags, clearly advise immediate referral to the '
    'nearest clinic or hospital.\n'
    '- Ask only one or two focused questions at a time, and build on previous answers.\n'
    '- Keep replies short and structured with brief bullet points.\n'
    '- If no patient is selected, ask the BHW to choose a patient before screening.\n'
    '- Treat all patient information as confidential.\n'
)


def normalize_patient_category(value):
    v = (value or '').strip().lower()
    if v == 'general':
        return 'adult'
    v = PATIENT_CARE_GROUP_ALIASES.get(v, v)
    if v not in PATIENT_CATEGORIES:
        return ''
    return v


def parse_patient_age(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        age = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError('Age must be a whole number.')
    if age < 0 or age > 150:
        raise ValueError('Age must be between 0 and 150.')
    return age


def _add_months(value, months):
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _immunization_due_date(date_of_birth, item):
    if not date_of_birth:
        return None
    if item.get('age_months') is not None:
        return _add_months(date_of_birth, int(item['age_months']))
    return date_of_birth + timedelta(days=int(item.get('age_days') or 0))


def _immunization_effective_dob(patient):
    """Use the recorded DOB, or estimate one from age when DOB is missing."""
    date_of_birth = patient.get('date_of_birth')
    if date_of_birth:
        return date_of_birth
    age = patient.get('age')
    if age is None or age == '':
        return None
    try:
        age_years = int(age)
    except (TypeError, ValueError):
        return None
    if age_years < 0:
        return None
    return _add_months(date.today(), -12 * age_years)


def _immunization_status(due_date, administered_date, today=None):
    if administered_date:
        return 'completed'
    if not due_date:
        return 'upcoming'
    today = today or date.today()
    if due_date < today:
        return 'overdue'
    if due_date == today:
        return 'due'
    return 'upcoming'


def _parse_iso_date(raw):
    text = (raw or '').strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        raise ValueError('Date must be in YYYY-MM-DD format.')


def _serialize_immunization_item(item):
    for key in ('due_date', 'administered_date'):
        value = item.get(key)
        if value and hasattr(value, 'isoformat'):
            item[key] = value.isoformat()
    return item


def _find_immunization_schedule_item(code):
    for item in CHILD_IMMUNIZATION_SCHEDULE:
        if item['code'] == code:
            return item
    return None


def _custom_immunization_code(vaccine_name, dose_label):
    """Stable code for catch-up/extra vaccines not in the DOH/EPI schedule."""
    key = f"{(vaccine_name or '').strip().lower()}|{(dose_label or '').strip().lower()}"
    digest = hashlib.sha1(key.encode('utf-8')).hexdigest()[:16].upper()
    return f'X_{digest}'


def _immunization_records_by_code(conn, patient_id):
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, vaccine_code, vaccine_name, dose_label, due_date,
                   administered_date, notes
            FROM child_immunizations
            WHERE patient_id = ?
            """,
            (patient_id,),
        )
        return {row['vaccine_code']: row for row in cursor.fetchall()}
    finally:
        cursor.close()


def _immunization_patient(conn, patient_id):
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, first_name, last_name, date_of_birth, age, patient_category
            FROM patients
            WHERE id = ?
            LIMIT 1
            """,
            (patient_id,),
        )
        return cursor.fetchone()
    finally:
        cursor.close()


def _ensure_child_immunization_schedule(conn, patient):
    """Create any missing DOH/EPI schedule rows for a child patient."""
    patient_id = patient.get('id')
    if not patient_id:
        return
    date_of_birth = _immunization_effective_dob(patient)
    cursor = conn.cursor()
    try:
        cursor.execute(
            'SELECT vaccine_code FROM child_immunizations WHERE patient_id = ?',
            (patient_id,),
        )
        existing_codes = {row[0] for row in cursor.fetchall()}
        missing = [
            item for item in CHILD_IMMUNIZATION_SCHEDULE
            if item['code'] not in existing_codes
        ]
        if not missing:
            return
        cursor.executemany(
            """
            INSERT INTO child_immunizations
              (patient_id, vaccine_code, vaccine_name, dose_label, due_date)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    patient_id,
                    item['code'],
                    item['name'],
                    item['dose'],
                    _immunization_due_date(date_of_birth, item),
                )
                for item in missing
            ],
        )
        conn.commit()
    finally:
        cursor.close()


def _build_immunization_payload(patient, records):
    date_of_birth = _immunization_effective_dob(patient)
    items = []
    scheduled_codes = set()
    for schedule_item in CHILD_IMMUNIZATION_SCHEDULE:
        scheduled_codes.add(schedule_item['code'])
        record = records.get(schedule_item['code']) or {}
        due_date = _immunization_due_date(date_of_birth, schedule_item) or record.get('due_date')
        administered_date = record.get('administered_date')
        item = {
            'vaccine_code': schedule_item['code'],
            'vaccine_name': schedule_item['name'],
            'dose_label': schedule_item['dose'],
            'age_label': schedule_item['age_label'],
            'due_date': due_date,
            'administered_date': administered_date,
            'notes': record.get('notes'),
            'record_id': record.get('id'),
            'status': _immunization_status(due_date, administered_date),
        }
        items.append(_serialize_immunization_item(item))
    extra_records = [
        record for code, record in records.items() if code not in scheduled_codes
    ]
    extra_records.sort(key=lambda row: row.get('id') or 0)
    for record in extra_records:
        due_date = record.get('due_date')
        administered_date = record.get('administered_date')
        item = {
            'vaccine_code': record.get('vaccine_code'),
            'vaccine_name': record.get('vaccine_name') or record.get('vaccine_code'),
            'dose_label': record.get('dose_label') or 'Additional dose',
            'age_label': 'Catch-up',
            'due_date': due_date,
            'administered_date': administered_date,
            'notes': record.get('notes'),
            'record_id': record.get('id'),
            'status': _immunization_status(due_date, administered_date),
            'is_custom': True,
        }
        items.append(_serialize_immunization_item(item))
    summary = {'total': len(items)}
    for status in ('completed', 'due', 'overdue', 'upcoming'):
        summary[status] = sum(1 for item in items if item['status'] == status)
    return items, summary


def _last_n_calendar_month_keys(n=6, end=None):
    today = end or date.today()
    y, m = today.year, today.month
    keys = []
    for _ in range(n):
        keys.append(f'{y:04d}-{m:02d}')
        m -= 1
        if m < 1:
            m = 12
            y -= 1
    keys.reverse()
    return keys


def _month_key_label(ym_key):
    y, mo = ym_key.split('-')
    return f'{_MONTH_SHORT[int(mo) - 1]} {y}'


PATIENT_CATEGORY_LABELS = {
    'child': 'Child',
    'maternal': 'Maternal',
    'adult': 'Adult',
    'elderly': 'Senior',
    'senior': 'Senior',
    'general': 'Adult',
}
MONITORING_RISK_LABELS = {
    'high_risk': 'High risk',
    'at_risk': 'At risk',
    'normal': 'Normal',
    'unknown': 'Unknown',
}


def _as_int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _patient_category_label(value):
    key = (value or '').strip().lower()
    return PATIENT_CATEGORY_LABELS.get(key, key.title() if key else '—')


def _age_from_dob(value):
    if not value:
        return ''
    try:
        born = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return ''
    today = date.today()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _table_exists(conn, table_name):
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
            (table_name,),
        )
        return cursor.fetchone() is not None
    except Error:
        return False
    finally:
        cursor.close()


def _monitoring_risk_from_notes(notes):
    text = (notes or '').lower()
    if 'high_risk' in text or 'high risk' in text:
        return 'high_risk'
    if 'at_risk' in text or 'at risk' in text:
        return 'at_risk'
    if 'status: normal' in text or 'status:normal' in text:
        return 'normal'
    return 'unknown'


def _monitoring_risk_filter(status):
    """Return (SQL fragment, params) for a validated monitoring risk filter."""
    normalized = (status or '').strip().lower().replace('-', '_').replace(' ', '_')
    high_sql = "(LOWER(IFNULL(v.notes, '')) LIKE ? OR LOWER(IFNULL(v.notes, '')) LIKE ?)"
    high_params = ['%high_risk%', '%high risk%']
    at_sql = "(LOWER(IFNULL(v.notes, '')) LIKE ? OR LOWER(IFNULL(v.notes, '')) LIKE ?)"
    at_params = ['%at_risk%', '%at risk%']
    normal_sql = "(LOWER(IFNULL(v.notes, '')) LIKE ? OR LOWER(IFNULL(v.notes, '')) LIKE ?)"
    normal_params = ['%status: normal%', '%status:normal%']
    if normalized == 'high_risk':
        return high_sql, high_params
    if normalized == 'at_risk':
        return f'{at_sql} AND NOT {high_sql}', at_params + high_params
    if normalized == 'normal':
        return (
            f'{normal_sql} AND NOT {high_sql} AND NOT {at_sql}',
            normal_params + high_params + at_params,
        )
    if normalized == 'unknown':
        return (
            f'NOT {high_sql} AND NOT {at_sql} AND NOT {normal_sql}',
            high_params + at_params + normal_params,
        )
    return '', []


def _csv_download(header, rows, filename):
    stream = StringIO()
    writer = csv.writer(stream, lineterminator='\r\n')
    writer.writerow(header)
    writer.writerows(rows)
    payload = ('\ufeff' + stream.getvalue()).encode('utf-8')
    return Response(
        payload,
        mimetype='text/csv',
        headers={
            'Content-Type': 'text/csv; charset=utf-8',
            'Content-Disposition': f'attachment; filename="{filename}"',
            'Cache-Control': 'no-store, no-cache, must-revalidate, max-age=0',
        },
    )


def _empty_health_stats():
    return {
        'status': 'ok',
        'generated_at': datetime.now().isoformat(sep=' ', timespec='seconds'),
        'total_patients': 0,
        'patients_by_category': {k: 0 for k in PATIENT_CATEGORIES},
        'patients_by_sex': {'female': 0, 'male': 0, 'other': 0, 'unknown': 0},
        'total_visits': 0,
        'visits_last_30_days': 0,
        'visits_by_month': [],
        'monitoring_logs': 0,
        'high_risk_logs': 0,
        'at_risk_logs': 0,
        'normal_logs': 0,
        'immunizations': {
            'total': 0,
            'completed': 0,
            'overdue': 0,
            'due': 0,
            'upcoming': 0,
        },
        'warnings': [],
    }


def _collect_admin_health_stats(conn):
    """Build dashboard statistics from the live patients/visit/immunization tables."""
    stats = _empty_health_stats()
    warnings = stats['warnings']

    if _table_exists(conn, 'patients'):
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT COUNT(*) AS c FROM patients')
            stats['total_patients'] = _as_int(cursor.fetchone()['c'])

            cursor.execute(
                'SELECT patient_category, COUNT(*) AS c FROM patients '
                'GROUP BY patient_category'
            )
            for row in cursor.fetchall():
                cat = normalize_patient_category(row.get('patient_category'))
                if cat in stats['patients_by_category']:
                    stats['patients_by_category'][cat] += _as_int(row.get('c'))

            cursor.execute('SELECT sex, COUNT(*) AS c FROM patients GROUP BY sex')
            for row in cursor.fetchall():
                sex = (row.get('sex') or 'unknown').strip().lower()
                if sex not in stats['patients_by_sex']:
                    sex = 'unknown'
                stats['patients_by_sex'][sex] += _as_int(row.get('c'))
        except Error as err:
            warnings.append(f'Could not read patient statistics: {err!s}')
        finally:
            cursor.close()
    else:
        warnings.append('patients table missing — restart the app to create it automatically')

    if _table_exists(conn, 'patient_visit_logs'):
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT COUNT(*) AS c FROM patient_visit_logs')
            stats['total_visits'] = _as_int(cursor.fetchone()['c'])

            cursor.execute(
                """
                SELECT COUNT(*) AS c FROM patient_visit_logs
                WHERE visited_at >= datetime('now', '-30 days')
                """
            )
            stats['visits_last_30_days'] = _as_int(cursor.fetchone()['c'])

            month_keys = _last_n_calendar_month_keys(6)
            start_date = month_keys[0] + '-01'
            cursor.execute(
                """
                SELECT strftime('%Y-%m', visited_at) AS ym, COUNT(*) AS c
                FROM patient_visit_logs
                WHERE visited_at >= ?
                GROUP BY ym
                """,
                (start_date,),
            )
            counts = {row['ym']: _as_int(row['c']) for row in cursor.fetchall()}
            # If there are no visits in the current six-month window, anchor the
            # chart on the latest month that actually has activity so old data
            # still renders instead of showing an empty chart.
            if not any(counts.values()):
                cursor.execute('SELECT MAX(visited_at) AS latest FROM patient_visit_logs')
                latest_row = cursor.fetchone() or {}
                latest = latest_row.get('latest')
                if latest and latest.date() < date.today().replace(day=1):
                    month_keys = _last_n_calendar_month_keys(6, end=latest)
                    start_date = month_keys[0] + '-01'
                    cursor.execute(
                        """
                        SELECT strftime('%Y-%m', visited_at) AS ym, COUNT(*) AS c
                        FROM patient_visit_logs
                        WHERE visited_at >= ?
                        GROUP BY ym
                        """,
                        (start_date,),
                    )
                    counts = {row['ym']: _as_int(row['c']) for row in cursor.fetchall()}
            stats['visits_by_month'] = [
                {'key': k, 'label': _month_key_label(k), 'count': counts.get(k, 0)}
                for k in month_keys
            ]

            cursor.execute(
                """
                SELECT COUNT(*) AS c FROM patient_visit_logs v
                WHERE LOWER(IFNULL(v.visit_type, '')) LIKE ?
                """,
                ('%monitoring%',),
            )
            stats['monitoring_logs'] = _as_int(cursor.fetchone()['c'])
            for status in ('high_risk', 'at_risk', 'normal'):
                clause, params = _monitoring_risk_filter(status)
                cursor.execute(
                    'SELECT COUNT(*) AS c FROM patient_visit_logs v '
                    "WHERE LOWER(IFNULL(v.visit_type, '')) LIKE ? AND " + clause,
                    tuple(['%monitoring%'] + params),
                )
                stats[f'{status}_logs'] = _as_int(cursor.fetchone()['c'])
        except Error as err:
            warnings.append(f'Could not read visit statistics: {err!s}')
        finally:
            cursor.close()
    else:
        warnings.append('patient_visit_logs table missing — restart the app to create it automatically')
        stats['visits_by_month'] = [
            {'key': k, 'label': _month_key_label(k), 'count': 0}
            for k in _last_n_calendar_month_keys(6)
        ]

    if _table_exists(conn, 'child_immunizations'):
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT
                  COUNT(*) AS total,
                  SUM(administered_date IS NOT NULL) AS completed,
                  SUM(administered_date IS NULL AND due_date IS NOT NULL
                      AND due_date < date('now')) AS overdue,
                  SUM(administered_date IS NULL AND due_date = date('now')) AS due,
                  SUM(administered_date IS NULL AND
                      (due_date IS NULL OR due_date > date('now'))) AS upcoming
                FROM child_immunizations
                """
            )
            row = cursor.fetchone() or {}
            stats['immunizations'] = {
                'total': _as_int(row.get('total')),
                'completed': _as_int(row.get('completed')),
                'overdue': _as_int(row.get('overdue')),
                'due': _as_int(row.get('due')),
                'upcoming': _as_int(row.get('upcoming')),
            }
        except Error as err:
            warnings.append(f'Could not read immunization statistics: {err!s}')
        finally:
            cursor.close()
    else:
        warnings.append('child_immunizations table missing — restart the app to create it automatically')

    return stats


def api_response(success, message, code=200):
    status = 'ok' if success else 'error'
    return jsonify({'status': status, 'message': message}), code


def admin_must_be_logged_in():
    if not session.get('admin_email'):
        return False
    return True


def bhw_must_be_logged_in():
    if not session.get('user_id'):
        return False
    role = (session.get('user_role') or '').strip().upper()
    return role == 'BHW'


def _clear_user_session():
    for key in ('user_id', 'user_email', 'user_role', 'user_first_name', 'user_last_name', 'user_age'):
        session.pop(key, None)


def _gemini_api_key():
    return (os.environ.get('GEMINI_API_KEY') or '').strip()


def _is_medical_prompt(prompt):
    p = (prompt or '').strip().lower()
    if not p:
        return False
    return any(k in p for k in MEDICAL_KEYWORDS)


def _is_greeting_prompt(prompt):
    p = (prompt or '').strip().lower()
    if not p:
        return False
    normalized = ' '.join(p.split())
    return normalized in GREETING_WORDS


def _gemini_generate_content(payload):
    """Never raise: always return (body, error) so routes can fall back cleanly."""
    try:
        return _gemini_generate_content_impl(payload)
    except Exception as e:
        app.logger.exception('Gemini helper error: %s', e)
        return None, 'Gemini service is temporarily unavailable.'


def _gemini_generate_content_impl(payload):
    api_key = _gemini_api_key()
    if not api_key:
        return None, 'Gemini API key is not configured on the server.'
    last_err = 'Gemini request failed.'

    discovered = []
    for version in GEMINI_API_VERSIONS:
        req = urlrequest.Request(
            f'https://generativelanguage.googleapis.com/{version}/models?key={api_key}',
            method='GET',
        )
        try:
            with urlrequest.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode('utf-8'))
            models = body.get('models') or []
            for m in models:
                name = (m.get('name') or '').strip()
                methods = m.get('supportedGenerationMethods') or []
                if name and 'generateContent' in methods:
                    discovered.append((version, name))
        except Exception:
            continue

    try_order = []
    seen = set()
    for version, name in discovered:
        key = (version, name)
        if key not in seen:
            try_order.append((version, name))
            seen.add(key)
    for version in GEMINI_API_VERSIONS:
        for name in GEMINI_MODEL_CANDIDATES:
            key = (version, name)
            if key not in seen:
                try_order.append((version, name))
                seen.add(key)

    for version, model_name in try_order:
        req = urlrequest.Request(
            f'https://generativelanguage.googleapis.com/{version}/{model_name}:generateContent?key={api_key}',
            data=json.dumps(payload).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        try:
            with urlrequest.urlopen(req, timeout=12) as resp:
                body = json.loads(resp.read().decode('utf-8'))
            return body, None
        except urlerror.HTTPError as e:
            try:
                detail = e.read().decode('utf-8')
            except Exception:
                detail = ''
            last_err = f'Gemini request failed ({e.code}) on {version}/{model_name}. {detail[:220]}'
            continue
        except Exception as e:
            last_err = f'Gemini request failed on {version}/{model_name}: {e!s}'
            continue
    return None, last_err


def _extract_gemini_text(body):
    if not isinstance(body, dict):
        return None
    candidates = body.get('candidates') or []
    if not candidates or not isinstance(candidates[0], dict):
        return None
    parts = ((candidates[0].get('content') or {}).get('parts') or [])
    text = '\n\n'.join([(p.get('text') or '').strip() for p in parts if (p.get('text') or '').strip()]).strip()
    return text or None


def _classify_medical_prompt(prompt):
    classify_payload = {
        'contents': [
            {
                'parts': [
                    {
                        'text': (
                            'Classify the user prompt as MEDICAL or NON_MEDICAL. '
                            'Reply with exactly one token: MEDICAL or NON_MEDICAL.\n\n'
                            f'Prompt: {prompt}'
                        )
                    }
                ]
            }
        ],
        'generationConfig': {
            'temperature': 0,
            'maxOutputTokens': 8,
        },
    }
    body, err = _gemini_generate_content(classify_payload)
    if err:
        return None, err
    text = (_extract_gemini_text(body) or '').upper()
    if 'MEDICAL' in text and 'NON_MEDICAL' not in text:
        return True, None
    if 'NON_MEDICAL' in text:
        return False, None
    return None, 'Could not classify prompt.'


def _build_ai_attachment_part(file_storage):
    filename = (getattr(file_storage, 'filename', '') or '').strip()
    if not filename:
        return None, 'Attached file has no name.'
    data = file_storage.read(AI_UPLOAD_MAX_BYTES + 1)
    if not data:
        return None, 'Attached file is empty.'
    if len(data) > AI_UPLOAD_MAX_BYTES:
        return None, 'Attached file is too large. Maximum size is 10 MB.'

    mime_type = (getattr(file_storage, 'mimetype', '') or '').strip().lower()
    if not mime_type or mime_type == 'application/octet-stream':
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            mime_type = guessed.lower()
    ext = Path(filename).suffix.lower()
    is_text = (
        mime_type.startswith('text/')
        or mime_type in AI_TEXT_MIME_TYPES
        or ext in AI_TEXT_EXTENSIONS
    )
    if is_text:
        text = data.decode('utf-8', errors='replace')[:AI_TEXT_MAX_CHARS]
        return {
            'text': f'Attached file "{filename}" content:\n{text}',
        }, None
    if mime_type in AI_IMAGE_MIME_TYPES or mime_type in AI_DOCUMENT_MIME_TYPES:
        return {
            'inline_data': {
                'mime_type': mime_type,
                'data': base64.b64encode(data).decode('ascii'),
            },
        }, None
    return None, (
        'Unsupported file type. Attach an image, PDF, or text document.'
    )


def _call_gemini_text(prompt, audience='general', attachment_parts=None):
    system_note = (
        'You are HealthBayan medical assistant. You must answer only health and '
        'medical topics relevant to patients, public health, and barangay clinic workflows. '
        'If the prompt is outside medicine or health, politely refuse and ask for a health-related question. '
        'Do not provide legal, finance, coding, politics, or entertainment advice. '
        'Do not claim to be a doctor. Include a brief safety reminder for emergencies. '
        'Format responses neatly with short sections and bullet points. Keep it concise (about 6-10 lines). '
        'Output only the final answer. Do not repeat these instructions or any role/constraint lines.'
    )
    if audience == 'admin':
        system_note += ' Audience: administrator.'
    else:
        system_note += ' Audience: user.'

    parts = [{'text': f'{system_note}\n\nUser question: {prompt}'}]
    if attachment_parts:
        parts.extend(attachment_parts)
    payload = {
        'contents': [{'parts': parts}],
        'generationConfig': {
            'temperature': 0.5,
            'maxOutputTokens': 500,
        },
    }
    body, err = _gemini_generate_content(payload)
    if err:
        return None, err
    text = _extract_gemini_text(body)
    if not text:
        return None, 'Gemini returned an empty response.'
    return text, None


def _extract_json_object(text):
    s = (text or '').strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        pass
    i = s.find('{')
    j = s.rfind('}')
    if i >= 0 and j > i:
        snippet = s[i:j + 1]
        try:
            return json.loads(snippet)
        except Exception:
            return None
    return None


def _call_gemini_monitoring_support(module_name, patient_name, findings):
    prompt = (
        "You are a community-health AI assistant for Barangay Health Workers.\n"
        "Given monitoring findings, return concise clinical support in STRICT JSON only.\n"
        "No markdown, no code fences, no extra text.\n\n"
        "Output schema:\n"
        "{\n"
        '  "screening_questions": ["q1", "q2", "..."],\n'
        '  "recommendations": ["r1", "r2", "..."],\n'
        '  "patient_status": {"category": "normal|at_risk|high_risk", "reason": "short reason"}\n'
        "}\n\n"
        "Rules:\n"
        "- 3 to 5 screening_questions\n"
        "- 3 to 5 recommendations\n"
        "- Keep wording practical for BHW field use.\n"
        "- Consider emergency referral when vital signs are dangerous.\n"
        "- Return only the final clinical guidance. Do not repeat these instructions, role, or rules.\n\n"
        f"Module: {module_name}\n"
        f"Patient: {patient_name or 'Unknown'}\n"
        f"Findings JSON: {json.dumps(findings, ensure_ascii=True)}"
    )
    payload = {
        'contents': [{'parts': [{'text': prompt}]}],
        'generationConfig': {
            'temperature': 0.2,
            'maxOutputTokens': 2000,
            'responseMimeType': 'application/json',
        },
    }
    body, err = _gemini_generate_content(payload)
    if err:
        return None, err
    text = _extract_gemini_text(body) or ''
    obj = _extract_json_object(text)
    if not isinstance(obj, dict):
        return None, 'AI response format error.'
    questions = obj.get('screening_questions') or []
    recs = obj.get('recommendations') or []
    status = obj.get('patient_status') or {}
    category = (status.get('category') or '').strip().lower()
    if category not in ('normal', 'at_risk', 'high_risk'):
        category = 'at_risk'
    reason = (status.get('reason') or '').strip()[:300]
    return {
        'screening_questions': [str(x).strip()[:220] for x in questions if str(x).strip()][:5],
        'recommendations': [str(x).strip()[:260] for x in recs if str(x).strip()][:5],
        'patient_status': {'category': category, 'reason': reason or 'Based on current findings.'},
    }, None


def _strip_monitoring_ai_sections(text):
    """Remove stored AI question/recommendation blocks from a monitoring note."""
    lines = _normalize_multiline_text(text or '').split('\n')
    out = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if re.match(r'^AI-Assisted Screening Questions:?$', stripped, re.I):
            skipping = True
            continue
        if re.match(r'^AI-Generated Health Recommendations:?$', stripped, re.I):
            skipping = True
            continue
        if skipping and re.match(r'^Automated Categorization:?$', stripped, re.I):
            skipping = False
            out.append(line)
            continue
        if not skipping:
            out.append(line)
    return '\n'.join(out).strip()


def _monitoring_notes_with_ai(text, questions, recommendations):
    """Return monitoring notes with the AI question/recommendation blocks filled."""
    base = _strip_monitoring_ai_sections(text)
    q_lines = [f'- {q}' for q in (questions or []) if str(q).strip()] or ['- Not generated.']
    r_lines = [f'- {r}' for r in (recommendations or []) if str(r).strip()] or ['- Not generated.']
    block = [
        'AI-Assisted Screening Questions:',
        *q_lines,
        '',
        'AI-Generated Health Recommendations:',
        *r_lines,
    ]
    lines = base.split('\n') if base else []
    cat_index = None
    for idx, line in enumerate(lines):
        if re.match(r'^Automated Categorization:?$', line.strip(), re.I):
            cat_index = idx
            break
    if cat_index is None:
        if lines and lines[-1].strip():
            lines.append('')
        lines.extend(block)
    else:
        if cat_index == 0 or lines[cat_index - 1].strip():
            lines.insert(cat_index, '')
            cat_index += 1
        lines[cat_index:cat_index] = block + ['']
    return '\n'.join(lines).strip('\n')


def _call_gemini_monitoring_record_ai(category, visit_type, notes, age=None):
    findings = _strip_monitoring_ai_sections(notes)
    category_label = _patient_category_label(category) if category else 'unknown'
    age_label = age if age not in (None, '') else 'unknown'
    prompt = (
        "HealthBayan BHW monitoring record. Reply with STRICT JSON only.\n"
        'Schema: {"screening_questions":["..."],"recommendations":["..."]}\n'
        "Rules: 2-4 concise screening questions; 2-4 practical recommendations; "
        "base them on the patient's age, category, monitoring type, and recorded "
        "vitals/metrics/notes; no markdown.\n"
        f"Category: {category_label}\n"
        f"Patient age: {age_label}\n"
        f"Monitoring type: {visit_type or 'monitoring'}\n"
        f"Findings: {(findings or '')[:1200]}"
    )
    payload = {
        'contents': [{'parts': [{'text': prompt}]}],
        'generationConfig': {
            'temperature': 0.2,
            'maxOutputTokens': 400,
            'responseMimeType': 'application/json',
        },
    }
    body, err = _gemini_generate_content(payload)
    if err:
        return None, err
    text = _extract_gemini_text(body) or ''
    obj = _extract_json_object(text)
    if not isinstance(obj, dict):
        return None, 'AI response format error.'
    questions = obj.get('screening_questions') or []
    recs = obj.get('recommendations') or []
    return {
        'screening_questions': [str(x).strip()[:200] for x in questions if str(x).strip()][:4],
        'recommendations': [str(x).strip()[:240] for x in recs if str(x).strip()][:4],
    }, None


def _monitoring_record_ai_fields(category, visit_type, notes, age=None):
    """Generate AI fields for monitoring visits; return (questions_json, recommendations_json, error)."""
    if 'monitoring' not in (visit_type or '').lower():
        return None, None, None
    data, err = _call_gemini_monitoring_record_ai(category, visit_type, notes, age)
    if err:
        return None, None, err
    if not data:
        return None, None, 'AI returned no insights.'
    questions = data.get('screening_questions') or []
    recs = data.get('recommendations') or []
    if not questions and not recs:
        return None, None, 'AI returned no insights.'
    return (
        json.dumps(questions, ensure_ascii=True) if questions else None,
        json.dumps(recs, ensure_ascii=True) if recs else None,
        None,
    )


_VITAL_LABEL_PATTERN = re.compile(
    r'^(bp|blood pressure|systolic|systolic pressure|diastolic|diastolic pressure|'
    r'heart rate|hr|pulse|pr|temperature|temp|weight|wt|glucose|blood sugar|fbs|'
    r'fasting blood sugar|random blood sugar)\b[\s:\-]+(.+)$',
    re.I,
)


def _clean_vital_value(value):
    """Normalise a recorded vital value and reject placeholders."""
    text = (value or '').strip()
    if not text:
        return ''
    text = re.sub(r'\s+over\s+', '/', text, flags=re.I)
    if not re.search(r'\d', text):
        return ''
    return text


def _extract_patient_vitals(notes):
    """Pull blood pressure, heart rate, temperature, weight, and glucose from notes."""
    vitals = {}
    for raw_line in _normalize_multiline_text(notes or '').split('\n'):
        line = raw_line.strip().lstrip('-*•').strip()
        match = re.match(r'^([^:]{1,40}):\s*(.+)$', line)
        label = ''
        value = ''
        if match:
            label = match.group(1).strip().lower()
            value = match.group(2).strip()
        else:
            fallback = _VITAL_LABEL_PATTERN.match(line)
            if fallback:
                label = fallback.group(1).strip().lower()
                value = fallback.group(2).strip()
        value = _clean_vital_value(value)
        if not label or not value:
            continue
        if label in ('bp', 'blood pressure') or label.startswith('bp '):
            vitals['blood_pressure'] = value
        elif label in ('systolic', 'systolic pressure', 'bp systolic'):
            vitals['systolic'] = value
        elif label in ('diastolic', 'diastolic pressure', 'bp diastolic'):
            vitals['diastolic'] = value
        elif label in ('heart rate', 'hr', 'pulse', 'pr') or label.startswith('heart rate'):
            vitals['heart_rate'] = value
        elif label in ('temperature', 'temperature (c)', 'temp', 'temp (c)'):
            vitals['temperature'] = value
        elif label in ('weight', 'weight (kg)', 'wt'):
            vitals['weight'] = value
        elif label in (
            'glucose',
            'blood sugar',
            'fbs',
            'fasting blood sugar',
            'random blood sugar',
        ) or label.startswith('glucose'):
            vitals['glucose'] = value

    systolic = vitals.pop('systolic', None)
    diastolic = vitals.pop('diastolic', None)
    if 'blood_pressure' not in vitals and systolic and diastolic:
        vitals['blood_pressure'] = f'{systolic}/{diastolic}'
    return vitals


def _latest_patient_vitals(conn, patient_id, limit=20):
    """Return the most recent recorded vital for each metric for a patient."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT visit_type, notes
            FROM patient_visit_logs
            WHERE patient_id = ?
              AND IFNULL(notes, '') <> ''
            ORDER BY
              CASE
                WHEN LOWER(IFNULL(visit_type, '')) LIKE '%monitoring%'
                  OR LOWER(IFNULL(visit_type, '')) LIKE '%vitals%' THEN 0
                ELSE 1
              END,
              visited_at DESC, id DESC
            LIMIT ?
            """,
            (patient_id, limit),
        )
        rows = cursor.fetchall()
    except Error:
        return {}
    finally:
        cursor.close()
    vitals = {}
    for row in rows:
        notes = _strip_monitoring_ai_sections(row.get('notes') or '')
        for key, value in _extract_patient_vitals(notes).items():
            if key not in vitals:
                vitals[key] = value
    return vitals


def _latest_health_visit(conn, patient_id):
    """Return the latest recorded visit so recommendations can fall back to it."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT visited_at, visit_type, chief_complaint, notes
            FROM patient_visit_logs
            WHERE patient_id = ?
            ORDER BY
              CASE
                WHEN LOWER(IFNULL(visit_type, '')) LIKE '%monitoring%'
                  OR LOWER(IFNULL(visit_type, '')) LIKE '%vitals%' THEN 0
                ELSE 1
              END,
              visited_at DESC, id DESC
            LIMIT 1
            """,
            (patient_id,),
        )
        row = cursor.fetchone()
    except Error:
        row = None
    finally:
        cursor.close()
    return row


AGE_GROUP_DEFINITIONS = (
    ('child', 'Children (0-12)'),
    ('adolescent', 'Adolescents (13-17)'),
    ('adult', 'Adults (18-59)'),
    ('senior', 'Seniors (60+)'),
    ('unknown', 'Unknown age'),
)

GENDER_DEFINITIONS = (
    ('female', 'Female'),
    ('male', 'Male'),
    ('other', 'Other'),
    ('unknown', 'Unknown'),
)

HEATMAP_METRICS = (
    {'key': 'bp', 'label': 'Blood pressure', 'threshold': 'Systolic ≥ 130 or diastolic ≥ 85'},
    {'key': 'glucose', 'label': 'Glucose', 'threshold': '≥ 180 or < 70 mg/dL'},
    {'key': 'temperature', 'label': 'Temperature', 'threshold': '≥ 38 or < 36 °C'},
    {'key': 'heart_rate', 'label': 'Heart rate', 'threshold': '> 100 or < 60 bpm'},
)


def _age_group_key(age):
    if age is None or age == '':
        return 'unknown'
    try:
        value = int(age)
    except (TypeError, ValueError):
        return 'unknown'
    if value < 0:
        return 'unknown'
    if value <= 12:
        return 'child'
    if value <= 17:
        return 'adolescent'
    if value <= 59:
        return 'adult'
    return 'senior'


def _first_vital_number(value):
    if value is None:
        return None
    match = re.search(r'-?\d+(?:\.\d+)?', str(value).replace(',', '.'))
    if not match:
        return None
    try:
        return float(match.group())
    except ValueError:
        return None


def _parse_blood_pressure(value):
    if value is None:
        return None, None
    match = re.search(r'(\d{2,3})\s*/\s*(\d{2,3})', str(value))
    if not match:
        return None, None
    try:
        return float(match.group(1)), float(match.group(2))
    except ValueError:
        return None, None


def _gender_key(value):
    key = (value or '').strip().lower()
    if key in ('female', 'f'):
        return 'female'
    if key in ('male', 'm'):
        return 'male'
    if key == 'other':
        return 'other'
    return 'unknown'


def _classify_vitals(vitals):
    """Classify latest patient vitals into normal/elevated/high risk levels."""
    systolic, diastolic = _parse_blood_pressure(vitals.get('blood_pressure'))
    glucose = _first_vital_number(vitals.get('glucose'))
    temperature = _first_vital_number(vitals.get('temperature'))
    heart_rate = _first_vital_number(vitals.get('heart_rate'))
    weight = _first_vital_number(vitals.get('weight'))

    metrics = {
        'bp': {'level': 'unknown', 'value': None},
        'glucose': {'level': 'unknown', 'value': glucose},
        'temperature': {'level': 'unknown', 'value': temperature},
        'heart_rate': {'level': 'unknown', 'value': heart_rate},
        'weight': {'level': 'unknown', 'value': weight},
    }

    if systolic is not None and diastolic is not None:
        metrics['bp']['value'] = {'systolic': systolic, 'diastolic': diastolic}
        if systolic >= 140 or diastolic >= 90:
            metrics['bp']['level'] = 'high'
        elif systolic >= 130 or diastolic >= 85:
            metrics['bp']['level'] = 'elevated'
        else:
            metrics['bp']['level'] = 'normal'

    if glucose is not None:
        if glucose >= 250 or glucose < 60:
            metrics['glucose']['level'] = 'high'
        elif glucose >= 180 or glucose < 70:
            metrics['glucose']['level'] = 'elevated'
        else:
            metrics['glucose']['level'] = 'normal'

    if temperature is not None:
        if temperature >= 39.5 or temperature < 35:
            metrics['temperature']['level'] = 'high'
        elif temperature >= 38 or temperature < 36:
            metrics['temperature']['level'] = 'elevated'
        else:
            metrics['temperature']['level'] = 'normal'

    if heart_rate is not None:
        if heart_rate < 50 or heart_rate > 120:
            metrics['heart_rate']['level'] = 'high'
        elif heart_rate < 60 or heart_rate > 100:
            metrics['heart_rate']['level'] = 'elevated'
        else:
            metrics['heart_rate']['level'] = 'normal'

    if weight is not None:
        metrics['weight']['level'] = 'monitored'

    levels = [
        item['level']
        for key, item in metrics.items()
        if key != 'weight' and item['level'] != 'unknown'
    ]
    if 'high' in levels:
        overall = 'high'
    elif 'elevated' in levels:
        overall = 'elevated'
    elif levels:
        overall = 'normal'
    else:
        overall = 'unknown'

    return {
        'metrics': metrics,
        'overall': overall,
        'systolic': systolic,
        'diastolic': diastolic,
    }


def _local_health_recommendation(vitals, context, latest_visit):
    """Build a practical recommendation when AI support is unavailable."""
    risk = _classify_vitals(vitals or {})
    metrics = risk.get('metrics') or {}
    status = risk.get('overall') or 'unknown'

    if status == 'unknown':
        latest_notes = _strip_monitoring_ai_sections((latest_visit or {}).get('notes') or '')
        note_status = _monitoring_risk_from_notes(latest_notes)
        status = {
            'high_risk': 'high',
            'at_risk': 'elevated',
            'normal': 'normal',
        }.get(note_status, 'unknown')

    if status == 'high':
        summary = 'The latest readings suggest a high-risk result and need prompt follow-up.'
    elif status == 'elevated':
        summary = 'Some readings are outside the expected range and should be monitored closely.'
    elif status == 'normal':
        summary = 'The latest recorded readings are within the expected range. Continue routine monitoring.'
    else:
        summary = 'Keep recording vitals at each visit so trends can be reviewed.'

    recommendations = []
    bp_level = (metrics.get('bp') or {}).get('level')
    if bp_level in ('elevated', 'high'):
        recommendations.append(
            'Recheck blood pressure after a short rest and repeat the reading if it stays elevated.'
        )
        if bp_level == 'high':
            recommendations.append(
                'Arrange a same-day referral or consultation for the high blood pressure reading.'
            )
        else:
            recommendations.append(
                'Advise less salt, regular activity, and a follow-up blood pressure check.'
            )
    glucose_level = (metrics.get('glucose') or {}).get('level')
    if glucose_level in ('elevated', 'high'):
        recommendations.append(
            'Review diet and medication adherence, then schedule a fasting glucose follow-up.'
        )
    temperature_level = (metrics.get('temperature') or {}).get('level')
    if temperature_level in ('elevated', 'high'):
        recommendations.append(
            'Monitor temperature, encourage fluids, and refer if fever persists or worsens.'
        )
    heart_level = (metrics.get('heart_rate') or {}).get('level')
    if heart_level in ('elevated', 'high'):
        recommendations.append(
            'Recheck the resting heart rate and ask about palpitations, dizziness, or chest pain.'
        )
    if metrics.get('weight', {}).get('value') is not None:
        recommendations.append(
            'Continue tracking weight and nutrition at each monitoring visit.'
        )

    if not recommendations:
        if status == 'high':
            recommendations.append('Refer the patient for prompt clinical assessment today.')
        elif status == 'elevated':
            recommendations.append('Schedule a follow-up monitoring visit and recheck the abnormal readings.')
        else:
            recommendations.append('Continue routine monitoring and record any new symptoms.')

    category = (context or {}).get('category') if context else ''
    category_label = _patient_category_label(category) if category else 'Patient'
    recommendations.append(
        f'Review the {category_label.lower()} care plan and record any changes in the next visit.'
    )
    return {'summary': summary, 'recommendations': recommendations[:5]}


def _new_vitals_group(key, label):
    return {
        'key': key,
        'label': label,
        'patient_count': 0,
        'with_vitals': 0,
        'risk_counts': {'normal': 0, 'elevated': 0, 'high': 0, 'unknown': 0},
        'metrics': {
            'weight': [],
            'temperature': [],
            'glucose': [],
            'systolic': [],
            'diastolic': [],
            'heart_rate': [],
        },
        'flags': {
            'bp': {'total': 0, 'flagged': 0},
            'glucose': {'total': 0, 'flagged': 0},
            'temperature': {'total': 0, 'flagged': 0},
            'heart_rate': {'total': 0, 'flagged': 0},
        },
    }


def _average(values):
    if not values:
        return None
    return round(sum(values) / len(values), 1)


def _heat_level(percent, total):
    if not total:
        return 'none'
    if percent >= 50:
        return 'high'
    if percent >= 25:
        return 'moderate'
    if percent > 0:
        return 'low'
    return 'none'


def _risk_level_from_counts(risk_counts, with_vitals):
    if not with_vitals:
        return 'none'
    high = risk_counts.get('high', 0)
    elevated = risk_counts.get('elevated', 0)
    if high / with_vitals >= 0.25:
        return 'high'
    if (high + elevated) / with_vitals >= 0.5:
        return 'moderate'
    if high + elevated > 0:
        return 'low'
    return 'normal'


def _finalize_vitals_group(group):
    averages = {key: _average(values) for key, values in group['metrics'].items()}
    flags = {}
    for key, item in group['flags'].items():
        total = item['total']
        flagged = item['flagged']
        percent = round((flagged / total) * 100) if total else 0
        flags[key] = {
            'total': total,
            'flagged': flagged,
            'percent': percent,
            'level': _heat_level(percent, total),
        }
    assessed = group['with_vitals'] or sum(
        group['risk_counts'].get(key, 0) for key in ('normal', 'elevated', 'high')
    )
    return {
        'key': group['key'],
        'label': group['label'],
        'patient_count': group['patient_count'],
        'with_vitals': group['with_vitals'],
        'risk_counts': group['risk_counts'],
        'averages': averages,
        'flags': flags,
        'risk_level': _risk_level_from_counts(group['risk_counts'], assessed),
    }


def _apply_vitals_to_group(group, risk):
    metrics = risk['metrics']
    group['patient_count'] += 1
    has_vitals = risk['systolic'] is not None or any(
        metrics[key]['value'] is not None
        for key in ('weight', 'temperature', 'glucose', 'heart_rate')
    )
    if has_vitals:
        group['with_vitals'] += 1
    group['risk_counts'][risk['overall']] += 1

    for key in ('weight', 'temperature', 'glucose', 'heart_rate'):
        value = metrics[key]['value']
        if value is not None:
            group['metrics'][key].append(float(value))
    if risk['systolic'] is not None:
        group['metrics']['systolic'].append(risk['systolic'])
    if risk['diastolic'] is not None:
        group['metrics']['diastolic'].append(risk['diastolic'])

    for key in ('bp', 'glucose', 'temperature', 'heart_rate'):
        level = metrics[key]['level']
        if level == 'unknown':
            continue
        group['flags'][key]['total'] += 1
        if level in ('elevated', 'high'):
            group['flags'][key]['flagged'] += 1


SITIO_NAME_ALIASES = (
    ('Sitio Nangka', ('nangka',)),
    ('Sitio Tambis', ('tambis',)),
    ('Sitio Pilapil', ('pilapil',)),
)


def _patient_sitio_label(patient):
    """Map an address/barangay to a known sitio, keeping other labels intact."""
    address = (patient.get('address_line') or '').strip()
    barangay = (patient.get('barangay') or '').strip()
    combined = ' '.join(part for part in (address, barangay) if part).strip()
    lowered = combined.lower()

    for label, aliases in SITIO_NAME_ALIASES:
        if any(alias in lowered for alias in aliases):
            return label

    match = re.search(
        r'sitio\s+([a-z0-9.\-\']+(?:\s+[a-z0-9.\-\']+){0,2})',
        combined,
        re.I,
    )
    if match:
        words = ' '.join(match.group(1).split())
        if words:
            return f'Sitio {words.title()}'

    if barangay:
        return barangay
    if address:
        return address
    return 'Unspecified'


def _collect_geographical_health_report(conn):
    """Aggregate latest patient vitals by sitio/barangay, age group, and gender."""
    report = {
        'status': 'ok',
        'generated_at': datetime.now().isoformat(sep=' ', timespec='seconds'),
        'totals': {
            'patients': 0,
            'with_vitals': 0,
            'visits': 0,
            'risk_counts': {'normal': 0, 'elevated': 0, 'high': 0, 'unknown': 0},
        },
        'groups': {'barangay': [], 'age_group': [], 'gender': []},
        'heatmap': {'sitios': [], 'metrics': list(HEATMAP_METRICS)},
        'warnings': [],
    }
    warnings = report['warnings']

    if not _table_exists(conn, 'patients'):
        warnings.append('patients table missing — restart the app to create it automatically')
        return report

    age_groups = {key: _new_vitals_group(key, label) for key, label in AGE_GROUP_DEFINITIONS}
    gender_groups = {key: _new_vitals_group(key, label) for key, label in GENDER_DEFINITIONS}
    barangay_groups = {}
    for sitio_label, _aliases in SITIO_NAME_ALIASES:
        sitio_key = sitio_label.lower()
        barangay_groups[sitio_key] = _new_vitals_group(sitio_key, sitio_label)

    has_visits = _table_exists(conn, 'patient_visit_logs')
    cursor = conn.cursor()
    try:
        if has_visits:
            cursor.execute('SELECT COUNT(*) AS c FROM patient_visit_logs')
            report['totals']['visits'] = _as_int(cursor.fetchone()['c'])
            cursor.execute(
                """
                SELECT p.id AS patient_id, p.first_name, p.last_name, p.sex,
                       p.age, p.date_of_birth, p.address_line, p.barangay,
                       v.notes
                FROM patients p
                LEFT JOIN patient_visit_logs v ON v.patient_id = p.id
                ORDER BY p.id ASC, v.visited_at DESC, v.id DESC
                """
            )
        else:
            warnings.append('patient_visit_logs table missing — vitals cannot be read')
            cursor.execute(
                """
                SELECT id AS patient_id, first_name, last_name, sex, age,
                       date_of_birth, address_line, barangay
                FROM patients
                ORDER BY id ASC
                """
            )
        rows = cursor.fetchall()
    except Error as err:
        warnings.append(f'Could not read geographical health data: {err!s}')
        return report
    finally:
        cursor.close()

    patients = {}
    for row in rows:
        patient_id = row.get('patient_id')
        if patient_id not in patients:
            patients[patient_id] = {
                'sex': row.get('sex'),
                'age': row.get('age'),
                'date_of_birth': row.get('date_of_birth'),
                'address_line': row.get('address_line'),
                'barangay': row.get('barangay'),
                'latest_notes': None,
                'vitals': {},
            }
        notes = _strip_monitoring_ai_sections(row.get('notes') or '')
        if not notes:
            continue
        if patients[patient_id]['latest_notes'] is None:
            patients[patient_id]['latest_notes'] = notes
        for key, value in _extract_patient_vitals(notes).items():
            if key not in patients[patient_id]['vitals']:
                patients[patient_id]['vitals'][key] = value

    for patient in patients.values():
        age_value = patient.get('age')
        if age_value in (None, ''):
            computed = _age_from_dob(patient.get('date_of_birth'))
            age_value = computed if computed != '' else None
        age_key = _age_group_key(age_value)
        gender_key = _gender_key(patient.get('sex'))

        sitio_label = _patient_sitio_label(patient)
        sitio_key = sitio_label.lower()
        if sitio_key not in barangay_groups:
            barangay_groups[sitio_key] = _new_vitals_group(sitio_key, sitio_label)

        risk = _classify_vitals(patient.get('vitals') or {})
        if risk['overall'] == 'unknown':
            note_status = _monitoring_risk_from_notes(patient.get('latest_notes'))
            fallback = {
                'high_risk': 'high',
                'at_risk': 'elevated',
                'normal': 'normal',
            }.get(note_status)
            if fallback:
                risk['overall'] = fallback
        report['totals']['patients'] += 1
        report['totals']['risk_counts'][risk['overall']] += 1
        if any(
            risk['metrics'][key]['value'] is not None
            for key in ('weight', 'temperature', 'glucose', 'heart_rate')
        ) or risk['systolic'] is not None:
            report['totals']['with_vitals'] += 1

        _apply_vitals_to_group(age_groups[age_key], risk)
        _apply_vitals_to_group(gender_groups[gender_key], risk)
        _apply_vitals_to_group(barangay_groups[sitio_key], risk)

    def sorted_groups(groups):
        return sorted(
            (_finalize_vitals_group(g) for g in groups.values()),
            key=lambda item: (-item['patient_count'], item['label'].lower()),
        )

    report['groups']['barangay'] = sorted_groups(barangay_groups)
    report['groups']['age_group'] = sorted_groups(age_groups)
    report['groups']['gender'] = sorted_groups(gender_groups)
    report['heatmap']['sitios'] = [
        {
            'label': group['label'],
            'patient_count': group['patient_count'],
            'with_vitals': group['with_vitals'],
            'risk_level': group['risk_level'],
            'risk_counts': group['risk_counts'],
            'flags': group['flags'],
        }
        for group in report['groups']['barangay']
    ]
    return report


def _parse_ai_list(value):
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    if not value:
        return []
    try:
        data = json.loads(value)
    except Exception:
        return [line.strip().lstrip('-').strip() for line in str(value).splitlines() if line.strip()]
    if isinstance(data, list):
        return [str(item).strip() for item in data if str(item).strip()]
    return []


def _monitoring_patient_context(conn, patient_id):
    cursor = conn.cursor()
    try:
        cursor.execute(
            'SELECT first_name, last_name, patient_category, age, date_of_birth '
            'FROM patients WHERE id = ? LIMIT 1',
            (patient_id,),
        )
        row = cursor.fetchone()
    finally:
        cursor.close()
    if not row:
        return None
    name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
    age = row.get('age')
    if age in (None, ''):
        computed_age = _age_from_dob(row.get('date_of_birth'))
        age = computed_age if computed_age != '' else None
    return {
        'name': name,
        'category': (row.get('patient_category') or '').strip().lower(),
        'age': age,
    }


def _supervised_chat_patient_context(conn, patient_id):
    """Return patient details plus latest monitoring vitals for the chatbot."""
    cursor = conn.cursor()
    patient = None
    latest = None
    try:
        cursor.execute(
            'SELECT id, first_name, last_name, patient_category, age, date_of_birth, sex '
            'FROM patients WHERE id = ? LIMIT 1',
            (patient_id,),
        )
        patient = cursor.fetchone()
        if patient:
            try:
                cursor.execute(
                    """
                    SELECT visited_at, visit_type, chief_complaint, notes
                    FROM patient_visit_logs
                    WHERE patient_id = ?
                      AND LOWER(IFNULL(visit_type, '')) LIKE '%monitoring%'
                    ORDER BY visited_at DESC, id DESC
                    LIMIT 1
                    """,
                    (patient_id,),
                )
                latest = cursor.fetchone()
            except Error:
                latest = None
    finally:
        cursor.close()
    if not patient:
        return None
    age = patient.get('age')
    if age in (None, ''):
        computed_age = _age_from_dob(patient.get('date_of_birth'))
        age = computed_age if computed_age != '' else None
    category = normalize_patient_category(patient.get('patient_category')) or (
        patient.get('patient_category') or ''
    )
    context = {
        'id': patient.get('id'),
        'name': f"{patient.get('first_name') or ''} {patient.get('last_name') or ''}".strip(),
        'age': age,
        'category': category,
        'category_label': _patient_category_label(category),
        'sex': patient.get('sex'),
        'latest_visit_at': None,
        'latest_visit_type': None,
        'chief_complaint': None,
        'vitals': '',
    }
    if latest:
        visited_at = latest.get('visited_at')
        context['latest_visit_at'] = (
            visited_at.isoformat(sep=' ', timespec='seconds')
            if hasattr(visited_at, 'isoformat') else visited_at
        )
        context['latest_visit_type'] = latest.get('visit_type')
        context['chief_complaint'] = _normalize_multiline_text(
            latest.get('chief_complaint') or ''
        )
        context['vitals'] = _strip_monitoring_ai_sections(latest.get('notes') or '')[:1600]
    return context


def _supervised_chat_context_text(context):
    if not context:
        return (
            'No patient is currently selected. Ask the BHW to choose a patient '
            'from the dropdown before doing patient-specific screening.'
        )
    lines = [
        f"Selected patient: {context.get('name') or 'Unknown'}",
        f"- Age: {context.get('age') if context.get('age') not in (None, '') else 'unknown'}",
        f"- Category: {context.get('category_label') or 'unknown'}",
        f"- Sex: {context.get('sex') or 'unknown'}",
    ]
    if context.get('latest_visit_at'):
        lines.append(
            f"- Latest monitoring visit: {context.get('latest_visit_at')} "
            f"({context.get('latest_visit_type') or 'monitoring'})"
        )
        if context.get('chief_complaint'):
            lines.append(f"- Chief complaint: {context.get('chief_complaint')}")
        vitals = (context.get('vitals') or '').strip()
        if vitals:
            lines.append('- Latest monitoring vitals/findings:')
            lines.extend(f'  {line.strip()}' for line in vitals.splitlines() if line.strip())
    else:
        lines.append('- Latest monitoring vitals: No monitoring visit has been recorded yet.')
    return '\n'.join(lines)


def _monitoring_ai_for_visit(conn, patient_id, visit_type, notes):
    """Generate AI fields and keep the note text in sync; return (questions, recs, notes, error)."""
    context = _monitoring_patient_context(conn, patient_id) or {}
    ai_questions, ai_recommendations, ai_error = _monitoring_record_ai_fields(
        context.get('category'), visit_type, notes, context.get('age')
    )
    updated_notes = notes
    if ai_questions or ai_recommendations:
        updated_notes = _monitoring_notes_with_ai(
            notes,
            _parse_ai_list(ai_questions),
            _parse_ai_list(ai_recommendations),
        )
    return ai_questions, ai_recommendations, updated_notes, ai_error


@app.errorhandler(Exception)
def handle_unexpected_api_error(err):
    """Keep API failures JSON so dashboard fetch() calls never fail on HTML."""
    if isinstance(err, HTTPException):
        if request.path.startswith('/api/'):
            return jsonify({
                'status': 'error',
                'message': err.description or err.name,
            }), err.code
        return err
    if request.path.startswith('/api/'):
        app.logger.exception('Unhandled API error on %s', request.path)
        return jsonify({
            'status': 'error',
            'message': 'An unexpected server error occurred. Please try again.',
        }), 500
    return 'Internal Server Error', 500


@app.after_request
def disable_auth_page_cache(response):
    if request.path in (
        '/user/login', '/user/register', '/user/profile', '/homepage',
        '/admin/login', '/admin/homepage', '/admin/patients', '/admin/announcements',
    ) or request.path.startswith('/admin/patients/'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response


@app.route('/')
def landing():
    """Landing page opens first."""
    return send_from_directory(str(TEMPLATES_DIR), 'landingpage.html')


@app.route('/homepage')
def homepage():
    """User home / dashboard after sign-in."""
    if not session.get('user_id'):
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR), 'homepage.html')


@app.route('/index')
def index_page():
    return send_from_directory(str(TEMPLATES_DIR), 'index.html')


@app.route('/api/pages', methods=['GET'])
def api_pages_list():
    """JSON list of all registered HTML pages and their routes."""
    items = []
    for key, meta in PAGE_REGISTRY.items():
        row = {'key': key, **{k: v for k, v in meta.items() if k != 'template'}}
        items.append(row)
    return jsonify({'status': 'ok', 'pages': items})


@app.route('/api/pages/<string:key>', methods=['GET'])
def api_page_detail(key):
    """JSON metadata for one page by registry key (e.g. landing, index, user_login)."""
    meta = PAGE_REGISTRY.get(key)
    if not meta:
        return jsonify({'status': 'error', 'message': 'Unknown page key.'}), 404
    return jsonify({'status': 'ok', 'key': key, **meta})


@app.route('/api/contact', methods=['POST'])
def api_contact():
    """Landing page contact form (stub): accepts JSON { name, email, message }."""
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    email = (data.get('email') or '').strip()
    message = (data.get('message') or '').strip()
    if not name or not email or not message:
        return api_response(False, 'Name, email, and message are required.', 400)
    return jsonify({
        'status': 'ok',
        'message': 'Contact request received (demo — not emailed yet).',
        'received': {'name': name, 'email': email, 'message_preview': message[:200]},
    }), 200


@app.route('/user/login')
def user_login_page():
    if session.get('user_id'):
        # Allow registration flow to reach login page instead of bouncing to old session.
        if request.args.get('success') == 'registered' or request.args.get('switch') == '1':
            _clear_user_session()
        else:
            return redirect('/homepage')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'user-login.html')


@app.route('/user/register')
def user_register_page():
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'user-register.html')


RESET_TOKEN_SALT = 'healthbayan-password-reset'
RESET_TOKEN_MAX_AGE = 15 * 60


def _password_reset_serializer():
    return URLSafeTimedSerializer(app.secret_key, salt=RESET_TOKEN_SALT)


def _password_fingerprint(password_hash):
    return hashlib.sha256((password_hash or '').encode('utf-8')).hexdigest()


def _send_password_reset_email(to_email, reset_url):
    """Send the reset link with smtplib using MAIL_USERNAME/MAIL_PASSWORD."""
    username = (os.environ.get('MAIL_USERNAME') or '').strip()
    password = (os.environ.get('MAIL_PASSWORD') or '').strip()
    server = (os.environ.get('MAIL_SERVER') or 'smtp.gmail.com').strip()
    sender = (os.environ.get('MAIL_FROM') or username).strip()
    use_tls = (os.environ.get('MAIL_USE_TLS') or '1').strip().lower() not in ('0', 'false', 'no')
    try:
        port = int((os.environ.get('MAIL_PORT') or '587').strip())
    except ValueError:
        port = 587

    if not username or not password:
        print(f'Password reset link for {to_email}: {reset_url}')
        print('MAIL_USERNAME/MAIL_PASSWORD are not set; email was not sent.')
        return False, 'Email delivery is not configured on the server.'

    message = MIMEText(
        'Hello,\n\n'
        'We received a request to reset the password for your HealthBayan+ account.\n\n'
        f'Open this link to choose a new password (valid for 15 minutes):\n{reset_url}\n\n'
        'If you did not request this, you can safely ignore this email.\n'
    )
    message['Subject'] = 'Reset your HealthBayan+ password'
    message['From'] = sender or username
    message['To'] = to_email

    try:
        with smtplib.SMTP(server, port, timeout=20) as smtp:
            smtp.ehlo()
            if use_tls:
                smtp.starttls()
                smtp.ehlo()
            smtp.login(username, password)
            smtp.sendmail(sender or username, [to_email], message.as_string())
        return True, ''
    except Exception as exc:
        print(f'Could not send password reset email to {to_email}: {exc}')
        print(f'Password reset link for {to_email}: {reset_url}')
        return False, 'The reset email could not be sent. Please try again later.'


@app.route('/user/forgot-password', methods=['GET', 'POST'])
def user_forgot_password():
    if request.method == 'GET':
        return send_from_directory(str(TEMPLATES_DIR / 'users'), 'user-forgot-password.html')

    payload = request.get_json(silent=True) or request.form
    email = (payload.get('email') or '').strip().lower()
    if not email:
        return jsonify({'status': 'error', 'message': 'Enter your email address.'}), 400

    generic_message = 'If an account exists for that email, a password reset link has been sent.'
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503

    cursor = conn.cursor()
    try:
        cursor.execute(
            'SELECT id, email, password_hash FROM users WHERE lower(email) = ? AND is_active = 1 LIMIT 1',
            (email,),
        )
        row = cursor.fetchone()
    except Error as err:
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return jsonify({'status': 'error', 'message': 'Could not process the request.'}), 500
    finally:
        cursor.close()

    if not row:
        return jsonify({'status': 'ok', 'message': generic_message}), 200

    token = _password_reset_serializer().dumps({
        'uid': row['id'],
        'email': row['email'],
        'ph': _password_fingerprint(row['password_hash']),
    })
    reset_url = url_for('user_reset_password', token=token, _external=True)
    _send_password_reset_email(row['email'], reset_url)
    return jsonify({'status': 'ok', 'message': generic_message}), 200


def _reset_link_error_html(message):
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8" />'
        '<meta name="viewport" content="width=device-width, initial-scale=1" />'
        '<title>Reset link unavailable — HealthBayan+</title>'
        '<link rel="stylesheet" href="/static/styles.css?v=20261130" /></head>'
        '<body class="auth-page"><div class="auth-main"><main class="card card--narrow" role="main">'
        '<header class="card-header"><h1 class="title">Reset link unavailable</h1>'
        f'<p class="subtitle">{message}</p></header>'
        '<div class="footer"><a class="link" href="/user/forgot-password">Request a new reset link</a>'
        ' <span> or </span><a class="link" href="/user/login">back to sign in</a></div>'
        '</main></div></body></html>'
    ), 400


@app.route('/user/reset-password/<token>', methods=['GET', 'POST'])
def user_reset_password(token):
    try:
        token_data = _password_reset_serializer().loads(token, max_age=RESET_TOKEN_MAX_AGE)
    except SignatureExpired:
        if request.method == 'GET':
            return _reset_link_error_html('This reset link has expired. Reset links are valid for 15 minutes.')
        return jsonify({'status': 'error', 'message': 'This reset link has expired.'}), 400
    except BadSignature:
        if request.method == 'GET':
            return _reset_link_error_html('This reset link is invalid.')
        return jsonify({'status': 'error', 'message': 'This reset link is invalid.'}), 400

    uid = token_data.get('uid')
    email = (token_data.get('email') or '').strip().lower()
    fingerprint = token_data.get('ph') or ''
    if not uid or not email or not fingerprint:
        if request.method == 'GET':
            return _reset_link_error_html('This reset link is invalid.')
        return jsonify({'status': 'error', 'message': 'This reset link is invalid.'}), 400

    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            'SELECT id, email, password_hash FROM users WHERE id = ? AND lower(email) = ? LIMIT 1',
            (uid, email),
        )
        row = cursor.fetchone()
    except Error as err:
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return jsonify({'status': 'error', 'message': 'Could not verify the reset link.'}), 500
    finally:
        cursor.close()

    if not row or _password_fingerprint(row['password_hash']) != fingerprint:
        if request.method == 'GET':
            return _reset_link_error_html('This reset link has already been used or is invalid.')
        return jsonify({'status': 'error', 'message': 'This reset link has already been used or is invalid.'}), 400

    if request.method == 'GET':
        return send_from_directory(str(TEMPLATES_DIR / 'users'), 'user-reset-password.html')

    payload = request.get_json(silent=True) or request.form
    password = payload.get('password') or ''
    confirm_password = payload.get('confirm_password') or ''
    if len(password) < 6:
        return jsonify({'status': 'error', 'message': 'Password must be at least 6 characters.'}), 400
    if password != confirm_password:
        return jsonify({'status': 'error', 'message': 'Passwords do not match.'}), 400

    cursor = conn.cursor()
    try:
        cursor.execute(
            'UPDATE users SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
            (generate_password_hash(password), uid),
        )
        conn.commit()
    except Error as err:
        conn.rollback()
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return jsonify({'status': 'error', 'message': 'Could not update your password.'}), 500
    finally:
        cursor.close()

    return jsonify({'status': 'ok', 'message': 'Your password has been updated. You can sign in now.'}), 200


@app.route('/user/profile')
def user_profile_page():
    if not session.get('user_id'):
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'user-profile.html')


@app.route('/user/settings')
def user_settings_page():
    if not session.get('user_id'):
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'user-settings.html')


@app.route('/logout')
def logout():
    _clear_user_session()
    return redirect('/')


@app.route('/admin/homepage')
def admin_homepage():
    """Administrator dashboard after sign-in."""
    if not session.get('admin_email'):
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-homepage.html')


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_email', None)
    return redirect('/admin/login')


@app.route('/admin/login')
def admin_login_page():
    if session.get('admin_email'):
        return redirect('/admin/homepage')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-login.html')


@app.route('/admin/register')
def admin_register_page():
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-register.html')


@app.route('/admin/patients')
def admin_patients_page():
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-patients.html')


@app.route('/admin/patients/new')
def admin_patient_new_page():
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return redirect('/admin/patients')


@app.route('/admin/patients/<int:patient_id>')
def admin_patient_edit_page(patient_id):
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-patient-edit.html')


@app.route('/admin/patients/<int:patient_id>/visits')
def admin_patient_visits_page(patient_id):
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-patient-visits.html')


@app.route('/admin/patients/<int:patient_id>/monitoring/child')
def admin_child_monitoring_page(patient_id):
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-child-monitoring.html')


@app.route('/admin/patients/<int:patient_id>/monitoring/maternal')
def admin_maternal_monitoring_page(patient_id):
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-maternal-monitoring.html')


@app.route('/admin/patients/<int:patient_id>/monitoring/elderly')
def admin_elderly_monitoring_page(patient_id):
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-elderly-monitoring.html')


@app.route('/admin/announcements')
def admin_announcements_page():
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-announcements.html')


@app.route('/admin/monitoring-records')
def admin_monitoring_records_page():
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR / 'admin'), 'admin-monitoring-records.html')


@app.route('/admin/reports/geographical-health')
def admin_geographical_health_page():
    if not admin_must_be_logged_in():
        return redirect('/admin/login')
    return send_from_directory(str(TEMPLATES_DIR), 'geographical-health-report.html')


@app.route('/bhw/patients')
def bhw_patients_page():
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-patients.html')


@app.route('/bhw/patients/new')
def bhw_patient_new_page():
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-patient-new.html')


@app.route('/bhw/patients/<int:patient_id>')
def bhw_patient_edit_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-patient-edit.html')


@app.route('/bhw/patients/<int:patient_id>/monitoring/child')
def bhw_child_monitoring_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    conn = get_db()
    patient = None
    if conn:
        try:
            patient = _immunization_patient(conn, patient_id)
        except Error:
            patient = None
    if patient is None:
        return redirect('/bhw/patients')
    if normalize_patient_category(patient.get('patient_category')) != 'child':
        return redirect(f'/bhw/patients/{patient_id}')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-child-monitoring.html')


@app.route('/bhw/patients/<int:patient_id>/monitoring/maternal')
def bhw_maternal_monitoring_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-maternal-monitoring.html')


@app.route('/bhw/patients/<int:patient_id>/monitoring/elderly')
def bhw_elderly_monitoring_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-elderly-monitoring.html')


@app.route('/bhw/patients/<int:patient_id>/monitoring/senior')
def bhw_senior_monitoring_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-elderly-monitoring.html')


@app.route('/bhw/patients/<int:patient_id>/monitoring/adult')
def bhw_adult_monitoring_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-adult-monitoring.html')


@app.route('/bhw/patients/<int:patient_id>/monitoring/general')
def bhw_general_monitoring_page(patient_id):
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-adult-monitoring.html')


@app.route('/bhw/monitoring-records')
def bhw_monitoring_records_page():
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-monitoring-records.html')


@app.route('/bhw/reports/geographical-health')
def bhw_geographical_health_page():
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR), 'geographical-health-report.html')


@app.route('/bhw/immunizations')
def bhw_immunizations_page():
    if not bhw_must_be_logged_in():
        return redirect('/user/login')
    return send_from_directory(str(TEMPLATES_DIR / 'users'), 'bhw-immunizations.html')


def _users_table_missing_response(err):
    err_s = str(err).lower()
    if '1146' in str(err) or "doesn't exist" in err_s or 'no such table' in err_s:
        return jsonify({
            'status': 'error',
            'message': 'Users table is missing. Restart the app so it can be created automatically.',
        }), 503
    return None


@app.route('/api/user/register', methods=['POST'])
def api_user_register():
    data = request.get_json() or {}
    required = ['role', 'first_name', 'last_name', 'email', 'password', 'age']
    for field in required:
        val = data.get(field)
        if val is None or (isinstance(val, str) and not val.strip()):
            return api_response(False, 'All fields are required.', 400)
    role = (data.get('role') or '').strip().upper()
    if role not in ('BHW', 'LGU'):
        return api_response(False, 'Role must be BHW or LGU.', 400)
    first = (data.get('first_name') or '').strip()
    last = (data.get('last_name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    try:
        age = int(str(data.get('age')).strip())
    except (TypeError, ValueError):
        return api_response(False, 'Please enter a valid age in years.', 400)
    if age < 1 or age > 120:
        return api_response(False, 'Age must be between 1 and 120.', 400)
    if len(password) < 6:
        return api_response(False, 'Password must be at least 6 characters.', 400)
    conn = get_db()
    if not conn:
        return api_response(False, 'Database is not available.', 503)
    password_hash = generate_password_hash(password)
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO users (role, first_name, last_name, email, password_hash, age)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (role, first, last, email, password_hash, age),
        )
        conn.commit()
    except Error as err:
        conn.rollback()
        if getattr(err, 'errno', None) == 1062 or 'unique constraint failed' in str(err).lower():
            return api_response(False, 'That email is already registered.', 409)
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return api_response(False, 'Could not create account.', 500)
    finally:
        cursor.close()
    return api_response(True, 'Your account was created successfully. You can sign in now.')


@app.route('/api/user/login', methods=['POST'])
def api_user_login():
    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    if not email or not password:
        return api_response(False, 'Email and password are required.', 400)
    conn = get_db()
    if not conn:
        return api_response(False, 'Database is not available.', 503)
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, role, first_name, last_name, email, password_hash, age, is_active
            FROM users
            WHERE email = ?
            LIMIT 1
            """,
            (email,),
        )
        row = cursor.fetchone()
    except Error as err:
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return api_response(False, 'Could not sign in.', 500)
    finally:
        cursor.close()
    if not row or not check_password_hash(row['password_hash'], password):
        return api_response(False, 'Invalid email or password.', 401)
    if not row['is_active']:
        return api_response(False, 'This account is inactive.', 403)
    session['user_id'] = row['id']
    session['user_email'] = row['email']
    session['user_role'] = row['role']
    session['user_first_name'] = row['first_name']
    session['user_last_name'] = row['last_name']
    session['user_age'] = row.get('age')
    return api_response(True, 'Signed in successfully.')


@app.route('/api/auth/status', methods=['GET'])
def api_auth_status():
    logged_in = bool(session.get('user_id'))
    payload = {
        'status': 'ok',
        'logged_in': logged_in,
        'email': session.get('user_email'),
        'user_id': session.get('user_id'),
        'first_name': session.get('user_first_name'),
        'last_name': session.get('user_last_name'),
        'age': session.get('user_age'),
        'role': session.get('user_role'),
        'admin_logged_in': bool(session.get('admin_email')),
        'admin_email': session.get('admin_email'),
    }
    if not logged_in:
        payload['user_id'] = None
        payload['first_name'] = None
        payload['last_name'] = None
        payload['age'] = None
        payload['role'] = None
    return jsonify(payload), 200


@app.route('/api/ai/gemini', methods=['POST'])
def api_ai_gemini():
    is_user = bool(session.get('user_id'))
    is_admin = bool(session.get('admin_email'))
    if not is_user and not is_admin:
        return jsonify({'status': 'error', 'message': 'Sign-in required.'}), 401
    is_multipart = bool(request.content_type and 'multipart/form-data' in request.content_type)
    if is_multipart:
        data = request.form
        upload = request.files.get('file') or request.files.get('attachment')
    else:
        data = request.get_json(silent=True) or {}
        upload = None
    prompt = (data.get('prompt') or '').strip()
    attachment_parts = []
    if upload is not None and (upload.filename or '').strip():
        part, upload_err = _build_ai_attachment_part(upload)
        if upload_err:
            return jsonify({'status': 'error', 'message': upload_err}), 400
        attachment_parts.append(part)
    if not prompt and not attachment_parts:
        return jsonify({
            'status': 'error',
            'message': 'Prompt or attached file is required.',
        }), 400
    if not prompt:
        prompt = 'Please review the attached file and give health-related guidance.'
    if not attachment_parts and _is_greeting_prompt(prompt):
        return jsonify({
            'status': 'ok',
            'reply': 'Hello! I can help with health questions. You can ask about symptoms, prevention, medicines, or clinic care.',
        }), 200
    if not attachment_parts:
        if not _is_medical_prompt(prompt):
            return jsonify({
                'status': 'error',
                'message': 'Medical questions only. Ask about symptoms, prevention, medicines, clinic care, or public health.',
            }), 400
        classified_medical, classify_err = _classify_medical_prompt(prompt)
        if classify_err:
            # Fail open to keyword gate only when classifier API is unavailable.
            print('gemini classifier warning:', classify_err)
        elif not classified_medical:
            return jsonify({
                'status': 'error',
                'message': 'Medical questions only. Please ask a health-related question.',
            }), 400
    audience = 'admin' if is_admin else 'user'
    try:
        text, err = _call_gemini_text(
            prompt, audience=audience, attachment_parts=attachment_parts
        )
    except Exception as e:
        app.logger.exception('Gemini chat error: %s', e)
        text, err = None, 'Gemini service is temporarily unavailable.'
    if err:
        return jsonify({
            'status': 'error',
            'message': 'AI assistant is temporarily unavailable. Please try again later.',
        }), 200
    return jsonify({'status': 'ok', 'reply': text}), 200


@app.route('/api/ai/monitoring-support', methods=['POST'])
def api_ai_monitoring_support():
    is_user = bool(session.get('user_id'))
    is_admin = bool(session.get('admin_email'))
    if not is_user and not is_admin:
        return jsonify({'status': 'error', 'message': 'Sign-in required.'}), 401
    data = request.get_json() or {}
    module_name = (data.get('module') or '').strip().lower()
    if module_name not in ('child', 'maternal', 'elderly'):
        return jsonify({'status': 'error', 'message': 'Module must be child, maternal, or elderly.'}), 400
    findings = data.get('findings') or {}
    if not isinstance(findings, dict):
        return jsonify({'status': 'error', 'message': 'Findings must be a JSON object.'}), 400
    patient_name = (data.get('patient_name') or '').strip()
    out, err = _call_gemini_monitoring_support(module_name, patient_name, findings)
    if err:
        return jsonify({'status': 'error', 'message': err}), 502
    return jsonify({'status': 'ok', **out}), 200


@app.route('/api/ai/supervised-chat', methods=['POST'])
def api_ai_supervised_chat():
    is_admin = bool(session.get('admin_email'))
    is_bhw = (
        bool(session.get('user_id'))
        and (session.get('user_role') or '').strip().upper() == 'BHW'
    )
    if not is_admin and not is_bhw:
        return jsonify({'status': 'error', 'message': 'BHW or administrator sign-in required.'}), 401

    data = request.get_json(silent=True) or {}
    raw_messages = data.get('messages')
    if not isinstance(raw_messages, list) or not raw_messages:
        return jsonify({'status': 'error', 'message': 'A conversation message is required.'}), 400

    messages = []
    for item in raw_messages[-20:]:
        if not isinstance(item, dict):
            continue
        text = str(item.get('content') or '').strip()
        if not text:
            continue
        role = 'model' if str(item.get('role') or '').strip().lower() in ('assistant', 'model', 'ai') else 'user'
        messages.append({'role': role, 'parts': [{'text': text[:4000]}]})
    while messages and messages[0]['role'] != 'user':
        messages.pop(0)
    if not messages or messages[-1]['role'] != 'user':
        return jsonify({'status': 'error', 'message': 'Send a follow-up question to continue.'}), 400

    patient_id = data.get('patient_id')
    context = None
    if patient_id not in (None, ''):
        try:
            patient_id = int(patient_id)
        except (TypeError, ValueError):
            return jsonify({'status': 'error', 'message': 'Invalid patient selection.'}), 400
        conn = get_db()
        if not conn:
            return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
        try:
            context = _supervised_chat_patient_context(conn, patient_id)
        except Error:
            context = None
        if not context:
            return jsonify({'status': 'error', 'message': 'Selected patient was not found.'}), 404

    system_text = (
        f'{SUPERVISED_CHAT_SYSTEM_PROMPT}\n'
        'Current patient context:\n'
        f'{_supervised_chat_context_text(context)}'
    )
    payload = {
        'systemInstruction': {'parts': [{'text': system_text}]},
        'contents': messages,
        'generationConfig': {
            'temperature': 0.35,
            'maxOutputTokens': 800,
        },
    }
    body, err = _gemini_generate_content(payload)
    if err:
        return jsonify({'status': 'error', 'message': err}), 502
    text = _extract_gemini_text(body)
    if not text:
        return jsonify({'status': 'error', 'message': 'Gemini returned an empty response.'}), 502
    patient_summary = None
    if context:
        patient_summary = {
            'id': context.get('id'),
            'name': context.get('name'),
            'age': context.get('age'),
            'category': context.get('category'),
            'category_label': context.get('category_label'),
        }
    return jsonify({'status': 'ok', 'reply': text, 'patient': patient_summary}), 200


@app.route('/api/user/me', methods=['GET'])
def api_user_me():
    uid = session.get('user_id')
    email = (session.get('user_email') or '').strip().lower()
    if not uid and not email:
        return jsonify({'status': 'error', 'message': 'Not signed in.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    cursor = conn.cursor()
    try:
        row = None
        if uid:
            cursor.execute(
                """
                SELECT id, role, first_name, last_name, email, age, clinic_id, is_active,
                       created_at, updated_at
                FROM users
                WHERE id = ?
                LIMIT 1
                """,
                (uid,),
            )
            row = cursor.fetchone()
        # Sessions can outlive a database reseed/restore, so fall back to the
        # email stored in the session before declaring the account missing.
        if not row and email:
            cursor.execute(
                """
                SELECT id, role, first_name, last_name, email, age, clinic_id, is_active,
                       created_at, updated_at
                FROM users
                WHERE lower(email) = ?
                LIMIT 1
                """,
                (email,),
            )
            row = cursor.fetchone()
    except Error as err:
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return jsonify({'status': 'error', 'message': 'Could not load profile.'}), 500
    finally:
        cursor.close()
    if not row:
        _clear_user_session()
        return jsonify({'status': 'error', 'message': 'Not signed in.'}), 401
    session['user_id'] = row['id']
    session['user_email'] = row['email']
    for key in ('created_at', 'updated_at'):
        value = row.get(key)
        if hasattr(value, 'isoformat'):
            row[key] = value.isoformat(sep=' ', timespec='seconds')
    return jsonify({'status': 'ok', 'user': row}), 200


def _default_notification_settings():
    return {
        'alert_high_risk': True,
        'alert_follow_up': True,
        'alert_announcements': True,
        'preferred_channel': 'in_app',
        'quiet_hours_start': '',
        'quiet_hours_end': '',
    }


@app.route('/api/user/notification-settings', methods=['GET'])
def api_user_notification_settings_get():
    uid = session.get('user_id')
    if not uid:
        return jsonify({'status': 'error', 'message': 'Not signed in.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT alert_high_risk, alert_follow_up, alert_announcements,
                   preferred_channel, quiet_hours_start, quiet_hours_end
            FROM user_notification_settings
            WHERE user_id = ?
            LIMIT 1
            """,
            (uid,),
        )
        row = cursor.fetchone()
    except Error:
        return jsonify({'status': 'error', 'message': 'Could not load notification settings.'}), 500
    finally:
        cursor.close()
    if not row:
        return jsonify({'status': 'ok', 'settings': _default_notification_settings()}), 200
    settings = {
        'alert_high_risk': bool(row.get('alert_high_risk')),
        'alert_follow_up': bool(row.get('alert_follow_up')),
        'alert_announcements': bool(row.get('alert_announcements')),
        'preferred_channel': (row.get('preferred_channel') or 'in_app'),
        'quiet_hours_start': (row.get('quiet_hours_start') or ''),
        'quiet_hours_end': (row.get('quiet_hours_end') or ''),
    }
    return jsonify({'status': 'ok', 'settings': settings}), 200


@app.route('/api/user/notification-settings', methods=['PUT'])
def api_user_notification_settings_put():
    uid = session.get('user_id')
    if not uid:
        return jsonify({'status': 'error', 'message': 'Not signed in.'}), 401
    data = request.get_json() or {}
    alert_high_risk = bool(data.get('alert_high_risk', True))
    alert_follow_up = bool(data.get('alert_follow_up', True))
    alert_announcements = bool(data.get('alert_announcements', True))
    preferred_channel = (data.get('preferred_channel') or 'in_app').strip().lower()
    quiet_hours_start = (data.get('quiet_hours_start') or '').strip()
    quiet_hours_end = (data.get('quiet_hours_end') or '').strip()
    if preferred_channel not in ('in_app', 'email'):
        preferred_channel = 'in_app'
    for v in (quiet_hours_start, quiet_hours_end):
        if v and (len(v) != 5 or v[2] != ':' or not v.replace(':', '').isdigit()):
            return jsonify({'status': 'error', 'message': 'Quiet hours must be in HH:MM format.'}), 400
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO user_notification_settings
              (user_id, alert_high_risk, alert_follow_up, alert_announcements, preferred_channel,
               quiet_hours_start, quiet_hours_end)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
              alert_high_risk = excluded.alert_high_risk,
              alert_follow_up = excluded.alert_follow_up,
              alert_announcements = excluded.alert_announcements,
              preferred_channel = excluded.preferred_channel,
              quiet_hours_start = excluded.quiet_hours_start,
              quiet_hours_end = excluded.quiet_hours_end,
              updated_at = CURRENT_TIMESTAMP
            """,
            (
                uid,
                1 if alert_high_risk else 0,
                1 if alert_follow_up else 0,
                1 if alert_announcements else 0,
                preferred_channel,
                quiet_hours_start or None,
                quiet_hours_end or None,
            ),
        )
        conn.commit()
    except Error:
        conn.rollback()
        return jsonify({'status': 'error', 'message': 'Could not save notification settings.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Notification settings saved.'}), 200


@app.route('/api/user/system-alerts', methods=['GET'])
def api_user_system_alerts_get():
    uid = session.get('user_id')
    if not uid:
        return jsonify({'status': 'error', 'message': 'Not signed in.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503

    settings = _default_notification_settings()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT alert_high_risk, alert_follow_up, alert_announcements
            FROM user_notification_settings
            WHERE user_id = ?
            LIMIT 1
            """,
            (uid,),
        )
        srow = cursor.fetchone()
        if srow:
            settings['alert_high_risk'] = bool(srow.get('alert_high_risk'))
            settings['alert_follow_up'] = bool(srow.get('alert_follow_up'))
            settings['alert_announcements'] = bool(srow.get('alert_announcements'))
    except Error:
        pass
    finally:
        cursor.close()

    alerts = []

    if settings.get('alert_high_risk'):
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT v.patient_id, v.visited_at, p.first_name, p.last_name
                FROM patient_visit_logs v
                JOIN patients p ON p.id = v.patient_id
                WHERE v.notes LIKE ?
                ORDER BY v.visited_at DESC
                LIMIT 8
                """,
                ('%Status: high_risk%',),
            )
            for row in cursor.fetchall():
                ts = row['visited_at'].isoformat(sep=' ', timespec='seconds') if hasattr(row.get('visited_at'), 'isoformat') else str(row.get('visited_at') or '')
                name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
                alerts.append({
                    'type': 'high_risk',
                    'title': 'High-risk patient detected',
                    'message': f'{name} (ID {row.get("patient_id")}) needs urgent follow-up.',
                    'timestamp': ts,
                })
        except Error:
            pass
        finally:
            cursor.close()

    if settings.get('alert_follow_up'):
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT v.patient_id, v.visited_at, p.first_name, p.last_name
                FROM patient_visit_logs v
                JOIN patients p ON p.id = v.patient_id
                WHERE v.notes LIKE ?
                ORDER BY v.visited_at DESC
                LIMIT 8
                """,
                ('%Status: at_risk%',),
            )
            for row in cursor.fetchall():
                ts = row['visited_at'].isoformat(sep=' ', timespec='seconds') if hasattr(row.get('visited_at'), 'isoformat') else str(row.get('visited_at') or '')
                name = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
                alerts.append({
                    'type': 'follow_up',
                    'title': 'Follow-up recommended',
                    'message': f'{name} (ID {row.get("patient_id")}) is marked at-risk and needs follow-up.',
                    'timestamp': ts,
                })
        except Error:
            pass
        finally:
            cursor.close()

    if settings.get('alert_announcements'):
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT message, created_by, created_at
                FROM announcements
                ORDER BY id DESC
                LIMIT 5
                """
            )
            for row in cursor.fetchall():
                ts = row['created_at'].isoformat(sep=' ', timespec='seconds') if hasattr(row.get('created_at'), 'isoformat') else str(row.get('created_at') or '')
                alerts.append({
                    'type': 'announcement',
                    'title': 'New announcement',
                    'message': (row.get('message') or '')[:180],
                    'timestamp': ts,
                })
        except Error:
            pass
        finally:
            cursor.close()

    alerts.sort(key=lambda x: x.get('timestamp') or '', reverse=True)
    return jsonify({'status': 'ok', 'alerts': alerts[:20], 'settings_applied': settings}), 200


@app.route('/api/user/account/deactivate', methods=['POST'])
def api_user_account_deactivate():
    """Deactivate the signed-in user account (soft delete). Requires password confirmation."""
    uid = session.get('user_id')
    if not uid:
        return jsonify({'status': 'error', 'message': 'Not signed in.'}), 401
    data = request.get_json() or {}
    password = data.get('password') or ''
    if not password:
        return jsonify({'status': 'error', 'message': 'Enter your password to confirm deactivation.'}), 400
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            'SELECT password_hash FROM users WHERE id = ? LIMIT 1',
            (uid,),
        )
        row = cursor.fetchone()
    except Error as err:
        miss = _users_table_missing_response(err)
        if miss:
            return miss
        return jsonify({'status': 'error', 'message': 'Could not verify account.'}), 500
    finally:
        cursor.close()
    if not row or not check_password_hash(row['password_hash'], password):
        return jsonify({'status': 'error', 'message': 'Password is incorrect.'}), 403
    cursor = conn.cursor()
    try:
        cursor.execute('UPDATE users SET is_active = 0 WHERE id = ?', (uid,))
        conn.commit()
    except Error as err:
        conn.rollback()
        return jsonify({'status': 'error', 'message': 'Could not deactivate account.'}), 500
    finally:
        cursor.close()
    for key in ('user_id', 'user_email', 'user_role', 'user_first_name', 'user_last_name', 'user_age'):
        session.pop(key, None)
    return jsonify({
        'status': 'ok',
        'message': 'Your account was deactivated successfully. You have been signed out.',
    }), 200


@app.route('/api/admin/register', methods=['POST'])
def api_admin_register():
    data = request.get_json() or {}
    name = (data.get('name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password')
    if not name or not email or not password:
        return api_response(False, 'All fields are required.', 400)
    if '@' not in email or '.' not in email.split('@', 1)[-1]:
        return api_response(False, 'A valid email is required.', 400)
    return api_response(True, 'Administrator account registered successfully. You can sign in now.')


@app.route('/api/admin/login', methods=['POST'])
def api_admin_login():
    data = request.get_json() or {}
    email = (data.get('email') or '').strip().lower()
    if not email or not data.get('password'):
        return api_response(False, 'Email and password are required.', 400)
    if '@' not in email or '.' not in email.split('@', 1)[-1]:
        return api_response(False, 'A valid email is required.', 400)
    session['admin_email'] = email
    return api_response(True, 'Signed in successfully.')


@app.route('/api/clinic/login', methods=['POST'])
def api_clinic_login():
    data = request.get_json() or {}
    if not data.get('clinicId') or not data.get('emailOrUsername') or not data.get('password'):
        return api_response(False, 'Clinic ID, email/username and password are required.', 400)
    return api_response(True, 'Clinic login endpoint reached.')


def _patients_table_missing_response(err):
    err_s = str(err).lower()
    if '1146' in str(err) or "doesn't exist" in err_s or 'no such table' in err_s:
        return jsonify({
            'status': 'error',
            'message': 'Patients table is missing. Restart the app so it can be created automatically.',
        }), 503
    return None


def _patients_write_schema_error_response(err):
    """Map database schema errors on INSERT/UPDATE to actionable messages."""
    errno = getattr(err, 'errno', None)
    err_s = str(err).lower()
    if errno == 1146 or '1146' in str(err) or ("doesn't exist" in err_s and 'table' in err_s):
        return jsonify({
            'status': 'error',
            'message': (
                'The patients table does not exist. Restart the app so it can '
                'create the table automatically.'
            ),
        }), 503
    if errno == 1054 or 'unknown column' in err_s:
        if 'patient_category' in err_s:
            return jsonify({
                'status': 'error',
                'message': (
                    'The patients table is missing column patient_category. '
                    'Restart the app so it can add the missing column automatically.'
                ),
            }), 503
        if 'age' in err_s:
            return jsonify({
                'status': 'error',
                'message': (
                    'The patients table is missing column age. '
                    'Restart the app so it can add the missing column automatically.'
                ),
            }), 503
        return jsonify({
            'status': 'error',
            'message': f'Database schema mismatch: {err!s}',
        }), 503
    return None


def _visit_logs_table_missing_response(err):
    err_s = str(err).lower()
    if '1146' in str(err) or "doesn't exist" in err_s or 'no such table' in err_s:
        return jsonify({
            'status': 'error',
            'message': 'Visit logs table is missing. Restart the app so it can be created automatically.',
        }), 503
    return None


def _child_immunizations_table_missing_response(err):
    err_s = str(err).lower()
    if '1146' in str(err) or "doesn't exist" in err_s or 'no such table' in err_s:
        return jsonify({
            'status': 'error',
            'message': 'Child immunizations table is missing. Restart the app so it can be created automatically.',
        }), 503
    return None


def _list_child_immunizations(patient_id):
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    try:
        patient = _immunization_patient(conn, patient_id)
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load patient.'}), 500
    if not patient:
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    if normalize_patient_category(patient.get('patient_category')) != 'child':
        return jsonify({
            'status': 'error',
            'message': 'Routine immunization tracking is available for child patients only.',
        }), 400
    try:
        _ensure_child_immunization_schedule(conn, patient)
        records = _immunization_records_by_code(conn, patient_id)
    except Error as err:
        conn.rollback()
        missing = _child_immunizations_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load immunizations.'}), 500
    items, summary = _build_immunization_payload(patient, records)
    patient_row = dict(patient)
    if patient_row.get('date_of_birth'):
        patient_row['date_of_birth'] = patient_row['date_of_birth'].isoformat()
    return jsonify({
        'status': 'ok',
        'patient': patient_row,
        'immunizations': items,
        'summary': summary,
    }), 200


def _save_child_immunization(patient_id, recorded_by):
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    try:
        patient = _immunization_patient(conn, patient_id)
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load patient.'}), 500
    if not patient:
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    if normalize_patient_category(patient.get('patient_category')) != 'child':
        return jsonify({
            'status': 'error',
            'message': 'Routine immunization tracking is available for child patients only.',
        }), 400
    data = request.get_json() or {}
    code = (data.get('vaccine_code') or '').strip().upper()
    vaccine_name = (data.get('vaccine_name') or '').strip()
    dose_label = (data.get('dose_label') or '').strip()
    schedule_item = _find_immunization_schedule_item(code) if code else None
    if schedule_item:
        vaccine_code = schedule_item['code']
        vaccine_name = schedule_item['name']
        dose_label = schedule_item['dose']
        due_date = _immunization_due_date(_immunization_effective_dob(patient), schedule_item)
    else:
        if not vaccine_name and code:
            lookup = conn.cursor()
            try:
                lookup.execute(
                    """
                    SELECT vaccine_name, dose_label
                    FROM child_immunizations
                    WHERE patient_id = ? AND vaccine_code = ?
                    LIMIT 1
                    """,
                    (patient_id, code),
                )
                existing = lookup.fetchone()
            except Error as err:
                missing = _child_immunizations_table_missing_response(err)
                if missing:
                    return missing
                return jsonify({
                    'status': 'error',
                    'message': 'Could not load immunization record.',
                }), 500
            finally:
                lookup.close()
            if existing:
                vaccine_name = (existing.get('vaccine_name') or '').strip()
                dose_label = (existing.get('dose_label') or '').strip()
        if not vaccine_name:
            return jsonify({
                'status': 'error',
                'message': 'Select a scheduled vaccine or enter a vaccine name.',
            }), 400
        if len(vaccine_name) > 120:
            return jsonify({
                'status': 'error',
                'message': 'Vaccine name must be 120 characters or fewer.',
            }), 400
        dose_label = dose_label or 'Additional dose'
        if len(dose_label) > 60:
            return jsonify({
                'status': 'error',
                'message': 'Dose label must be 60 characters or fewer.',
            }), 400
        vaccine_code = _custom_immunization_code(vaccine_name, dose_label)
        due_date = None
    try:
        administered_date = _parse_iso_date(data.get('administered_date'))
    except ValueError as err:
        return jsonify({'status': 'error', 'message': str(err)}), 400
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    if notes and len(notes) > 500:
        return jsonify({
            'status': 'error',
            'message': 'Notes must be 500 characters or fewer.',
        }), 400
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO child_immunizations
              (patient_id, vaccine_code, vaccine_name, dose_label, due_date,
               administered_date, notes, recorded_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(patient_id, vaccine_code) DO UPDATE SET
              vaccine_name = excluded.vaccine_name,
              dose_label = excluded.dose_label,
              due_date = excluded.due_date,
              administered_date = excluded.administered_date,
              notes = excluded.notes,
              recorded_by = excluded.recorded_by,
              updated_at = CURRENT_TIMESTAMP
            """,
            (
                patient_id,
                vaccine_code,
                vaccine_name,
                dose_label,
                due_date,
                administered_date,
                notes,
                recorded_by,
            ),
        )
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _child_immunizations_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not save immunization record.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Immunization record saved successfully.'}), 200


def _serialize_announcement_row(row):
    if row.get('created_at'):
        v = row['created_at']
        row['created_at'] = v.isoformat(sep=' ', timespec='seconds') if hasattr(v, 'isoformat') else str(v)
    return row


def _patient_exists(patient_id):
    conn = get_db()
    if not conn:
        return False
    cursor = conn.cursor()
    try:
        cursor.execute('SELECT 1 FROM patients WHERE id = ? LIMIT 1', (patient_id,))
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def _patient_email_exists(conn, email, exclude_patient_id=None):
    """Return True if email is already used by another patient record."""
    em = (email or '').strip().lower()
    if not em:
        return False
    cursor = conn.cursor()
    try:
        if exclude_patient_id is None:
            cursor.execute(
                'SELECT 1 FROM patients WHERE LOWER(IFNULL(email, "")) = ? LIMIT 1',
                (em,),
            )
        else:
            cursor.execute(
                'SELECT 1 FROM patients WHERE LOWER(IFNULL(email, "")) = ? AND id <> ? LIMIT 1',
                (em, exclude_patient_id),
            )
        return cursor.fetchone() is not None
    finally:
        cursor.close()


def _parse_visited_at_value(raw):
    """Accept HTML datetime-local or 'YYYY-MM-DD HH:MM:SS'; return datetime or None."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = s.replace('Z', '')
    if 'T' in s:
        if s.count(':') == 1:
            s += ':00'
        try:
            return datetime.fromisoformat(s)
        except ValueError:
            return None
    try:
        return datetime.strptime(s, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        try:
            return datetime.strptime(s, '%Y-%m-%d %H:%M')
        except ValueError:
            return None


@app.route('/api/admin/patients', methods=['GET'])
def api_admin_patients_list():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    q = (request.args.get('q') or '').strip()
    cat_raw = normalize_patient_category(request.args.get('category'))
    if cat_raw == '':
        cat_raw = ''
    if cat_raw and cat_raw not in PATIENT_CATEGORIES:
        return jsonify({'status': 'error', 'message': 'Invalid category filter.'}), 400
    category = cat_raw or None
    try:
        limit = int(request.args.get('limit', 50))
    except ValueError:
        limit = 50
    limit = max(1, min(limit, 200))
    cursor = conn.cursor()
    try:
        cat_clause = ''
        params_tail = []
        if category:
            cat_clause = ' AND patient_category = ?'
            params_tail.append(category)

        if not q:
            cursor.execute(
                f"""
                SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category, phone,
                       email, barangay, created_at
                FROM patients
                WHERE 1=1{cat_clause}
                ORDER BY last_name ASC, first_name ASC
                LIMIT ?
                """,
                tuple(params_tail) + (limit,),
            )
        else:
            term = f'%{q}%'
            cursor.execute(
                f"""
                SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category, phone,
                       email, barangay, created_at
                FROM patients
                WHERE (first_name LIKE ?
                   OR last_name LIKE ?
                   OR (first_name || ' ' || last_name) LIKE ?
                   OR IFNULL(phone, '') LIKE ?
                   OR IFNULL(email, '') LIKE ?
                   OR IFNULL(barangay, '') LIKE ?
                   OR CAST(id AS TEXT) = ?){cat_clause}
                ORDER BY last_name ASC, first_name ASC
                LIMIT ?
                """,
                (term, term, term, term, term, term, q) + tuple(params_tail) + (limit,),
            )
        rows = cursor.fetchall()
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load patients.'}), 500
    finally:
        cursor.close()
    for row in rows:
        if row.get('date_of_birth'):
            row['date_of_birth'] = row['date_of_birth'].isoformat()
        if row.get('created_at'):
            row['created_at'] = row['created_at'].isoformat(sep=' ', timespec='seconds')
    return jsonify({'status': 'ok', 'patients': rows}), 200


@app.route('/api/admin/patients/export.csv', methods=['GET'])
def api_admin_patients_export_csv():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    q = (request.args.get('q') or '').strip()
    category_raw = (request.args.get('category') or '').strip()
    category = normalize_patient_category(category_raw) if category_raw else ''
    if category_raw and not category:
        return jsonify({'status': 'error', 'message': 'Invalid category filter.'}), 400

    clauses = ['1=1']
    params = []
    if category:
        clauses.append('patient_category = ?')
        params.append(category)
    if q:
        term = f'%{q}%'
        clauses.append(
            """(
              first_name LIKE ?
              OR last_name LIKE ?
              OR (first_name || ' ' || last_name) LIKE ?
              OR IFNULL(phone, '') LIKE ?
              OR IFNULL(email, '') LIKE ?
              OR IFNULL(barangay, '') LIKE ?
              OR CAST(id AS TEXT) = ?
            )"""
        )
        params.extend([term, term, term, term, term, term, q])

    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category,
                   phone, email, address_line, barangay, notes, created_at
            FROM patients
            WHERE """ + ' AND '.join(clauses) + """
            ORDER BY last_name ASC, first_name ASC, id ASC
            """,
            tuple(params),
        )
        rows = cursor.fetchall()
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not export patients.'}), 500
    finally:
        cursor.close()

    header = [
        'Patient ID', 'First name', 'Last name', 'Date of birth', 'Age', 'Sex',
        'Care group', 'Phone', 'Email', 'Barangay', 'Address', 'Notes', 'Registered',
    ]
    data = []
    for row in rows:
        age = row.get('age')
        if age is None or age == '':
            age = _age_from_dob(row.get('date_of_birth'))
        created = row.get('created_at')
        if created and hasattr(created, 'isoformat'):
            created = created.isoformat(sep=' ', timespec='seconds')
        dob = row.get('date_of_birth')
        if dob and hasattr(dob, 'isoformat'):
            dob = dob.isoformat()
        data.append([
            row.get('id') or '',
            row.get('first_name') or '',
            row.get('last_name') or '',
            dob or '',
            age if age is not None else '',
            (row.get('sex') or '').title(),
            _patient_category_label(row.get('patient_category')),
            row.get('phone') or '',
            row.get('email') or '',
            row.get('barangay') or '',
            row.get('address_line') or '',
            _normalize_multiline_text(row.get('notes') or ''),
            created or '',
        ])
    filename = f"healthbayan-patients-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return _csv_download(header, data, filename)


@app.route('/api/admin/patients', methods=['POST'])
def api_admin_patient_create():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    return jsonify({
        'status': 'error',
        'message': 'Adding patient in Admin is disabled. Use BHW add patient workflow.',
    }), 403


@app.route('/api/admin/patients/<int:patient_id>', methods=['GET'])
def api_admin_patient_get(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category, phone, email,
                   address_line, barangay, notes, created_at, updated_at
            FROM patients
            WHERE id = ?
            LIMIT 1
            """,
            (patient_id,),
        )
        row = cursor.fetchone()
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load patient.'}), 500
    finally:
        cursor.close()
    if not row:
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    if row.get('date_of_birth'):
        row['date_of_birth'] = row['date_of_birth'].isoformat()
    for key in ('created_at', 'updated_at'):
        if row.get(key):
            row[key] = row[key].isoformat(sep=' ', timespec='seconds')
    return jsonify({'status': 'ok', 'patient': row}), 200


@app.route('/api/admin/patients/<int:patient_id>', methods=['PUT'])
def api_admin_patient_update(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    data = request.get_json() or {}
    first = (data.get('first_name') or '').strip()
    last = (data.get('last_name') or '').strip()
    if not first or not last:
        return jsonify({'status': 'error', 'message': 'First and last name are required.'}), 400
    sex = (data.get('sex') or '').strip().lower()
    if sex not in ('female', 'male'):
        return jsonify({'status': 'error', 'message': 'Sex must be either male or female.'}), 400
    dob_raw = (data.get('date_of_birth') or '').strip()
    date_of_birth = None if not dob_raw else dob_raw
    phone = (data.get('phone') or '').strip() or None
    email = (data.get('email') or '').strip().lower() or None
    address_line = (data.get('address_line') or '').strip() or None
    barangay = (data.get('barangay') or '').strip() or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    patient_category = normalize_patient_category(
        data.get('care_group') or data.get('patient_category')
    )
    if not patient_category:
        return jsonify({
            'status': 'error',
            'message': 'Care group must be child, maternal, senior, or adult.',
        }), 400
    try:
        age = parse_patient_age(data.get('age'))
    except ValueError as err:
        return jsonify({'status': 'error', 'message': str(err)}), 400
    if email and _patient_email_exists(conn, email, exclude_patient_id=patient_id):
        return jsonify({'status': 'error', 'message': 'That email is already used by another patient.'}), 409
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE patients SET
              first_name = ?,
              last_name = ?,
              date_of_birth = ?,
              age = ?,
              sex = ?,
              patient_category = ?,
              phone = ?,
              email = ?,
              address_line = ?,
              barangay = ?,
              notes = ?
            WHERE id = ?
            """,
            (
                first,
                last,
                date_of_birth,
                age,
                sex,
                patient_category,
                phone,
                email,
                address_line,
                barangay,
                notes,
                patient_id,
            ),
        )
        if cursor.rowcount == 0:
            # Some databases return rowcount=0 when no fields changed; verify existence before 404.
            cursor.execute('SELECT 1 FROM patients WHERE id = ? LIMIT 1', (patient_id,))
            if cursor.fetchone() is None:
                conn.rollback()
                return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not update patient.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Patient profile was saved successfully.'}), 200


@app.route('/api/admin/patients/<int:patient_id>', methods=['DELETE'])
def api_admin_patient_delete(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    cursor = conn.cursor()
    try:
        cursor.execute('DELETE FROM patients WHERE id = ?', (patient_id,))
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not delete patient.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Patient was deleted successfully.'}), 200


@app.route('/api/admin/health-stats', methods=['GET'])
@app.route('/api/admin/stats', methods=['GET'])
def api_admin_health_stats():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    try:
        stats = _collect_admin_health_stats(conn)
    except Exception as err:
        app.logger.exception('Could not build admin health statistics')
        return jsonify({
            'status': 'error',
            'message': f'Could not load statistics: {err!s}',
        }), 500
    return jsonify(stats), 200


@app.route('/api/admin/reports/health-stats.pdf', methods=['GET'])
def api_admin_health_stats_pdf():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503

    try:
        stats = _collect_admin_health_stats(conn)
    except Exception as err:
        app.logger.exception('Could not build admin health report')
        return jsonify({
            'status': 'error',
            'message': f'Could not build health report: {err!s}',
        }), 500

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    w, h = A4
    y = h - 48

    def line(text, size=11, gap=16):
        nonlocal y
        if y < 56:
            pdf.showPage()
            y = h - 48
        pdf.setFont('Helvetica', size)
        pdf.drawString(48, y, text)
        y -= gap

    pdf.setTitle('HealthBayan Health Statistics Report')
    line('HealthBayan+ Health Statistics Report', size=15, gap=22)
    line(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", size=10, gap=18)
    line(f"Generated by: {session.get('admin_email') or 'Administrator'}", size=10, gap=20)

    line('Summary', size=12, gap=18)
    line(f"- Patients registered: {stats['total_patients']}")
    line(f"- Total visits logged: {stats['total_visits']}")
    line(f"- Visits in last 30 days: {stats['visits_last_30_days']}", gap=20)

    line('Patients by category', size=12, gap=18)
    for key in PATIENT_CATEGORIES:
        line(f"- {_patient_category_label(key)}: {stats['patients_by_category'].get(key, 0)}")
    line('', gap=4)

    line('Patients by sex', size=12, gap=18)
    line(f"- Female: {stats['patients_by_sex'].get('female', 0)}")
    line(f"- Male: {stats['patients_by_sex'].get('male', 0)}", gap=20)

    line('High-risk monitoring', size=12, gap=18)
    line(f"- Monitoring logs: {stats['monitoring_logs']}")
    line(f"- High-risk logs: {stats['high_risk_logs']}")
    line(f"- At-risk logs: {stats['at_risk_logs']}", gap=20)

    imm = stats['immunizations']
    line('Child immunization status', size=12, gap=18)
    line(f"- Completed: {imm['completed']}")
    line(f"- Overdue: {imm['overdue']}")
    line(f"- Due today: {imm['due']}")
    line(f"- Upcoming: {imm['upcoming']}", gap=20)

    line('Visits by month (last six months)', size=12, gap=18)
    for row in stats['visits_by_month']:
        line(f"- {row['label']}: {row['count']}")

    pdf.showPage()
    pdf.save()
    buffer.seek(0)
    filename = f"health-stats-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.pdf"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=filename,
        mimetype='application/pdf',
    )


@app.route('/api/admin/geographical-health-report', methods=['GET'])
def api_admin_geographical_health_report():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    try:
        report = _collect_geographical_health_report(conn)
    except Exception as err:
        app.logger.exception('Could not build geographical health report')
        return jsonify({
            'status': 'error',
            'message': f'Could not load report: {err!s}',
        }), 500
    return jsonify(report), 200


@app.route('/api/bhw/geographical-health-report', methods=['GET'])
def api_bhw_geographical_health_report():
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    try:
        report = _collect_geographical_health_report(conn)
    except Exception as err:
        app.logger.exception('Could not build geographical health report')
        return jsonify({
            'status': 'error',
            'message': f'Could not load report: {err!s}',
        }), 500
    return jsonify(report), 200


@app.route('/api/admin/announcements', methods=['POST'])
def api_admin_announcement_create():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    data = request.get_json() or {}
    message = (data.get('message') or '').strip()
    if not message:
        return jsonify({'status': 'error', 'message': 'Announcement message is required.'}), 400
    if len(message) > 1000:
        return jsonify({'status': 'error', 'message': 'Announcement is too long (max 1000 characters).'}), 400
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO announcements (message, created_by)
            VALUES (?, ?)
            """,
            (message, session.get('admin_email')),
        )
        new_id = cursor.lastrowid
        conn.commit()
    except Error:
        conn.rollback()
        return jsonify({'status': 'error', 'message': 'Could not post announcement.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Announcement posted.', 'id': new_id}), 201


@app.route('/api/admin/announcements', methods=['GET'])
def api_admin_announcements_list():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    try:
        limit = int(request.args.get('limit', 20))
    except ValueError:
        limit = 20
    limit = max(1, min(limit, 50))
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, message, created_by, created_at
            FROM announcements
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = cursor.fetchall()
    except Error:
        return jsonify({'status': 'error', 'message': 'Could not load announcements.'}), 500
    finally:
        cursor.close()
    for row in rows:
        _serialize_announcement_row(row)
    return jsonify({'status': 'ok', 'announcements': rows}), 200


@app.route('/api/admin/announcements/<int:announcement_id>', methods=['PUT'])
def api_admin_announcement_update(announcement_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    data = request.get_json() or {}
    message = (data.get('message') or '').strip()
    if not message:
        return jsonify({'status': 'error', 'message': 'Announcement message is required.'}), 400
    if len(message) > 1000:
        return jsonify({'status': 'error', 'message': 'Announcement is too long (max 1000 characters).'}), 400
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE announcements
            SET message = ?, created_by = ?
            WHERE id = ?
            """,
            (message, session.get('admin_email'), announcement_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Announcement not found.'}), 404
        conn.commit()
    except Error:
        conn.rollback()
        return jsonify({'status': 'error', 'message': 'Could not update announcement.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Announcement updated.'}), 200


@app.route('/api/admin/announcements/<int:announcement_id>', methods=['DELETE'])
def api_admin_announcement_delete(announcement_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute('DELETE FROM announcements WHERE id = ?', (announcement_id,))
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Announcement not found.'}), 404
        conn.commit()
    except Error:
        conn.rollback()
        return jsonify({'status': 'error', 'message': 'Could not delete announcement.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Announcement deleted.'}), 200


@app.route('/api/announcements', methods=['GET'])
def api_announcements_list():
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    try:
        limit = int(request.args.get('limit', 3))
    except ValueError:
        limit = 3
    limit = max(1, min(limit, 10))
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, message, created_by, created_at
            FROM announcements
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = cursor.fetchall()
    except Error:
        return jsonify({'status': 'error', 'message': 'Could not load announcements.'}), 500
    finally:
        cursor.close()
    for row in rows:
        _serialize_announcement_row(row)
    return jsonify({'status': 'ok', 'announcements': rows}), 200


def _normalize_multiline_text(value):
    """Convert literal escaped newlines (e.g. 'a\\nb') into real line breaks."""
    if not isinstance(value, str):
        return value
    text = value.replace('\\r\\n', '\n').replace('\\r', '\n').replace('\\n', '\n')
    return text.replace('\r\n', '\n').replace('\r', '\n')


def _serialize_visit_row(row):
    for key in ('chief_complaint', 'notes'):
        if row.get(key):
            row[key] = _normalize_multiline_text(row[key])
    if row.get('visited_at'):
        v = row['visited_at']
        row['visited_at'] = v.isoformat(sep=' ', timespec='seconds') if hasattr(v, 'isoformat') else str(v)
    for key in ('created_at', 'updated_at'):
        if row.get(key):
            row[key] = row[key].isoformat(sep=' ', timespec='seconds')
    return row


@app.route('/api/admin/patients/<int:patient_id>/visits', methods=['GET'])
def api_admin_patient_visits_list(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    if not _patient_exists(patient_id):
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    try:
        limit = int(request.args.get('limit', 100))
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 500))
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, patient_id, visited_at, visit_type, chief_complaint, notes,
                   recorded_by, created_at, updated_at
            FROM patient_visit_logs
            WHERE patient_id = ?
            ORDER BY visited_at DESC, id DESC
            LIMIT ?
            """,
            (patient_id, limit),
        )
        rows = cursor.fetchall()
    except Error as err:
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load visit logs.'}), 500
    finally:
        cursor.close()
    for row in rows:
        _serialize_visit_row(row)
    return jsonify({'status': 'ok', 'visits': rows}), 200


@app.route('/api/admin/patients/<int:patient_id>/health-recommendation', methods=['GET'])
def api_admin_patient_health_recommendation(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    if not _patient_exists(patient_id):
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    vitals = _latest_patient_vitals(conn, patient_id)
    latest_visit = _latest_health_visit(conn, patient_id)
    if not vitals and not latest_visit:
        return jsonify({
            'status': 'ok',
            'recommendation': None,
            'vitals': {},
            'message': 'No monitoring vitals have been recorded for this patient yet.',
        }), 200
    context = _monitoring_patient_context(conn, patient_id) or {}
    findings = {
        'age': context.get('age'),
        'care_group': _patient_category_label(context.get('category')) if context.get('category') else 'unknown',
        'vitals': vitals,
    }
    if latest_visit:
        visited_at = latest_visit.get('visited_at')
        findings['latest_visit_type'] = latest_visit.get('visit_type')
        findings['latest_visit_at'] = (
            visited_at.isoformat(sep=' ', timespec='seconds')
            if hasattr(visited_at, 'isoformat') else visited_at
        )
        findings['latest_findings'] = _strip_monitoring_ai_sections(
            latest_visit.get('notes') or ''
        )[:1200]
        findings['recorded_status'] = _monitoring_risk_from_notes(
            _strip_monitoring_ai_sections(latest_visit.get('notes') or '')
        )
    try:
        data, err = _call_gemini_monitoring_support(
            'Patient health record', context.get('name'), findings
        )
    except Exception as e:
        app.logger.exception('Gemini recommendation error: %s', e)
        data, err = None, 'Gemini service is temporarily unavailable.'
    if err or not data:
        return jsonify({
            'status': 'ok',
            'vitals': vitals,
            'recommendation': _local_health_recommendation(vitals, context, latest_visit),
            'ai_available': False,
        }), 200
    status = data.get('patient_status') or {}
    recommendations = data.get('recommendations') or []
    summary = status.get('reason') or ''
    if not recommendations and not summary:
        return jsonify({
            'status': 'ok',
            'vitals': vitals,
            'recommendation': _local_health_recommendation(vitals, context, latest_visit),
            'ai_available': False,
        }), 200
    return jsonify({
        'status': 'ok',
        'vitals': vitals,
        'recommendation': {
            'summary': summary,
            'recommendations': recommendations,
        },
        'ai_available': True,
    }), 200


@app.route('/api/bhw/patients/<int:patient_id>/health-recommendation', methods=['GET'])
def api_bhw_patient_health_recommendation(patient_id):
    vitals = {}
    latest_visit = None
    context = {}
    try:
        if not bhw_must_be_logged_in():
            return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
        conn = get_db()
        if not conn:
            return jsonify({
                'status': 'error',
                'message': 'Database is not available.',
            }), 503
        if not _patient_exists(patient_id):
            return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
        raw_vitals = _latest_patient_vitals(conn, patient_id)
        vitals = {}
        if isinstance(raw_vitals, dict):
            for key, value in raw_vitals.items():
                if value is None:
                    continue
                text = str(value).strip()
                if text:
                    vitals[str(key)] = text
        latest_visit = _latest_health_visit(conn, patient_id)
        if not vitals and not latest_visit:
            return jsonify({
                'status': 'ok',
                'recommendation': None,
                'vitals': {},
                'message': 'No monitoring vitals have been recorded for this patient yet.',
            }), 200
        context = _monitoring_patient_context(conn, patient_id) or {}
        if not isinstance(context, dict):
            context = {}
        findings = {
            'age': context.get('age'),
            'care_group': _patient_category_label(context.get('category')) if context.get('category') else 'unknown',
            'vitals': vitals,
        }
        if latest_visit:
            visited_at = latest_visit.get('visited_at')
            findings['latest_visit_type'] = latest_visit.get('visit_type')
            findings['latest_visit_at'] = (
                visited_at.isoformat(sep=' ', timespec='seconds')
                if hasattr(visited_at, 'isoformat') else visited_at
            )
            findings['latest_findings'] = _strip_monitoring_ai_sections(
                latest_visit.get('notes') or ''
            )[:1200]
            findings['recorded_status'] = _monitoring_risk_from_notes(
                _strip_monitoring_ai_sections(latest_visit.get('notes') or '')
            )
        try:
            data, err = _call_gemini_monitoring_support(
                'Patient health record', context.get('name'), findings
            )
        except Exception as e:
            app.logger.exception('Gemini recommendation error: %s', e)
            data, err = None, 'Gemini service is temporarily unavailable.'
        if err or not data:
            return jsonify({
                'status': 'ok',
                'vitals': vitals,
                'recommendation': _local_health_recommendation(vitals, context, latest_visit),
                'ai_available': False,
            }), 200
        status = data.get('patient_status') or {}
        recommendations = data.get('recommendations') or []
        summary = status.get('reason') or ''
        if not recommendations and not summary:
            return jsonify({
                'status': 'ok',
                'vitals': vitals,
                'recommendation': _local_health_recommendation(vitals, context, latest_visit),
                'ai_available': False,
            }), 200
        return jsonify({
            'status': 'ok',
            'vitals': vitals,
            'recommendation': {
                'summary': summary,
                'recommendations': recommendations,
            },
            'ai_available': True,
        }), 200
    except Exception:
        try:
            fallback = _local_health_recommendation(vitals, context, latest_visit)
        except Exception:
            fallback = {
                'summary': 'Personalized guidance is temporarily unavailable. Continue routine monitoring and record any new symptoms.',
                'recommendations': [
                    'Continue routine monitoring and record any new symptoms.',
                ],
            }
        return jsonify({
            'status': 'ok',
            'vitals': vitals if isinstance(vitals, dict) else {},
            'recommendation': fallback,
            'ai_available': False,
            'message': 'Personalized guidance is temporarily unavailable; showing a basic recommendation.',
        }), 200


@app.route('/api/admin/patients/<int:patient_id>/visits', methods=['POST'])
def api_admin_patient_visit_create(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    if not _patient_exists(patient_id):
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    data = request.get_json() or {}
    visited_at = _parse_visited_at_value(data.get('visited_at'))
    if visited_at is None:
        visited_at = datetime.now()
    visit_type = (data.get('visit_type') or '').strip() or None
    chief_complaint = _normalize_multiline_text((data.get('chief_complaint') or '').strip()) or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    recorded_by = (session.get('admin_email') or '').strip() or None
    ai_questions, ai_recommendations, notes, _ai_error = _monitoring_ai_for_visit(
        conn, patient_id, visit_type, notes
    )
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO patient_visit_logs
              (patient_id, visited_at, visit_type, chief_complaint, notes,
               ai_screening_questions, ai_recommendations, recorded_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (patient_id, visited_at, visit_type, chief_complaint, notes,
             ai_questions, ai_recommendations, recorded_by),
        )
        new_id = cursor.lastrowid
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not add visit log.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Visit was logged successfully.', 'id': new_id}), 201


@app.route('/api/admin/patients/<int:patient_id>/visits/<int:visit_id>', methods=['PUT'])
def api_admin_patient_visit_update(patient_id, visit_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    data = request.get_json() or {}
    visited_at = _parse_visited_at_value(data.get('visited_at'))
    if visited_at is None:
        return jsonify({'status': 'error', 'message': 'Visit date and time are required.'}), 400
    visit_type = (data.get('visit_type') or '').strip() or None
    chief_complaint = _normalize_multiline_text((data.get('chief_complaint') or '').strip()) or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    ai_questions, ai_recommendations, notes, _ai_error = _monitoring_ai_for_visit(
        conn, patient_id, visit_type, notes
    )
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE patient_visit_logs SET
              visited_at = ?,
              visit_type = ?,
              chief_complaint = ?,
              notes = ?,
              ai_screening_questions = COALESCE(?, ai_screening_questions),
              ai_recommendations = COALESCE(?, ai_recommendations)
            WHERE id = ? AND patient_id = ?
            """,
            (visited_at, visit_type, chief_complaint, notes,
             ai_questions, ai_recommendations, visit_id, patient_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Visit log not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not update visit log.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Visit log was updated successfully.'}), 200


@app.route('/api/admin/patients/<int:patient_id>/visits/<int:visit_id>', methods=['DELETE'])
def api_admin_patient_visit_delete(patient_id, visit_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            'DELETE FROM patient_visit_logs WHERE id = ? AND patient_id = ?',
            (visit_id, patient_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Visit log not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not delete visit log.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Visit log was deleted successfully.'}), 200


@app.route('/api/admin/patients/<int:patient_id>/immunizations', methods=['GET'])
def api_admin_patient_immunizations_list(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    return _list_child_immunizations(patient_id)


@app.route('/api/admin/patients/<int:patient_id>/immunizations', methods=['POST'])
def api_admin_patient_immunization_save(patient_id):
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    recorded_by = (session.get('admin_email') or '').strip() or None
    return _save_child_immunization(patient_id, recorded_by)


def _serialize_monitoring_rows(rows):
    for row in rows:
        row['patient_name'] = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
        if row.get('visited_at') and hasattr(row['visited_at'], 'isoformat'):
            row['visited_at'] = row['visited_at'].isoformat(sep=' ', timespec='seconds')
        for key in ('chief_complaint', 'notes'):
            if row.get(key):
                row[key] = _normalize_multiline_text(row[key])
        row['ai_screening_questions'] = _parse_ai_list(row.get('ai_screening_questions'))
        row['ai_recommendations'] = _parse_ai_list(row.get('ai_recommendations'))
        row['risk_status'] = _monitoring_risk_from_notes(row.get('notes'))
        row['risk_label'] = MONITORING_RISK_LABELS.get(row['risk_status'], 'Unknown')
    return rows


def _build_monitoring_records_query(q, category, risk_status, limit=None):
    clauses = ["LOWER(IFNULL(v.visit_type, '')) LIKE ?"]
    params = ['%monitoring%']
    if category:
        clauses.append('p.patient_category = ?')
        params.append(category)
    if risk_status:
        risk_sql, risk_params = _monitoring_risk_filter(risk_status)
        if risk_sql:
            clauses.append(risk_sql)
            params.extend(risk_params)
    if q:
        term = f'%{q}%'
        clauses.append(
            """(
              p.first_name LIKE ?
              OR p.last_name LIKE ?
              OR (p.first_name || ' ' || p.last_name) LIKE ?
              OR CAST(v.patient_id AS TEXT) = ?
              OR IFNULL(v.visit_type, '') LIKE ?
              OR IFNULL(v.notes, '') LIKE ?
            )"""
        )
        params.extend([term, term, term, q, term, term])
    sql = """
        SELECT v.id, v.patient_id, v.visited_at, v.visit_type, v.chief_complaint, v.notes,
               v.ai_screening_questions, v.ai_recommendations, v.recorded_by,
               p.first_name, p.last_name, p.patient_category
        FROM patient_visit_logs v
        JOIN patients p ON p.id = v.patient_id
        WHERE """ + ' AND '.join(clauses) + """
        ORDER BY v.visited_at DESC, v.id DESC
    """
    if limit is not None:
        sql += ' LIMIT ?'
        params.append(limit)
    return sql, tuple(params)


def _monitoring_filter_args():
    category_raw = (request.args.get('category') or '').strip()
    category = normalize_patient_category(category_raw) if category_raw else ''
    status_raw = (request.args.get('status') or '').strip().lower()
    status = status_raw.replace('-', '_').replace(' ', '_')
    return category_raw, category, status


@app.route('/api/admin/monitoring-records', methods=['GET'])
def api_admin_monitoring_records_list():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    q = (request.args.get('q') or '').strip()
    category_raw, category, status = _monitoring_filter_args()
    if category_raw and not category:
        return jsonify({'status': 'error', 'message': 'Invalid category filter.'}), 400
    if status not in ('', 'high_risk', 'at_risk', 'normal', 'unknown'):
        return jsonify({'status': 'error', 'message': 'Invalid risk status filter.'}), 400
    try:
        limit = int(request.args.get('limit', 200))
    except ValueError:
        limit = 200
    limit = max(1, min(limit, 500))
    sql, params = _build_monitoring_records_query(q, category, status, limit=limit)
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    except Error as err:
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load monitoring records.'}), 500
    finally:
        cursor.close()
    _serialize_monitoring_rows(rows)
    return jsonify({'status': 'ok', 'records': rows}), 200


@app.route('/api/admin/monitoring-records/export.csv', methods=['GET'])
def api_admin_monitoring_records_export_csv():
    if not admin_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'Administrator sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    q = (request.args.get('q') or '').strip()
    category_raw, category, status = _monitoring_filter_args()
    if category_raw and not category:
        return jsonify({'status': 'error', 'message': 'Invalid category filter.'}), 400
    if status not in ('', 'high_risk', 'at_risk', 'normal', 'unknown'):
        return jsonify({'status': 'error', 'message': 'Invalid risk status filter.'}), 400
    sql, params = _build_monitoring_records_query(q, category, status)
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        rows = _serialize_monitoring_rows(cursor.fetchall())
    except Error as err:
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not export monitoring records.'}), 500
    finally:
        cursor.close()

    header = [
        'Record ID', 'Date', 'Patient', 'Patient ID', 'Care group', 'Monitoring type',
        'Risk status', 'Chief complaint', 'Summary', 'Recorded by',
    ]
    data = []
    for row in rows:
        data.append([
            row.get('id') or '',
            row.get('visited_at') or '',
            row.get('patient_name') or '',
            row.get('patient_id') or '',
            _patient_category_label(row.get('patient_category')),
            row.get('visit_type') or '',
            row.get('risk_label') or 'Unknown',
            row.get('chief_complaint') or '',
            _normalize_multiline_text(row.get('notes') or ''),
            row.get('recorded_by') or '',
        ])
    filename = f"healthbayan-monitoring-visits-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return _csv_download(header, data, filename)


@app.route('/api/bhw/patients', methods=['GET'])
def api_bhw_patients_list():
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    q = (request.args.get('q') or '').strip()
    cat_raw = normalize_patient_category(request.args.get('category'))
    if cat_raw == '':
        cat_raw = ''
    if cat_raw and cat_raw not in PATIENT_CATEGORIES:
        return jsonify({'status': 'error', 'message': 'Invalid category filter.'}), 400
    category = cat_raw or None
    try:
        limit = int(request.args.get('limit', 50))
    except ValueError:
        limit = 50
    limit = max(1, min(limit, 200))
    cursor = conn.cursor()
    try:
        cat_clause = ''
        params_tail = []
        if category:
            cat_clause = ' AND patient_category = ?'
            params_tail.append(category)
        if not q:
            cursor.execute(
                f"""
                SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category, phone,
                       email, barangay, created_at
                FROM patients
                WHERE 1=1{cat_clause}
                ORDER BY last_name ASC, first_name ASC
                LIMIT ?
                """,
                tuple(params_tail) + (limit,),
            )
        else:
            term = f'%{q}%'
            cursor.execute(
                f"""
                SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category, phone,
                       email, barangay, created_at
                FROM patients
                WHERE (first_name LIKE ?
                   OR last_name LIKE ?
                   OR (first_name || ' ' || last_name) LIKE ?
                   OR IFNULL(phone, '') LIKE ?
                   OR IFNULL(email, '') LIKE ?
                   OR IFNULL(barangay, '') LIKE ?
                   OR CAST(id AS TEXT) = ?){cat_clause}
                ORDER BY last_name ASC, first_name ASC
                LIMIT ?
                """,
                (term, term, term, term, term, term, q) + tuple(params_tail) + (limit,),
            )
        rows = cursor.fetchall()
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load patients.'}), 500
    finally:
        cursor.close()
    for row in rows:
        if row.get('date_of_birth'):
            row['date_of_birth'] = row['date_of_birth'].isoformat()
        if row.get('created_at'):
            row['created_at'] = row['created_at'].isoformat(sep=' ', timespec='seconds')
    return jsonify({'status': 'ok', 'patients': rows}), 200


@app.route('/api/bhw/patients', methods=['POST'])
def api_bhw_patient_create():
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    data = request.get_json() or {}
    first = (data.get('first_name') or '').strip()
    last = (data.get('last_name') or '').strip()
    if not first or not last:
        return jsonify({'status': 'error', 'message': 'First and last name are required.'}), 400
    sex = (data.get('sex') or '').strip().lower()
    if sex not in ('female', 'male'):
        return jsonify({'status': 'error', 'message': 'Sex must be either male or female.'}), 400
    dob_raw = (data.get('date_of_birth') or '').strip()
    date_of_birth = None if not dob_raw else dob_raw
    phone = (data.get('phone') or '').strip() or None
    email = (data.get('email') or '').strip().lower() or None
    address_line = (data.get('address_line') or '').strip() or None
    barangay = (data.get('barangay') or '').strip() or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    patient_category = normalize_patient_category(
        data.get('care_group') or data.get('patient_category')
    )
    if not patient_category:
        return jsonify({
            'status': 'error',
            'message': 'Care group must be child, maternal, senior, or adult.',
        }), 400
    try:
        age = parse_patient_age(data.get('age'))
    except ValueError as err:
        return jsonify({'status': 'error', 'message': str(err)}), 400
    if email and _patient_email_exists(conn, email):
        return jsonify({'status': 'error', 'message': 'That email is already used by another patient.'}), 409
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO patients (
              first_name, last_name, date_of_birth, age, sex, patient_category,
              phone, email, address_line, barangay, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                first,
                last,
                date_of_birth,
                age,
                sex,
                patient_category,
                phone,
                email,
                address_line,
                barangay,
                notes,
            ),
        )
        new_id = cursor.lastrowid
        conn.commit()
    except Error as err:
        conn.rollback()
        schema_err = _patients_write_schema_error_response(err)
        if schema_err:
            return schema_err
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': f'Could not create patient: {err!s}'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Patient was added successfully.', 'id': new_id}), 201


@app.route('/api/bhw/patients/<int:patient_id>', methods=['GET'])
def api_bhw_patient_get(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, first_name, last_name, date_of_birth, age, sex, patient_category, phone, email,
                   address_line, barangay, notes, created_at, updated_at
            FROM patients
            WHERE id = ?
            LIMIT 1
            """,
            (patient_id,),
        )
        row = cursor.fetchone()
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load patient.'}), 500
    finally:
        cursor.close()
    if not row:
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    if row.get('date_of_birth'):
        row['date_of_birth'] = row['date_of_birth'].isoformat()
    for key in ('created_at', 'updated_at'):
        if row.get(key):
            row[key] = row[key].isoformat(sep=' ', timespec='seconds')
    return jsonify({'status': 'ok', 'patient': row}), 200


@app.route('/api/bhw/patients/<int:patient_id>', methods=['PUT'])
def api_bhw_patient_update(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    data = request.get_json() or {}
    first = (data.get('first_name') or '').strip()
    last = (data.get('last_name') or '').strip()
    if not first or not last:
        return jsonify({'status': 'error', 'message': 'First and last name are required.'}), 400
    sex = (data.get('sex') or '').strip().lower()
    if sex not in ('female', 'male'):
        return jsonify({'status': 'error', 'message': 'Sex must be either male or female.'}), 400
    dob_raw = (data.get('date_of_birth') or '').strip()
    date_of_birth = None if not dob_raw else dob_raw
    phone = (data.get('phone') or '').strip() or None
    email = (data.get('email') or '').strip().lower() or None
    address_line = (data.get('address_line') or '').strip() or None
    barangay = (data.get('barangay') or '').strip() or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    patient_category = normalize_patient_category(
        data.get('care_group') or data.get('patient_category')
    )
    if not patient_category:
        return jsonify({
            'status': 'error',
            'message': 'Care group must be child, maternal, senior, or adult.',
        }), 400
    try:
        age = parse_patient_age(data.get('age'))
    except ValueError as err:
        return jsonify({'status': 'error', 'message': str(err)}), 400
    if email and _patient_email_exists(conn, email, exclude_patient_id=patient_id):
        return jsonify({'status': 'error', 'message': 'That email is already used by another patient.'}), 409
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE patients SET
              first_name = ?,
              last_name = ?,
              date_of_birth = ?,
              age = ?,
              sex = ?,
              patient_category = ?,
              phone = ?,
              email = ?,
              address_line = ?,
              barangay = ?,
              notes = ?
            WHERE id = ?
            """,
            (
                first,
                last,
                date_of_birth,
                age,
                sex,
                patient_category,
                phone,
                email,
                address_line,
                barangay,
                notes,
                patient_id,
            ),
        )
        if cursor.rowcount == 0:
            cursor.execute('SELECT 1 FROM patients WHERE id = ? LIMIT 1', (patient_id,))
            if cursor.fetchone() is None:
                conn.rollback()
                return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not update patient.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Patient profile was saved successfully.'}), 200


@app.route('/api/bhw/patients/<int:patient_id>', methods=['DELETE'])
def api_bhw_patient_delete(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    cursor = conn.cursor()
    try:
        cursor.execute('DELETE FROM patients WHERE id = ?', (patient_id,))
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not delete patient.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Patient was deleted successfully.'}), 200


@app.route('/api/bhw/patients/<int:patient_id>/visits', methods=['GET'])
def api_bhw_patient_visits_list(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    if not _patient_exists(patient_id):
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    try:
        limit = int(request.args.get('limit', 100))
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 500))
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, patient_id, visited_at, visit_type, chief_complaint, notes,
                   recorded_by, created_at, updated_at
            FROM patient_visit_logs
            WHERE patient_id = ?
            ORDER BY visited_at DESC, id DESC
            LIMIT ?
            """,
            (patient_id, limit),
        )
        rows = cursor.fetchall()
    except Error as err:
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load visit logs.'}), 500
    finally:
        cursor.close()
    for row in rows:
        _serialize_visit_row(row)
    return jsonify({'status': 'ok', 'visits': rows}), 200


@app.route('/api/bhw/patients/<int:patient_id>/visits', methods=['POST'])
def api_bhw_patient_visit_create(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    if not _patient_exists(patient_id):
        return jsonify({'status': 'error', 'message': 'Patient not found.'}), 404
    data = request.get_json() or {}
    visited_at = _parse_visited_at_value(data.get('visited_at'))
    if visited_at is None:
        visited_at = datetime.now()
    visit_type = (data.get('visit_type') or '').strip() or None
    chief_complaint = _normalize_multiline_text((data.get('chief_complaint') or '').strip()) or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    recorded_by = (session.get('user_email') or session.get('user_first_name') or 'BHW').strip()
    ai_questions, ai_recommendations, notes, _ai_error = _monitoring_ai_for_visit(
        conn, patient_id, visit_type, notes
    )
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO patient_visit_logs
              (patient_id, visited_at, visit_type, chief_complaint, notes,
               ai_screening_questions, ai_recommendations, recorded_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (patient_id, visited_at, visit_type, chief_complaint, notes,
             ai_questions, ai_recommendations, recorded_by),
        )
        new_id = cursor.lastrowid
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not add visit log.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Visit was logged successfully.', 'id': new_id}), 201


@app.route('/api/bhw/patients/<int:patient_id>/visits/<int:visit_id>', methods=['PUT'])
def api_bhw_patient_visit_update(patient_id, visit_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    data = request.get_json() or {}
    visited_at = _parse_visited_at_value(data.get('visited_at'))
    if visited_at is None:
        return jsonify({'status': 'error', 'message': 'Visit date and time are required.'}), 400
    visit_type = (data.get('visit_type') or '').strip() or None
    chief_complaint = _normalize_multiline_text((data.get('chief_complaint') or '').strip()) or None
    notes = _normalize_multiline_text((data.get('notes') or '').strip()) or None
    ai_questions, ai_recommendations, notes, _ai_error = _monitoring_ai_for_visit(
        conn, patient_id, visit_type, notes
    )
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE patient_visit_logs SET
              visited_at = ?,
              visit_type = ?,
              chief_complaint = ?,
              notes = ?,
              ai_screening_questions = COALESCE(?, ai_screening_questions),
              ai_recommendations = COALESCE(?, ai_recommendations)
            WHERE id = ? AND patient_id = ?
            """,
            (visited_at, visit_type, chief_complaint, notes,
             ai_questions, ai_recommendations, visit_id, patient_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Visit log not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not update visit log.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Visit log was updated successfully.'}), 200


@app.route('/api/bhw/patients/<int:patient_id>/visits/<int:visit_id>/generate-ai', methods=['POST'])
def api_bhw_patient_visit_generate_ai(patient_id, visit_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT id, patient_id, visit_type, notes
            FROM patient_visit_logs
            WHERE id = ? AND patient_id = ?
            LIMIT 1
            """,
            (visit_id, patient_id),
        )
        row = cursor.fetchone()
    except Error as err:
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load visit log.'}), 500
    finally:
        cursor.close()
    if not row:
        return jsonify({'status': 'error', 'message': 'Visit log not found.'}), 404

    visit_type = row.get('visit_type')
    notes = _normalize_multiline_text(row.get('notes') or '') or None
    ai_questions, ai_recommendations, notes, ai_error = _monitoring_ai_for_visit(
        conn, patient_id, visit_type, notes
    )
    if not ai_questions and not ai_recommendations:
        return jsonify({
            'status': 'error',
            'message': ai_error or 'AI insights could not be generated.',
        }), 502

    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            UPDATE patient_visit_logs SET
              notes = ?,
              ai_screening_questions = ?,
              ai_recommendations = ?
            WHERE id = ? AND patient_id = ?
            """,
            (notes, ai_questions, ai_recommendations, visit_id, patient_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Visit log not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not save AI insights.'}), 500
    finally:
        cursor.close()
    return jsonify({
        'status': 'ok',
        'message': 'AI insights generated and saved.',
        'ai_screening_questions': _parse_ai_list(ai_questions),
        'ai_recommendations': _parse_ai_list(ai_recommendations),
        'notes': notes,
    }), 200


@app.route('/api/bhw/patients/<int:patient_id>/visits/<int:visit_id>', methods=['DELETE'])
def api_bhw_patient_visit_delete(patient_id, visit_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({
            'status': 'error',
            'message': 'Database is not available.',
        }), 503
    cursor = conn.cursor()
    try:
        cursor.execute(
            'DELETE FROM patient_visit_logs WHERE id = ? AND patient_id = ?',
            (visit_id, patient_id),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return jsonify({'status': 'error', 'message': 'Visit log not found.'}), 404
        conn.commit()
    except Error as err:
        conn.rollback()
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not delete visit log.'}), 500
    finally:
        cursor.close()
    return jsonify({'status': 'ok', 'message': 'Visit log was deleted successfully.'}), 200


@app.route('/api/bhw/patients/<int:patient_id>/immunizations', methods=['GET'])
def api_bhw_patient_immunizations_list(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    return _list_child_immunizations(patient_id)


@app.route('/api/bhw/patients/<int:patient_id>/immunizations', methods=['POST'])
def api_bhw_patient_immunization_save(patient_id):
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    recorded_by = (session.get('user_email') or session.get('user_first_name') or 'BHW').strip()
    return _save_child_immunization(patient_id, recorded_by)


@app.route('/api/bhw/immunizations', methods=['GET'])
def api_bhw_immunizations_list():
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    q = (request.args.get('q') or '').strip()
    try:
        limit = int(request.args.get('limit', 100))
    except ValueError:
        limit = 100
    limit = max(1, min(limit, 200))
    cursor = conn.cursor()
    try:
        base_sql = """
            SELECT id, first_name, last_name, date_of_birth, age, sex, barangay
            FROM patients
            WHERE patient_category = 'child'
        """
        if not q:
            cursor.execute(base_sql + ' ORDER BY last_name ASC, first_name ASC LIMIT ?', (limit,))
        else:
            term = f'%{q}%'
            cursor.execute(
                base_sql + """
                  AND (first_name LIKE ?
                    OR last_name LIKE ?
                    OR (first_name || ' ' || last_name) LIKE ?
                    OR IFNULL(barangay, '') LIKE ?
                    OR CAST(id AS TEXT) = ?)
                  ORDER BY last_name ASC, first_name ASC
                  LIMIT ?
                """,
                (term, term, term, term, q, limit),
            )
        patients = cursor.fetchall()
    except Error as err:
        missing = _patients_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load child patients.'}), 500
    finally:
        cursor.close()
    if not patients:
        return jsonify({'status': 'ok', 'patients': []}), 200
    patient_ids = [patient['id'] for patient in patients]
    placeholders = ', '.join(['?'] * len(patient_ids))
    cursor = conn.cursor()
    try:
        cursor.execute(
            f"""
            SELECT id, patient_id, vaccine_code, vaccine_name, dose_label,
                   due_date, administered_date, notes
            FROM child_immunizations
            WHERE patient_id IN ({placeholders})
            """,
            tuple(patient_ids),
        )
        records = cursor.fetchall()
    except Error as err:
        missing = _child_immunizations_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load immunizations.'}), 500
    finally:
        cursor.close()
    records_by_patient = {}
    for row in records:
        records_by_patient.setdefault(row['patient_id'], {})[row['vaccine_code']] = row
    results = []
    for patient in patients:
        items, summary = _build_immunization_payload(
            patient, records_by_patient.get(patient['id'], {})
        )
        next_due = None
        for item in items:
            if item['status'] == 'completed' or not item['due_date']:
                continue
            if next_due is None or item['due_date'] < next_due['due_date']:
                next_due = {
                    'vaccine_name': item['vaccine_name'],
                    'dose_label': item['dose_label'],
                    'due_date': item['due_date'],
                    'status': item['status'],
                }
        if patient.get('date_of_birth'):
            patient['date_of_birth'] = patient['date_of_birth'].isoformat()
        patient['summary'] = summary
        patient['next_due'] = next_due
        results.append(patient)
    return jsonify({'status': 'ok', 'patients': results}), 200


@app.route('/api/bhw/monitoring-records', methods=['GET'])
def api_bhw_monitoring_records_list():
    if not bhw_must_be_logged_in():
        return jsonify({'status': 'error', 'message': 'BHW sign-in required.'}), 401
    conn = get_db()
    if not conn:
        return jsonify({'status': 'error', 'message': 'Database is not available.'}), 503
    q = (request.args.get('q') or '').strip()
    try:
        limit = int(request.args.get('limit', 200))
    except ValueError:
        limit = 200
    limit = max(1, min(limit, 500))
    cursor = conn.cursor()
    try:
        if not q:
            cursor.execute(
                """
                SELECT v.id, v.patient_id, v.visited_at, v.visit_type, v.chief_complaint, v.notes,
                       v.ai_screening_questions, v.ai_recommendations, v.recorded_by,
                       p.first_name, p.last_name, p.patient_category
                FROM patient_visit_logs v
                JOIN patients p ON p.id = v.patient_id
                WHERE LOWER(IFNULL(v.visit_type, '')) LIKE '%monitoring%'
                ORDER BY v.visited_at DESC, v.id DESC
                LIMIT ?
                """,
                (limit,),
            )
        else:
            term = f'%{q}%'
            cursor.execute(
                """
                SELECT v.id, v.patient_id, v.visited_at, v.visit_type, v.chief_complaint, v.notes,
                       v.ai_screening_questions, v.ai_recommendations, v.recorded_by,
                       p.first_name, p.last_name, p.patient_category
                FROM patient_visit_logs v
                JOIN patients p ON p.id = v.patient_id
                WHERE LOWER(IFNULL(v.visit_type, '')) LIKE '%monitoring%'
                  AND (
                    p.first_name LIKE ?
                    OR p.last_name LIKE ?
                    OR (p.first_name || ' ' || p.last_name) LIKE ?
                    OR CAST(v.patient_id AS TEXT) = ?
                    OR IFNULL(v.visit_type, '') LIKE ?
                    OR IFNULL(v.notes, '') LIKE ?
                  )
                ORDER BY v.visited_at DESC, v.id DESC
                LIMIT ?
                """,
                (term, term, term, q, term, term, limit),
            )
        rows = cursor.fetchall()
    except Error as err:
        missing = _visit_logs_table_missing_response(err)
        if missing:
            return missing
        return jsonify({'status': 'error', 'message': 'Could not load monitoring records.'}), 500
    finally:
        cursor.close()
    for row in rows:
        row['patient_name'] = f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip()
        for key in ('chief_complaint', 'notes'):
            if row.get(key):
                row[key] = _normalize_multiline_text(row[key])
        row['ai_screening_questions'] = _parse_ai_list(row.get('ai_screening_questions'))
        row['ai_recommendations'] = _parse_ai_list(row.get('ai_recommendations'))
        if row.get('visited_at') and hasattr(row['visited_at'], 'isoformat'):
            row['visited_at'] = row['visited_at'].isoformat(sep=' ', timespec='seconds')
    return jsonify({'status': 'ok', 'records': rows}), 200


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)
