import os
from datetime import timedelta
import certifi
from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', '8f4b2e9c7a1d6f3e0b8a5c2d9e7f4a1b6c3d8e0f2a5b7c9d1e3f6a8b0c2d4e6f')

    # TiDB Cloud / MySQL Connection Settings
    DB_USER = os.environ.get('DB_USER', '4KXZU4Bpb3zUkvX.root')
    DB_PASSWORD = os.environ.get('DB_PASSWORD', 'oHBxspJQkIb8lSIc')
    DB_HOST = os.environ.get('DB_HOST', 'gateway01.ap-northeast-1.prod.aws.tidbcloud.com')
    DB_PORT = os.environ.get('DB_PORT', '4000')
    DB_NAME = os.environ.get('DB_NAME', 'janakinfra_company')

    SQLALCHEMY_DATABASE_URI = (
        f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Connection pooling & SSL/TLS for TiDB Cloud
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
        "pool_recycle": 280,
        "pool_size": 5,
        "max_overflow": 10,
        "connect_args": {
            "ssl": {
                "ca": certifi.where(),
            }
        },
    }

    # Session & Cookie Security
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    # Set True in production over HTTPS
    SESSION_COOKIE_SECURE = os.environ.get('FLASK_ENV') == 'production'

    # File Uploads
    UPLOAD_FOLDER = os.path.join(os.path.abspath(os.path.dirname(__file__)), 'static', 'uploads')
    MAX_CONTENT_LENGTH = 4 * 1024 * 1024  # 4 MB max upload
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}

    # Gmail SMTP
    MAIL_SERVER = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT = int(os.environ.get('MAIL_PORT', 587))
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS', 'True').lower() == 'true'
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER', MAIL_USERNAME)
