from datetime import datetime, timedelta
from database import get_connection
from config import EXPIRE_HOURS, SEAL_TYPES
from logger_alert import LoggerAlert


class TimeoutMonitor:
    def __init__(self):
        self.conn = get_connection()
        self.logger_alert = LoggerAlert()

    def close(self):
        self.logger_alert.close()
        self.conn.close()

    def check_and_expire(self):
        now = datetime.now()
        expire_threshold = now - timedelta(hours=EXPIRE_HOURS)

        apps = self.conn.execute(
            """SELECT sa.*, e.name as applicant_name, e.email, e.phone, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'approved'
            AND sa.approved_at IS NOT NULL
            ORDER BY sa.approved_at"""
        ).fetchall()

        expired_list = []
        for app in apps:
            try:
                approved_time = datetime.strptime(app["approved_at"], "%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                continue

            if approved_time < expire_threshold:
                self.conn.execute(
                    "UPDATE seal_applications SET status = 'expired', expired_at = datetime('now','localtime') WHERE id = ?",
                    (app["id"],),
                )
                self.logger_alert.send_alert("seal_expired", "warning",
                                   f"用印申请超时作废: 申请号 {app['application_no']}, 申请人 {app['applicant_name']}, 部门 {app['dept_name']}",
                                   app["id"])
                self.logger_alert.log_operation(None, "auto_expire", "seal_application", app["id"],
                                    f"超时自动作废: {app['application_no']}")
                expired_list.append(dict(app))

        self.conn.commit()

        for app in expired_list:
            self._notify_applicant(app)

        return expired_list

    def get_expiring_soon(self, hours_before=2):
        now = datetime.now()
        warning_threshold = now - timedelta(hours=EXPIRE_HOURS - hours_before)

        apps = self.conn.execute(
            """SELECT sa.*, e.name as applicant_name, e.email, e.phone, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'approved'
            AND sa.approved_at IS NOT NULL
            ORDER BY sa.approved_at"""
        ).fetchall()

        expiring = []
        for app in apps:
            try:
                approved_time = datetime.strptime(app["approved_at"], "%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                continue

            if warning_threshold <= approved_time < (now - timedelta(hours=EXPIRE_HOURS)):
                time_left = EXPIRE_HOURS - (now - approved_time).total_seconds() / 3600
                expiring.append({**dict(app), "hours_left": round(time_left, 1)})

        return expiring

    def _notify_applicant(self, app):
        print(f"[通知] 申请人 {app['applicant_name']}({app.get('email','')}): "
              f"您的用印申请 {app['application_no']} 因超{EXPIRE_HOURS}小时未用印已自动作废。")
        if app.get("phone"):
            print(f"  [短信通知] {app['phone']}: 用印申请{app['application_no']}已过期作废")
