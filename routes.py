import os
import csv
import io
import secrets
from datetime import datetime, date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from flask import (
    render_template, redirect, url_for, flash, request,
    send_file, Response, abort
)
from flask_login import login_user, logout_user, login_required, current_user
from flask_mail import Message
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.utils import secure_filename

try:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    REPORTLAB_AVAILABLE = True
    REPORTLAB_IMPORT_ERROR = None
except ImportError as exc:
    REPORTLAB_AVAILABLE = False
    REPORTLAB_IMPORT_ERROR = str(exc)

from models import (
    db, User, Employee, Department, Attendance, Leave,
    Payroll, Task, Notice, NoticeAcceptance, PasswordReset,
    ActivityLog, CompanySettings
)


def allowed_file(filename, allowed):
    if not filename or '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[1].lower()
    return ext in allowed


def save_profile_photo(file_storage, flask_app):
    allowed = flask_app.config.get('ALLOWED_EXTENSIONS', {'png', 'jpg', 'jpeg', 'webp'})
    upload_dir = flask_app.config.get('UPLOAD_FOLDER')
    if not file_storage or not file_storage.filename or not upload_dir:
        return None
    if not allowed_file(file_storage.filename, allowed):
        return None
    safe_name = f"{secrets.token_hex(8)}_{secure_filename(file_storage.filename)}"
    try:
        os.makedirs(upload_dir, exist_ok=True)
        file_storage.save(os.path.join(upload_dir, safe_name))
        return safe_name
    except OSError:
        return None


def log_activity(action):
    try:
        uid = current_user.id if current_user.is_authenticated else None
        db.session.add(ActivityLog(user_id=uid, action=action))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()


def send_email_safe(mail, flask_app, subject, recipients, body):
    if not flask_app.config.get('MAIL_USERNAME') or not recipients:
        return False
    try:
        msg = Message(subject=subject, recipients=recipients, body=body)
        mail.send(msg)
        return True
    except Exception:
        return False


def management_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_management:
            flash('Access denied. Management privileges required.', 'danger')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated


