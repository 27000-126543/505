import json
from datetime import datetime
from database import get_connection
from config import (APPROVAL_FLOWS, BUDGET_LIMITS, EXTRA_APPROVAL_TRIGGERS,
                    SEAL_TYPES, MONTHLY_QUOTA, SENSITIVE_WORD_REVIEW_ROLE,
                    ADMIN_ROLES)
from logger_alert import LoggerAlert


class ApprovalEngine:
    def __init__(self):
        self.conn = get_connection()
        self.logger_alert = LoggerAlert()

    def close(self):
        self.logger_alert.close()
        self.conn.close()

    def _get_applicant(self, applicant_id):
        row = self.conn.execute(
            "SELECT e.*, d.name as dept_name FROM employees e JOIN departments d ON e.department_id = d.id WHERE e.id = ?",
            (applicant_id,),
        ).fetchone()
        return dict(row) if row else None

    def _check_over_quota(self, department_id, seal_type):
        now = datetime.now()
        row = self.conn.execute(
            "SELECT used_count, quota_limit FROM seal_quotas WHERE department_id = ? AND seal_type = ? AND year = ? AND month = ?",
            (department_id, seal_type, now.year, now.month),
        ).fetchone()

        if row and row["quota_limit"] > 0 and row["used_count"] >= row["quota_limit"]:
            return True
        return False

    def _check_over_budget(self, seal_type, amount):
        limit = BUDGET_LIMITS.get(seal_type, 0)
        if limit > 0 and amount > limit:
            return True
        return False

    def _build_approval_flow(self, seal_type, is_over_quota, is_over_budget):
        base_flow = APPROVAL_FLOWS.get(seal_type, ["department_manager"])
        flow = list(base_flow)

        if is_over_quota:
            extra = EXTRA_APPROVAL_TRIGGERS.get("over_quota", "general_manager")
            if extra not in flow:
                flow.append(extra)

        if is_over_budget:
            extra = EXTRA_APPROVAL_TRIGGERS.get("over_budget", "ceo")
            if extra not in flow:
                flow.append(extra)

        return flow

    def create_application(self, applicant_id, seal_type, document_title,
                           document_amount=0, file_path=None, file_name=None,
                           reason=None, has_sensitive=False, sensitive_words=None):
        if seal_type not in SEAL_TYPES:
            return None, f"无效的用印类型: {seal_type}，可选: {list(SEAL_TYPES.keys())}"

        applicant = self._get_applicant(applicant_id)
        if not applicant:
            return None, "申请人不存在"

        is_over_quota = self._check_over_quota(applicant["department_id"], seal_type)
        is_over_budget = self._check_over_budget(seal_type, document_amount)

        flow = self._build_approval_flow(seal_type, is_over_quota, is_over_budget)
        flow_json = json.dumps(flow, ensure_ascii=False)

        now = datetime.now()
        application_no = f"SEAL{now.strftime('%Y%m%d%H%M%S')}{applicant_id:03d}"

        if has_sensitive:
            initial_status = "sensitive_blocked"
        else:
            initial_status = "pending_approval"

        self.conn.execute(
            """INSERT INTO seal_applications
            (application_no, applicant_id, seal_type, document_title, document_amount,
             file_path, file_name, reason, status, current_step, approval_flow,
             is_over_quota, is_over_budget)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
            (application_no, applicant_id, seal_type, document_title, document_amount,
             file_path, file_name, reason, initial_status, flow_json,
             int(is_over_quota), int(is_over_budget)),
        )
        self.conn.commit()

        app_row = self.conn.execute(
            "SELECT * FROM seal_applications WHERE application_no = ?", (application_no,)
        ).fetchone()
        app_id = app_row["id"]

        self.logger_alert.log_operation(applicant_id, "submit_application", "seal_application", app_id,
                            f"提交用印申请: {application_no}, 类型: {SEAL_TYPES[seal_type]}")

        if has_sensitive and sensitive_words:
            self.logger_alert.send_alert("sensitive_hit", "critical",
                               f"敏感词命中，申请已拦截: {application_no}, 命中词: {','.join(sensitive_words)}",
                               app_id)
            self._add_action_log(app_id, "sensitive_blocked",
                                 f"命中敏感词: {','.join(sensitive_words)}，申请暂不进入审批，等待复核",
                                 operator_name=applicant.get("name"))

        if is_over_quota:
            self.logger_alert.send_alert("over_quota", "warning",
                               f"部门 {applicant['dept_name']} 用印次数超标，申请号: {application_no}",
                               app_id)

        if is_over_budget:
            self.logger_alert.send_alert("over_budget", "critical",
                               f"用印金额超标，申请号: {application_no}, 金额: {document_amount}",
                               app_id)

        result = dict(app_row)
        result["_has_sensitive"] = has_sensitive
        result["_sensitive_words"] = sensitive_words or []
        return result, None

    def review_sensitive_application(self, application_id, decision, reviewer_role,
                                     reviewer_name, comment=None):
        if decision not in ("release", "reject"):
            return False, "决策只能是 release(放行) 或 reject(拒绝)"

        if reviewer_role != SENSITIVE_WORD_REVIEW_ROLE:
            return (False,
                    f"✗ 权限不足: 只有 {SENSITIVE_WORD_REVIEW_ROLE} 角色可以执行敏感词复核，"
                    f"您的角色是 {reviewer_role}。请联系法务/风控人员处理。")

        app = self.conn.execute(
            "SELECT * FROM seal_applications WHERE id = ?", (application_id,)
        ).fetchone()

        if not app:
            return False, "申请不存在"

        if app["status"] != "sensitive_blocked":
            return False, f"申请状态为 {app['status']}，不是敏感词拦截状态，无法复核"

        sensitive_words_str = ""
        if app["file_name"]:
            sensitive_words_str = "已记录(见预警或日志)"

        self.conn.execute(
            """INSERT INTO sensitive_review_records
            (application_id, sensitive_words, decision, reviewer_name,
             reviewer_role, review_comment)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (application_id, sensitive_words_str, decision,
             reviewer_name, reviewer_role, comment),
        )

        if decision == "release":
            self.conn.execute(
                "UPDATE seal_applications SET status = 'pending_approval' WHERE id = ?",
                (application_id,),
            )
            self.conn.commit()
            self._add_action_log(application_id, "sensitive_release",
                                 f"敏感词复核放行: {comment or '无'}",
                                 operator_name=reviewer_name)
            self.logger_alert.log_operation(None, "sensitive_release",
                                            "seal_application", application_id,
                                            f"复核人 {reviewer_name}({reviewer_role}) 放行申请 {app['application_no']}，理由: {comment or '无'}")
            return True, f"已放行，申请 {app['application_no']} 进入审批流程"
        else:
            self.conn.execute(
                "UPDATE seal_applications SET status = 'sensitive_rejected' WHERE id = ?",
                (application_id,),
            )
            self.conn.commit()
            self._add_action_log(application_id, "sensitive_reject",
                                 f"敏感词复核拒绝: {comment or '无'}",
                                 operator_name=reviewer_name)
            self.logger_alert.log_operation(None, "sensitive_reject",
                                            "seal_application", application_id,
                                            f"复核人 {reviewer_name}({reviewer_role}) 拒绝申请 {app['application_no']}，理由: {comment or '无'}")
            return True, f"已拒绝，申请 {app['application_no']} 已驳回，理由: {comment or '无'}"

    def get_sensitive_blocked_list(self):
        rows = self.conn.execute(
            """SELECT sa.*, e.name as applicant_name, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'sensitive_blocked'
            ORDER BY sa.created_at DESC"""
        ).fetchall()
        return [dict(r) for r in rows]

    def process_approval(self, application_id, approver_role, approver_name,
                         action, comment=None):
        try:
            app = self.conn.execute(
                "SELECT * FROM seal_applications WHERE id = ?", (application_id,)
            ).fetchone()
        except Exception as e:
            return False, f"查询申请时发生错误: {e}", None

        if not app:
            return False, f"✗ 申请ID {application_id} 不存在，请检查申请ID是否正确", None

        status_desc = {
            "pending_approval": "待审批",
            "approved": "已批准",
            "rejected": "已拒绝",
            "verified": "已核验",
            "expired": "已过期作废",
            "sensitive_blocked": "敏感词拦截待复核",
            "sensitive_rejected": "敏感词复核已拒绝",
        }

        if app["status"] == "sensitive_blocked":
            return False, "✗ 该申请被敏感词拦截，尚未放行，请先通过 sensitive-review 复核后再审批", None

        if app["status"] == "sensitive_rejected":
            return False, "✗ 该申请已因敏感词问题被复核拒绝，无法审批", None

        if app["status"] == "approved":
            return False, f"✗ 申请 {app['application_no']} 已经审批通过，无需重复审批", None

        if app["status"] == "verified":
            return False, f"✗ 申请 {app['application_no']} 已完成核验盖章，流程已结束", None

        if app["status"] == "rejected":
            return False, f"✗ 申请 {app['application_no']} 已经被拒绝，无法再审批", None

        if app["status"] == "expired":
            return False, f"✗ 申请 {app['application_no']} 已过期作废，无法再审批", None

        if app["status"] != "pending_approval":
            return False, f"✗ 申请状态为 {status_desc.get(app['status'], app['status'])}，当前不允许审批", None

        if action not in ("approve", "reject"):
            return False, f"✗ 无效的审批动作 '{action}'，只能是 approve 或 reject", None

        try:
            flow = json.loads(app["approval_flow"])
        except (ValueError, TypeError):
            return False, "✗ 审批流程数据损坏，无法执行审批", None

        current_step = app["current_step"]

        if current_step >= len(flow):
            return False, f"✗ 申请 {app['application_no']} 审批流程已走完（{len(flow)} 步），请查看状态", None

        expected_role = flow[current_step]
        if approver_role != expected_role:
            desc_flow = " → ".join(
                [f"{i+1}.{r}" + (" ←当前" if i == current_step else "")
                 for i, r in enumerate(flow)]
            )
            return (False,
                    f"✗ 审批角色不匹配。当前第 {current_step+1}/{len(flow)} 步需 {expected_role} 审批，"
                    f"您提供的角色是 {approver_role}。完整流程: {desc_flow}",
                    None)

        try:
            self.conn.execute(
                """INSERT INTO approval_records
                (application_id, approver_role, approver_name, action, comment)
                VALUES (?, ?, ?, ?, ?)""",
                (application_id, approver_role, approver_name, action, comment),
            )

            if action == "reject":
                self.conn.execute(
                    "UPDATE seal_applications SET status = 'rejected' WHERE id = ?",
                    (application_id,),
                )
                self.conn.commit()
                self.logger_alert.log_operation(None, "reject_application", "seal_application", application_id,
                                    f"审批拒绝: {approver_name}({approver_role}), 意见: {comment or '无'}")
                return True, "申请已拒绝", None

            if action == "approve":
                next_step = current_step + 1
                if next_step >= len(flow):
                    self.conn.execute(
                        "UPDATE seal_applications SET status = 'approved', approved_at = datetime('now','localtime'), current_step = ? WHERE id = ?",
                        (next_step, application_id),
                    )
                    self._increment_quota(app["applicant_id"], app["seal_type"])
                    self.conn.commit()
                    self.logger_alert.log_operation(None, "approve_application", "seal_application", application_id,
                                        f"审批通过，流程完成: {approver_name}({approver_role})")

                    from qrcode_manager import QRCodeManager
                    qrm = QRCodeManager()
                    qr_result, qr_error = qrm.generate_qrcode(application_id)
                    qrm.close()

                    qr_info = None
                    if qr_result:
                        qr_info = qr_result

                    return True, "审批通过，全部流程已完成", qr_info
                else:
                    self.conn.execute(
                        "UPDATE seal_applications SET current_step = ? WHERE id = ?",
                        (next_step, application_id),
                    )
                    self.conn.commit()
                    self.logger_alert.log_operation(None, "step_approve", "seal_application", application_id,
                                        f"步骤审批通过: {approver_name}({approver_role}), 下一步: {flow[next_step]}")
                    return True, f"步骤审批通过，下一步审批人: {flow[next_step]}", None
        except Exception as e:
            self.conn.rollback()
            return False, f"✗ 执行审批时发生错误: {e}", None

        return False, "✗ 未知审批操作", None

    def get_pending_approvals(self, approver_role):
        rows = self.conn.execute(
            """SELECT sa.*, e.name as applicant_name, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.status = 'pending_approval'
            ORDER BY sa.created_at DESC"""
        ).fetchall()

        result = []
        for row in rows:
            try:
                flow = json.loads(row["approval_flow"])
                if row["current_step"] < len(flow) and flow[row["current_step"]] == approver_role:
                    result.append(dict(row))
            except (ValueError, TypeError):
                continue
        return result

    def _increment_quota(self, applicant_id, seal_type):
        now = datetime.now()
        applicant = self._get_applicant(applicant_id)
        if not applicant:
            return

        dept_id = applicant["department_id"]
        row = self.conn.execute(
            "SELECT id, used_count FROM seal_quotas WHERE department_id = ? AND seal_type = ? AND year = ? AND month = ?",
            (dept_id, seal_type, now.year, now.month),
        ).fetchone()

        if row:
            self.conn.execute(
                "UPDATE seal_quotas SET used_count = used_count + 1 WHERE id = ?",
                (row["id"],),
            )
        else:
            self.conn.execute(
                "INSERT INTO seal_quotas (department_id, seal_type, year, month, used_count, quota_limit) VALUES (?, ?, ?, ?, 1, ?)",
                (dept_id, seal_type, now.year, now.month, MONTHLY_QUOTA.get(seal_type, 50)),
            )
        self.conn.commit()

    def _add_action_log(self, application_id, action_type, action_detail,
                        original_role=None, target_role=None, operator_name=None):
        self.conn.execute(
            """INSERT INTO approval_action_logs
            (application_id, action_type, action_detail, original_role,
             target_role, operator_name)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (application_id, action_type, action_detail,
             original_role, target_role, operator_name),
        )
        self.conn.commit()

    def remind_pending(self, application_id, operator_name=None):
        app = self.conn.execute(
            """SELECT sa.*, e.name as applicant_name, d.name as dept_name
            FROM seal_applications sa
            JOIN employees e ON sa.applicant_id = e.id
            JOIN departments d ON e.department_id = d.id
            WHERE sa.id = ?""",
            (application_id,),
        ).fetchone()

        if not app:
            return False, "申请不存在"

        if app["status"] != "pending_approval":
            return False, f"申请状态为 {app['status']}，无法催办"

        try:
            flow = json.loads(app["approval_flow"])
        except (ValueError, TypeError):
            return False, "审批流程数据损坏"

        current_step = app["current_step"]
        if current_step >= len(flow):
            return False, "审批流程已走完，无需催办"

        current_role = flow[current_step]
        self._add_action_log(
            application_id, "remind",
            f"催办提醒: 当前步骤 {current_step+1}/{len(flow)} ({current_role})",
            operator_name=operator_name or app["applicant_name"],
        )
        self.logger_alert.log_operation(None, "remind_approval",
                                        "seal_application", application_id,
                                        f"催办申请 {app['application_no']}，当前审批角色: {current_role}")
        self.logger_alert.send_alert(
            "approval_remind", "warning",
            f"审批催办: 申请 {app['application_no']} 等待 {current_role} 审批已超时，请尽快处理",
            application_id,
        )
        return True, f"已催办，提醒发送给 {current_role}"

    def transfer_approval(self, application_id, original_role, target_role,
                          operator_role, operator_name, reason=None):
        from config import ROLE_HIERARCHY

        if target_role not in ROLE_HIERARCHY:
            return False, f"目标角色 {target_role} 不是有效角色"

        try:
            orig_idx = ROLE_HIERARCHY.index(original_role)
            tgt_idx = ROLE_HIERARCHY.index(target_role)
            op_idx = ROLE_HIERARCHY.index(operator_role) if operator_role in ROLE_HIERARCHY else -1
        except ValueError:
            return False, f"源角色 {original_role} 或目标角色 {target_role} 不在角色层级中"

        if target_role != original_role and tgt_idx < orig_idx:
            return False, f"转交只允许同角色或上级角色，{target_role} 级别低于 {original_role}"

        if operator_role != original_role and operator_role not in ADMIN_ROLES:
            admin_list = "、".join(ADMIN_ROLES)
            return (False,
                    f"✗ 权限不足: 只有当前审批角色({original_role}) 或管理员角色({admin_list}) "
                    f"可以执行转交，您的角色是 {operator_role}。")

        app = self.conn.execute(
            "SELECT * FROM seal_applications WHERE id = ?", (application_id,)
        ).fetchone()

        if not app:
            return False, "申请不存在"

        if app["status"] != "pending_approval":
            return False, f"申请状态为 {app['status']}，无法转交"

        try:
            flow = json.loads(app["approval_flow"])
        except (ValueError, TypeError):
            return False, "审批流程数据损坏"

        current_step = app["current_step"]
        if current_step >= len(flow):
            return False, "审批流程已完成，无法转交"

        if flow[current_step] != original_role:
            return (False,
                    f"当前步骤需要 {flow[current_step]} 审批，不是 {original_role}，无法转交")

        flow[current_step] = target_role
        new_flow_json = json.dumps(flow, ensure_ascii=False)

        self.conn.execute(
            "UPDATE seal_applications SET approval_flow = ? WHERE id = ?",
            (new_flow_json, application_id),
        )
        self._add_action_log(
            application_id, "transfer",
            f"转交审批: {original_role} → {target_role}，理由: {reason or '无'}",
            original_role=original_role,
            target_role=target_role,
            operator_name=operator_name,
        )
        self.conn.commit()
        self.logger_alert.log_operation(
            None, "transfer_approval", "seal_application", application_id,
            f"{operator_name} 将审批权转交: {original_role}→{target_role}, 理由: {reason or '无'}"
        )
        return True, f"转交成功，当前步骤审批人改为 {target_role}"

    def get_action_logs(self, application_id):
        rows = self.conn.execute(
            "SELECT * FROM approval_action_logs WHERE application_id = ? ORDER BY created_at",
            (application_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_sensitive_review(self, application_id):
        row = self.conn.execute(
            "SELECT * FROM sensitive_review_records WHERE application_id = ?",
            (application_id,),
        ).fetchone()
        return dict(row) if row else None
