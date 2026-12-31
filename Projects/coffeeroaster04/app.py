import csv
import io
import math
import os
import secrets
import uuid
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (
    Flask,
    Response,
    abort,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, URLSafeSerializer
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash

import calculations as calc
from artisan_import import MAX_FILE_BYTES, ArtisanFileError, read_artisan_roast
from data_persistence import (
    load_release_notes,
    load_roast_profiles,
    load_roast_records,
    load_roasters,
    load_users,
    save_roast_profiles,
    save_roast_records,
    save_users,
)
from email_sender import GMAIL_ADDRESS, send_email
from roasters import (
    DEFAULT_PROFILE_STYLE,
    LEGACY_SETTINGS,
    PROFILE_STYLES,
    TEMP_UNITS,
    chart_opening,
    migrate_profile_styles,
    migrate_roaster_ids,
    profile_style,
    settings_for,
    wizard_for_style,
)
from validators import (
    validate_ambient_temperature,
    validate_bean_name,
    validate_date,
    validate_email,
    validate_finished_weight,
    validate_first_crack,
    validate_green_weight,
    validate_password,
    validate_profile_name,
    validate_profile_style,
    validate_roast_time,
    validate_roaster_id,
    validate_start_condition,
    validate_target_development_time,
    validate_target_first_crack,
    validate_temperature,
)

START_CONDITION_LABELS = {
    "cold": "Cold start",
    "warm": "Warm start",
    "preheated": "Preheated",
}

ROAST_TABLE_COLUMNS = [
    "Date",
    "Bean Name",
    "Roast Profile",
    "Roaster",
    "Green (g)",
    "Finished (g)",
    "Roast Time",
    "1st Crack",
    "Weight Loss (%)",
    "Dev Time",
    "Classification",
]

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)
# Room for the largest roast file and the form around it; nothing else here is this big.
app.config["MAX_CONTENT_LENGTH"] = MAX_FILE_BYTES + 100_000


def format_release_date(iso_date):
    released = date.fromisoformat(iso_date)
    return f"{released:%B} {released.day}, {released.year}"


def format_mm_ss(total_seconds):
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def format_optional_mm_ss(total_seconds):
    return format_mm_ss(total_seconds) if total_seconds is not None else ""


def format_optional_weight(grams):
    return f"{grams:.1f}".removesuffix(".0") if grams is not None else ""


DEFAULT_ROASTER_ID = "fresh-roast-sr800"
MAX_IMPORTED_GREEN_WEIGHT_G = (
    100_000  # an upper bound for typing errors, not a real batch
)

roast_records = load_roast_records()
roast_profiles = load_roast_profiles()
roasters = load_roasters()
release_notes = load_release_notes()
users = load_users()

# One-time, idempotent: profiles and records that predate roaster selection get a roaster.
_profiles_changed, _records_changed = migrate_roaster_ids(
    roasters, roast_profiles, roast_records, DEFAULT_ROASTER_ID
)
# The same for the profile style (drip) that profiles and records predate.
_styles_profiles_changed, _styles_records_changed = migrate_profile_styles(
    roast_profiles, roast_records
)
if _profiles_changed or _styles_profiles_changed:
    save_roast_profiles(roast_profiles)
if _records_changed or _styles_records_changed:
    save_roast_records(roast_records)


def sorted_roasters():
    return sorted(roasters.items(), key=lambda item: item[1]["name"].lower())


def profile_settings(profile):
    """The limits, units, and grid that apply to a saved profile (via its roaster)."""
    return settings_for(
        roasters,
        profile.get("roaster_id"),
        rows=len(profile.get("temps") or []) or None,
    )


def wizard_config_for(settings, rows, style=DEFAULT_PROFILE_STYLE):
    """What the profile wizard needs from its roaster and style, or None if it has none."""
    wizard = wizard_for_style(settings["wizard"], style)
    if not wizard:
        return None
    start_temp = wizard["profile_start_temp"]
    first_crack_temp = wizard["default_first_crack_temp"]
    return {
        "rows": rows,
        "timeToFirstCrack": wizard["time_to_first_crack_s"],
        "naturalAdjustSeconds": wizard["natural_time_adjust_s"] or 0,
        "dtrByLevel": wizard["dtr_by_level"],
        "startTemp": start_temp,
        "defaultFirstCrackTemp": first_crack_temp,
        # A temperature curve needs both temperatures; without them the wizard
        # only fills the target first-crack and development times.
        "hasCurve": start_temp is not None and first_crack_temp is not None,
    }


def roaster_name(profile):
    roaster = roasters.get(profile.get("roaster_id"))
    return roaster["name"] if roaster else None


