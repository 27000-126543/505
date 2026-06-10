import os
import json
import hashlib
from datetime import datetime
from database import get_connection
from config import QRCODE_DIR, PHOTO_DIR, SEAL_TYPES
from logger_alert import LoggerAlert


class QRCodeManager:
    def __init__(self):
        self.conn = get_connection()
        self.logger_alert = LoggerAlert()

    def close(self):
        self.logger_alert.close()
        self.conn.close()

    def generate_qrcode(self, application_id):
        app = self.conn.execute(
            "SELECT * FROM seal_applications WHERE id = ?", (application_id,)
        ).fetchone()

        if not app:
            return None, "申请不存在"

        if app["status"] != "approved":
            return None, f"申请状态为 {app['status']}，无法生成二维码"

        token_data = f"{app['application_no']}|{app['seal_type']}|{app['approved_at']}|{os.urandom(8).hex()}"
        verify_token = hashlib.sha256(token_data.encode()).hexdigest()[:16]

        qr_data = {
            "application_no": app["application_no"],
            "seal_type": app["seal_type"],
            "seal_type_name": SEAL_TYPES.get(app["seal_type"], ""),
            "document_title": app["document_title"],
            "approved_at": app["approved_at"],
            "verify_token": verify_token,
            "applicant_id": app["applicant_id"],
        }

        qr_content = json.dumps(qr_data, ensure_ascii=False)

        qr_path = os.path.join(QRCODE_DIR, f"{app['application_no']}.json")
        os.makedirs(QRCODE_DIR, exist_ok=True)
        with open(qr_path, "w", encoding="utf-8") as f:
            f.write(qr_content)

        self.conn.execute(
            "UPDATE seal_applications SET qrcode_path = ? WHERE id = ?",
            (qr_path, application_id),
        )
        self.conn.commit()

        try:
            import qrcode as qrcode_lib
            img = qrcode_lib.make(qr_content)
            img_path = os.path.join(QRCODE_DIR, f"{app['application_no']}.png")
            img.save(img_path)
        except ImportError:
            img_path = None

        return {
            "application_no": app["application_no"],
            "qr_data_path": qr_path,
            "qr_image_path": img_path,
            "verify_token": verify_token,
        }, None

    def verify_and_seal(self, verify_token, verifier_name, photo_path=None, notes=None):
        if not photo_path or not os.path.exists(photo_path):
            return False, "核验盖章必须提供有效的盖章照片文件路径，未提供或路径无效，核验拒绝"

        qr_files = [f for f in os.listdir(QRCODE_DIR) if f.endswith(".json")]

        matched_app = None
        for qr_file in qr_files:
            qr_path = os.path.join(QRCODE_DIR, qr_file)
            with open(qr_path, "r", encoding="utf-8") as f:
                qr_data = json.load(f)
            if qr_data.get("verify_token") == verify_token:
                matched_app = qr_data
                break

        if not matched_app:
            return False, "二维码验证失败，无效的核验令牌"

        app = self.conn.execute(
            "SELECT * FROM seal_applications WHERE application_no = ?",
            (matched_app["application_no"],),
        ).fetchone()

        if not app:
            return False, "对应的申请记录不存在"

        if app["status"] == "verified":
            return False, "该申请已核验盖章，请勿重复操作"

        if app["status"] == "expired":
            return False, "该申请已过期作废，无法盖章"

        if app["status"] != "approved":
            return False, f"申请状态为 {app['status']}，无法核验"

        app_photo_dir = os.path.join(PHOTO_DIR, matched_app["application_no"])
        os.makedirs(app_photo_dir, exist_ok=True)
        dest = os.path.join(app_photo_dir, f"seal_photo_{datetime.now().strftime('%Y%m%d%H%M%S')}.jpg")
        import shutil
        shutil.copy2(photo_path, dest)
        saved_photo = dest

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.conn.execute(
            """INSERT INTO seal_verifications (application_id, verifier_name, photo_path, notes)
            VALUES (?, ?, ?, ?)""",
            (app["id"], verifier_name, saved_photo, notes),
        )
        self.conn.execute(
            "UPDATE seal_applications SET status = 'verified', verified_at = ? WHERE id = ?",
            (now, app["id"]),
        )
        self.conn.commit()

        self.logger_alert.log_operation(None, "verify_seal", "seal_application", app["id"],
                            f"线下核验盖章: 核验人 {verifier_name}, 申请号 {matched_app['application_no']}, 照片 {saved_photo}")

        return True, f"核验成功，盖章已完成。申请号: {matched_app['application_no']}, 照片已保存: {saved_photo}"

    def get_application_qrcode(self, application_id):
        app = self.conn.execute(
            "SELECT * FROM seal_applications WHERE id = ?", (application_id,)
        ).fetchone()

        if not app or not app["qrcode_path"]:
            return None

        with open(app["qrcode_path"], "r", encoding="utf-8") as f:
            return json.load(f)
