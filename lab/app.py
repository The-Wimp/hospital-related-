from flask import (
    Flask, render_template, request, redirect, url_for, session, flash
)
from flask_sqlalchemy import SQLAlchemy
# pip install flask_sqlalchemy
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import text, func
from datetime import datetime, date
import json
import os

# =========================================================
# Flask setup
# =========================================================
app = Flask(__name__)
app.secret_key = "supersecretkey"
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///ehr.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

# =========================================================
# Models
# =========================================================
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(50), nullable=False)  # admin, doctor, technician

    def set_password(self, password):
        self.password = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password, password)

class Patient(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    uhid = db.Column(db.String(50), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    age = db.Column(db.Integer, nullable=False)
    gender = db.Column(db.String(10), nullable=False)
    lab_requests = db.relationship("LabRequest", backref="patient", lazy=True)

class LabRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    patient_id = db.Column(db.Integer, db.ForeignKey("patient.id"))
    test_name = db.Column(db.String(100), nullable=False)
    sample_type = db.Column(db.String(50), nullable=True)
    status = db.Column(db.String(20), default="Pending")  # Doctor sees status; Admin read-only
    lab = db.Column(db.String(50), nullable=True)

    # Dates
    requested_at = db.Column(db.DateTime)              # auto when doctor creates
    date_of_receiving = db.Column(db.Date)             # technician fills
    date_of_reporting = db.Column(db.Date)             # technician fills

    # Microbiology free-text fields
    findings = db.Column(db.Text)
    abnormal_findings = db.Column(db.Text)
    impression = db.Column(db.Text)  # store raw; tail is added only when rendering report

    # Structured JSON blob for Biochemistry / Pathology, etc.
    structured_report = db.Column(db.Text)  # JSON string (section/values)

# =========================================================
# Hardcoded lab passwords (per-department)
# =========================================================
LAB_PASSWORDS = {
    "biochemistry": "biochem123",
    "microbiology": "micro123",
    "pathology": "patho123",
}

# =========================================================
# Master lab test dictionary (Doctor selection)
# =========================================================
MICRO_SECTIONS = {
    "Wet Mounts / Stainings": [
        "Grams staining",
        "Acid-fast staining",
        "Hanging drop",
        "KOH mount",
        "India ink staining",
        "Stool ova and cysts",
    ],
    "Culture and Sensitivity – Bacterial": [
        "Urine", "Pus", "Sputum", "Blood", "Stool",
        "Wound swab", "Throat swab", "Conjunctival swab",
        "Vaginal swab", "Tissue culture", "Cerebrospinal fluid (CSF)",
        "Synovial fluid culture", "Ascitic fluid culture",
        "Pericardial fluid for culture", "Amniotic fluid for culture",
        "Any other fluids for culture",
    ],
    "Culture – Fungal": ["Any specimen"],
    "Serology": [
        "HIV – Rapid", "HBsAg – Rapid", "HCV – Rapid", "Dengue – ELISA",
        "Rheumatoid factor", "Anti-Streptolysin O", "C-Reactive Protein", "Widal test"
    ],
}

BIOCHEM_SECTIONS = {
    "Kidney Function Test": ["Glucose", "Urea", "Creatinine"],
    "Liver Function Test": [
        "Total Bilirubin", "Direct Bilirubin", "Indirect Bilirubin",
        "Total Protein", "Albumin", "SGOT", "SGPT", "Alkaline Phosphatase"
    ],
    "Lipid Profile": ["Total Cholesterol", "HDL", "LDL", "Triglycerides", "VLDL", "TC/HDL Ratio"],
    "Serum Electrolytes": ["Sodium", "Potassium", "Chloride", "Calcium", "Magnesium", "Phosphorus"],
    "Pancreatic Function Test": ["Serum Lipase", "Amylase"],
    "Cardiac Markers": ["Troponin -I", "Troponin -T", "LDH"],
    "Thyroid Function Test": ["TSH", "T3", "T4"],
    "Miscellaneous": ["Uric Acid", "HbA1c", "ADA", "INR", "UIBC"],
}

PATHO_SECTIONS = {
    "Pathology Reporting": [
        "Name of surgery",
        "Nature of specimen",
        "Intraoperative findings",
        "Gross findings",
        "Microscopic examination",
        "Signature of the reporting doctor",
    ]
}

LAB_TESTS = {
    "microbiology": MICRO_SECTIONS,
    "biochemistry": BIOCHEM_SECTIONS,
    "pathology": PATHO_SECTIONS,
}

# Placeholders for units (kept generic per your request)
BIOCHEM_UNITS = {}  # show "(unit)" placeholders in UI

# Tail for impressions (rendered only in final report view)
IMPRESSION_TAIL = "Correlate with clinical diagnosis/clinician."

# =========================================================
# Jinja helpers
# =========================================================
@app.template_filter("json_loads")
def json_loads_filter(s):
    try:
        if not s:
            return {}
        if isinstance(s, str):
            return json.loads(s)
        return s
    except Exception:
        return {}

@app.template_filter("fmt_dt")
def fmt_dt(dt):
    if not dt:
        return "-"
    return dt.strftime("%Y-%m-%d %H:%M")

@app.template_filter("fmt_d")
def fmt_d(d):
    if not d:
        return "-"
    if isinstance(d, (datetime, )):
        d = d.date()
    return d.strftime("%Y-%m-%d")

# =========================================================
# Utilities / bootstrap (auto-migrate)
# =========================================================
def ensure_schema_upgrades():
    """Create tables and backfill new columns if you run this on an old DB."""
    db.create_all()

    # PRAGMA returns columns for table names — but table might be empty or old; try-catch
    try:
        cols = db.session.execute(text("PRAGMA table_info(lab_request)")).fetchall()
        col_names = {c[1] for c in cols}
    except Exception:
        col_names = set()

    new_cols = {
        "findings": "TEXT",
        "abnormal_findings": "TEXT",
        "impression": "TEXT",
        "structured_report": "TEXT",
        "requested_at": "DATETIME",
        "date_of_receiving": "DATE",
        "date_of_reporting": "DATE",
        "lab": "VARCHAR(50)",
    }
    for col, typ in new_cols.items():
        if col not in col_names:
            try:
                db.session.execute(text(f"ALTER TABLE lab_request ADD COLUMN {col} {typ}"))
            except Exception:
                # if DB is very old or different, ignore errors (safe)
                pass
    db.session.commit()

def ensure_default_users():
    """Seed admin/doctor/tech if they don't exist."""
    defaults = [
        ("admin", "admin123", "admin"),
        ("doctor", "doc123", "doctor"),
        ("tech", "tech123", "technician")
    ]
    for u, pwd, role in defaults:
        if not User.query.filter_by(username=u).first():
            user = User(username=u, role=role)
            user.set_password(pwd)
            db.session.add(user)
    db.session.commit()

def require_login():
    return "user_id" in session

def get_biochem_section_for_test(test_name: str):
    for sec, params in BIOCHEM_SECTIONS.items():
        if test_name in params:
            return sec
    return None

# =========================================================
# Auth / Core navigation (kept as-is)
# =========================================================
@app.route("/")
def home():
    if "user_id" in session:
        role = session.get("role")
        if role == "admin":
            return redirect(url_for("dashboard_admin"))
        elif role == "doctor":
            return redirect(url_for("dashboard_doctor"))
        elif role == "technician":
            return redirect(url_for("technician_select_lab"))
    return redirect(url_for("login"))

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = User.query.filter_by(username=request.form["username"]).first()
        if user and user.check_password(request.form["password"]):
            session["user_id"] = user.id
            session["role"] = user.role
            return redirect(url_for("home"))
        flash("Invalid credentials", "error")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# =========================================================
# Admin
# =========================================================
@app.route("/dashboard/admin", methods=["GET", "POST"])
def dashboard_admin():
    if not require_login() or session.get("role") != "admin":
        return redirect(url_for("login"))

    # Old feature kept: add patient
    if request.method == "POST" and request.form.get("add_patient"):
        try:
            p = Patient(
                uhid=request.form["uhid"].strip(),
                name=request.form["name"].strip(),
                age=int(request.form["age"]),
                gender=request.form["gender"]
            )
            db.session.add(p)
            db.session.commit()
            flash("Patient added.", "success")
        except Exception as e:
            db.session.rollback()
            flash("UHID must be unique.", "error")
        return redirect(url_for("dashboard_admin"))

    # Search patients (old feature preserved)
    query = request.args.get("q", "").strip()
    patients_q = Patient.query
    if query:
        patients_q = patients_q.filter(
            (Patient.name.ilike(f"%{query}%")) | (Patient.uhid.ilike(f"%{query}%"))
        )
    patients = patients_q.order_by(Patient.name).all()

    # Summary cards
    total_requests = db.session.query(func.count(LabRequest.id)).scalar() or 0
    pending_requests = db.session.query(func.count(LabRequest.id)).filter(LabRequest.status == "Pending").scalar() or 0
    completed_requests = db.session.query(func.count(LabRequest.id)).filter(LabRequest.status == "Completed").scalar() or 0

    today_start = datetime.combine(date.today(), datetime.min.time())
    today_end = datetime.combine(date.today(), datetime.max.time())
    todays_requests = db.session.query(func.count(LabRequest.id)).filter(
        LabRequest.requested_at >= today_start,
        LabRequest.requested_at <= today_end
    ).scalar() or 0

    # Read-only full request list (latest first)
    reqs = db.session.query(LabRequest).order_by(LabRequest.id.desc()).all()
    requests_view = []
    for r in reqs:
        requests_view.append({
            "id": r.id,
            "patient_name": f"{r.patient.uhid} — {r.patient.name}" if r.patient else "Unknown",
            "department": r.lab.capitalize() if r.lab else "-",
            "test_name": r.test_name,
            "requested_at": r.requested_at.strftime("%Y-%m-%d %H:%M") if r.requested_at else "-",
            "date_of_receiving": r.date_of_receiving.strftime("%Y-%m-%d") if r.date_of_receiving else "-",
            "date_of_reporting": r.date_of_reporting.strftime("%Y-%m-%d") if r.date_of_reporting else "-",
            "status": r.status or "-",
            "id_only": r.id
        })

    return render_template(
        "dashboard_admin.html",
        patients=patients,
        query=query,
        total_requests=total_requests,
        pending_requests=pending_requests,
        completed_requests=completed_requests,
        todays_requests=todays_requests,
        requests=requests_view
    )

# =========================================================
# Doctor
# =========================================================
@app.route("/dashboard/doctor", methods=["GET", "POST"])
def dashboard_doctor():
    if not require_login() or session.get("role") != "doctor":
        return redirect(url_for("login"))

    # Search patients
    query = request.args.get("q", "").strip()
    patients_q = Patient.query
    if query:
        patients_q = patients_q.filter(
            (Patient.name.ilike(f"%{query}%")) | (Patient.uhid.ilike(f"%{query}%"))
        )
    patients = patients_q.order_by(Patient.name).all()

    # Add new patient (kept)
    if request.method == "POST" and request.form.get("add_patient"):
        try:
            p = Patient(
                uhid=request.form["uhid"].strip(),
                name=request.form["name"].strip(),
                age=int(request.form["age"]),
                gender=request.form["gender"]
            )
            db.session.add(p)
            db.session.commit()
            flash("Patient added.", "success")
        except Exception:
            db.session.rollback()
            flash("UHID must be unique.", "error")
        return redirect(url_for("dashboard_doctor"))

    # Create lab requests (department-aware)
    if request.method == "POST" and request.form.get("create_request"):
        try:
            patient_id = int(request.form["patient_id"])
        except Exception:
            flash("Select a patient.", "error")
            return redirect(url_for("dashboard_doctor"))

        sample_type = request.form.get("sample_type", "").strip()
        selected = request.form.getlist("tests")
        if not selected:
            flash("Select at least one test.", "error")
            return redirect(url_for("dashboard_doctor"))

        now = datetime.now()
        created = 0
        for val in selected:
            try:
                lab, test_name = val.split("|", 1)
                lab = lab.lower().strip()
            except ValueError:
                continue

            # Only mapped departments (safety)
            if lab not in LAB_TESTS:
                continue

            lr = LabRequest(
                patient_id=patient_id,
                test_name=test_name.strip(),
                sample_type=sample_type or None,
                lab=lab,
                status="Pending",
                requested_at=now
            )
            db.session.add(lr)
            created += 1
        db.session.commit()
        flash(f"Created {created} lab request(s).", "success")
        return redirect(url_for("dashboard_doctor"))

    return render_template("dashboard_doctor.html", patients=patients, lab_tests=LAB_TESTS, query=query)

# =========================================================
# Technician (single dashboard, dynamic by department)
# =========================================================
@app.route("/technician/select")
def technician_select_lab():
    if not require_login() or session.get("role") != "technician":
        return redirect(url_for("login"))
    return render_template("select_lab.html")

@app.route("/technician/<lab>/password", methods=["GET", "POST"])
def technician_lab_password(lab):
    if not require_login() or session.get("role") != "technician":
        return redirect(url_for("login"))
    lab = lab.lower()
    if lab not in LAB_PASSWORDS:
        flash("Unknown lab.", "error")
        return redirect(url_for("technician_select_lab"))

    if request.method == "POST":
        pwd = request.form.get("lab_password", "")
        if pwd == LAB_PASSWORDS[lab]:
            allowed = set(session.get("labs_allowed", []))
            allowed.add(lab)
            session["labs_allowed"] = list(allowed)
            return redirect(url_for("technician_lab_dashboard", lab=lab))
        else:
            flash("Incorrect lab password.", "error")

    return render_template("lab_password.html", lab=lab)

@app.route("/technician/<lab>/dashboard", methods=["GET", "POST"])
def technician_lab_dashboard(lab):
    if not require_login() or session.get("role") != "technician":
        return redirect(url_for("login"))

    lab = lab.lower()
    if lab not in LAB_PASSWORDS:
        flash("Unknown lab.", "error")
        return redirect(url_for("technician_select_lab"))

    allowed = set(session.get("labs_allowed", []))
    if lab not in allowed:
        return redirect(url_for("technician_lab_password", lab=lab))

    # Save one request's report
    if request.method == "POST":
        try:
            req_id = int(request.form["req_id"])
        except Exception:
            flash("Invalid request.", "error")
            return redirect(url_for("technician_lab_dashboard", lab=lab))

        lr = LabRequest.query.get_or_404(req_id)
        if lr.lab != lab:
            flash("Cannot modify another department's request.", "error")
            return redirect(url_for("technician_lab_dashboard", lab=lab))

        # Common date fields (all departments)
        dorcv = request.form.get("date_of_receiving", "").strip()
        dorpt = request.form.get("date_of_reporting", "").strip()
        lr.date_of_receiving = datetime.strptime(dorcv, "%Y-%m-%d").date() if dorcv else None
        lr.date_of_reporting = datetime.strptime(dorpt, "%Y-%m-%d").date() if dorpt else None

        # Department-specific storage
        if lab == "microbiology":
            # Free text fields (tail ONLY shown in report; NOT stored here)
            lr.findings = (request.form.get("findings", "") or "").strip() or None
            lr.abnormal_findings = (request.form.get("abnormal_findings", "") or "").strip() or None
            lr.impression = (request.form.get("impression", "") or "").strip() or None

        elif lab == "biochemistry":
            # Locate the section that contains the requested test
            section_name = get_biochem_section_for_test(lr.test_name)
            report = {"section": section_name or "Biochemistry", "values": {}}

            # Collect all params for that section; highlight handled in template
            if section_name:
                for p in BIOCHEM_SECTIONS[section_name]:
                    key = f"bio__{p}"
                    report["values"][p] = request.form.get(key, "").strip() or None
            else:
                # fallback: collect any bio__* posted values
                for k, v in request.form.items():
                    if k.startswith("bio__"):
                        label = k.replace("bio__", "", 1)
                        report["values"][label] = v.strip() or None

            lr.structured_report = json.dumps(report)

        elif lab == "pathology":
            # Capture all free-text reporting fields (no impression)
            patho = {
                "Name of surgery": request.form.get("path__Name of surgery", "").strip() or None,
                "Nature of specimen": request.form.get("path__Nature of specimen", "").strip() or None,
                "Intraoperative findings": request.form.get("path__Intraoperative findings", "").strip() or None,
                "Gross findings": request.form.get("path__Gross findings", "").strip() or None,
                "Microscopic examination": request.form.get("path__Microscopic examination", "").strip() or None,
                "Signature of the reporting doctor": request.form.get("path__Signature of the reporting doctor", "").strip() or None,
            }
            lr.structured_report = json.dumps({"section": "Pathology Reporting", "values": patho})

        # Mark as completed
        lr.status = "Completed"
        db.session.commit()
        flash("Report saved.", "success")
        return redirect(url_for("technician_lab_dashboard", lab=lab))

    # GET — show only this lab's requests
    pending = LabRequest.query.filter_by(lab=lab, status="Pending").order_by(LabRequest.id.desc()).all()
    completed = LabRequest.query.filter_by(lab=lab, status="Completed").order_by(LabRequest.id.desc()).all()
    lab_title = lab.capitalize()

    # Pass biochem sections for dynamic rendering
    return render_template(
        "dashboard_tech.html",
        lab=lab, lab_title=lab_title,
        pending=pending, completed=completed,
        biochem_sections=BIOCHEM_SECTIONS,
        impression_tail=IMPRESSION_TAIL,
    )

@app.route("/dashboard/technician")
def dashboard_tech_legacy():
    # legacy redirect to the new select screen
    return redirect(url_for("technician_select_lab"))

# =========================================================
# Patient History (doctor/admin can view)
# =========================================================
@app.route("/patient/<int:patient_id>/history")
def patient_history(patient_id):
    if not require_login():
        return redirect(url_for("login"))
    patient = Patient.query.get_or_404(patient_id)

    # Optional date range filter
    start = request.args.get("start", "").strip()
    end = request.args.get("end", "").strip()

    q = LabRequest.query.filter_by(patient_id=patient.id)

    if start:
        try:
            start_dt = datetime.strptime(start, "%Y-%m-%d")
            q = q.filter(LabRequest.requested_at >= start_dt)
        except Exception:
            pass
    if end:
        try:
            end_dt = datetime.strptime(end, "%Y-%m-%d")
            end_dt = datetime.combine(end_dt, datetime.max.time())  # inclusive
            q = q.filter(LabRequest.requested_at <= end_dt)
        except Exception:
            pass

    # newest first by requested_at then id
    requests = q.order_by(LabRequest.requested_at.desc().nullslast(), LabRequest.id.desc()).all()
    role = session.get("role")
    return render_template(
        "patient_history.html",
        patient=patient,
        requests=requests,
        role=role,
        impression_tail=IMPRESSION_TAIL,  # so templates can append tail ONLY in report view
    )

# =========================================================
# Bootstrap
# =========================================================
with app.app_context():
    ensure_schema_upgrades()   # << auto-migrate columns if needed
    ensure_default_users()     # << seed admin/doctor/tech if missing

if __name__ == "__main__":
    # host/port can be customized if needed
    app.run(debug=True)
