"""Runs the register steps directly against YOUR database and prints the real error.
No browser, no web server involved.   Run from backend/:  python debug_register.py
It creates a test user and deletes it again."""
import traceback

from werkzeug.security import generate_password_hash

from app import create_app
from app.models import User, db

app = create_app()
print("App code loaded from:", app.root_path)
print("Database:", app.config["SQLALCHEMY_DATABASE_URI"].split("@")[-1])

with app.app_context():
    try:
        print("Step 1: look up an email ...")
        User.query.filter_by(email="debug-test@example.com").first()
        print("   OK")

        print("Step 2: insert a user ...")
        u = User(name="Debug", email="debug-test@example.com",
                 password_hash=generate_password_hash("password123"))
        db.session.add(u)
        db.session.commit()
        print("   OK, new id =", u.id)

        print("Step 3: delete the test user ...")
        db.session.delete(u)
        db.session.commit()
        print("   OK")
        print("\nRESULT: the database side of registering works.")
        print("The 500 is coming from the web layer - see the notes I sent.")
    except Exception:
        db.session.rollback()
        print("\nRESULT: FAILED. This is the real error:\n")
        traceback.print_exc()
