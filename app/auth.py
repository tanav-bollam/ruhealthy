"""Accounts: sign up, log in/out, goals, delete account (Flask-Login + Flask-WTF CSRF)."""

from __future__ import annotations

from urllib.parse import urlsplit

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from sqlalchemy import delete, select
from werkzeug.security import check_password_hash, generate_password_hash
from wtforms import BooleanField, DecimalField, EmailField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional

from app import db, today
from app.models import ApiToken, CustomFood, LogEntry, User

bp = Blueprint("auth", __name__)


class SignupForm(FlaskForm):
    email = EmailField("Email", validators=[DataRequired(), Email(check_deliverability=False), Length(max=254)])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=8, max=128)])
    confirm = PasswordField("Confirm password", validators=[DataRequired(), EqualTo("password")])
    submit = SubmitField("Create account")


class LoginForm(FlaskForm):
    email = EmailField("Email", validators=[DataRequired(), Email(check_deliverability=False)])
    password = PasswordField("Password", validators=[DataRequired()])
    remember = BooleanField("Keep me logged in")
    submit = SubmitField("Log in")


class GoalsForm(FlaskForm):
    goal_kcal = DecimalField("Calories (kcal)", places=0, validators=[Optional(), NumberRange(0, 10000)])
    goal_protein_g = DecimalField("Protein (g)", places=0, validators=[Optional(), NumberRange(0, 1000)])
    goal_carbs_g = DecimalField("Carbs (g)", places=0, validators=[Optional(), NumberRange(0, 2000)])
    goal_fat_g = DecimalField("Fat (g)", places=0, validators=[Optional(), NumberRange(0, 1000)])
    submit = SubmitField("Save goals")


class DeleteForm(FlaskForm):
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Delete my account and all my logs")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def find_user(email: str) -> User | None:
    return db().scalar(select(User).where(User.email == normalize_email(email)))


def mark_active(user: User) -> None:
    """Usage counter: store only the last active date (no history, IPs or page views)."""
    if user.last_active_on != today():
        user.last_active_on = today()
        db().commit()


def _safe_next(target: str | None) -> str | None:
    if not target:
        return None
    parts = urlsplit(target)
    return target if not parts.scheme and not parts.netloc and target.startswith("/") else None


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    form = SignupForm()
    if form.validate_on_submit():
        if find_user(form.email.data):
            form.email.errors.append("An account with this email already exists.")
        else:
            user = User(email=normalize_email(form.email.data),
                        password_hash=generate_password_hash(form.password.data))
            db().add(user)
            db().commit()
            login_user(user)
            mark_active(user)
            flash("Welcome! Goals are optional: set them under Account if you want progress bars.", "success")
            return redirect(url_for("views.menus"))
    return render_template("auth/signup.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        user = find_user(form.email.data)
        if user and check_password_hash(user.password_hash, form.password.data):
            login_user(user, remember=form.remember.data)
            mark_active(user)
            return redirect(_safe_next(request.args.get("next")) or url_for("views.dashboard"))
        flash("Wrong email or password.", "error")
    return render_template("auth/login.html", form=form)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("Logged out.", "info")
    return redirect(url_for("views.menus"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    user = db().get(User, current_user.id)
    form = GoalsForm(obj=user)
    delete_form = DeleteForm(prefix="del")
    if form.submit.data and form.validate_on_submit():
        for f in ("goal_kcal", "goal_protein_g", "goal_carbs_g", "goal_fat_g"):
            v = getattr(form, f).data
            setattr(user, f, float(v) if v is not None else None)
        db().commit()
        flash("Goals saved.", "success")
        return redirect(url_for("auth.account"))
    return render_template("auth/account.html", form=form, delete_form=delete_form, user=user)


@bp.route("/account/delete", methods=["POST"])
@login_required
def delete_account():
    form = DeleteForm(prefix="del")
    user = db().get(User, current_user.id)
    if not form.validate_on_submit() or not check_password_hash(user.password_hash, form.password.data):
        flash("Password did not match; nothing was deleted.", "error")
        return redirect(url_for("auth.account"))
    s = db()
    s.execute(delete(LogEntry).where(LogEntry.user_id == user.id))
    s.execute(delete(CustomFood).where(CustomFood.user_id == user.id))
    s.execute(delete(ApiToken).where(ApiToken.user_id == user.id))
    s.delete(user)
    s.commit()
    logout_user()
    flash("Your account and all of its data were deleted.", "info")
    return redirect(url_for("views.menus"))
