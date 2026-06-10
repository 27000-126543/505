import os
import json
import csv
from datetime import datetime
from database import get_connection
from config import SEAL_TYPES


class QueryExport:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def query_applications(self, document_title=None, seal_type=None,
                           start_date=None, end_date=None, status=None,
                           department_id=None, applicant_id=None,
                           page=1, page_size=20):
        conditions = []
        params = []

        if document_title:
            conditions.append("sa.document_title LIKE ?")
            params.append(f"%{document_title}%")

        if seal_type:
            conditions.append("sa.seal_type = ?")
            params.append(seal_type)

        if start_date:
            conditions.append("date(sa.created_at) >= ?")
            params.append(start_date)

        if end_date:
            conditions.append("date(sa.created_at) <= ?")
            params.append(end_date)

        if status:
            conditions.append("sa.status = ?")
            params.append(status)

        if department_id:
            conditions.append("e.department_id = ?")
            params.append(department_id)

        if applicant_id:
            conditions.append("sa.applicant_id = ?")
            params.append(applicant_id)

        where_clause = " AND ".join(conditions) if conditions else "1=1"

        count_sql = f"""SELECT COUNT(*) as total FROM seal_applications sa
                        JOIN employees e ON sa.applicant_id = e.id
                        JOIN departments d ON e.department_id = d.id
                        WHERE {where_clause}"""
        total = self.conn.execute(count_sql, params).fetchone()["total"]

        offset = (page - 1) * page_size
        query_sql = f"""SELECT sa.*, e.name as applicant_name, e.employee_id,
                        d.name as dept_name
                        FROM seal_applications sa
                        JOIN employees e ON sa.applicant_id = e.id
                        JOIN departments d ON e.department_id = d.id
                        WHERE {where_clause}
                        ORDER BY sa.created_at DESC
                        LIMIT ? OFFSET ?"""
        rows = self.conn.execute(query_sql, params + [page_size, offset]).fetchall()

        results = []
        for row in rows:
            r = dict(row)
            r["seal_type_name"] = SEAL_TYPES.get(r["seal_type"], r["seal_type"])
            results.append(r)

        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size,
            "data": results,
        }

    def export_csv(self, output_path, document_title=None, seal_type=None,
                   start_date=None, end_date=None, status=None,
                   department_id=None):
        result = self.query_applications(
            document_title=document_title, seal_type=seal_type,
            start_date=start_date, end_date=end_date, status=status,
            department_id=department_id, page=1, page_size=999999,
        )

        os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)

        with open(output_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([
                "申请号", "申请人", "工号", "部门", "用印类型", "文件标题",
                "文件金额", "申请时间", "审批时间", "核验时间", "状态",
                "超次数", "超预算",
            ])

            status_map = {
                "pending_approval": "待审批", "approved": "已批准",
                "rejected": "已拒绝", "verified": "已核验", "expired": "已作废",
            }

            for item in result["data"]:
                writer.writerow([
                    item["application_no"],
                    item["applicant_name"],
                    item["employee_id"],
                    item["dept_name"],
                    item["seal_type_name"],
                    item["document_title"],
                    item["document_amount"],
                    item["created_at"],
                    item["approved_at"] or "",
                    item["verified_at"] or "",
                    status_map.get(item["status"], item["status"]),
                    "是" if item["is_over_quota"] else "否",
                    "是" if item["is_over_budget"] else "否",
                ])

        return output_path, len(result["data"])

    def get_application_detail(self, application_id):
        app = self.conn.execute(
            """SELECT sa.*, e.name as applicant_name, e.employee_id, e.phone, e.email,
               d.name as dept_name
               FROM seal_applications sa
               JOIN employees e ON sa.applicant_id = e.id
               JOIN departments d ON e.department_id = d.id
               WHERE sa.id = ?""",
            (application_id,),
        ).fetchone()

        if not app:
            return None

        approvals = self.conn.execute(
            "SELECT * FROM approval_records WHERE application_id = ? ORDER BY created_at",
            (application_id,),
        ).fetchall()

        verification = self.conn.execute(
            "SELECT * FROM seal_verifications WHERE application_id = ?",
            (application_id,),
        ).fetchone()

        result = dict(app)
        result["seal_type_name"] = SEAL_TYPES.get(result["seal_type"], result["seal_type"])
        result["approval_records"] = [dict(r) for r in approvals]
        result["verification"] = dict(verification) if verification else None

        result["qrcode_info"] = None
        if result.get("qrcode_path") and os.path.exists(result["qrcode_path"]):
            try:
                with open(result["qrcode_path"], "r", encoding="utf-8") as f:
                    result["qrcode_info"] = json.load(f)
            except Exception:
                pass

        return result
