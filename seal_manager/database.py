import sqlite3
import os
from datetime import datetime
from config import DB_PATH


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _column_exists(cursor, table_name, column_name):
    cursor.execute(f"PRAGMA table_info({table_name})")
    columns = [row["name"] for row in cursor.fetchall()]
    return column_name in columns


def _migrate_alert_channel_column(cursor):
    if not _column_exists(cursor, "alert_records", "channel"):
        cursor.execute("ALTER TABLE alert_records ADD COLUMN channel TEXT DEFAULT 'default'")


def init_db():
    conn = get_connection()
    c = conn.cursor()

    c.execute("""
    CREATE TABLE IF NOT EXISTS departments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        manager_name TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime'))
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        employee_id TEXT NOT NULL UNIQUE,
        department_id INTEGER NOT NULL,
        role TEXT DEFAULT 'staff',
        phone TEXT,
        email TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (department_id) REFERENCES departments(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS seal_applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_no TEXT NOT NULL UNIQUE,
        applicant_id INTEGER NOT NULL,
        seal_type TEXT NOT NULL,
        document_title TEXT NOT NULL,
        document_amount REAL DEFAULT 0,
        file_path TEXT,
        file_name TEXT,
        reason TEXT,
        status TEXT DEFAULT 'pending',
        current_step INTEGER DEFAULT 0,
        approval_flow TEXT,
        qrcode_path TEXT,
        is_over_quota INTEGER DEFAULT 0,
        is_over_budget INTEGER DEFAULT 0,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        approved_at TEXT,
        verified_at TEXT,
        expired_at TEXT,
        FOREIGN KEY (applicant_id) REFERENCES employees(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS approval_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL,
        approver_role TEXT NOT NULL,
        approver_name TEXT,
        action TEXT NOT NULL,
        comment TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (application_id) REFERENCES seal_applications(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS seal_verifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL UNIQUE,
        verifier_name TEXT NOT NULL,
        verified_at TEXT DEFAULT (datetime('now','localtime')),
        photo_path TEXT,
        notes TEXT,
        FOREIGN KEY (application_id) REFERENCES seal_applications(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS seal_quotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        department_id INTEGER NOT NULL,
        seal_type TEXT NOT NULL,
        year INTEGER NOT NULL,
        month INTEGER NOT NULL,
        used_count INTEGER DEFAULT 0,
        quota_limit INTEGER DEFAULT 0,
        FOREIGN KEY (department_id) REFERENCES departments(id),
        UNIQUE(department_id, seal_type, year, month)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS sensitive_words (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        word TEXT NOT NULL UNIQUE,
        category TEXT DEFAULT 'general',
        created_at TEXT DEFAULT (datetime('now','localtime'))
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS operation_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        operator_id INTEGER,
        action TEXT NOT NULL,
        target_type TEXT,
        target_id INTEGER,
        detail TEXT,
        ip_address TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (operator_id) REFERENCES employees(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS alert_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        alert_type TEXT NOT NULL,
        severity TEXT DEFAULT 'warning',
        message TEXT NOT NULL,
        application_id INTEGER,
        channel TEXT DEFAULT 'default',
        is_sent INTEGER DEFAULT 0,
        fail_reason TEXT,
        sent_at TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (application_id) REFERENCES seal_applications(id)
    )
    """)

    _migrate_alert_channel_column(c)

    c.execute("""
    CREATE TABLE IF NOT EXISTS sensitive_review_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL UNIQUE,
        sensitive_words TEXT NOT NULL,
        decision TEXT NOT NULL,
        reviewer_name TEXT,
        reviewer_role TEXT,
        review_comment TEXT,
        reviewed_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (application_id) REFERENCES seal_applications(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS approval_action_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL,
        action_type TEXT NOT NULL,
        action_detail TEXT NOT NULL,
        original_role TEXT,
        target_role TEXT,
        operator_name TEXT,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (application_id) REFERENCES seal_applications(id)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS monthly_statistics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        department_id INTEGER,
        seal_type TEXT,
        year INTEGER NOT NULL,
        month INTEGER NOT NULL,
        total_count INTEGER DEFAULT 0,
        approved_count INTEGER DEFAULT 0,
        rejected_count INTEGER DEFAULT 0,
        expired_count INTEGER DEFAULT 0,
        avg_approval_hours REAL DEFAULT 0,
        expire_rate REAL DEFAULT 0,
        created_at TEXT DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (department_id) REFERENCES departments(id),
        UNIQUE(department_id, seal_type, year, month)
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS alert_channels (
        channel TEXT PRIMARY KEY,
        webhook_url TEXT DEFAULT '',
        enabled INTEGER DEFAULT 1,
        updated_at TEXT DEFAULT (datetime('now','localtime'))
    )
    """)

    c.execute("""
    CREATE TABLE IF NOT EXISTS alert_type_bindings (
        alert_type TEXT PRIMARY KEY,
        channel TEXT NOT NULL,
        updated_at TEXT DEFAULT (datetime('now','localtime'))
    )
    """)

    conn.commit()
    conn.close()