def style_label(profile):
    return PROFILE_STYLES[profile_style(profile)]


def sorted_profiles():
    owned = {
        profile_id: profile
        for profile_id, profile in roast_profiles.items()
        if profile.get("owner") == session.get("user_email")
    }
    return sorted(
        owned.items(),
        key=lambda item: (not item[1].get("favorite", False), item[1]["name"].lower()),
    )


def _is_safe_next(next_url):
    return bool(next_url) and next_url.startswith("/") and not next_url.startswith("//")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_email" not in session:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def _find_user_by_valid_token(token_field, expires_field, token):
    if not token:
        return None, None
    for email, user in users.items():
        if user.get(token_field) == token:
            expires = user.get(expires_field)
            if expires and datetime.fromisoformat(expires) > datetime.now():
                return email, user
            return None, None
    return None, None


@app.context_processor
def inject_current_user():
    email = session.get("user_email")
    return {"current_user": users.get(email) if email else None}


@app.context_processor
def inject_roaster_name():
    return {"roaster_name": roaster_name, "style_label": style_label}


@app.context_processor
def inject_app_version():
    # The newest release note is the app's version, so the two cannot disagree.
    return {"app_version": release_notes[0]["version"] if release_notes else None}


@app.route("/signup", methods=["GET", "POST"])
def signup():
    values = {"email": ""}
    error = None
    next_url = request.values.get("next", "")

    if request.method == "POST":
        values["email"] = request.form.get("email", "")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        next_url = request.form.get("next", "")

        try:
            email = validate_email(values["email"])
            validate_password(password)
            if password != confirm:
                raise ValueError("Passwords do not match.")
            if email in users:
                raise ValueError("An account with this email already exists.")
        except ValueError as exc:
            error = str(exc)
        else:
            is_first_account = not users
            verify_token = secrets.token_urlsafe(32)
            users[email] = {
                "password_hash": generate_password_hash(password),
                "created_at": datetime.now().isoformat(),
                "email_verified": False,
                "verify_token": verify_token,
                "verify_token_expires": (
                    datetime.now() + timedelta(hours=24)
                ).isoformat(),
                "reset_token": None,
                "reset_token_expires": None,
            }
            save_users(users)
            send_email(
                email,
                "Verify your email - Crackle",
                "Click to verify your email: "
                + url_for("verify_email", token=verify_token, _external=True),
            )

            if is_first_account:
                migrated = False
                for record in roast_records.values():
                    if "owner" not in record:
                        record["owner"] = email
                        migrated = True
                for profile in roast_profiles.values():
                    if "owner" not in profile:
                        profile["owner"] = email
                        migrated = True
                if migrated:
                    save_roast_records(roast_records)
                    save_roast_profiles(roast_profiles)

            session["user_email"] = email
            return redirect(next_url if _is_safe_next(next_url) else url_for("home"))

    return render_template("signup.html", values=values, error=error, next=next_url)


@app.route("/login", methods=["GET", "POST"])
def login():
    values = {"email": ""}
    error = None
    next_url = request.values.get("next", "")

    if request.method == "POST":
        values["email"] = request.form.get("email", "")
        password = request.form.get("password", "")
        next_url = request.form.get("next", "")

        email = values["email"].strip().lower()
        user = users.get(email)
        if user is None or not check_password_hash(user["password_hash"], password):
            error = "Invalid email or password."
        else:
            session["user_email"] = email
            return redirect(next_url if _is_safe_next(next_url) else url_for("home"))

    return render_template("login.html", values=values, error=error, next=next_url)


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("user_email", None)
    return redirect(url_for("home"))


@app.route("/verify-email/<token>")
def verify_email(token):
    _email, user = _find_user_by_valid_token(
        "verify_token", "verify_token_expires", token
    )
    if user is None:
        return render_template("verify_email_result.html", success=False)

    user["email_verified"] = True
    user["verify_token"] = None
    user["verify_token_expires"] = None
    save_users(users)
    return render_template("verify_email_result.html", success=True)


