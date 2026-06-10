import sys
import os
import argparse
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import init_db, seed_demo_data, get_connection
from file_validator import FileValidator
from approval_engine import ApprovalEngine
from qrcode_manager import QRCodeManager
from timeout_monitor import TimeoutMonitor
from report_generator import ReportGenerator
from query_export import QueryExport
from logger_alert import LoggerAlert
from config import SEAL_TYPES, DAILY_REPORT_TIME


class SealManagerCLI:
    def __init__(self):
        init_db()
        seed_demo_data()
        self.conn = get_connection()

    def _list_employees(self):
        rows = self.conn.execute(
            "SELECT e.id, e.name, e.employee_id, e.role, d.name as dept_name FROM employees e JOIN departments d ON e.department_id = d.id ORDER BY e.id"
        ).fetchall()
        print("\n员工列表:")
        print(f"{'ID':<5}{'姓名':<10}{'工号':<10}{'角色':<20}{'部门':<10}")
        print("-" * 55)
        for r in rows:
            print(f"{r['id']:<5}{r['name']:<10}{r['employee_id']:<10}{r['role']:<20}{r['dept_name']:<10}")

    def cmd_init(self, args):
        init_db()
        seed_demo_data()
        print("✓ 数据库初始化完成，演示数据已导入")

    def cmd_list_employees(self, args):
        self._list_employees()

    def cmd_submit(self, args):
        engine = ApprovalEngine()
        validator = FileValidator()

        file_path = args.file
        file_result = None
        if file_path:
            result, errors = validator.upload_file(file_path, "TEMP")
            if errors:
                for e in errors:
                    print(f"  文件校验错误: {e}")
                if not result:
                    engine.close()
                    return
            file_result = result

        seal_type = args.seal_type
        if seal_type not in SEAL_TYPES:
            print(f"  错误: 无效的用印类型 '{seal_type}'")
            print(f"  可选类型: {', '.join(f'{k}({v})' for k, v in SEAL_TYPES.items())}")
            engine.close()
            return

        has_sensitive = False
        sensitive_words_list = []
        if file_result and file_result.get("has_sensitive"):
            has_sensitive = True
            sensitive_words_list = file_result["sensitive_words_found"]

        app, error = engine.create_application(
            applicant_id=args.applicant,
            seal_type=seal_type,
            document_title=args.title,
            document_amount=args.amount or 0,
            file_path=file_result["file_path"] if file_result else None,
            file_name=file_result["file_name"] if file_result else None,
            reason=args.reason,
            has_sensitive=has_sensitive,
            sensitive_words=sensitive_words_list,
        )

        if error:
            print(f"  提交失败: {error}")
        else:
            if has_sensitive:
                print(f"\n⚠  敏感词命中，申请已拦截未进入审批")
                print(f"  申请号: {app['application_no']}")
                print(f"  用印类型: {SEAL_TYPES[seal_type]}")
                print(f"  文件: {file_result['file_name'] if file_result else '-' }")
                print(f"  命中敏感词: {', '.join(sensitive_words_list)}")
                print(f"  当前状态: sensitive_blocked（待复核放行）")
                print(f"  请使用 sensitive-review 命令放行或拒绝，例如:")
                print(f"    python main.py sensitive-review --application-id {app['id']} --decision release --reviewer-role legal_review --reviewer-name 钱法务 --comment '经复核确认没问题'")
            else:
                print(f"\n✓ 用印申请提交成功!")
                print(f"  申请号: {app['application_no']}")
                print(f"  用印类型: {SEAL_TYPES[seal_type]}")
                print(f"  文件标题: {app['document_title']}")
                print(f"  审批流程: {app['approval_flow']}")
                print(f"  超次数: {'是' if app['is_over_quota'] else '否'}")
                print(f"  超预算: {'是' if app['is_over_budget'] else '否'}")
                if file_result and file_result.get("has_sensitive"):
                    print(f"  ⚠ 检测到敏感词: {', '.join(file_result['sensitive_words_found'])}")

        engine.close()

    def cmd_pending(self, args):
        engine = ApprovalEngine()
        pending = engine.get_pending_approvals(args.role)

        if not pending:
            print(f"  角色 '{args.role}' 暂无待审批申请")
            engine.close()
            return

        print(f"\n待审批列表 (角色: {args.role}):")
        print(f"{'ID':<5}{'申请号':<25}{'申请人':<10}{'部门':<10}{'类型':<8}{'文件标题':<20}")
        print("-" * 78)
        for p in pending:
            print(f"{p['id']:<5}{p['application_no']:<25}{p['applicant_name']:<10}"
                  f"{p['dept_name']:<10}{SEAL_TYPES.get(p['seal_type'],''):<8}{p['document_title']:<20}")

        engine.close()

    def cmd_approve(self, args):
        engine = ApprovalEngine()

        rows = self.conn.execute(
            "SELECT e.*, d.name as dept_name FROM employees e JOIN departments d ON e.department_id = d.id WHERE e.role = ?",
            (args.role,),
        ).fetchall()

        approver_name = rows[0]["name"] if rows else args.role

        success, message, qr_info = engine.process_approval(
            application_id=args.application_id,
            approver_role=args.role,
            approver_name=approver_name,
            action=args.action,
            comment=args.comment,
        )

        if success:
            print(f"✓ {message}")
            if qr_info:
                print(f"\n  ┌────────────────────────────────────────┐")
                print(f"  │  二维码已自动生成                        │")
                print(f"  │  核验令牌: {qr_info['verify_token']}                  │")
                print(f"  │  申请号:   {qr_info['application_no']}  │")
                print(f"  └────────────────────────────────────────┘")
                if qr_info.get("qr_image_path"):
                    print(f"  二维码图片: {qr_info['qr_image_path']}")
                print(f"  二维码数据: {qr_info['qr_data_path']}")
        else:
            print(f"✗ {message}")

        engine.close()

    def cmd_qrcode(self, args):
        qrm = QRCodeManager()
        result, error = qrm.generate_qrcode(args.application_id)

        if error:
            print(f"  生成失败: {error}")
        else:
            print(f"\n✓ 二维码生成成功!")
            print(f"  申请号: {result['application_no']}")
            print(f"  核验令牌: {result['verify_token']}")
            print(f"  数据文件: {result['qr_data_path']}")
            if result.get("qr_image_path"):
                print(f"  图片文件: {result['qr_image_path']}")

        qrm.close()

    def cmd_verify(self, args):
        qrm = QRCodeManager()
        success, message = qrm.verify_and_seal(
            verify_token=args.token,
            verifier_name=args.verifier,
            photo_path=args.photo,
            notes=args.notes,
        )

        if success:
            print(f"✓ {message}")
        else:
            print(f"✗ {message}")

        qrm.close()

    def cmd_expire_check(self, args):
        monitor = TimeoutMonitor()
        expired = monitor.check_and_expire()

        if expired:
            print(f"\n已处理 {len(expired)} 条过期申请:")
            for app in expired:
                print(f"  申请号: {app['application_no']}, 申请人: {app['applicant_name']}, 部门: {app['dept_name']}")
        else:
            print("  暂无过期申请")

        expiring = monitor.get_expiring_soon()
        if expiring:
            print(f"\n即将过期 ({len(expiring)} 条):")
            for app in expiring:
                print(f"  申请号: {app['application_no']}, 剩余 {app['hours_left']} 小时")

        monitor.close()

    def cmd_report(self, args):
        generator = ReportGenerator()
        report_path = generator.generate_pdf_report(args.date)

        print(f"\n✓ 统计报告已生成: {report_path}")

        generator.close()

    def cmd_query(self, args):
        qe = QueryExport()
        result = qe.query_applications(
            document_title=args.title,
            seal_type=args.seal_type,
            start_date=args.start_date,
            end_date=args.end_date,
            status=args.status,
            department_id=args.dept_id,
            page=args.page or 1,
        )

        status_map = {
            "pending_approval": "待审批", "approved": "已批准",
            "rejected": "已拒绝", "verified": "已核验", "expired": "已作废",
        }

        print(f"\n查询结果 (共{result['total']}条, 第{result['page']}/{result['total_pages']}页):")
        print(f"{'ID':<5}{'申请号':<25}{'申请人':<8}{'部门':<8}{'类型':<8}{'标题':<16}{'状态':<8}{'申请时间':<20}")
        print("-" * 98)

        for item in result["data"]:
            print(f"{item['id']:<5}{item['application_no']:<25}{item['applicant_name']:<8}"
                  f"{item['dept_name']:<8}{item['seal_type_name']:<8}{item['document_title'][:14]:<16}"
                  f"{status_map.get(item['status'], item['status']):<8}{item['created_at']:<20}")

        qe.close()

    def cmd_export(self, args):
        qe = QueryExport()
        output = args.output or f"seal_export_{datetime.now().strftime('%Y%m%d%H%M%S')}.csv"

        path, count = qe.export_csv(
            output_path=output,
            document_title=args.title,
            seal_type=args.seal_type,
            start_date=args.start_date,
            end_date=args.end_date,
            status=args.status,
            department_id=args.dept_id,
        )

        print(f"\n✓ 已导出 {count} 条记录到: {path}")
        qe.close()

    def cmd_detail(self, args):
        qe = QueryExport()
        detail = qe.get_application_detail(args.application_id)

        if not detail:
            print("  申请不存在")
            qe.close()
            return

        status_map = {
            "pending_approval": "待审批", "approved": "已批准",
            "rejected": "已拒绝", "verified": "已核验", "expired": "已作废",
            "sensitive_blocked": "敏感词拦截待复核",
            "sensitive_rejected": "敏感词复核已拒绝",
        }

        print(f"\n{'='*60}")
        print(f"  申请详情")
        print(f"{'='*60}")
        print(f"  申请号: {detail['application_no']}")
        print(f"  申请人: {detail['applicant_name']} ({detail['employee_id']})")
        print(f"  部门: {detail['dept_name']}")
        print(f"  用印类型: {detail['seal_type_name']}")
        print(f"  文件标题: {detail['document_title']}")
        print(f"  文件金额: {detail['document_amount']}")
        print(f"  状态: {status_map.get(detail['status'], detail['status'])}")
        print(f"  申请时间: {detail['created_at']}")
        print(f"  审批时间: {detail['approved_at'] or '-'}")
        print(f"  核验时间: {detail['verified_at'] or '-'}")
        print(f"  超次数: {'是' if detail['is_over_quota'] else '否'}")
        print(f"  超预算: {'是' if detail['is_over_budget'] else '否'}")

        if detail["approval_records"]:
            print(f"\n  审批记录:")
            for ar in detail["approval_records"]:
                action_map = {"approve": "通过", "reject": "拒绝"}
                print(f"    {ar['created_at']} | {ar['approver_name']}({ar['approver_role']}) | {action_map.get(ar['action'], ar['action'])} | {ar['comment'] or ''}")

        engine = ApprovalEngine()
        action_logs = engine.get_action_logs(args.application_id)
        if action_logs:
            print(f"\n  催办/转交/敏感词等动作日志:")
            for log in action_logs:
                extra = ""
                if log.get("original_role") and log.get("target_role"):
                    extra = f" [{log['original_role']} → {log['target_role']}]"
                print(f"    {log['created_at']} | {log['operator_name'] or '系统'} | "
                      f"{log['action_type']} | {log['action_detail']}{extra}")

        sensitive_review = engine.get_sensitive_review(args.application_id)
        if sensitive_review:
            decision_map = {"release": "放行", "reject": "拒绝"}
            print(f"\n  敏感词复核记录:")
            print(f"    复核人: {sensitive_review['reviewer_name']}({sensitive_review['reviewer_role']})")
            print(f"    决策: {decision_map.get(sensitive_review['decision'], sensitive_review['decision'])}")
            print(f"    理由: {sensitive_review['review_comment'] or '无'}")
            print(f"    复核时间: {sensitive_review['reviewed_at']}")
        engine.close()

        qr_info = detail.get("qrcode_info")
        if qr_info:
            print(f"\n  二维码核验信息:")
            print(f"    核验令牌: {qr_info.get('verify_token', '-')}")
            print(f"    用印类型: {qr_info.get('seal_type_name', '-')}")
            print(f"    批准时间: {qr_info.get('approved_at', '-')}")

        if detail["verification"]:
            v = detail["verification"]
            print(f"\n  核验记录:")
            print(f"    核验人: {v['verifier_name']}")
            print(f"    核验时间: {v['verified_at']}")
            print(f"    盖章照片: {v['photo_path'] or '-'}")
            print(f"    备注: {v['notes'] or '-'}")

        qe.close()

    def cmd_sensitive_review(self, args):
        if args.list:
            engine = ApprovalEngine()
            blocked = engine.get_sensitive_blocked_list()
            if not blocked:
                print("  暂无敏感词拦截的申请")
            else:
                print(f"\n敏感词拦截待处理 ({len(blocked)} 条):")
                print(f"{'ID':<5}{'申请号':<25}{'申请人':<10}{'部门':<10}{'类型':<8}{'创建时间':<20}")
                print("-" * 78)
                for b in blocked:
                    print(f"{b['id']:<5}{b['application_no']:<25}{b['applicant_name']:<10}"
                          f"{b['dept_name']:<10}{SEAL_TYPES.get(b['seal_type'],''):<8}{b['created_at']:<20}")
            engine.close()
            return

        if not args.application_id:
            print("  错误: 必须提供 --application-id，或使用 --list")
            return
        if not args.decision:
            print("  错误: 必须提供 --decision release|reject")
            return

        engine = ApprovalEngine()
        success, message = engine.review_sensitive_application(
            application_id=args.application_id,
            decision=args.decision,
            reviewer_role=args.reviewer_role,
            reviewer_name=args.reviewer_name,
            comment=args.comment,
        )
        print(f"{'✓' if success else '✗'} {message}")
        engine.close()

    def cmd_remind(self, args):
        engine = ApprovalEngine()
        if args.list:
            from config import PENDING_REMIND_HOURS
            pending = self.conn.execute(
                """SELECT sa.id, sa.application_no, sa.created_at, sa.approval_flow,
                          sa.current_step, e.name as applicant_name, d.name as dept_name
                   FROM seal_applications sa
                   JOIN employees e ON sa.applicant_id = e.id
                   JOIN departments d ON e.department_id = d.id
                   WHERE sa.status = 'pending_approval'
                   AND sa.created_at <= datetime('now','localtime',?)
                   ORDER BY sa.created_at""",
                (f"-{PENDING_REMIND_HOURS} hours",),
            ).fetchall()
            if not pending:
                print(f"  暂无超过 {PENDING_REMIND_HOURS} 小时未处理的审批")
            else:
                print(f"\n超时待催办 ({len(pending)} 条，阈值 {PENDING_REMIND_HOURS}h):")
                print(f"{'ID':<5}{'申请号':<25}{'申请人':<10}{'部门':<10}{'提交时间':<20}")
                print("-" * 78)
                for p in pending:
                    print(f"{p['id']:<5}{p['application_no']:<25}{p['applicant_name']:<10}"
                          f"{p['dept_name']:<10}{p['created_at']:<20}")
            engine.close()
            return

        success, message = engine.remind_pending(
            application_id=args.application_id,
            operator_name=args.operator,
        )
        print(f"{'✓' if success else '✗'} {message}")
        engine.close()

    def cmd_transfer(self, args):
        engine = ApprovalEngine()
        success, message = engine.transfer_approval(
            application_id=args.application_id,
            original_role=args.from_role,
            target_role=args.to_role,
            operator_role=args.operator_role,
            operator_name=args.operator,
            reason=args.reason,
        )
        print(f"{'✓' if success else '✗'} {message}")
        engine.close()

    def cmd_alerts(self, args):
        la = LoggerAlert()

        if args.check_abnormal:
            alerts = la.check_abnormal_patterns()
            if alerts:
                print(f"\n检测到 {len(alerts)} 个异常:")
                for a in alerts:
                    print(f"  [{a[1].upper()}] {a[2]}")
            else:
                print("  未检测到异常模式")
            la.close()
            return

        if args.retry_id is not None:
            ok, msg = la.retry_send(args.retry_id)
            print(f"{'✓' if ok else '✗'} 预警ID {args.retry_id}: {msg}")
            la.close()
            return

        if args.retry_all:
            success, total = la.retry_all_unsent()
            print(f"✓ 已重试 {total} 条，成功 {success} 条，失败 {total-success} 条")
            la.close()
            return

        if args.send:
            unsent = la.get_unsent_alerts()
            if unsent:
                la.mark_alerts_sent([a["id"] for a in unsent])
                print(f"\n✓ 已标记 {len(unsent)} 条预警为已发送")
            else:
                print("  暂无未发送预警")
            la.close()
            return

        limit = args.limit or 50
        alerts = la.list_alerts(limit=limit, only_unsent=args.only_unsent,
                                alert_type=args.type, channel=args.channel)

        if not alerts:
            print("  暂无预警记录")
            la.close()
            return

        print(f"\n预警台账 (共{len(alerts)}条，按时间倒序):")
        print(f"{'ID':<5}{'类型':<18}{'级别':<8}{'渠道':<12}{'状态':<14}{'失败原因':<28}{'申请号':<18}{'创建时间':<20}")
        print("-" * 125)
        for a in alerts:
            status = "已发送" if a["is_sent"] else "未发送"
            if a["is_sent"] and a.get("sent_at"):
                status += f" {a['sent_at']}"
            print(f"{a['id']:<5}{a['alert_type']:<18}"
                  f"{a['severity'].upper():<8}"
                  f"{(a.get('channel') or 'default'):<12}"
                  f"{status:<14}"
                  f"{(a.get('fail_reason') or '')[:26]:<28}"
                  f"{(a.get('application_no') or ''):<18}"
                  f"{a['created_at']:<20}")
            short_msg = a['message'][:100] + ("..." if len(a['message'])>100 else "")
            print(f"     内容: {short_msg}")
            print()

        la.close()

    def cmd_audit(self, args):
        from audit_manager import AuditManager

        am = AuditManager()

        filters = {}
        if args.application_id:
            filters["application_id"] = args.application_id
        if args.application_no:
            filters["application_no"] = args.application_no
        if args.operator:
            filters["operator_name"] = args.operator
        if args.action:
            filters["action_type"] = args.action
        if args.start_time:
            filters["start_time"] = args.start_time
        if args.end_time:
            filters["end_time"] = args.end_time

        if args.export_package:
            pkg_dir, count, sha256 = am.export_audit_package(**filters)
            print(f"✓ 已导出审计留痕包到: {pkg_dir}")
            print(f"  记录数: {count}")
            print(f"  CSV 哈希: {sha256}")
            am.close()
            return

        if args.export_csv:
            file_path, count, meta, sha256 = am.export_audit_csv(**filters)
            print(f"✓ 已导出 {count} 条审计记录到: {file_path}")
            print(f"  SHA-256: {sha256}")
            am.close()
            return

        limit = args.limit or 50
        records, used_filters = am.get_audit_trail(limit=limit, **filters)

        if not records:
            print("  暂无审计记录")
            am.close()
            return

        print(f"\n审计时间线 (共{len(records)}条，按时间正序):")
        if used_filters:
            desc = "、".join(f"{k}={v}" for k, v in used_filters.items())
            print(f"  筛选条件: {desc}")
        print(f"{'步骤':<6}{'时间':<20}{'申请号':<25}{'动作':<18}{'操作人':<14}{'详情'}")
        print("-" * 110)
        for idx, r in enumerate(records, 1):
            detail = (r.get("action_detail") or "")
            extra = r.get("extra") or ""
            if extra:
                detail = detail + " | " + extra
            detail = detail[:50]
            operator = r.get("operator_name") or "系统"
            if len(operator) > 12:
                operator = operator[:11] + "…"
            print(f"{idx:<6}{r['event_time']:<20}"
                  f"{(r.get('application_no') or '-'):<25}"
                  f"{r['action_type']:<18}"
                  f"{operator:<14}"
                  f"{detail}")

        am.close()

    def cmd_health(self, args):
        from health_monitor import HealthMonitor
        from config import SEAL_TYPES

        hm = HealthMonitor()
        dash = hm.get_dashboard()

        print("\n" + "=" * 70)
        print("  印章系统运维健康状态")
        print(f"  生成时间: {dash['generated_at']}")
        print("=" * 70)

        items = [
            ("今日申请量", dash["today_application_count"], ""),
            ("待敏感词复核", dash["pending_review_count"], "🔴 需要立即处理" if dash["pending_review_count"] > 0 else ""),
            ("审批超时(>8h)", dash["timeout_pending_count"], "🟡 需要催办" if dash["timeout_pending_count"] > 0 else ""),
            ("未发送预警", dash["unsent_alert_count"], "🔴 请检查webhook" if dash["unsent_alert_count"] > 0 else ""),
            ("二维码即将过期", dash["soon_expire_qr_count"], "🟡 尽快联系用印人" if dash["soon_expire_qr_count"] > 0 else ""),
        ]
        for label, val, hint in items:
            print(f"  {label:<18}: {val:<6} {hint}")

        if args.detail in ("all", "review"):
            pending_list = hm.get_pending_review_list()
            if pending_list:
                print(f"\n  待复核列表({len(pending_list)}):")
                print(f"  {'ID':<5}{'申请号':<25}{'申请人':<10}{'部门':<10}{'提交时间':<20}")
                print("  " + "-" * 70)
                for p in pending_list:
                    print(f"  {p['id']:<5}{p['application_no']:<25}{p['applicant_name']:<10}{p['dept_name']:<10}{p['created_at']:<20}")

        if args.detail in ("all", "timeout"):
            timeout_list = hm.get_timeout_pending_list()
            if timeout_list:
                print(f"\n  审批超时列表({len(timeout_list)}):")
                print(f"  {'ID':<5}{'申请号':<25}{'申请人':<10}{'部门':<10}{'提交时间':<20}")
                print("  " + "-" * 70)
                for p in timeout_list:
                    print(f"  {p['id']:<5}{p['application_no']:<25}{p['applicant_name']:<10}{p['dept_name']:<10}{p['created_at']:<20}")

        if args.detail in ("all", "alerts"):
            unsent = hm.get_unsent_alert_list()
            if unsent:
                print(f"\n  未发送预警({len(unsent)}):")
                print(f"  {'ID':<5}{'类型':<18}{'级别':<8}{'渠道':<12}{'申请号':<20}{'失败原因'}")
                print("  " + "-" * 70)
                for a in unsent:
                    print(f"  {a['id']:<5}{a['alert_type']:<18}{a['severity'].upper():<8}"
                          f"{(a.get('channel') or 'default'):<12}"
                          f"{(a.get('application_no') or ''):<20}"
                          f"{(a.get('fail_reason') or '')[:30]}")

        if args.detail in ("all", "qrcode"):
            qr_list = hm.get_soon_expire_qr_list()
            if qr_list:
                print(f"\n  即将过期二维码({len(qr_list)}):")
                print(f"  {'ID':<5}{'申请号':<25}{'申请人':<10}{'部门':<10}{'批准时间':<20}")
                print("  " + "-" * 70)
                for q in qr_list:
                    print(f"  {q['id']:<5}{q['application_no']:<25}{q['applicant_name']:<10}{q['dept_name']:<10}{q['approved_at']:<20}")

        if args.summary in ("all", "dept"):
            dept_summary = hm.get_summary_by_department()
            if dept_summary:
                print(f"\n  按部门汇总:")
                print(f"  {'部门':<10}{'总量':<6}{'待审批':<8}{'已批准':<8}{'已核验':<8}{'已拒绝':<8}{'已作废':<8}{'被拦截':<8}")
                print("  " + "-" * 70)
                for d in dept_summary:
                    if d["total"] == 0:
                        continue
                    print(f"  {d['dept_name']:<10}{d['total']:<6}"
                          f"{d['pending']:<8}{d['approved']:<8}{d['verified']:<8}"
                          f"{d['rejected']:<8}{d['expired']:<8}{d['blocked']:<8}")

        if args.summary in ("all", "type"):
            type_summary = hm.get_summary_by_seal_type()
            if type_summary:
                print(f"\n  按印章类型汇总:")
                print(f"  {'类型':<10}{'总量':<6}{'待审批':<8}{'已批准':<8}{'已核验':<8}{'已拒绝':<8}{'已作废':<8}{'被拦截':<8}")
                print("  " + "-" * 70)
                for s in type_summary:
                    type_name = SEAL_TYPES.get(s["seal_type"], s["seal_type"])
                    print(f"  {type_name:<10}{s['total']:<6}"
                          f"{s['pending']:<8}{s['approved']:<8}{s['verified']:<8}"
                          f"{s['rejected']:<8}{s['expired']:<8}{s['blocked']:<8}")

        if args.summary in ("all", "status"):
            status_summary = hm.get_summary_by_status()
            if status_summary:
                status_map = {
                    "pending_approval": "待审批", "approved": "已批准",
                    "rejected": "已拒绝", "verified": "已核验", "expired": "已作废",
                    "sensitive_blocked": "敏感词拦截待复核",
                    "sensitive_rejected": "敏感词复核已拒绝",
                }
                print(f"\n  按状态汇总:")
                for s in status_summary:
                    print(f"    {status_map.get(s['status'], s['status'])}: {s['cnt']}")

        hm.close()

    def cmd_channel_config(self, args):
        from alert_channel_manager import AlertChannelManager

        acm = AlertChannelManager()

        if args.action == "list":
            channels = acm.list_channels()
            bindings = acm.list_bindings()

            print(f"\n预警渠道配置:")
            print(f"{'渠道':<16}{'启用':<6}{'来源':<8}{'Webhook地址':<50}{'更新时间'}")
            print("-" * 100)
            for ch in channels:
                status = "✓" if ch["enabled"] else "✗"
                url = ch["webhook_url"] or "(未配置)"
                if len(url) > 48:
                    url = url[:45] + "..."
                print(f"{ch['channel']:<16}{status:<6}{ch['source']:<8}{url:<50}{ch['updated_at']}")

            print(f"\n预警类型→渠道绑定:")
            print(f"{'预警类型':<22}{'绑定渠道':<16}{'来源':<8}{'更新时间'}")
            print("-" * 60)
            for b in bindings:
                print(f"{b['alert_type']:<22}{b['channel']:<16}{b['source']:<8}{b['updated_at']}")

        elif args.action == "set-webhook":
            ok, msg = acm.set_channel_webhook(args.channel, args.webhook_url)
            print(f"{'✓' if ok else '✗'} {msg}")

        elif args.action == "enable":
            ok, msg = acm.set_channel_enabled(args.channel, True)
            print(f"{'✓' if ok else '✗'} {msg}")

        elif args.action == "disable":
            ok, msg = acm.set_channel_enabled(args.channel, False)
            print(f"{'✓' if ok else '✗'} {msg}")

        elif args.action == "bind":
            ok, msg = acm.set_alert_binding(args.alert_type, args.channel)
            print(f"{'✓' if ok else '✗'} {msg}")

        elif args.action == "reset-channel":
            ok, msg = acm.reset_channel(args.channel)
            print(f"{'✓' if ok else '✗'} {msg}")

        elif args.action == "reset-binding":
            ok, msg = acm.reset_binding(args.alert_type)
            print(f"{'✓' if ok else '✗'} {msg}")

        acm.close()

    def cmd_demo(self, args):
        print("\n" + "=" * 60)
        print("  印章管理系统 - 完整流程演示")
        print("=" * 60)

        engine = ApprovalEngine()
        qrm = QRCodeManager()
        la = LoggerAlert()

        print("\n[1/7] 提交用印申请...")
        app, error = engine.create_application(
            applicant_id=1,
            seal_type="contract",
            document_title="技术服务合同-2026-001",
            document_amount=80000,
            reason="与客户签署年度技术服务合同",
        )
        if error:
            print(f"  提交失败: {error}")
            return

        print(f"  ✓ 申请号: {app['application_no']}")
        print(f"  ✓ 审批流程: {app['approval_flow']}")
        app_id = app["id"]

        print("\n[2/7] 部门经理审批...")
        success, msg, qr_info = engine.process_approval(app_id, "department_manager", "张技术", "approve", "同意")
        print(f"  {'✓' if success else '✗'} {msg}")

        print("\n[3/7] 法务审批(最后一步)...")
        success, msg, qr_info = engine.process_approval(app_id, "legal_review", "钱法务", "approve", "合同条款无问题")
        print(f"  {'✓' if success else '✗'} {msg}")
        if qr_info:
            print(f"  ✓ 二维码已自动生成! 核验令牌: {qr_info['verify_token']}")
            verify_token = qr_info["verify_token"]
        else:
            print(f"  二维码自动生成失败，手动生成...")
            result, error = qrm.generate_qrcode(app_id)
            if error:
                print(f"  生成失败: {error}")
                verify_token = None
            else:
                verify_token = result["verify_token"]
                print(f"  ✓ 核验令牌: {verify_token}")

        if verify_token:
            demo_photo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "photos", "demo_seal.jpg")
            os.makedirs(os.path.dirname(demo_photo), exist_ok=True)
            with open(demo_photo, "wb") as f:
                f.write(b"FAKE_SEAL_PHOTO_FOR_DEMO")

            print("\n[5/7] 扫码核验盖章(带照片)...")
            success, msg = qrm.verify_and_seal(verify_token, "管理员李印", photo_path=demo_photo, notes="已当面盖章确认")
            print(f"  {'✓' if success else '✗'} {msg}")

        print("\n[6/7] 检查过期申请...")
        monitor = TimeoutMonitor()
        expired = monitor.check_and_expire()
        print(f"  ✓ 检查完成，过期 {len(expired)} 条")
        monitor.close()

        print("\n[7/7] 生成统计报告...")
        generator = ReportGenerator()
        report_path = generator.generate_pdf_report()
        print(f"  ✓ 报告路径: {report_path}")
        generator.close()

        la.log_operation(1, "demo_run", "system", 0, "完整流程演示执行完毕")

        print(f"\n{'='*60}")
        print("  ✓ 演示完成!")
        print(f"{'='*60}")

        engine.close()
        qrm.close()
        la.close()

    def cmd_scheduler(self, args):
        import time
        import signal

        running = True
        report_generated_today = False
        last_report_date = None

        def signal_handler(sig, frame):
            nonlocal running
            running = False
            print("\n  调度器停止中...")

        signal.signal(signal.SIGINT, signal_handler)

        interval = args.interval or 300

        print(f"  调度器启动 (间隔 {interval}s)")
        print(f"  任务: 过期检查 + 异常检测 + 每日自动日报")
        print(f"  日报时间: {DAILY_REPORT_TIME}")
        print("  按 Ctrl+C 停止\n")

        while running:
            try:
                monitor = TimeoutMonitor()
                expired = monitor.check_and_expire()
                if expired:
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] 过期处理: {len(expired)} 条")
                monitor.close()

                la = LoggerAlert()
                alerts = la.check_abnormal_patterns()
                if alerts:
                    print(f"  [{datetime.now().strftime('%H:%M:%S')}] 异常预警: {len(alerts)} 条")
                la.close()

                now = datetime.now()
                today_str = now.strftime("%Y-%m-%d")

                if last_report_date != today_str:
                    report_generated_today = False
                    last_report_date = today_str

                if not report_generated_today:
                    try:
                        report_hour, report_minute = map(int, DAILY_REPORT_TIME.split(":"))
                        if now.hour > report_hour or (now.hour == report_hour and now.minute >= report_minute):
                            print(f"  [{now.strftime('%H:%M:%S')}] 开始生成每日统计日报...")
                            try:
                                generator = ReportGenerator()
                                report_path = generator.generate_pdf_report()
                                generator.close()
                                report_generated_today = True
                                print(f"  [{now.strftime('%H:%M:%S')}] ✓ 日报生成成功: {report_path}")

                                la2 = LoggerAlert()
                                la2.log_operation(None, "auto_daily_report", "system", 0,
                                                  f"每日统计日报自动生成成功: {report_path}")
                                la2.close()
                            except Exception as e:
                                print(f"  [{now.strftime('%H:%M:%S')}] ✗ 日报生成失败: {e}")
                                la2 = LoggerAlert()
                                la2.log_operation(None, "auto_daily_report_failed", "system", 0,
                                                  f"每日统计日报自动生成失败: {e}")
                                la2.close()
                    except (ValueError, AttributeError):
                        pass

                time.sleep(interval)
            except KeyboardInterrupt:
                running = False

        print("  调度器已停止")

    def run(self):
        parser = argparse.ArgumentParser(
            description="企业级印章使用申请与审批管理系统",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""
使用示例:
  python main.py demo                          # 运行完整流程演示
  python main.py submit --applicant 1 --seal-type contract --title "合同标题" --file x.docx
  python main.py sensitive-review --list       # 列出被敏感词拦截的申请
  python main.py sensitive-review --application-id 7 --decision release --reviewer-role legal_review --reviewer-name 钱法务 --comment "已复核无问题"
  python main.py pending --role department_manager
  python main.py remind --list                 # 列出超过阈值未审批的申请
  python main.py remind --application-id 1 --operator "张三"
  python main.py transfer --application-id 1 --from-role department_manager --to-role legal_review --operator-role department_manager --operator "张技术" --reason "出差转交"
  python main.py approve --application-id 1 --role department_manager --action approve
  python main.py qrcode --application-id 1
  python main.py verify --token XXXX --verifier "管理员" --photo seal.jpg
  python main.py query --title "合同" --seal-type contract
  python main.py export --output records.csv
  python main.py alerts                         # 查看完整预警台账(含状态/渠道/失败原因)
  python main.py alerts --only-unsent           # 仅看未发送
  python main.py alerts --channel finance       # 按渠道过滤
  python main.py alerts --retry-id 1            # 重推单条(按原渠道)
  python main.py alerts --retry-all             # 重推所有未发送
  python main.py audit                          # 查看审计追踪时间线
  python main.py audit --application-no SEAL20260610XXXXXX   # 按申请号查
  python main.py audit --application-id 1       # 按申请ID查
  python main.py audit --operator "张三"         # 按操作人查
  python main.py audit --action approve         # 按动作类型查
  python main.py audit --export-csv             # 导出CSV(带哈希)
  python main.py audit --export-package         # 导出审计留痕包(CSV+说明+哈希)
  python main.py expire-check
  python main.py report --date 2026-06-10
  python main.py scheduler --interval 300
            """,
        )

        subparsers = parser.add_subparsers(dest="command", help="可用命令")

        subparsers.add_parser("init", help="初始化数据库与演示数据")
        subparsers.add_parser("list-employees", help="列出所有员工")

        p_submit = subparsers.add_parser("submit", help="提交用印申请")
        p_submit.add_argument("--applicant", type=int, required=True, help="申请人ID")
        p_submit.add_argument("--seal-type", required=True, choices=list(SEAL_TYPES.keys()), help="用印类型")
        p_submit.add_argument("--title", required=True, help="文件标题")
        p_submit.add_argument("--amount", type=float, help="文件金额")
        p_submit.add_argument("--file", help="待上传文件路径")
        p_submit.add_argument("--reason", help="用印原因")

        p_pending = subparsers.add_parser("pending", help="查看待审批列表")
        p_pending.add_argument("--role", required=True, help="审批角色")

        p_approve = subparsers.add_parser("approve", help="审批操作")
        p_approve.add_argument("--application-id", type=int, required=True, help="申请ID")
        p_approve.add_argument("--role", required=True, help="审批角色")
        p_approve.add_argument("--action", required=True, choices=["approve", "reject"], help="审批动作")
        p_approve.add_argument("--comment", help="审批意见")

        p_sr = subparsers.add_parser("sensitive-review", help="敏感词复核(放行/拒绝)")
        p_sr.add_argument("--list", action="store_true", help="列出敏感词拦截申请")
        p_sr.add_argument("--application-id", type=int, help="申请ID")
        p_sr.add_argument("--decision", choices=["release", "reject"], help="决策: release(放行)/reject(拒绝)")
        p_sr.add_argument("--reviewer-role", default="legal_review", help="复核人角色")
        p_sr.add_argument("--reviewer-name", default="管理员", help="复核人姓名")
        p_sr.add_argument("--comment", help="复核理由")

        p_remind = subparsers.add_parser("remind", help="审批催办")
        p_remind.add_argument("--list", action="store_true", help="列出超时待催办申请")
        p_remind.add_argument("--application-id", type=int, help="申请ID")
        p_remind.add_argument("--operator", help="操作人姓名")

        p_transfer = subparsers.add_parser("transfer", help="审批转交")
        p_transfer.add_argument("--application-id", type=int, required=True, help="申请ID")
        p_transfer.add_argument("--from-role", required=True, help="原审批角色")
        p_transfer.add_argument("--to-role", required=True, help="目标审批角色(同角色或上级)")
        p_transfer.add_argument("--operator-role", required=True, help="操作人角色(权限校验)")
        p_transfer.add_argument("--operator", required=True, help="操作人姓名")
        p_transfer.add_argument("--reason", help="转交理由")

        p_qrcode = subparsers.add_parser("qrcode", help="生成二维码")
        p_qrcode.add_argument("--application-id", type=int, required=True, help="申请ID")

        p_verify = subparsers.add_parser("verify", help="扫码核验盖章")
        p_verify.add_argument("--token", required=True, help="核验令牌")
        p_verify.add_argument("--verifier", required=True, help="核验人姓名")
        p_verify.add_argument("--photo", required=True, help="盖章照片路径(必填)")
        p_verify.add_argument("--notes", help="备注")

        p_expire = subparsers.add_parser("expire-check", help="检查过期申请")

        p_report = subparsers.add_parser("report", help="生成统计报告")
        p_report.add_argument("--date", help="统计日期 (YYYY-MM-DD)")

        p_query = subparsers.add_parser("query", help="查询历史记录")
        p_query.add_argument("--title", help="文件标题关键词")
        p_query.add_argument("--seal-type", choices=list(SEAL_TYPES.keys()), help="用印类型")
        p_query.add_argument("--start-date", help="开始日期")
        p_query.add_argument("--end-date", help="结束日期")
        p_query.add_argument("--status", help="状态过滤")
        p_query.add_argument("--dept-id", type=int, help="部门ID")
        p_query.add_argument("--page", type=int, help="页码")

        p_export = subparsers.add_parser("export", help="批量导出记录")
        p_export.add_argument("--output", help="输出文件路径")
        p_export.add_argument("--title", help="文件标题关键词")
        p_export.add_argument("--seal-type", choices=list(SEAL_TYPES.keys()), help="用印类型")
        p_export.add_argument("--start-date", help="开始日期")
        p_export.add_argument("--end-date", help="结束日期")
        p_export.add_argument("--status", help="状态过滤")
        p_export.add_argument("--dept-id", type=int, help="部门ID")

        p_detail = subparsers.add_parser("detail", help="查看申请详情")
        p_detail.add_argument("--application-id", type=int, required=True, help="申请ID")

        p_alerts = subparsers.add_parser("alerts", help="预警台账管理")
        p_alerts.add_argument("--check-abnormal", action="store_true", help="检测异常模式")
        p_alerts.add_argument("--only-unsent", action="store_true", help="仅显示未发送预警")
        p_alerts.add_argument("--type", help="按预警类型过滤")
        p_alerts.add_argument("--channel", help="按渠道过滤(default/risk_control/finance/approval/admin)")
        p_alerts.add_argument("--send", action="store_true", help="标记所有未发送预警为已发送")
        p_alerts.add_argument("--retry-id", type=int, help="重试指定预警ID的推送(按原渠道)")
        p_alerts.add_argument("--retry-all", action="store_true", help="重试所有未发送预警")
        p_alerts.add_argument("--limit", type=int, help="显示条数(默认50)")

        p_audit = subparsers.add_parser("audit", help="审计追踪(完整操作时间线)")
        p_audit.add_argument("--application-id", type=int, help="按申请ID过滤")
        p_audit.add_argument("--application-no", help="按申请号过滤(例如 SEAL20260610XXXXXX)")
        p_audit.add_argument("--operator", help="按操作人姓名过滤")
        p_audit.add_argument("--action", help="按动作类型过滤(submit/approve/reject/remind/transfer/sensitive_release/verify/expired等)")
        p_audit.add_argument("--start-time", help="开始时间 (YYYY-MM-DD HH:MM:SS)")
        p_audit.add_argument("--end-time", help="结束时间 (YYYY-MM-DD HH:MM:SS)")
        p_audit.add_argument("--limit", type=int, help="显示条数(默认50)")
        p_audit.add_argument("--export-csv", action="store_true", help="导出为CSV文件(带SHA-256哈希)")
        p_audit.add_argument("--export-package", action="store_true", help="导出完整审计留痕包(CSV+说明文件+哈希)")

        p_health = subparsers.add_parser("health", help="系统运维健康状态")
        p_health.add_argument("--detail", choices=["all", "review", "timeout", "alerts", "qrcode", "none"],
                              default="none", help="显示明细类别")
        p_health.add_argument("--summary", choices=["all", "dept", "type", "status", "none"],
                              default="all", help="显示汇总类别")

        p_ch = subparsers.add_parser("channel-config", help="预警渠道与绑定配置")
        p_ch.add_argument("action", choices=["list", "set-webhook", "enable", "disable",
                                              "bind", "reset-channel", "reset-binding"],
                          help="操作动作")
        p_ch.add_argument("--channel", help="渠道名(default/risk_control/finance/approval/admin)")
        p_ch.add_argument("--webhook-url", help="Webhook地址(set-webhook 时必填)")
        p_ch.add_argument("--alert-type", help="预警类型(bind/reset-binding 时必填)")

        subparsers.add_parser("demo", help="运行完整流程演示")

        p_scheduler = subparsers.add_parser("scheduler", help="启动后台调度器")
        p_scheduler.add_argument("--interval", type=int, default=300, help="检查间隔(秒)")

        args = parser.parse_args()

        if not args.command:
            parser.print_help()
            return

        command_map = {
            "init": self.cmd_init,
            "list-employees": self.cmd_list_employees,
            "submit": self.cmd_submit,
            "pending": self.cmd_pending,
            "approve": self.cmd_approve,
            "sensitive-review": self.cmd_sensitive_review,
            "remind": self.cmd_remind,
            "transfer": self.cmd_transfer,
            "qrcode": self.cmd_qrcode,
            "verify": self.cmd_verify,
            "expire-check": self.cmd_expire_check,
            "report": self.cmd_report,
            "query": self.cmd_query,
            "export": self.cmd_export,
            "detail": self.cmd_detail,
            "alerts": self.cmd_alerts,
            "audit": self.cmd_audit,
            "health": self.cmd_health,
            "channel-config": self.cmd_channel_config,
            "demo": self.cmd_demo,
            "scheduler": self.cmd_scheduler,
        }

        handler = command_map.get(args.command)
        if handler:
            handler(args)
        else:
            parser.print_help()


if __name__ == "__main__":
    cli = SealManagerCLI()
    cli.run()
