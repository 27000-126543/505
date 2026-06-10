import csv
import os
import hashlib
import json
from datetime import datetime
from database import get_connection
from config import REPORT_DIR


class AuditManager:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def _resolve_application_id(self, application_id=None, application_no=None):
        if application_id is not None:
            return application_id
        if application_no:
            row = self.conn.execute(
                "SELECT id FROM seal_applications WHERE application_no = ?",
                (application_no,),
            ).fetchone()
            return row["id"] if row else None
        return None

    def get_audit_trail(self, application_id=None, application_no=None,
                        operator_name=None, action_type=None,
                        start_time=None, end_time=None, limit=100):
        filters = {}
        resolved_id = self._resolve_application_id(application_id, application_no)

        conditions = []
        params = []

        if resolved_id is not None:
            conditions.append("application_id = ?")
            params.append(resolved_id)
            filters["application_id"] = resolved_id
        elif application_no:
            conditions.append("application_no = ?")
            params.append(application_no)
            filters["application_no"] = application_no

        if operator_name:
            conditions.append("operator_name LIKE ?")
            params.append(f"%{operator_name}%")
            filters["operator_name"] = operator_name

        if action_type:
            conditions.append("action_type = ?")
            params.append(action_type)
            filters["action_type"] = action_type

        if start_time:
            conditions.append("event_time >= ?")
            params.append(start_time)
            filters["start_time"] = start_time

        if end_time:
            conditions.append("event_time <= ?")
            params.append(end_time)
            filters["end_time"] = end_time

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
                'application' as source,
                '' as extra
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id

            UNION ALL

            SELECT
                aal.application_id,
                sa.application_no,
                aal.action_type,
                aal.action_detail,
                aal.operator_name,
                '' as operator_role,
                aal.created_at as event_time,
                'action_log' as source,
                '' as extra
            FROM approval_action_logs aal
            JOIN seal_applications sa ON aal.application_id = sa.id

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
                END as action_detail,
                ar.approver_name as operator_name,
                ar.approver_role as operator_role,
                ar.created_at as event_time,
                'approval_record' as source,
                COALESCE(ar.comment, '') as extra
            FROM approval_records ar
            JOIN seal_applications sa ON ar.application_id = sa.id

            UNION ALL

            SELECT
                sa.id as application_id,
                sa.application_no,
                'qrcode_generate' as action_type,
                '生成二维码核验令牌' as action_detail,
                '系统' as operator_name,
                '' as operator_role,
                sa.approved_at as event_time,
                'application' as source,
                COALESCE(sa.qrcode_path, '') as extra
            FROM seal_applications sa
            WHERE sa.qrcode_path IS NOT NULL AND sa.approved_at IS NOT NULL

            UNION ALL

            SELECT
                sv.application_id,
                sa.application_no,
                'verify' as action_type,
                '线下核验盖章完成' as action_detail,
                sv.verifier_name as operator_name,
                '' as operator_role,
                sv.verified_at as event_time,
                'verification' as source,
                COALESCE(sv.notes, '') || ' | 照片:' || COALESCE(sv.photo_path, '') as extra
            FROM seal_verifications sv
            JOIN seal_applications sa ON sv.application_id = sa.id

            UNION ALL

            SELECT
                sa.id as application_id,
                sa.application_no,
                'expired' as action_type,
                '超期未用印自动作废' as action_detail,
                '系统' as operator_name,
                '' as operator_role,
                sa.expired_at as event_time,
                'application' as source,
                '' as extra
            FROM seal_applications sa
            WHERE sa.status = 'expired' AND sa.expired_at IS NOT NULL
        ) AS audit_view
        WHERE {where} AND event_time IS NOT NULL
        ORDER BY event_time ASC
        LIMIT ?
        """

        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows], filters

    def export_audit_csv(self, file_path=None, **filters):
        records, used_filters = self.get_audit_trail(limit=10000, **filters)

        if file_path is None:
            os.makedirs(REPORT_DIR, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            suffix = ""
            if used_filters.get("application_id"):
                suffix = f"_app{used_filters['application_id']}"
            elif used_filters.get("application_no"):
                suffix = f"_{used_filters['application_no']}"
            file_path = os.path.join(REPORT_DIR, f"audit_trail{timestamp}{suffix}.csv")

        fieldnames = [
            "event_time", "application_no", "action_type",
            "action_detail", "operator_name", "operator_role",
            "source", "extra"
        ]

        csv_content_lines = []
        csv_content_lines.append(",".join(fieldnames))
        with open(file_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                row = {k: (r.get(k) or "") for k in fieldnames}
                writer.writerow(row)
                csv_content_lines.append(
                    ",".join('"' + str(row[k]).replace('"', '""') + '"' for k in fieldnames)
                )

        sha256 = hashlib.sha256("\n".join(csv_content_lines).encode("utf-8")).hexdigest()

        meta = {
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "filters": used_filters,
            "record_count": len(records),
            "csv_file": os.path.basename(file_path),
            "csv_sha256": sha256,
        }

        return file_path, len(records), meta, sha256

    def export_audit_package(self, package_dir=None, **filters):
        records, used_filters = self.get_audit_trail(limit=10000, **filters)

        os.makedirs(REPORT_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = ""
        if used_filters.get("application_id"):
            suffix = f"_app{used_filters['application_id']}"
        elif used_filters.get("application_no"):
            suffix = f"_{used_filters['application_no']}"

        if package_dir is None:
            package_dir = os.path.join(REPORT_DIR, f"audit_package{timestamp}{suffix}")
        os.makedirs(package_dir, exist_ok=True)

        csv_path = os.path.join(package_dir, "audit_trail.csv")
        fieldnames = [
            "event_time", "application_no", "action_type",
            "action_detail", "operator_name", "operator_role",
            "source", "extra"
        ]

        csv_content_lines = []
        csv_content_lines.append(",".join(fieldnames))
        with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in records:
                row = {k: (r.get(k) or "") for k in fieldnames}
                writer.writerow(row)
                csv_content_lines.append(
                    ",".join('"' + str(row[k]).replace('"', '""') + '"' for k in fieldnames)
                )

        sha256 = hashlib.sha256("\n".join(csv_content_lines).encode("utf-8")).hexdigest()

        filter_desc = []
        if used_filters.get("application_id"):
            filter_desc.append(f"申请ID: {used_filters['application_id']}")
        if used_filters.get("application_no"):
            filter_desc.append(f"申请号: {used_filters['application_no']}")
        if used_filters.get("operator_name"):
            filter_desc.append(f"操作人: {used_filters['operator_name']}")
        if used_filters.get("action_type"):
            filter_desc.append(f"动作类型: {used_filters['action_type']}")
        if used_filters.get("start_time"):
            filter_desc.append(f"开始时间: {used_filters['start_time']}")
        if used_filters.get("end_time"):
            filter_desc.append(f"结束时间: {used_filters['end_time']}")
        if not filter_desc:
            filter_desc.append("无筛选条件(全量)")

        readme_path = os.path.join(package_dir, "AUDIT_README.txt")
        with open(readme_path, "w", encoding="utf-8") as f:
            f.write("=" * 60 + "\n")
            f.write("  印章管理系统 - 审计留痕包\n")
            f.write("=" * 60 + "\n\n")
            f.write(f"导出时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"筛选条件:\n")
            for fd in filter_desc:
                f.write(f"  - {fd}\n")
            f.write(f"\n记录总数: {len(records)}\n")
            f.write(f"\nCSV 文件: audit_trail.csv\n")
            f.write(f"SHA-256 校验值: {sha256}\n\n")
            f.write(f"校验命令: sha256sum audit_trail.csv\n\n")
            f.write("动作类型说明:\n")
            f.write("  submit              - 提交申请\n")
            f.write("  sensitive_blocked   - 敏感词拦截\n")
            f.write("  sensitive_release   - 敏感词放行\n")
            f.write("  sensitive_reject    - 敏感词拒绝\n")
            f.write("  approve             - 审批通过\n")
            f.write("  reject              - 审批拒绝\n")
            f.write("  remind              - 催办\n")
            f.write("  transfer            - 转交\n")
            f.write("  qrcode_generate     - 生成二维码\n")
            f.write("  verify              - 线下核验盖章\n")
            f.write("  expired             - 超期自动作废\n")
            f.write("\n" + "=" * 60 + "\n")

        return package_dir, len(records), sha256