@app.route("/resend-verification", methods=["POST"])
@login_required
def resend_verification():
    email = session["user_email"]
    user = users[email]
    verify_token = secrets.token_urlsafe(32)
    user["verify_token"] = verify_token
    user["verify_token_expires"] = (datetime.now() + timedelta(hours=24)).isoformat()
    save_users(users)
    send_email(
        email,
        "Verify your email - Crackle",
        "Click to verify your email: "
        + url_for("verify_email", token=verify_token, _external=True),
    )
    return redirect(url_for("home"))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    values = {"email": ""}
    submitted = False

    if request.method == "POST":
        values["email"] = request.form.get("email", "")
        email = values["email"].strip().lower()
        user = users.get(email)
        if user is not None:
            reset_token = secrets.token_urlsafe(32)
            user["reset_token"] = reset_token
            user["reset_token_expires"] = (
                datetime.now() + timedelta(hours=1)
            ).isoformat()
            save_users(users)
            send_email(
                email,
                "Reset your password - Crackle",
                "Click to reset your password: "
                + url_for("reset_password", token=reset_token, _external=True),
            )
        # Always the same response, whether or not the email is registered,
        # so this route can't be used to find out which emails have accounts.
        submitted = True

    return render_template("forgot_password.html", values=values, submitted=submitted)


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    email, user = _find_user_by_valid_token("reset_token", "reset_token_expires", token)
    if user is None:
        return render_template("reset_password.html", valid=False, error=None)

    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        try:
            validate_password(password)
            if password != confirm:
                raise ValueError("Passwords do not match.")
        except ValueError as exc:
            error = str(exc)
        else:
            user["password_hash"] = generate_password_hash(password)
            user["reset_token"] = None
            user["reset_token_expires"] = None
            save_users(users)
            session["user_email"] = email
            return redirect(url_for("home"))

    return render_template("reset_password.html", valid=True, error=error)


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/whats-new")
def whats_new():
    releases = [
        {**release, "date_text": format_release_date(release["date"])}
        for release in release_notes
    ]
    return render_template("whats_new.html", releases=releases)


@app.route("/help")
def help_page():
    return render_template("help.html")


@app.route("/about", methods=["GET", "POST"])
def about():
    message = ""
    reply_to = ""
    error = None

    if request.method == "POST":
        message = request.form.get("message", "").strip()
        reply_to = request.form.get("reply_to", "").strip()
        if not message:
            error = "Enter a message before sending."
        else:
            body = message
            if reply_to:
                body += f"\n\n-- from: {reply_to}"
            send_email(GMAIL_ADDRESS, "Crackle feedback", body)
            return redirect(url_for("about", sent="1"))

    return render_template(
        "about.html",
        message=message,
        reply_to=reply_to,
        error=error,
        sent=request.args.get("sent") == "1",
    )


def _weight_loss_and_development_time(record):
    # A saved record was validated against its roaster's limits when it was saved, so
    # displaying it never re-checks them (the guards would reject e.g. a 60 g batch).
    weight_loss = calc.calculate_weight_loss(
        record["green_weight"], record["finished_weight"], min_g=0, max_g=math.inf
    )
    development_time = calc.calculate_development_time(
        record["total_roast_time"], record["time_of_first_crack"], min_total_seconds=0
    )
    return weight_loss, development_time


def _build_roast_row(record_id, record):
    weight_loss, development_time = _weight_loss_and_development_time(record)
    profile = roast_profiles.get(record.get("roast_profile_id"))
    roaster = roasters.get(record.get("roaster_id"))
    classification = calc.classify_roast(weight_loss)
    return {
        "id": record_id,
        "date": record["date"],
        "bean_name": record["bean_name"],
        "profile_name": profile["name"] if profile else "-",
        "roaster_name": roaster["name"] if roaster else "-",
        "green_weight": record["green_weight"],
        "finished_weight": record["finished_weight"],
        "total_roast_time": format_mm_ss(record["total_roast_time"]),
        "time_of_first_crack": format_mm_ss(record["time_of_first_crack"]),
        "weight_loss": weight_loss,
        "development_time": format_mm_ss(development_time),
        "classification": classification,
        "classification_class": classification.lower().replace(" ", "-"),
    }


@app.route("/roasts")
@login_required
def view_roasts():
    rows = [
        _build_roast_row(record_id, record)
        for record_id, record in roast_records.items()
        if record.get("owner") == session["user_email"]
    ]
    return render_template("roasts.html", columns=ROAST_TABLE_COLUMNS, rows=rows)


@app.route("/roasts/export")
@login_required
def export_roasts():
    rows = [
        _build_roast_row(record_id, record)
        for record_id, record in roast_records.items()
        if record.get("owner") == session["user_email"]
    ]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(ROAST_TABLE_COLUMNS)
    for row in rows:
        writer.writerow(
            [
                row["date"],
                row["bean_name"],
                row["profile_name"],
                row["roaster_name"],
                f"{row['green_weight']:.1f}",
                f"{row['finished_weight']:.1f}",
                row["total_roast_time"],
                row["time_of_first_crack"],
                f"{row['weight_loss']:.2f}",
                row["development_time"],
                row["classification"],
            ]
        )
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=crackle-roasts.csv"},
    )


