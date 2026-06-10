import csv
import os
from datetime import datetime
from database import get_connection
from config import REPORT_DIR


EVENT_TYPE_LABELS = {
    "submit": "提交申请",
    "sensitive_blocked": "敏感词拦截",
    "sensitive_release": "敏感词放行",
    "sensitive_reject": "敏感词拒绝",
    "approve": "审批通过",
    "step_approve": "步骤审批通过",
    "reject": "审批拒绝",
    "remind": "催办",
    "transfer": "转交",
    "qrcode_generate": "生成二维码",
    "verify": "核验盖章",
    "expired": "过期作废",
    "approve_application": "最终审批通过",
    "reject_application": "审批拒绝",
    "submit_application": "提交申请",
    "remind_approval": "催办审批",
    "transfer_approval": "转交审批",
    "sensitive_release_review": "敏感词复核放行",
}


class AuditManager:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def get_audit_trail(self, application_id=None, operator_name=None,
                        action_type=None, start_time=None, end_time=None,
                        limit=100):
        conditions = []
        params = []

        if application_id:
            conditions.append("application_id = ?")
            params.append(application_id)

        if operator_name:
            conditions.append("operator_name LIKE ?")
            params.append(f"%{operator_name}%")

        if action_type:
            conditions.append("action_type = ?")
            params.append(action_type)

        if start_time:
            conditions.append("event_time >= ?")
            params.append(start_time)

        if end_time:
            conditions.append("event_time <= ?")
            params.append(end_time)

        where = " AND ".join(conditions) if conditions else "1=1"
        params.append(limit)

        sql = f"""
        SELECT * FROM (
            SELECT
                sa.id as application_id,
                sa.application_no,
                'submit' as action_type,
                '提交用印申请' as action_detail,
                e.name as operator_name,
                '' as operator_role,
                sa.created_at as event_time,
                'application' as source
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id

            UNION ALL

            SELECT
                ar.application_id,
                sa.application_no,
                CASE ar.action
                    WHEN 'approve' THEN 'approve'
                    WHEN 'reject' THEN 'reject'
                    ELSE ar.action
                END as action_type,
                CASE ar.action
                    WHEN 'approve' THEN '审批通过'
                    WHEN 'reject' THEN '审批拒绝'
                    ELSE ar.action
                END || ' - ' || COALESCE(ar.comment, '') as action_detail,
                ar.approver_name as operator_name,
                ar.approver_role as operator_role,
                ar.created_at as event_time,
                'approval' as source
            FROM approval_records ar
            JOIN seal_applications sa ON ar.application_id = sa.id

            UNION ALL

            SELECT
                aal.application_id,
                sa.application_no,
                aal.action_type,
                aal.action_detail,
                aal.operator_name,
                '' as operator_role,
                aal.created_at as event_time,
                'action_log' as source
            FROM approval_action_logs aal
            JOIN seal_applications sa ON aal.application_id = sa.id

            UNION ALL

            SELECT
                sa.id as application_id,
                sa.application_no,
                'verify' as action_type,
                '线下核验盖章完成' as action_detail,
                '' as operator_name,
                '' as operator_role,
                sa.verified_at as event_time,
                'application' as source
            FROM seal_applications sa
            WHERE sa.status = 'verified' AND sa.verified_at IS NOT NULL

            UNION ALL

            SELECT
                sa.id as application_id,
                sa.application_no,
                'expired' as action_type,
                '超期未用印自动作废' as action_detail,
                '系统' as operator_name,
                '' as operator_role,
                sa.expired_at as event_time,
                'application' as source
            FROM seal_applications sa
            WHERE sa.status = 'expired' AND sa.expired_at IS NOT NULL

            UNION ALL

            SELECT
                sa.id as application_id,
                sa.application_no,
                'approved' as action_type,
                '全部审批通过，流程完成' as action_detail,
                '' as operator_name,
                '' as operator_role,
                sa.approved_at as event_time,
                'application' as source
            FROM seal_applications sa
            WHERE sa.status IN ('approved', 'verified') AND sa.approved_at IS NOT NULL
        ) AS audit_view
        WHERE {where} AND event_time IS NOT NULL
        ORDER BY event_time DESC
        LIMIT ?
        """

        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def export_audit_csv(self, file_path=None, **filters):
        records = self.get_audit_trail(limit=10000, **filters)

        if file_path is None:
            os.makedirs(REPORT_DIR, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            file_path = os.path.join(REPORT_DIR, f"audit_trail_{timestamp}.csv")

        fieldnames = [
            "event_time", "application_no", "action_type",
            "action_detail", "operator_name", "operator_role", "source"
        ]

        with open(file_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                writer.writerow({k: r.get(k, "") for k in fieldnames})

        return file_path, len(records)
