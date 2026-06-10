from database import get_connection
from config import (
    ALERT_CHANNEL_WEBHOOKS, ALERT_TYPE_TO_CHANNEL,
    ALERT_CHANNEL_ENABLED, ALERT_CHANNEL_DEFAULT,
)


DEFAULT_CHANNELS = ["default", "risk_control", "finance", "approval", "admin"]


class AlertChannelManager:
    def __init__(self):
        self.conn = get_connection()

    def close(self):
        self.conn.close()

    def list_channels(self):
        rows = self.conn.execute("SELECT * FROM alert_channels ORDER BY channel").fetchall()
        db_channels = {r["channel"]: dict(r) for r in rows}

        result = []
        all_channels = set(DEFAULT_CHANNELS) | set(db_channels.keys())
        for ch in sorted(all_channels):
            db = db_channels.get(ch, {})
            result.append({
                "channel": ch,
                "webhook_url": db.get("webhook_url") or ALERT_CHANNEL_WEBHOOKS.get(ch, ""),
                "enabled": bool(db.get("enabled", ALERT_CHANNEL_ENABLED.get(ch, True))),
                "source": "db" if ch in db_channels else (
                    "env" if ALERT_CHANNEL_WEBHOOKS.get(ch) else "default"
                ),
                "updated_at": db.get("updated_at", "-"),
            })
        return result

    def list_bindings(self):
        rows = self.conn.execute(
            "SELECT * FROM alert_type_bindings ORDER BY alert_type"
        ).fetchall()
        db_bindings = {r["alert_type"]: dict(r) for r in rows}

        all_types = set(ALERT_TYPE_TO_CHANNEL.keys()) | set(db_bindings.keys())
        result = []
        for at in sorted(all_types):
            db = db_bindings.get(at, {})
            result.append({
                "alert_type": at,
                "channel": db.get("channel") or ALERT_TYPE_TO_CHANNEL.get(at, ALERT_CHANNEL_DEFAULT),
                "source": "db" if at in db_bindings else "config",
                "updated_at": db.get("updated_at", "-"),
            })
        return result

    def set_channel_webhook(self, channel, webhook_url):
        if channel not in DEFAULT_CHANNELS and not channel.startswith("custom_"):
            return False, f"渠道名无效，允许: {', '.join(DEFAULT_CHANNELS)} 或以 custom_ 开头"

        self.conn.execute(
            """INSERT INTO alert_channels (channel, webhook_url, enabled, updated_at)
               VALUES (?, ?, 1, datetime('now','localtime'))
               ON CONFLICT(channel) DO UPDATE SET
                   webhook_url = excluded.webhook_url,
                   updated_at = datetime('now','localtime')""",
            (channel, webhook_url),
        )
        self.conn.commit()
        return True, f"已设置渠道 {channel} 的 webhook 地址"

    def set_channel_enabled(self, channel, enabled):
        row = self.conn.execute(
            "SELECT channel FROM alert_channels WHERE channel = ?", (channel,)
        ).fetchone()
        if not row:
            self.conn.execute(
                """INSERT INTO alert_channels (channel, webhook_url, enabled, updated_at)
                   VALUES (?, '', ?, datetime('now','localtime'))""",
                (channel, 1 if enabled else 0),
            )
        else:
            self.conn.execute(
                """UPDATE alert_channels SET enabled = ?, updated_at = datetime('now','localtime')
                   WHERE channel = ?""",
                (1 if enabled else 0, channel),
            )
        self.conn.commit()
        status = "开启" if enabled else "关闭"
        return True, f"渠道 {channel} 已{status}"

    def set_alert_binding(self, alert_type, channel):
        self.conn.execute(
            """INSERT INTO alert_type_bindings (alert_type, channel, updated_at)
               VALUES (?, ?, datetime('now','localtime'))
               ON CONFLICT(alert_type) DO UPDATE SET
                   channel = excluded.channel,
                   updated_at = datetime('now','localtime')""",
            (alert_type, channel),
        )
        self.conn.commit()
        return True, f"预警类型 {alert_type} 已绑定到渠道 {channel}"

    def reset_channel(self, channel):
        self.conn.execute("DELETE FROM alert_channels WHERE channel = ?", (channel,))
        self.conn.commit()
        return True, f"渠道 {channel} 已重置为环境变量/默认配置"

    def reset_binding(self, alert_type):
        self.conn.execute("DELETE FROM alert_type_bindings WHERE alert_type = ?", (alert_type,))
        self.conn.commit()
        return True, f"预警类型 {alert_type} 的渠道绑定已重置"