def _roast_curve_config(record, units, target_temps):
    """What the roast page's script draws for a roast from Artisan, or None for any other."""
    artisan = record.get("artisan")
    if not artisan:
        return None
    marks = [
        ("Dry end", artisan["dry_end"]),
        ("First crack", record["time_of_first_crack"]),
    ]
    return {
        "symbol": units["symbol"],
        "totalSeconds": record["total_roast_time"],
        "curve": artisan["curve"],
        "controls": artisan["controls"],
        "targetTemps": target_temps,
        "marks": [{"name": name, "at": at} for name, at in marks if at is not None],
    }


@app.route("/roasts/<record_id>")
@login_required
def roast_detail(record_id):
    record = roast_records.get(record_id)
    if record is None or record.get("owner") != session["user_email"]:
        abort(404)

    legacy_rows = LEGACY_SETTINGS["profile_grid_minutes"]
    target_temps = record.get("target_temps") or [None] * legacy_rows
    actual_temps = record.get("actual_temps") or [None] * len(target_temps)
    minutes = list(range(1, len(target_temps) + 1))
    profile = roast_profiles.get(record.get("roast_profile_id"))
    settings = settings_for(roasters, record.get("roaster_id"))
    # The record's own snapshot of the unit wins: it stays true if roasters.json changes.
    units = TEMP_UNITS.get(record.get("temp_unit", settings["temp_unit"]))

    weight_loss, development_time = _weight_loss_and_development_time(record)

    return render_template(
        "roast_detail.html",
        record=record,
        record_id=record_id,
        profile_name=profile["name"] if profile else "-",
        roaster_name=settings["roaster_name"],
        style_text=PROFILE_STYLES[
            profile_style({"style": record.get("profile_style")})
        ],
        start_condition_label=START_CONDITION_LABELS.get(record.get("start_condition")),
        units=units,
        minutes=minutes,
        target_temps=target_temps,
        actual_temps=actual_temps,
        curve_config=_roast_curve_config(record, units, target_temps),
        rate_of_rise=calc.calculate_rate_of_rise(actual_temps),
        target_rate_of_rise=calc.calculate_rate_of_rise(target_temps),
        weight_loss=weight_loss,
        development_time=format_mm_ss(development_time),
        classification=calc.classify_roast(weight_loss),
        dtr=calc.calculate_dtr(record["total_roast_time"], development_time),
    )


@app.route("/roasts/<record_id>/cupping", methods=["POST"])
@login_required
def save_cupping_notes(record_id):
    record = roast_records.get(record_id)
    if record is None or record.get("owner") != session["user_email"]:
        abort(404)

    notes = request.form.get("cupping_notes", "").strip()
    rating_raw = request.form.get("cupping_rating", "").strip()
    rating = None
    if rating_raw:
        try:
            rating = int(rating_raw)
        except ValueError:
            rating = None
        if rating is None or not 1 <= rating <= 5:
            abort(400)

    record["cupping_notes"] = notes
    record["cupping_rating"] = rating
    save_roast_records(roast_records)
    return redirect(url_for("roast_detail", record_id=record_id))


@app.route("/roasts/new")
@login_required
def select_profile():
    profiles = sorted_profiles()
    favorite_profiles = [item for item in profiles if item[1].get("favorite")]
    other_profiles = [item for item in profiles if not item[1].get("favorite")]
    return render_template(
        "select_profile.html",
        profiles=profiles,
        favorite_profiles=favorite_profiles,
        other_profiles=other_profiles,
    )


