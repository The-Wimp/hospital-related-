# reset_db.py
from app import db, User, app
from werkzeug.security import generate_password_hash

with app.app_context():
    print("🔄 Dropping and recreating database...")
    db.drop_all()
    db.create_all()

    # ✅ Default users
    admin = User(username="admin", password=generate_password_hash("admin123"), role="admin")
    doctor = User(username="doctor", password=generate_password_hash("doc123"), role="doctor")
    tech = User(username="tech", password=generate_password_hash("tech123"), role="technician")

    db.session.add_all([admin, doctor, tech])
    db.session.commit()

    print("✅ Database reset complete with default users:")
    print("   - admin / admin123 (Admin)")
    print("   - doctor / doc123 (Doctor)")
    print("   - tech / tech123 (Technician)")
