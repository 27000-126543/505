import os
import json
import logging
from datetime import datetime
from database import get_connection
from config import (
    LOG_DIR, ALERT_WEBHOOK_URL,
    ALERT_CHANNEL_WEBHOOKS, ALERT_TYPE_TO_CHANNEL,
    ALERT_CHANNEL_DEFAULT, ALERT_CHANNEL_ENABLED,
)


logger = logging.getLogger("seal_manager")
logger.setLevel(logging.DEBUG)

os.makedirs(LOG_DIR, exist_ok=True)

file_handler = logging.FileHandler(
    os.path.join(LOG_DIR, f"seal_manager_{datetime.now().strftime('%Y%m%d')}.log"),
    encoding="utf-8",
)
file_handler.setLevel(logging.DEBUG)
file_handler.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
))
logger.addHandler(file_handler)

console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
console_handler.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S"
))
logger.addHandler(console_handler)


def get_channel_for_alert_type(alert_type):
    try:
        from database import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT channel FROM alert_type_bindings WHERE alert_type = ?",
            (alert_type,),
        ).fetchone()
        conn.close()
        if row and row["channel"]:
            return row["channel"]
    except Exception:
        pass
    return ALERT_TYPE_TO_CHANNEL.get(alert_type, ALERT_CHANNEL_DEFAULT)


def get_webhook_for_channel(channel):
    try:
        from database import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT webhook_url FROM alert_channels WHERE channel = ?",
            (channel,),
        ).fetchone()
        conn.close()
        if row and row["webhook_url"]:
            return row["webhook_url"]
    except Exception:
        pass
    return ALERT_CHANNEL_WEBHOOKS.get(channel, ALERT_WEBHOOK_URL)


def is_channel_enabled(channel):
    try:
        from database import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT enabled FROM alert_channels WHERE channel = ?",
            (channel,),
        ).fetchone()
        conn.close()
        if row is not None:
            return bool(row["enabled"])
    except Exception:
        pass
    return ALERT_CHANNEL_ENABLED.get(channel, True)