def seed_demo_data():
    conn = get_connection()
    c = conn.cursor()

    c.execute("SELECT COUNT(*) FROM departments")
    if c.fetchone()[0] > 0:
        conn.close()
        return

    departments = [
        ("技术部", "张技术"), ("市场部", "李市场"),
        ("财务部", "王财务"), ("人事部", "赵人事"),
        ("法务部", "钱法务"), ("总经办", "孙总"),
    ]
    c.executemany("INSERT OR IGNORE INTO departments (name, manager_name) VALUES (?, ?)", departments)

    conn.commit()
    dept_rows = c.execute("SELECT id, name FROM departments").fetchall()
    dept_map = {row["name"]: row["id"] for row in dept_rows}

    employees = [
        ("张三", "EMP001", dept_map.get("技术部", 1), "staff", "13800000001", "zhangsan@corp.com"),
        ("李四", "EMP002", dept_map.get("市场部", 2), "staff", "13800000002", "lisi@corp.com"),
        ("王五", "EMP003", dept_map.get("财务部", 3), "manager", "13800000003", "wangwu@corp.com"),
        ("赵六", "EMP004", dept_map.get("人事部", 4), "staff", "13800000004", "zhaoliu@corp.com"),
        ("张技术", "EMP005", dept_map.get("技术部", 1), "manager", "13800000005", "zhangjs@corp.com"),
        ("李市场", "EMP006", dept_map.get("市场部", 2), "manager", "13800000006", "lisc@corp.com"),
        ("钱法务", "EMP007", dept_map.get("法务部", 5), "manager", "13800000007", "qianfy@corp.com"),
        ("孙总", "EMP008", dept_map.get("总经办", 6), "general_manager", "13800000008", "sunz@corp.com"),
        ("陈CFO", "EMP009", dept_map.get("财务部", 3), "cfo", "13800000009", "chencfo@corp.com"),
        ("周CEO", "EMP010", dept_map.get("总经办", 6), "ceo", "13800000010", "zhouceo@corp.com"),
    ]
    c.executemany(
        "INSERT OR IGNORE INTO employees (name, employee_id, department_id, role, phone, email) VALUES (?, ?, ?, ?, ?, ?)",
        employees,
    )

    from config import SENSITIVE_WORDS
    c.executemany(
        "INSERT OR IGNORE INTO sensitive_words (word) VALUES (?)",
        [(w,) for w in SENSITIVE_WORDS],
    )

    from config import MONTHLY_QUOTA
    now = datetime.now()
    for dept_id in dept_map.values():
        for seal_type, limit in MONTHLY_QUOTA.items():
            c.execute(
                "INSERT OR IGNORE INTO seal_quotas (department_id, seal_type, year, month, quota_limit) VALUES (?, ?, ?, ?, ?)",
                (dept_id, seal_type, now.year, now.month, limit),
            )

    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    seed_demo_data()
    print("Database initialized with demo data.")