@app.route("/roasts/new/<profile_id>", methods=["GET", "POST"])
@login_required
def add_roast(profile_id):
    profile = roast_profiles.get(profile_id)
    if profile is None or profile.get("owner") != session["user_email"]:
        abort(404)

    # The profile's roaster decides the limits, units, and row count for this roast; it
    # cannot be overridden here, since the profile's targets only fit that roaster.
    settings = profile_settings(profile)
    profile_temps = profile.get("temps") or [None] * settings["profile_grid_minutes"]
    rows = len(profile_temps)
    minutes = list(range(1, rows + 1))
    target_temps = calc.fill_forward(profile_temps)
    values = {
        "date": "",
        "bean_name": "",
        "bean_origin": "",
        "bean_variety": "",
        "bean_process": "",
        "start_condition": "",
        "ambient_temp": "",
        "green_weight": "",
        "actual_temps": [""] * rows,
        "first_crack": "",
        "roast_time": "",
        "finished_weight": "",
    }
    error = None

    if request.method == "POST":
        values["date"] = request.form.get("date", "")
        values["bean_name"] = request.form.get("bean_name", "")
        values["bean_origin"] = request.form.get("bean_origin", "").strip()
        values["bean_variety"] = request.form.get("bean_variety", "").strip()
        values["bean_process"] = request.form.get("bean_process", "").strip()
        values["start_condition"] = request.form.get("start_condition", "").strip()
        values["ambient_temp"] = request.form.get("ambient_temp", "").strip()
        values["green_weight"] = request.form.get("green_weight", "")
        values["actual_temps"] = [
            request.form.get(f"actual_temp_{minute}", "") for minute in minutes
        ]
        values["first_crack"] = request.form.get("first_crack", "")
        values["roast_time"] = request.form.get("roast_time", "")
        values["finished_weight"] = request.form.get("finished_weight", "")

        try:
            date = validate_date(values["date"])
            bean_name = validate_bean_name(values["bean_name"])
            start_condition = validate_start_condition(values["start_condition"])
            # Ambient is recorded in the roaster's own unit; a roaster with no
            # temperature unit has no ambient field, so anything posted is ignored.
            ambient_temp = None
            if settings["units"]:
                ambient_temp = validate_ambient_temperature(
                    values["ambient_temp"],
                    settings["units"]["ambient_min"],
                    settings["units"]["ambient_max"],
                )
            green_weight = validate_green_weight(
                values["green_weight"],
                settings["green_weight_min_g"],
                settings["green_weight_max_g"],
            )
            if settings["has_temp_readout"]:
                entered_actual_temps = [
                    validate_temperature(
                        value, settings["temp_min"], settings["temp_max"]
                    )
                    for value in values["actual_temps"]
                ]
            else:
                entered_actual_temps = [None] * rows
            total_roast_time = validate_roast_time(
                values["roast_time"],
                settings["roast_time_min_s"],
                settings["roast_time_max_s"],
            )
            time_of_first_crack = validate_first_crack(
                values["first_crack"], total_roast_time, settings["first_crack_min_s"]
            )
            finished_weight = validate_finished_weight(
                values["finished_weight"],
                green_weight,
                settings["finished_weight_min_g"],
            )
        except ValueError as exc:
            error = str(exc)
        else:
            actual_temps = calc.resolve_actual_temps(
                entered_actual_temps, total_roast_time
            )
            record_id = str(uuid.uuid4())
            roast_records[record_id] = {
                "date": date,
                "bean_name": bean_name,
                "bean_origin": values["bean_origin"],
                "bean_variety": values["bean_variety"],
                "bean_process": values["bean_process"],
                "start_condition": start_condition,
                "ambient_temp": ambient_temp,
                "green_weight": green_weight,
                "finished_weight": finished_weight,
                "total_roast_time": total_roast_time,
                "time_of_first_crack": time_of_first_crack,
                "roast_profile_id": profile_id,
                "roaster_id": profile.get("roaster_id"),
                "profile_style": profile_style(profile),
                "temp_unit": settings["temp_unit"],
                "target_temps": target_temps,
                "actual_temps": actual_temps,
                "owner": session["user_email"],
            }
            save_roast_records(roast_records)
            return redirect(url_for("roast_detail", record_id=record_id))

    target_first_crack = format_optional_mm_ss(profile.get("target_first_crack"))
    target_development_time = format_optional_mm_ss(
        profile.get("target_development_time")
    )
    roast_config = {
        "profileTemps": profile_temps,
        "targetDevelopmentSeconds": profile.get("target_development_time"),
        "rows": rows,
        # Only what the script draws with; the units table also holds server-side limits.
        "units": settings["units"]
        and {"symbol": settings["units"]["symbol"], "ror": settings["units"]["ror"]},
        "anchors": chart_opening(settings),
        # How long a roast keeps developing once cooling starts; unknown counts as 0.
        "coastSeconds": settings["cooling_coast_seconds"] or 0,
    }

    return render_template(
        "add_roast.html",
        profile=profile,
        profile_id=profile_id,
        settings=settings,
        start_conditions=START_CONDITION_LABELS,
        max_roast_time=format_mm_ss(settings["roast_time_max_s"]),
        roast_config=roast_config,
        minutes=minutes,
        target_temps=target_temps,
        target_first_crack=target_first_crack,
        target_development_time=target_development_time,
        values=values,
        error=error,
    )


def _own_artisan_roasts():
    """This account's roasts that came from Artisan, newest import last."""
    return [
        (record_id, record)
        for record_id, record in roast_records.items()
        if record.get("owner") == session["user_email"] and record.get("artisan")
    ]


