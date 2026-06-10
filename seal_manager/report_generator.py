import os
from datetime import datetime
from database import get_connection
from config import REPORT_DIR, SEAL_TYPES


class ReportGenerator:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def compute_daily_statistics(self, target_date=None):
        if target_date is None:
            target_date = datetime.now().strftime("%Y-%m-%d")

        departments = self.conn.execute("SELECT * FROM departments").fetchall()

        stats = []
        for dept in departments:
            for seal_type in SEAL_TYPES:
                total = self.conn.execute(
                    """SELECT COUNT(*) as cnt FROM seal_applications sa
                    JOIN employees e ON sa.applicant_id = e.id
                    WHERE e.department_id = ? AND sa.seal_type = ?
                    AND date(sa.created_at) = ?""",
                    (dept["id"], seal_type, target_date),
                ).fetchone()["cnt"]

                approved = self.conn.execute(
                    """SELECT COUNT(*) as cnt FROM seal_applications sa
                    JOIN employees e ON sa.applicant_id = e.id
                    WHERE e.department_id = ? AND sa.seal_type = ? AND sa.status IN ('approved','verified')
                    AND date(sa.created_at) = ?""",
                    (dept["id"], seal_type, target_date),
                ).fetchone()["cnt"]

                rejected = self.conn.execute(
                    """SELECT COUNT(*) as cnt FROM seal_applications sa
                    JOIN employees e ON sa.applicant_id = e.id
                    WHERE e.department_id = ? AND sa.seal_type = ? AND sa.status = 'rejected'
                    AND date(sa.created_at) = ?""",
                    (dept["id"], seal_type, target_date),
                ).fetchone()["cnt"]

                expired = self.conn.execute(
                    """SELECT COUNT(*) as cnt FROM seal_applications sa
                    JOIN employees e ON sa.applicant_id = e.id
                    WHERE e.department_id = ? AND sa.seal_type = ? AND sa.status = 'expired'
                    AND date(sa.created_at) = ?""",
                    (dept["id"], seal_type, target_date),
                ).fetchone()["cnt"]

                avg_hours = self.conn.execute(
                    """SELECT AVG(
                        (julianday(sa.approved_at) - julianday(sa.created_at)) * 24
                    ) as avg_h FROM seal_applications sa
                    JOIN employees e ON sa.applicant_id = e.id
                    WHERE e.department_id = ? AND sa.seal_type = ? AND sa.approved_at IS NOT NULL
                    AND date(sa.created_at) = ?""",
                    (dept["id"], seal_type, target_date),
                ).fetchone()["avg_h"]

                expire_rate = (expired / total * 100) if total > 0 else 0

                stat = {
                    "department_id": dept["id"],
                    "department_name": dept["name"],
                    "seal_type": seal_type,
                    "seal_type_name": SEAL_TYPES[seal_type],
                    "target_date": target_date,
                    "total_count": total,
                    "approved_count": approved,
                    "rejected_count": rejected,
                    "expired_count": expired,
                    "avg_approval_hours": round(avg_hours or 0, 2),
                    "expire_rate": round(expire_rate, 2),
                }
                stats.append(stat)

                now = datetime.now()
                self.conn.execute(
                    """INSERT OR REPLACE INTO monthly_statistics
                    (department_id, seal_type, year, month, total_count, approved_count,
                     rejected_count, expired_count, avg_approval_hours, expire_rate)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (dept["id"], seal_type, now.year, now.month,
                     total, approved, rejected, expired,
                     round(avg_hours or 0, 2), round(expire_rate, 2)),
                )

        self.conn.commit()
        return stats

    def generate_pdf_report(self, target_date=None):
        if target_date is None:
            target_date = datetime.now().strftime("%Y-%m-%d")

        stats = self.compute_daily_statistics(target_date)

        trend_data = self._get_trend_data(days=7, end_date=target_date)

        os.makedirs(REPORT_DIR, exist_ok=True)
        report_filename = f"seal_report_{target_date.replace('-','')}.pdf"
        report_path = os.path.join(REPORT_DIR, report_filename)

        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.units import mm
            from reportlab.lib import colors
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
        except ImportError:
            return self._generate_text_report(stats, trend_data, target_date, report_path)

        chart_path = self._generate_trend_chart(trend_data, target_date)

        doc = SimpleDocTemplate(report_path, pagesize=A4,
                                topMargin=20 * mm, bottomMargin=20 * mm,
                                leftMargin=15 * mm, rightMargin=15 * mm)

        styles = getSampleStyleSheet()
        elements = []

        try:
            font_paths = [
                "/System/Library/Fonts/PingFang.ttc",
                "/System/Library/Fonts/STHeiti Light.ttc",
                "/Library/Fonts/Arial Unicode.ttf",
            ]
            font_registered = False
            for fp in font_paths:
                if os.path.exists(fp):
                    try:
                        pdfmetrics.registerFont(TTFont("ChineseFont", fp))
                        styles["Title"].fontName = "ChineseFont"
                        styles["Normal"].fontName = "ChineseFont"
                        font_registered = True
                        break
                    except Exception:
                        continue

            if not font_registered:
                pass
        except Exception:
            pass

        elements.append(Paragraph(f"印章使用统计日报 - {target_date}", styles["Title"]))
        elements.append(Spacer(1, 10 * mm))

        table_data = [["部门", "用印类型", "申请数", "通过数", "拒绝数", "作废数", "作废率(%)", "平均审批(小时)"]]
        for s in stats:
            if s["total_count"] > 0:
                table_data.append([
                    s["department_name"], s["seal_type_name"],
                    str(s["total_count"]), str(s["approved_count"]),
                    str(s["rejected_count"]), str(s["expired_count"]),
                    str(s["expire_rate"]), str(s["avg_approval_hours"]),
                ])

        table = Table(table_data)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
            ("ALIGN", (0, 0), (-1, -1), "CENTER"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
            ("BACKGROUND", (0, 1), (-1, -1), colors.beige),
            ("GRID", (0, 0), (-1, -1), 1, colors.black),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 10 * mm))

        if chart_path and os.path.exists(chart_path):
            elements.append(Paragraph("近7日用印趋势", styles["Heading2"]))
            elements.append(Image(chart_path, width=160 * mm, height=80 * mm))

        doc.build(elements)
        return report_path

    def _generate_text_report(self, stats, trend_data, target_date, report_path):
        lines = []
        lines.append(f"{'='*60}")
        lines.append(f"  印章使用统计日报 - {target_date}")
        lines.append(f"{'='*60}")
        lines.append("")
        lines.append(f"{'部门':<10}{'用印类型':<10}{'申请数':<8}{'通过数':<8}{'拒绝数':<8}{'作废数':<8}{'作废率%':<10}{'平均审批(h)':<12}")
        lines.append("-" * 74)

        for s in stats:
            if s["total_count"] > 0:
                lines.append(
                    f"{s['department_name']:<10}{s['seal_type_name']:<10}"
                    f"{s['total_count']:<8}{s['approved_count']:<8}"
                    f"{s['rejected_count']:<8}{s['expired_count']:<8}"
                    f"{s['expire_rate']:<10}{s['avg_approval_hours']:<12}"
                )

        lines.append("")
        lines.append(f"{'='*60}")
        lines.append("近7日用印趋势:")
        lines.append("-" * 40)
        for day in trend_data:
            lines.append(f"  {day['date']}: 申请{day['total']} 通过{day['approved']} 作废{day['expired']}")

        with open(report_path.replace(".pdf", ".txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        return report_path.replace(".pdf", ".txt")

    def _get_trend_data(self, days=7, end_date=None):
        if end_date is None:
            end_date = datetime.now().strftime("%Y-%m-%d")

        trend = []
        for i in range(days - 1, -1, -1):
            from datetime import timedelta
            d = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=i)).strftime("%Y-%m-%d")

            total = self.conn.execute(
                "SELECT COUNT(*) as cnt FROM seal_applications WHERE date(created_at) = ?", (d,)
            ).fetchone()["cnt"]

            approved = self.conn.execute(
                "SELECT COUNT(*) as cnt FROM seal_applications WHERE date(created_at) = ? AND status IN ('approved','verified')", (d,)
            ).fetchone()["cnt"]

            expired = self.conn.execute(
                "SELECT COUNT(*) as cnt FROM seal_applications WHERE date(created_at) = ? AND status = 'expired'", (d,)
            ).fetchone()["cnt"]

            trend.append({"date": d, "total": total, "approved": approved, "expired": expired})

        return trend

    def _generate_trend_chart(self, trend_data, target_date):
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            return None

        try:
            plt.rcParams["font.sans-serif"] = ["PingFang SC", "Heiti SC", "SimHei", "Arial Unicode MS"]
            plt.rcParams["axes.unicode_minus"] = False
        except Exception:
            pass

        dates = [t["date"][5:] for t in trend_data]
        totals = [t["total"] for t in trend_data]
        approved = [t["approved"] for t in trend_data]
        expired = [t["expired"] for t in trend_data]

        fig, ax = plt.subplots(figsize=(10, 4))
        ax.plot(dates, totals, "b-o", label="申请数", linewidth=2)
        ax.plot(dates, approved, "g-s", label="通过数", linewidth=2)
        ax.plot(dates, expired, "r-^", label="作废数", linewidth=2)
        ax.set_xlabel("日期")
        ax.set_ylabel("数量")
        ax.set_title(f"近7日用印趋势 (截至{target_date})")
        ax.legend()
        ax.grid(True, alpha=0.3)

        chart_path = os.path.join(REPORT_DIR, f"trend_{target_date.replace('-','')}.png")
        fig.savefig(chart_path, dpi=150, bbox_inches="tight")
        plt.close(fig)

        return chart_path
