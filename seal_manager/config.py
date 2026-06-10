import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
QRCODE_DIR = os.path.join(BASE_DIR, "qrcodes")
REPORT_DIR = os.path.join(BASE_DIR, "reports")
LOG_DIR = os.path.join(BASE_DIR, "logs")
PHOTO_DIR = os.path.join(BASE_DIR, "photos")
DB_PATH = os.path.join(BASE_DIR, "seal_manager.db")

ALLOWED_FILE_TYPES = [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".png", ".jpg", ".jpeg"]
MAX_FILE_SIZE_MB = 50

SENSITIVE_WORDS = [
    "贿赂", "回扣", "挪用", "私分", "侵占", "洗钱",
    "非法", "违规", "欺诈", "伪造", "变造",
]

SEAL_TYPES = {
    "contract": "合同章",
    "official": "公章",
    "finance": "财务章",
}

APPROVAL_FLOWS = {
    "contract": ["department_manager", "legal_review"],
    "official": ["department_manager", "legal_review", "general_manager"],
    "finance": ["department_manager", "finance_review", "cfo"],
}

MONTHLY_QUOTA = {
    "contract": 50,
    "official": 30,
    "finance": 20,
}

BUDGET_LIMITS = {
    "contract": 100000,
    "official": 500000,
    "finance": 200000,
}

EXTRA_APPROVAL_TRIGGERS = {
    "over_quota": "general_manager",
    "over_budget": "ceo",
}

EXPIRE_HOURS = 24

DAILY_REPORT_TIME = os.environ.get("SEAL_DAILY_REPORT_TIME", "18:00")

ALERT_WEBHOOK_URL = os.environ.get("SEAL_ALERT_WEBHOOK_URL", "")

ALERT_CHANNEL_DEFAULT = "default"

ALERT_CHANNEL_WEBHOOKS = {
    "default": ALERT_WEBHOOK_URL,
    "risk_control": os.environ.get("SEAL_RISK_CONTROL_WEBHOOK", ""),
    "finance": os.environ.get("SEAL_FINANCE_WEBHOOK", ""),
    "approval": os.environ.get("SEAL_APPROVAL_WEBHOOK", ""),
    "admin": os.environ.get("SEAL_ADMIN_WEBHOOK", ""),
}

ALERT_TYPE_TO_CHANNEL = {
    "sensitive_hit": "risk_control",
    "over_quota": "finance",
    "over_budget": "finance",
    "approval_remind": "approval",
    "abnormal_volume": "admin",
    "abnormal_expire": "admin",
    "seal_expired": "admin",
}

ALERT_CHANNEL_ENABLED = {
    "default": True,
    "risk_control": True,
    "finance": True,
    "approval": True,
    "admin": True,
}

PENDING_REMIND_HOURS = int(os.environ.get("SEAL_PENDING_REMIND_HOURS", "8"))

ROLE_HIERARCHY = [
    "staff",
    "manager",
    "department_manager",
    "finance_review",
    "legal_review",
    "general_manager",
    "cfo",
    "ceo",
]

SENSITIVE_WORD_REVIEW_ROLE = "legal_review"

ADMIN_ROLES = ["ceo", "cfo", "general_manager"]