class LoggerAlert:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def log_operation(self, operator_id, action, target_type, target_id, detail, ip_address=None):
        self.conn.execute(
            "INSERT INTO operation_logs (operator_id, action, target_type, target_id, detail, ip_address) VALUES (?, ?, ?, ?, ?, ?)",
            (operator_id, action, target_type, target_id, detail, ip_address),
        )
        self.conn.commit()
        logger.info(f"[OPERATION] {action} | {target_type}:{target_id} | {detail}")

    def send_alert(self, alert_type, severity, message, application_id=None):
        channel = get_channel_for_alert_type(alert_type)

        self.conn.execute(
            "INSERT INTO alert_records (alert_type, severity, message, application_id, channel) VALUES (?, ?, ?, ?, ?)",
            (alert_type, severity, message, application_id, channel),
        )
        self.conn.commit()
        new_id = self.conn.execute("SELECT last_insert_rowid() as id").fetchone()["id"]

        log_level = logging.WARNING if severity == "warning" else logging.CRITICAL
        logger.log(log_level, f"[ALERT-{severity.upper()}] {alert_type} [{channel}] | {message}")

        sent, reason = self._push_to_webhook(channel, alert_type, severity, message)

        if sent:
            self.conn.execute(
                "UPDATE alert_records SET is_sent = 1, sent_at = datetime('now','localtime'), fail_reason = NULL WHERE id = ?",
                (new_id,),
            )
        else:
            self.conn.execute(
                "UPDATE alert_records SET fail_reason = ?, is_sent = 0 WHERE id = ?",
                (reason or "未知失败原因", new_id),
            )
        self.conn.commit()

        return sent

    def _push_to_webhook(self, channel, alert_type, severity, message):
        if not is_channel_enabled(channel):
            reason = f"渠道 {channel} 已关闭，跳过推送"
            logger.info(f"[WEBHOOK] {reason}: {message}")
            return False, reason

        webhook_url = get_webhook_for_channel(channel)
        if not webhook_url:
            reason = f"未配置 {channel} 渠道的 webhook 地址"
            logger.info(f"[WEBHOOK] {reason}，跳过推送: {message}")
            return False, reason

        payload = {
            "alert_type": alert_type,
            "severity": severity,
            "message": message,
            "channel": channel,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

        try:
            import urllib.request
            import urllib.error
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    logger.info(f"[WEBHOOK] 预警推送成功 [{channel}]: {message}")
                    return True, None
                else:
                    reason = f"HTTP {resp.status}"
                    logger.warning(f"[WEBHOOK] 预警推送失败 [{channel}] {reason}: {message}")
                    return False, reason
        except urllib.error.HTTPError as e:
            reason = f"HTTPError {e.code}: {e.reason}"
            logger.error(f"[WEBHOOK] 预警推送异常 [{channel}]: {reason}")
            return False, reason
        except urllib.error.URLError as e:
            reason = f"URLError: {e.reason}"
            logger.error(f"[WEBHOOK] 预警推送异常 [{channel}]: {reason}")
            return False, reason
        except Exception as e:
            reason = f"{type(e).__name__}: {e}"
            logger.error(f"[WEBHOOK] 预警推送异常 [{channel}]: {reason}")
            return False, reason

    def list_alerts(self, limit=50, only_unsent=False, alert_type=None, channel=None):
        conditions = []
        params = []
        if only_unsent:
            conditions.append("is_sent = 0")
        if alert_type:
            conditions.append("alert_type = ?")
            params.append(alert_type)
        if channel:
            conditions.append("channel = ?")
            params.append(channel)
        where = " AND ".join(conditions) if conditions else "1=1"
        params.append(limit)

        sql = f"""SELECT ar.*, sa.application_no
                  FROM alert_records ar
                  LEFT JOIN seal_applications sa ON ar.application_id = sa.id
                  WHERE {where}
                  ORDER BY ar.created_at DESC LIMIT ?"""
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def retry_send(self, alert_id):
        row = self.conn.execute(
            "SELECT * FROM alert_records WHERE id = ?", (alert_id,)
        ).fetchone()
        if not row:
            return False, f"预警ID {alert_id} 不存在"

        channel = row["channel"] or "default"
        sent, reason = self._push_to_webhook(
            channel, row["alert_type"], row["severity"], row["message"],
        )
        if sent:
            self.conn.execute(
                "UPDATE alert_records SET is_sent = 1, sent_at = datetime('now','localtime'), fail_reason = NULL WHERE id = ?",
                (alert_id,),
            )
            self.conn.commit()
            return True, f"推送成功 [{channel}]"
        else:
            self.conn.execute(
                "UPDATE alert_records SET fail_reason = ?, is_sent = 0 WHERE id = ?",
                (reason or "未知失败", alert_id),
            )
            self.conn.commit()
            return False, f"推送失败 [{channel}]: {reason}"

    def retry_all_unsent(self):
        unsent = self.conn.execute(
            "SELECT id FROM alert_records WHERE is_sent = 0"
        ).fetchall()
        total = len(unsent)
        success = 0
        for row in unsent:
            ok, _ = self.retry_send(row["id"])
            if ok:
                success += 1
        return success, total

    def get_unsent_alerts(self):
        rows = self.conn.execute(
            "SELECT * FROM alert_records WHERE is_sent = 0 ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_alerts_sent(self, alert_ids):
        if not alert_ids:
            return
        placeholders = ",".join(["?"] * len(alert_ids))
        self.conn.execute(
            f"UPDATE alert_records SET is_sent = 1, sent_at = datetime('now','localtime') WHERE id IN ({placeholders})",
            alert_ids,
        )
        self.conn.commit()

    def check_abnormal_patterns(self):
        alerts = []

        now = datetime.now()
        recent_count = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM seal_applications WHERE date(created_at) = date('now','localtime')"
        ).fetchone()["cnt"]

        if recent_count > 100:
            msg = f"今日用印申请量异常: {recent_count}次，超过100次阈值"
            alerts.append(("abnormal_volume", "critical", msg))

        expired_today = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM seal_applications WHERE status = 'expired' AND date(expired_at) = date('now','localtime')"
        ).fetchone()["cnt"]

        if expired_today > 10:
            msg = f"今日作废量异常: {expired_today}次，超过10次阈值"
            alerts.append(("abnormal_expire", "warning", msg))

        for alert_type, severity, message in alerts:
            self.send_alert(alert_type, severity, message)

        return alerts

    def get_operation_logs(self, target_type=None, target_id=None, limit=100):
        conditions = []
        params = []

        if target_type:
            conditions.append("target_type = ?")
            params.append(target_type)

        if target_id:
            conditions.append("target_id = ?")
            params.append(target_id)

        where = " AND ".join(conditions) if conditions else "1=1"

        rows = self.conn.execute(
            f"SELECT * FROM operation_logs WHERE {where} ORDER BY created_at DESC LIMIT ?",
            params + [limit],
        ).fetchall()
        return [dict(r) for r in rows]