def _already_imported(roast):
    """The id of the record this Artisan roast was saved as, or None."""
    for record_id, record in _own_artisan_roasts():
        if record["artisan"]["id"] == roast["id"]:
            return record_id
    return None


def _likely_roaster(roast):
    """The roaster this file is probably from: last time's answer, else the same name."""
    machine = roast["roaster"].lower()
    if not machine:
        return ""
    for _record_id, record in reversed(_own_artisan_roasts()):
        if (
            record["artisan"]["roaster"].lower() == machine
            and record.get("roaster_id") in roasters
        ):
            return record["roaster_id"]
    for roaster_id, roaster in roasters.items():
        if roaster["name"].lower() == machine:
            return roaster_id
    return ""


def _import_serializer():
    # The roast travels through the review form signed, so what is saved is what was read
    # from the file, with nothing kept on the server for a review that is abandoned.
    return URLSafeSerializer(app.secret_key, salt="artisan-import")


def _imported_record(roast, values):
    """The record to save for a reviewed Artisan roast. Raises ValueError on bad input.

    A roaster's limits describe what its profiles and the Add Roast form accept. This roast
    already happened, so only impossible values are refused.
    """
    date = validate_date(values["date"])
    bean_name = validate_bean_name(values["bean_name"])
    roaster_id = validate_roaster_id(values["roaster_id"], roasters, required=True)
    style = validate_profile_style(
        values["style"], PROFILE_STYLES, DEFAULT_PROFILE_STYLE
    )
    profile = None
    if values["profile_id"]:
        profile = roast_profiles.get(values["profile_id"])
        if profile is None or profile.get("owner") != session["user_email"]:
            raise ValueError("Choose a roast profile from the list, or none.")
        if profile.get("roaster_id") != roaster_id:
            raise ValueError(
                "That roast profile is for another roaster. Choose one for this roaster, "
                "or none."
            )
        if profile_settings(profile)["temp_unit"] != roast["temp_unit"]:
            raise ValueError(
                "That roast profile and this roast are in different temperature units, so "
                "they can't be compared. Choose another profile, or none."
            )
        style = profile_style(profile)
    green_weight = validate_green_weight(
        values["green_weight"], 1, MAX_IMPORTED_GREEN_WEIGHT_G
    )
    finished_weight = validate_finished_weight(
        values["finished_weight"], green_weight, 1
    )
    time_of_first_crack = validate_first_crack(
        values["first_crack"], roast["total_roast_time"], 1
    )

    # One row per minute, like every other roast; the longer of the roast and its profile.
    actual_temps = roast["minute_temps"]
    target_temps = calc.fill_forward(profile.get("temps") or []) if profile else []
    rows = max(len(actual_temps), len(target_temps))
    return {
        "date": date,
        "bean_name": bean_name,
        "bean_origin": "",
        "bean_variety": "",
        "bean_process": "",
        "start_condition": None,
        "ambient_temp": roast["ambient_temp"],
        "green_weight": green_weight,
        "finished_weight": finished_weight,
        "total_roast_time": roast["total_roast_time"],
        "time_of_first_crack": time_of_first_crack,
        "roast_profile_id": values["profile_id"] or None,
        "roaster_id": roaster_id,
        "profile_style": style,
        "temp_unit": roast["temp_unit"],
        "target_temps": target_temps + [None] * (rows - len(target_temps)),
        "actual_temps": actual_temps + [None] * (rows - len(actual_temps)),
        "artisan": {
            key: roast[key]
            for key in (
                "id",
                "roaster",
                "beans",
                "notes",
                "dry_end",
                "curve",
                "controls",
            )
        },
        "owner": session["user_email"],
    }


IMPORT_FIELDS = (
    "date",
    "bean_name",
    "green_weight",
    "finished_weight",
    "first_crack",
    "roaster_id",
    "profile_id",
    "style",
)


def _review_values(roast):
    """The review form's starting values: what the file says, blank where it says nothing."""
    return {
        "date": roast["date"] or "",
        "bean_name": roast["title"] or roast["beans"],
        "green_weight": format_optional_weight(roast["green_weight"]),
        "finished_weight": format_optional_weight(roast["finished_weight"]),
        "first_crack": format_optional_mm_ss(roast["time_of_first_crack"]),
        "roaster_id": _likely_roaster(roast),
        "profile_id": "",
        "style": DEFAULT_PROFILE_STYLE,
    }


def _choose_roast_file(error=None, existing_id=None):
    return render_template(
        "import_roast.html", roast=None, error=error, existing_id=existing_id
    )