def _parse_decimal(value, default='0.00'):
    try:
        return Decimal(str(value if value not in (None, '') else default).strip())
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def register_routes(flask_app, mail):

    @flask_app.context_processor
    def inject_company():
        try:
            settings = CompanySettings.query.first()
        except SQLAlchemyError:
            db.session.rollback()
            settings = None
        return {'company_settings': settings}

    @flask_app.route('/')
    def index():
        if current_user.is_authenticated:
            return redirect(url_for('dashboard'))
        return redirect(url_for('login'))

    # ── Authentication ───────────────────────────────────────────
    @flask_app.route('/login', methods=['GET', 'POST'])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for('dashboard'))

        if request.method == 'POST':
            identifier = request.form.get('identifier', '').strip()
            password = request.form.get('password', '')
            remember = bool(request.form.get('remember'))

            user = User.query.filter(
                (User.username == identifier) | (User.email == identifier.lower())
            ).first()

            if user and user.check_password(password):
                if not user.is_active:
                    flash('Your account is deactivated. Contact HR.', 'danger')
                    return redirect(url_for('login'))
                if not user.is_approved:
                    flash('Your management account is pending Head Manager approval.', 'warning')
                    return redirect(url_for('login'))

                login_user(user, remember=remember)
                log_activity(f'User {user.username} logged in.')
                return redirect(url_for('dashboard'))

            flash('Invalid username/email or password.', 'danger')

        return render_template('login.html')

    @flask_app.route('/register', methods=['GET', 'POST'])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for('dashboard'))

        departments = Department.query.order_by(Department.name.asc()).all()
        if request.method == 'POST':
            full_name = request.form.get('full_name', '').strip()
            username = request.form.get('username', '').strip()
            email = request.form.get('email', '').strip().lower()
            phone = request.form.get('phone', '').strip()
            emp_code = request.form.get('employee_code', '').strip() or f"JI-{secrets.randbelow(9000) + 1000}"
            password = request.form.get('password', '')
            confirm = request.form.get('confirm_password', '')
            role = request.form.get('role', 'employee').strip()
            dept_id = request.form.get('department_id') or None
            designation = request.form.get('designation', '').strip()
            gender = request.form.get('gender', 'Other').strip()
            dob = _parse_date(request.form.get('dob'))
            address = request.form.get('address', '').strip()

            if not full_name or not username or not email:
                flash('Full name, username, and email are required.', 'danger')
                return render_template('register.html', departments=departments)

            if len(password) < 6 or password != confirm:
                flash('Password must be at least 6 characters and match confirmation.', 'danger')
                return render_template('register.html', departments=departments)

            if User.query.filter((User.username == username) | (User.email == email)).first():
                flash('Username or email is already registered.', 'danger')
                return render_template('register.html', departments=departments)

            if role not in ('employee', 'manager', 'head_manager'):
                role = 'employee'
            is_approved = (role == 'employee')

            uploaded_photo = save_profile_photo(request.files.get('profile_photo'), flask_app)
            photo_name = uploaded_photo or 'default.png'

            settings = CompanySettings.query.first()
            default_leave = settings.default_leave_balance if settings and settings.default_leave_balance else 20

            try:
                user = User(
                    username=username,
                    email=email,
                    role=role,
                    is_active=True,
                    is_approved=is_approved,
                )
                user.set_password(password)
                db.session.add(user)
                db.session.flush()

                emp = Employee(
                    user_id=user.id,
                    employee_code=emp_code,
                    full_name=full_name,
                    phone=phone,
                    gender=gender if gender in ('Male', 'Female', 'Other') else 'Other',
                    dob=dob,
                    address=address,
                    department_id=int(dept_id) if dept_id else None,
                    designation=designation,
                    profile_photo=photo_name,
                    leave_balance=default_leave,
                )
                db.session.add(emp)
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                flash('Duplicate employee ID or account details.', 'danger')
                return render_template('register.html', departments=departments)

            log_activity(f'Registered new user {username} ({role})')
            send_email_safe(
                mail,
                flask_app,
                'Welcome to JANAKINFRA',
                [email],
                f'Hello {full_name},\n\nYour JANAKINFRA account ({username}) has been created.\n'
                + ('You can now sign in.' if is_approved else 'Your management role is awaiting approval.'),
            )

            flash(
                'Registration successful! You can now log in.'
                if is_approved else
                'Account created! Management accounts require Head Manager approval before login.',
                'success',
            )
            return redirect(url_for('login'))

        return render_template('register.html', departments=departments)

    @flask_app.route('/logout')
    @login_required
    def logout():
        log_activity(f'User {current_user.username} logged out.')
        logout_user()
        flash('You have been logged out.', 'info')
        return redirect(url_for('login'))

    @flask_app.route('/forgot-password', methods=['GET', 'POST'])
    def forgot_password():
        if request.method == 'POST':
            email = request.form.get('email', '').strip().lower()
            user = User.query.filter_by(email=email).first()
            if user:
                token = secrets.token_urlsafe(32)
                reset_entry = PasswordReset(
                    user_id=user.id,
                    token=token,
                    expires_at=datetime.utcnow() + timedelta(hours=1),
                )
                db.session.add(reset_entry)
                db.session.commit()
                reset_link = url_for('forgot_password', token=token, _external=True)
                send_email_safe(
                    mail,
                    flask_app,
                    'JANAKINFRA Password Reset',
                    [email],
                    f'Use this link to reset your JANAKINFRA password (valid for 1 hour):\n{reset_link}',
                )
            flash('If that email is registered, a password reset link has been sent.', 'info')
            return redirect(url_for('login'))

        return render_template('forgot_password.html')

    # ── Dashboards ───────────────────────────────────────────────
    @flask_app.route('/dashboard')
    @login_required
    def dashboard():
        today = date.today()
        notices = Notice.query.order_by(Notice.created_at.desc()).limit(5).all()

        if current_user.is_management:
            stats = {
                'total_employees': Employee.query.count(),
                'total_managers': User.query.filter(User.role.in_(['head_manager', 'manager'])).count(),
                'present_today': Attendance.query.filter_by(date=today, status='Present').count(),
                'absent_today': Attendance.query.filter_by(date=today, status='Absent').count(),
                'pending_leaves': Leave.query.filter_by(status='Pending').count(),
                'total_departments': Department.query.count(),
            }
            recent_activities = ActivityLog.query.order_by(ActivityLog.created_at.desc()).limit(8).all()
            pending_approvals = User.query.filter_by(is_approved=False).all()
            payroll_total = (
                db.session.query(db.func.coalesce(db.func.sum(Payroll.net_salary), 0))
                .filter_by(month=today.month, year=today.year)
                .scalar()
            )
            template = (
                'head_manager_dashboard.html'
                if current_user.role == 'head_manager'
                else 'manager_dashboard.html'
            )
            return render_template(
                template,
                stats=stats,
                recent_activities=recent_activities,
                notices=notices,
                pending_approvals=pending_approvals,
                payroll_total=payroll_total,
            )

        emp = current_user.employee
        my_tasks = (
            Task.query.filter_by(assigned_to=emp.id).order_by(Task.deadline.asc()).all()
            if emp else []
        )
        my_leaves = (
            Leave.query.filter_by(employee_id=emp.id).order_by(Leave.created_at.desc()).limit(5).all()
            if emp else []
        )
        my_att = Attendance.query.filter_by(employee_id=emp.id, date=today).first() if emp else None
        return render_template(
            'employee_dashboard.html',
            emp=emp,
            my_tasks=my_tasks,
            my_leaves=my_leaves,
            my_att=my_att,
            notices=notices,
        )

    @flask_app.route('/approve-user/<int:user_id>', methods=['POST'])
    @login_required
    @management_required
    def approve_user(user_id):
        target_user = db.session.get(User, user_id)
        if target_user:
            target_user.is_approved = True
            db.session.commit()
            log_activity(f'Approved user account: {target_user.username}')
            flash(f'Account {target_user.username} approved.', 'success')
        return redirect(url_for('dashboard'))

    # ── Employee Management ──────────────────────────────────────
    @flask_app.route('/employees', methods=['GET', 'POST'])
    @login_required
    @management_required
    def employees():
        if request.method == 'POST':
            full_name = request.form.get('full_name', '').strip()
            email = request.form.get('email', '').strip().lower()
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip() or 'Welcome@123'
            role = request.form.get('role', 'employee').strip()
            dept_id = request.form.get('department_id') or None
            designation = request.form.get('designation', '').strip()
            phone = request.form.get('phone', '').strip()
            salary = _parse_decimal(request.form.get('basic_salary'))
            code = request.form.get('employee_code', '').strip() or f"JI-{secrets.randbelow(9000) + 1000}"

            if not full_name or not email or not username:
                flash('Full name, username, and email are required.', 'danger')
                return redirect(url_for('employees'))

            if role not in ('employee', 'manager', 'head_manager'):
                role = 'employee'

            if User.query.filter((User.username == username) | (User.email == email)).first():
                flash('Username or email already exists.', 'danger')
            else:
                try:
                    new_user = User(
                        username=username,
                        email=email,
                        role=role,
                        is_active=True,
                        is_approved=True,
                    )
                    new_user.set_password(password)
                    db.session.add(new_user)
                    db.session.flush()

                    new_emp = Employee(
                        user_id=new_user.id,
                        employee_code=code,
                        full_name=full_name,
                        phone=phone,
                        department_id=int(dept_id) if dept_id else None,
                        designation=designation,
                        basic_salary=salary,
                    )
                    db.session.add(new_emp)
                    db.session.commit()
                    log_activity(f'Added employee {full_name} ({code})')
                    flash('Employee added successfully.', 'success')
                except IntegrityError:
                    db.session.rollback()
                    flash('Duplicate employee ID or account details.', 'danger')
            return redirect(url_for('employees'))

        q = request.args.get('q', '').strip()
        query = Employee.query
        if q:
            query = query.filter(
                Employee.full_name.ilike(f'%{q}%') | Employee.employee_code.ilike(f'%{q}%')
            )
        return render_template(
            'employees.html',
            employees=query.order_by(Employee.id.desc()).all(),
            departments=Department.query.order_by(Department.name.asc()).all(),
            q=q,
        )

    @flask_app.route('/employees/delete/<int:emp_id>', methods=['POST'])
    @login_required
    @management_required
    def delete_employee(emp_id):
        emp = db.session.get(Employee, emp_id)
        if emp and emp.user_id != current_user.id:
            emp_name = emp.full_name
            user_obj = emp.user
            db.session.delete(user_obj)
            db.session.commit()
            log_activity(f'Deleted employee {emp_name}')
            flash('Employee deleted.', 'success')
        elif emp and emp.user_id == current_user.id:
            flash('You cannot delete your own active account.', 'warning')
        return redirect(url_for('employees'))

    # ── Attendance Management ────────────────────────────────────
    @flask_app.route('/attendance', methods=['GET', 'POST'])
    @login_required
    def attendance():
        today = date.today()
        if request.method == 'POST':
            action = request.form.get('action', '').strip()
            emp = current_user.employee

            if action in ('checkin', 'checkout') and emp:
                rec = Attendance.query.filter_by(employee_id=emp.id, date=today).first()
                now_time = datetime.now().time()

                if action == 'checkin':
                    if not rec:
                        status = 'Late' if now_time.hour >= 10 else 'Present'
                        rec = Attendance(
                            employee_id=emp.id,
                            date=today,
                            check_in=now_time,
                            status=status,
                        )
                        db.session.add(rec)
                        db.session.commit()
                        log_activity(f'{emp.full_name} checked in ({status}).')
                        flash(f'Checked in at {now_time.strftime("%H:%M")} ({status}).', 'success')
                    else:
                        flash('Already checked in for today.', 'info')

                elif action == 'checkout':
                    if rec and not rec.check_out:
                        rec.check_out = now_time
                        db.session.commit()
                        log_activity(f'{emp.full_name} checked out.')
                        flash(f'Checked out at {now_time.strftime("%H:%M")}.', 'success')
                    elif not rec:
                        flash('Please check in before checking out.', 'warning')
                    else:
                        flash('Already checked out for today.', 'info')

            elif action == 'mark' and current_user.is_management:
                target_emp_id = request.form.get('employee_id')
                att_date = _parse_date(request.form.get('date')) or today
                status = request.form.get('status', 'Present')
                if target_emp_id and status in ('Present', 'Absent', 'Late', 'Half Day'):
                    rec = Attendance.query.filter_by(employee_id=int(target_emp_id), date=att_date).first()
                    if rec:
                        rec.status = status
                    else:
                        db.session.add(Attendance(employee_id=int(target_emp_id), date=att_date, status=status))
                    db.session.commit()
                    flash('Attendance updated.', 'success')

            return redirect(url_for('attendance'))

        if current_user.is_management:
            records = Attendance.query.order_by(Attendance.date.desc(), Attendance.id.desc()).limit(100).all()
            emps = Employee.query.order_by(Employee.full_name.asc()).all()
        else:
            emp = current_user.employee
            records = (
                Attendance.query.filter_by(employee_id=emp.id).order_by(Attendance.date.desc()).all()
                if emp else []
            )
            emps = []

        return render_template('attendance.html', records=records, employees=emps, today=today)

    # ── Leave Management ─────────────────────────────────────────
    @flask_app.route('/leave', methods=['GET', 'POST'])
    @login_required
    def leave():
        emp = current_user.employee
        if request.method == 'POST':
            if not emp:
                flash('No employee profile linked to this account.', 'danger')
                return redirect(url_for('leave'))

            leave_type = request.form.get('leave_type', 'Casual').strip()
            if leave_type not in ('Sick', 'Casual', 'Personal', 'Earned', 'Unpaid', 'Other'):
                leave_type = 'Casual'

            start = _parse_date(request.form.get('start_date'))
            end = _parse_date(request.form.get('end_date'))
            reason = request.form.get('reason', '').strip()

            if not start or not end or not reason:
                flash('Start date, end date, and reason are required.', 'danger')
                return redirect(url_for('leave'))

            if end < start:
                flash('End date cannot be earlier than start date.', 'danger')
                return redirect(url_for('leave'))

            days = (end - start).days + 1
            new_leave = Leave(
                employee_id=emp.id,
                leave_type=leave_type,
                start_date=start,
                end_date=end,
                days=days,
                reason=reason,
                status='Pending',
            )
            db.session.add(new_leave)
            db.session.commit()
            log_activity(f'{emp.full_name} applied for {days} day(s) {leave_type} leave.')
            flash('Leave application submitted.', 'success')
            return redirect(url_for('leave'))

        leaves = (
            Leave.query.order_by(Leave.created_at.desc()).all()
            if current_user.is_management
            else (Leave.query.filter_by(employee_id=emp.id).order_by(Leave.created_at.desc()).all() if emp else [])
        )
        return render_template('leave.html', leaves=leaves, emp=emp)

    @flask_app.route('/leave/action/<int:leave_id>/<string:status>', methods=['POST'])
    @login_required
    @management_required
    def leave_action(leave_id, status):
        lv = db.session.get(Leave, leave_id)
        if lv and status in ('Approved', 'Rejected'):
            if lv.status != 'Pending':
                flash('This leave request has already been reviewed.', 'info')
                return redirect(url_for('leave'))

            if status == 'Approved' and lv.leave_type != 'Unpaid':
                if lv.employee and lv.employee.leave_balance < lv.days:
                    flash('Insufficient leave balance to approve this request.', 'warning')
                    return redirect(url_for('leave'))
                if lv.employee:
                    lv.employee.leave_balance -= lv.days

            lv.status = status
            lv.reviewed_by = current_user.id
            db.session.commit()
            log_activity(f'{status} leave #{lv.id} for {lv.employee.full_name if lv.employee else "employee"}.')

            if lv.employee and lv.employee.user:
                send_email_safe(
                    mail,
                    flask_app,
                    f'JANAKINFRA Leave {status}',
                    [lv.employee.user.email],
                    f'Your {lv.leave_type} leave request ({lv.start_date} to {lv.end_date}) has been {status}.',
                )
            flash(f'Leave {status.lower()}.', 'success')
        return redirect(url_for('leave'))

    # ── Payroll Management ───────────────────────────────────────
    @flask_app.route('/payroll', methods=['GET', 'POST'])
    @login_required
    def payroll():
        if request.method == 'POST' and current_user.is_management:
            emp_id = request.form.get('employee_id')
            month = int(request.form.get('month') or date.today().month)
            year = int(request.form.get('year') or date.today().year)
            basic = _parse_decimal(request.form.get('basic_salary'))
            allowances = _parse_decimal(request.form.get('allowances'))
            bonuses = _parse_decimal(request.form.get('bonuses'))
            deductions = _parse_decimal(request.form.get('deductions'))
            net = basic + allowances + bonuses - deductions
            status = request.form.get('payment_status', 'Pending')
            if status not in ('Pending', 'Paid'):
                status = 'Pending'

            if emp_id:
                rec = Payroll.query.filter_by(employee_id=int(emp_id), month=month, year=year).first()
                if rec:
                    rec.basic_salary = basic
                    rec.allowances = allowances
                    rec.bonuses = bonuses
                    rec.deductions = deductions
                    rec.net_salary = net
                    rec.payment_status = status
                    if status == 'Paid' and not rec.paid_date:
                        rec.paid_date = date.today()
                else:
                    rec = Payroll(
                        employee_id=int(emp_id),
                        month=month,
                        year=year,
                        basic_salary=basic,
                        allowances=allowances,
                        bonuses=bonuses,
                        deductions=deductions,
                        net_salary=net,
                        payment_status=status,
                        paid_date=date.today() if status == 'Paid' else None,
                    )
                    db.session.add(rec)
                db.session.commit()
                log_activity(f'Saved payroll for employee #{emp_id} ({month}/{year})')
                flash('Payroll record saved.', 'success')
            return redirect(url_for('payroll'))

        if current_user.is_management:
            records = Payroll.query.order_by(Payroll.year.desc(), Payroll.month.desc(), Payroll.id.desc()).all()
        else:
            emp = current_user.employee
            records = (
                Payroll.query.filter_by(employee_id=emp.id).order_by(Payroll.year.desc(), Payroll.month.desc()).all()
                if emp else []
            )

        return render_template(
            'payroll.html',
            records=records,
            employees=Employee.query.order_by(Employee.full_name.asc()).all(),
        )

    @flask_app.route('/payroll/slip/<int:payroll_id>')
    @login_required
    def salary_slip_pdf(payroll_id):
        rec = db.session.get(Payroll, payroll_id)
        emp = current_user.employee
        if not rec or (not current_user.is_management and (not emp or rec.employee_id != emp.id)):
            abort(403)

        if not REPORTLAB_AVAILABLE:
            msg = 'PDF export library (reportlab) is not installed in this environment.'
            if REPORTLAB_IMPORT_ERROR:
                msg += f' ({REPORTLAB_IMPORT_ERROR})'
            flash(msg, 'warning')
            return redirect(url_for('payroll'))

        buf = io.BytesIO()
        p = canvas.Canvas(buf, pagesize=A4)
        p.setFont('Helvetica-Bold', 18)
        p.drawString(50, 790, 'JANAKINFRA - SALARY SLIP')
        p.setFont('Helvetica', 12)
        p.drawString(50, 755, f'Employee: {rec.employee.full_name} ({rec.employee.employee_code})')
        p.drawString(50, 735, f'Period: {rec.month}/{rec.year}')
        p.drawString(50, 715, f'Payment Status: {rec.payment_status}')
        p.line(50, 700, 540, 700)
        p.drawString(50, 675, f'Basic Salary:  Rs. {rec.basic_salary:.2f}')
        p.drawString(50, 655, f'Allowances:    Rs. {rec.allowances:.2f}')
        p.drawString(50, 635, f'Bonuses:       Rs. {rec.bonuses:.2f}')
        p.drawString(50, 615, f'Deductions:   -Rs. {rec.deductions:.2f}')
        p.setFont('Helvetica-Bold', 13)
        p.drawString(50, 580, f'Net Salary:    Rs. {rec.net_salary:.2f}')
        p.showPage()
        p.save()
        buf.seek(0)

        filename = f'slip_{rec.employee.employee_code}_{rec.month}_{rec.year}.pdf'
        return send_file(buf, as_attachment=True, download_name=filename)

    # ── Task Management ──────────────────────────────────────────
    @flask_app.route('/tasks', methods=['GET', 'POST'])
    @login_required
    def tasks():
        if request.method == 'POST' and current_user.is_management:
            title = request.form.get('title', '').strip()
            desc = request.form.get('description', '').strip()
            assigned_to = request.form.get('assigned_to')
            priority = request.form.get('priority', 'Medium').strip()
            deadline = _parse_date(request.form.get('deadline'))

            if title and assigned_to:
                t = Task(
                    title=title,
                    description=desc,
                    assigned_to=int(assigned_to),
                    assigned_by=current_user.id,
                    priority=priority if priority in ('Low', 'Medium', 'High', 'Urgent') else 'Medium',
                    status='Pending',
                    deadline=deadline,
                )
                db.session.add(t)
                db.session.commit()
                log_activity(f'Assigned task "{title}" to employee #{assigned_to}')
                flash('Task assigned successfully.', 'success')
            return redirect(url_for('tasks'))

        if current_user.is_management:
            all_tasks = Task.query.order_by(Task.created_at.desc()).all()
        else:
            emp = current_user.employee
            all_tasks = (
                Task.query.filter_by(assigned_to=emp.id).order_by(Task.created_at.desc()).all()
                if emp else []
            )

        return render_template(
            'tasks.html',
            tasks=all_tasks,
            employees=Employee.query.order_by(Employee.full_name.asc()).all(),
        )

    @flask_app.route('/tasks/status/<int:task_id>', methods=['POST'])
    @login_required
    def update_task_status(task_id):
        t = db.session.get(Task, task_id)
        emp = current_user.employee
        if t and (current_user.is_management or (emp and t.assigned_to == emp.id)):
            new_status = request.form.get('status', t.status).strip()
            if new_status in ('Pending', 'In Progress', 'Completed'):
                t.status = new_status
                db.session.commit()
                flash('Task status updated.', 'success')
        return redirect(url_for('tasks'))

    # ── Department Management ────────────────────────────────────
    @flask_app.route('/departments', methods=['GET', 'POST'])
    @login_required
    @management_required
    def departments():
        if request.method == 'POST':
            name = request.form.get('name', '').strip()
            desc = request.form.get('description', '').strip()
            mgr_id = request.form.get('manager_id') or None
            if name:
                if Department.query.filter_by(name=name).first():
                    flash('Department already exists.', 'warning')
                else:
                    dept = Department(
                        name=name,
                        description=desc,
                        manager_id=int(mgr_id) if mgr_id else None,
                    )
                    db.session.add(dept)
                    db.session.commit()
                    log_activity(f'Created department {name}')
                    flash('Department created.', 'success')
            return redirect(url_for('departments'))

        return render_template(
            'departments.html',
            departments=Department.query.order_by(Department.name.asc()).all(),
            employees=Employee.query.order_by(Employee.full_name.asc()).all(),
        )

    # ── Notices ──────────────────────────────────────────────────
    @flask_app.route('/notices', methods=['GET', 'POST'])
    @login_required
    def notices():
        emp = current_user.employee
        if request.method == 'POST' and current_user.is_management:
            title = request.form.get('title', '').strip()
            content = request.form.get('content', '').strip()
            is_important = bool(request.form.get('is_important'))
            n = Notice(
                 title=title,
                 content=content,
                 created_by=current_user.id,
                 is_important=is_important,
                )
            db.session.add(n)
            db.session.commit()
            log_activity(f'Published notice: {title}')
            flash('Notice published.', 'success')
            return redirect(url_for('notices'))

        all_notices = Notice.query.order_by(Notice.created_at.desc()).all()
        accepted_ids = (
            {
                a.notice_id
                for a in NoticeAcceptance.query.filter_by(employee_id=emp.id).all()
            }
            if emp
            else set()
        )
        return render_template('notices.html', notices=all_notices, accepted_ids=accepted_ids)

    @flask_app.route('/notices/accept/<int:notice_id>', methods=['POST'])
    @login_required
    def accept_notice(notice_id):
        emp = current_user.employee
        n = db.session.get(Notice, notice_id)
        if n and emp and not NoticeAcceptance.query.filter_by(notice_id=n.id, employee_id=emp.id).first():
            db.session.add(NoticeAcceptance(notice_id=n.id, employee_id=emp.id))
            db.session.commit()
            flash('Notice acknowledged.', 'success')
        return redirect(url_for('notices'))

    # ── Reports & CSV Export ─────────────────────────────────────
    @flask_app.route('/reports')
    @login_required
    @management_required
    def reports():
        return render_template(
            'reports.html',
            employees=Employee.query.order_by(Employee.full_name.asc()).all(),
            attendance_records=Attendance.query.order_by(Attendance.date.desc()).limit(50).all(),
            payroll_records=Payroll.query.order_by(Payroll.year.desc(), Payroll.month.desc()).limit(50).all(),
        )

    @flask_app.route('/reports/export/<string:report_type>')
    @login_required
    @management_required
    def export_report_csv(report_type):
        output = io.StringIO()
        writer = csv.writer(output)

        if report_type == 'employees':
            writer.writerow(['Code', 'Full Name', 'Designation', 'Phone', 'Basic Salary', 'Leave Balance', 'Status'])
            for e in Employee.query.order_by(Employee.id.asc()).all():
                writer.writerow([e.employee_code, e.full_name, e.designation, e.phone, e.basic_salary, e.leave_balance, e.status])
        elif report_type == 'attendance':
            writer.writerow(['Date', 'Employee', 'Check In', 'Check Out', 'Status'])
            for a in Attendance.query.order_by(Attendance.date.desc()).all():
                writer.writerow([
                    a.date,
                    a.employee.full_name if a.employee else a.employee_id,
                    a.check_in or '',
                    a.check_out or '',
                    a.status,
                ])
        elif report_type == 'payroll':
            writer.writerow(['Employee', 'Month', 'Year', 'Basic', 'Allowances', 'Bonuses', 'Deductions', 'Net Salary', 'Status'])
            for p_rec in Payroll.query.order_by(Payroll.year.desc(), Payroll.month.desc()).all():
                writer.writerow([
                    p_rec.employee.full_name if p_rec.employee else p_rec.employee_id,
                    p_rec.month,
                    p_rec.year,
                    p_rec.basic_salary,
                    p_rec.allowances,
                    p_rec.bonuses,
                    p_rec.deductions,
                    p_rec.net_salary,
                    p_rec.payment_status,
                ])
        else:
            abort(404)

        return Response(
            output.getvalue(),
            mimetype='text/csv',
            headers={'Content-Disposition': f'attachment; filename={report_type}_report.csv'},
        )

    # ── Company Settings & Profile ───────────────────────────────
    @flask_app.route('/settings', methods=['GET', 'POST'])
    @login_required
    @management_required
    def settings():
        comp = CompanySettings.query.first()
        if not comp:
            comp = CompanySettings(company_name='JANAKINFRA')
            db.session.add(comp)
            db.session.commit()

        if request.method == 'POST':
            comp.company_name = request.form.get('company_name', comp.company_name).strip() or comp.company_name
            comp.company_email = request.form.get('company_email', '').strip()
            comp.company_phone = request.form.get('company_phone', '').strip()
            comp.address = request.form.get('address', '').strip()
            try:
                comp.default_leave_balance = int(request.form.get('default_leave_balance') or comp.default_leave_balance)
            except ValueError:
                pass
            db.session.commit()
            log_activity('Updated company settings.')
            flash('Company settings updated.', 'success')
            return redirect(url_for('settings'))

        return render_template('settings.html', settings=comp)

    @flask_app.route('/profile', methods=['GET', 'POST'])
    @login_required
    def profile():
        emp = current_user.employee
        if request.method == 'POST' and emp:
            emp.full_name = request.form.get('full_name', emp.full_name).strip() or emp.full_name
            emp.phone = request.form.get('phone', emp.phone).strip()
            emp.address = request.form.get('address', emp.address).strip()
            uploaded = save_profile_photo(request.files.get('profile_photo'), flask_app)
            if uploaded:
                emp.profile_photo = uploaded
            db.session.commit()
            flash('Profile updated.', 'success')
            return redirect(url_for('profile'))

        return render_template('profile.html', emp=emp)
