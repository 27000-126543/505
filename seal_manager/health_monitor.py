from datetime import datetime, timedelta
from database import get_connection
from config import PENDING_REMIND_HOURS, EXPIRE_HOURS, SEAL_TYPES


class HealthMonitor:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def get_dashboard(self):
        today_start = datetime.now().strftime("%Y-%m-%d 00:00:00")

        today_count = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM seal_applications WHERE created_at >= ?",
            (today_start,),
        ).fetchone()["cnt"]

        pending_review = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM seal_applications WHERE status = 'sensitive_blocked'"
        ).fetchone()["cnt"]

        timeout_pending = self.conn.execute(
            """SELECT COUNT(*) as cnt FROM seal_applications
               WHERE status = 'pending_approval'
               AND created_at <= datetime('now','localtime',?)""",
            (f"-{PENDING_REMIND_HOURS} hours",),
        ).fetchone()["cnt"]

        unsent_alerts = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM alert_records WHERE is_sent = 0"
        ).fetchone()["cnt"]

        soon_expire_qr = self.conn.execute(
            """SELECT COUNT(*) as cnt FROM seal_applications
               WHERE status = 'approved' AND qrcode_path IS NOT NULL
               AND approved_at <= datetime('now','localtime',?)""",
            (f"-{int(EXPIRE_HOURS * 0.7)} hours",),
        ).fetchone()["cnt"]

        return {
            "today_application_count": today_count,
            "pending_review_count": pending_review,
            "timeout_pending_count": timeout_pending,
            "unsent_alert_count": unsent_alerts,
            "soon_expire_qr_count": soon_expire_qr,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def get_summary_by_department(self):
        rows = self.conn.execute("""
            SELECT d.name as dept_name,
                   COUNT(sa.id) as total,
                   SUM(CASE WHEN sa.status = 'pending_approval' THEN 1 ELSE 0 END) as pending,
                   SUM(CASE WHEN sa.status = 'approved' THEN 1 ELSE 0 END) as approved,
                   SUM(CASE WHEN sa.status = 'verified' THEN 1 ELSE 0 END) as verified,
                   SUM(CASE WHEN sa.status = 'rejected' THEN 1 ELSE 0 END) as rejected,
                   SUM(CASE WHEN sa.status = 'expired' THEN 1 ELSE 0 END) as expired,
                   SUM(CASE WHEN sa.status = 'sensitive_blocked' THEN 1 ELSE 0 END) as blocked
            FROM departments d
            LEFT JOIN employees e ON d.id = e.department_id
            LEFT JOIN seal_applications sa ON e.id = sa.applicant_id
            GROUP BY d.id
            ORDER BY total DESC
        """).fetchall()
        return [dict(r) for r in rows]

    def get_summary_by_seal_type(self):
        rows = self.conn.execute("""
            SELECT seal_type,
                   COUNT(*) as total,
                   SUM(CASE WHEN status = 'pending_approval' THEN 1 ELSE 0 END) as pending,
                   SUM(CASE WHEN status = 'approved' THEN 1 ELSE 0 END) as approved,
                   SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) as verified,
                   SUM(CASE WHEN status = 'rejected' THEN 1 ELSE 0 END) as rejected,
                   SUM(CASE WHEN status = 'expired' THEN 1 ELSE 0 END) as expired,
                   SUM(CASE WHEN status = 'sensitive_blocked' THEN 1 ELSE 0 END) as blocked
            FROM seal_applications
            GROUP BY seal_type
            ORDER BY total DESC
        """).fetchall()
        return [dict(r) for r in rows]

    def get_summary_by_status(self):
        rows = self.conn.execute("""
            SELECT status, COUNT(*) as cnt
            FROM seal_applications
            GROUP BY status
            ORDER BY cnt DESC
        """).fetchall()
        return [dict(r) for r in rows]

    def get_pending_review_list(self, limit=20):
        rows = self.conn.execute("""
            SELECT sa.id, sa.application_no, sa.document_title, sa.created_at,
                   e.name as applicant_name, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'sensitive_blocked'
            ORDER BY sa.created_at ASC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_timeout_pending_list(self, limit=20):
        rows = self.conn.execute(f"""
            SELECT sa.id, sa.application_no, sa.document_title, sa.created_at,
                   sa.current_step, sa.approval_flow,
                   e.name as applicant_name, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'pending_approval'
            AND sa.created_at <= datetime('now','localtime','-{PENDING_REMIND_HOURS} hours')
            ORDER BY sa.created_at ASC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_unsent_alert_list(self, limit=20):
        rows = self.conn.execute("""
            SELECT ar.id, ar.alert_type, ar.severity, ar.channel,
                   ar.fail_reason, ar.created_at, sa.application_no
            FROM alert_records ar
            LEFT JOIN seal_applications sa ON ar.application_id = sa.id
            WHERE ar.is_sent = 0
            ORDER BY ar.created_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_soon_expire_qr_list(self, limit=20):
        threshold = int(EXPIRE_HOURS * 0.7)
        rows = self.conn.execute(f"""
            SELECT sa.id, sa.application_no, sa.document_title, sa.approved_at,
                   e.name as applicant_name, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'approved' AND sa.qrcode_path IS NOT NULL
            AND sa.approved_at <= datetime('now','localtime','-{threshold} hours')
            ORDER BY sa.approved_at ASC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]