@app.route("/roasts/import", methods=["GET", "POST"])
@login_required
def import_roast():
    """Log a roast from an Artisan file: choose the file, review what it says, save."""
    if request.method == "GET":
        return _choose_roast_file()

    try:
        upload = request.files.get("roast_file")
        signed_roast = request.form.get("roast")
    except RequestEntityTooLarge:
        return _choose_roast_file("This file is too big to be a single roast.")

    reviewed = signed_roast is not None
    if reviewed:
        try:
            roast = _import_serializer().loads(signed_roast)
        except BadSignature:
            return _choose_roast_file("That review has expired. Choose the file again.")
        values = {field: request.form.get(field, "").strip() for field in IMPORT_FIELDS}
    else:
        if upload is None or not upload.filename:
            return _choose_roast_file("Choose the .alog file that Artisan saved.")
        try:
            roast = read_artisan_roast(upload.read())
        except ArtisanFileError as exc:
            return _choose_roast_file(str(exc))
        units = TEMP_UNITS[roast["temp_unit"]]
        ambient = roast["ambient_temp"]
        if ambient is not None and not (
            units["ambient_min"] <= ambient <= units["ambient_max"]
        ):
            roast["ambient_temp"] = None
        signed_roast = _import_serializer().dumps(roast)
        values = _review_values(roast)

    existing_id = _already_imported(roast)
    if existing_id:
        return _choose_roast_file("You have already imported this roast.", existing_id)

    error = None
    if reviewed:
        try:
            record = _imported_record(roast, values)
        except ValueError as exc:
            error = str(exc)
        else:
            record_id = str(uuid.uuid4())
            roast_records[record_id] = record
            save_roast_records(roast_records)
            return redirect(url_for("roast_detail", record_id=record_id))

    return render_template(
        "import_roast.html",
        roast=roast,
        signed_roast=signed_roast,
        units=TEMP_UNITS[roast["temp_unit"]],
        total_roast_time=format_mm_ss(roast["total_roast_time"]),
        roaster_options=sorted_roasters(),
        style_options=PROFILE_STYLES,
        # A profile in another unit could never be compared with this roast.
        profile_options=[
            (profile_id, profile)
            for profile_id, profile in sorted_profiles()
            if profile_settings(profile)["temp_unit"] == roast["temp_unit"]
        ],
        values=values,
        error=error,
    )


@app.route("/profiles")
@login_required
def list_profiles():
    return render_template("profiles.html", profiles=sorted_profiles())


@app.route("/profiles/<profile_id>/favorite", methods=["POST"])
@login_required
def toggle_profile_favorite(profile_id):
    profile = roast_profiles.get(profile_id)
    if profile is None or profile.get("owner") != session["user_email"]:
        abort(404)

    profile["favorite"] = not profile.get("favorite", False)
    save_roast_profiles(roast_profiles)

    next_url = request.form.get("next")
    safe_targets = {url_for("list_profiles"), url_for("select_profile")}
    if next_url in safe_targets:
        return redirect(next_url)
    return redirect(url_for("list_profiles"))


