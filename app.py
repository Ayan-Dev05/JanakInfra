import os
from flask import Flask
from flask_login import LoginManager
from flask_mail import Mail
from flask_wtf.csrf import CSRFProtect
from sqlalchemy.exc import SQLAlchemyError
from config import Config
from models import db, User, Employee, Department, CompanySettings

mail = Mail()
csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.login_view = 'login'
login_manager.login_message_category = 'warning'


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (ValueError, TypeError):
        return None


def create_app():
    flask_app = Flask(__name__)
    flask_app.config.from_object(Config)

    upload_dir = flask_app.config.get('UPLOAD_FOLDER')
    if upload_dir:
        try:
            os.makedirs(upload_dir, exist_ok=True)
        except OSError:
            pass

    db.init_app(flask_app)
    mail.init_app(flask_app)
    csrf.init_app(flask_app)
    login_manager.init_app(flask_app)

    from routes import register_routes
    register_routes(flask_app, mail)

    with flask_app.app_context():
        try:
            db.create_all()
            seed_initial_data()
        except SQLAlchemyError:
            db.session.rollback()

    return flask_app


def seed_initial_data():
    if not CompanySettings.query.first():
        db.session.add(
            CompanySettings(
                company_name='JANAKINFRA',
                company_email='hr@janakinfra.com',
                company_phone='+91-9876543210',
                address='Corporate Tower, India',
            )
        )
        db.session.commit()

    if not Department.query.first():
        for name, desc in [
            ('Engineering', 'Infrastructure & Software Engineering'),
            ('Human Resources', 'People Operations & Hiring'),
            ('Finance', 'Accounts, Billing & Payroll'),
            ('Operations', 'Site & Project Operations'),
        ]:
            db.session.add(Department(name=name, description=desc))
        db.session.commit()

    if not User.query.filter_by(username='admin').first():
        dept = Department.query.first()
        admin_user = User(
            username='admin',
            email='admin@janakinfra.com',
            role='head_manager',
            is_active=True,
            is_approved=True,
        )
        admin_user.set_password('Admin@123')
        db.session.add(admin_user)
        db.session.flush()

        admin_emp = Employee(
            user_id=admin_user.id,
            employee_code='JI-001',
            full_name='Head Manager',
            designation='Chief Operations Head',
            department_id=dept.id if dept else None,
            basic_salary=120000.00,
            leave_balance=20,
            status='Active',
        )
        db.session.add(admin_emp)
        db.session.commit()


# Top-level WSGI/ASGI app object for Gunicorn and Vercel
app = create_app()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5001, debug=True)