@app.route("/profiles/new", methods=["GET", "POST"])
@app.route("/profiles/<profile_id>", methods=["GET", "POST"])
@login_required
def add_edit_profile(profile_id=None):
    existing_profile = None
    if profile_id is not None:
        existing_profile = roast_profiles.get(profile_id)
        if (
            existing_profile is None
            or existing_profile.get("owner") != session["user_email"]
        ):
            abort(404)

    # A profile's roaster and style are chosen at creation and can never change
    # afterwards: the roaster decides its rows, limits, and units, and the style what
    # its targets are shaped for.
    if existing_profile:
        roaster_id = existing_profile.get("roaster_id")
        style = profile_style(existing_profile)
        if request.method == "POST" and (
            request.form.get("roaster_id", roaster_id or "") != (roaster_id or "")
            or request.form.get("style", style) != style
        ):
            abort(400)
    elif request.method == "POST":
        roaster_id = request.form.get("roaster_id", "").strip()
        style_input = request.form.get("style", "").strip()
        style = style_input if style_input in PROFILE_STYLES else DEFAULT_PROFILE_STYLE
    else:
        roaster_id = request.args.get("roaster", "").strip()
        style_input = request.args.get("style", "").strip()
        style = style_input or DEFAULT_PROFILE_STYLE
        if not roaster_id or roaster_id not in roasters or style not in PROFILE_STYLES:
            # Step 1 of adding a profile: pick the roaster, which decides the form's rows,
            # and the style. A missing style means the default, so older links still work.
            error = None
            if roaster_id and roaster_id not in roasters:
                error = "Choose a roaster from the list."
            elif style not in PROFILE_STYLES:
                error = "Choose a profile style from the list."
            return render_template(
                "choose_roaster.html",
                roaster_options=sorted_roasters(),
                style_options=PROFILE_STYLES,
                error=error,
            )

    known_roaster_id = roaster_id if roaster_id in roasters else None
    grid_rows = settings_for(roasters, known_roaster_id)["profile_grid_minutes"]
    existing_temps = list(existing_profile["temps"]) if existing_profile else []
    # Never truncate a saved profile; pad it if its roaster's grid is now longer.
    rows = max(len(existing_temps), grid_rows)
    existing_temps += [None] * (rows - len(existing_temps))
    settings = settings_for(roasters, known_roaster_id, rows=rows)
    minutes = list(range(1, rows + 1))
    values = {
        "name": existing_profile["name"] if existing_profile else "",
        "temps": ["" if temp is None else str(temp) for temp in existing_temps],
        "target_first_crack": format_optional_mm_ss(
            existing_profile.get("target_first_crack") if existing_profile else None
        ),
        "target_development_time": format_optional_mm_ss(
            existing_profile.get("target_development_time")
            if existing_profile
            else None
        ),
    }
    error = None

    if request.method == "POST":
        values["name"] = request.form.get("name", "")
        values["temps"] = [request.form.get(f"temp_{minute}", "") for minute in minutes]
        values["target_first_crack"] = request.form.get("target_first_crack", "")
        values["target_development_time"] = request.form.get(
            "target_development_time", ""
        )

        try:
            name = validate_profile_name(values["name"])
            if not existing_profile:
                validate_roaster_id(roaster_id, roasters, required=True)
                validate_profile_style(
                    request.form.get("style", "").strip(),
                    PROFILE_STYLES,
                    DEFAULT_PROFILE_STYLE,
                )
            if settings["has_temp_readout"]:
                temps = [
                    validate_temperature(
                        value, settings["temp_min"], settings["temp_max"]
                    )
                    for value in values["temps"]
                ]
            else:
                temps = [None] * rows
            target_first_crack = validate_target_first_crack(
                values["target_first_crack"], settings["roast_time_max_s"]
            )
            target_development_time = validate_target_development_time(
                values["target_development_time"], settings["roast_time_max_s"]
            )
        except ValueError as exc:
            error = str(exc)
        else:
            saved_profile_id = profile_id or str(uuid.uuid4())
            favorite = (
                existing_profile.get("favorite", False) if existing_profile else False
            )
            owner = (
                existing_profile["owner"] if existing_profile else session["user_email"]
            )
            roast_profiles[saved_profile_id] = {
                "name": name,
                "roaster_id": roaster_id or None,
                "style": style,
                "temps": temps,
                "target_first_crack": target_first_crack,
                "target_development_time": target_development_time,
                "favorite": favorite,
                "owner": owner,
            }
            save_roast_profiles(roast_profiles)
            return redirect(url_for("list_profiles"))

    return render_template(
        "profile_form.html",
        profile_id=profile_id,
        settings=settings,
        wizard_config=None
        if existing_profile
        else wizard_config_for(settings, rows, style),
        style=style,
        style_text=PROFILE_STYLES[style],
        minutes=minutes,
        values=values,
        error=error,
    )


@app.route("/roasts/<record_id>/delete", methods=["GET", "POST"])
@login_required
def delete_roast(record_id):
    record = roast_records.get(record_id)
    if record is None or record.get("owner") != session["user_email"]:
        abort(404)

    if request.method == "POST":
        del roast_records[record_id]
        save_roast_records(roast_records)
        return redirect(url_for("view_roasts"))

    return render_template(
        "delete_roast_confirm.html", record=record, record_id=record_id
    )


@app.route("/profiles/<profile_id>/delete", methods=["GET", "POST"])
@login_required
def delete_profile(profile_id):
    profile = roast_profiles.get(profile_id)
    if profile is None or profile.get("owner") != session["user_email"]:
        abort(404)

    if request.method == "POST":
        del roast_profiles[profile_id]
        save_roast_profiles(roast_profiles)
        return redirect(url_for("list_profiles"))

    referencing_roast_count = sum(
        1
        for record in roast_records.values()
        if record.get("roast_profile_id") == profile_id
    )
    return render_template(
        "delete_profile_confirm.html",
        profile=profile,
        referencing_roast_count=referencing_roast_count,
    )


def main():
    app.run(debug=True, host="0.0.0.0")


if __name__ == "__main__":
    main()
