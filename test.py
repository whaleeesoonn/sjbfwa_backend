import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import get_db
from models.models import Admin
from routes.admin import router


VALID_ADMIN = {
    "name": "Maria Santos",
    "email": "maria.santos@example.com",
    "username": "maria_admin",
    "password": "SecurePass123",
    "confirm_password": "SecurePass123",
}


def build_test_app(engine):
    session_factory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
    )

    app = FastAPI()
    app.include_router(router)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return app, session_factory


class AdminAuthTestCase(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Admin.__table__.create(bind=self.engine)
        self.app, self.session_factory = build_test_app(self.engine)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.engine.dispose()

    def admin_count(self):
        db = self.session_factory()
        try:
            return db.query(Admin).count()
        finally:
            db.close()

    def test_setup_status_reports_missing_admin(self):
        response = self.client.get("/admin/setup-status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "success": True,
                "admin_exists": False,
                "setup_required": True,
            },
        )

    def test_first_admin_setup_then_login(self):
        response = self.client.post("/admin/setup", json=VALID_ADMIN)
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["success"])
        self.assertNotIn("password_hash", response.json())
        self.assertNotIn("salt", response.json())

        status = self.client.get("/admin/setup-status").json()
        self.assertTrue(status["admin_exists"])
        self.assertFalse(status["setup_required"])

        db = self.session_factory()
        try:
            admin = db.query(Admin).one()
            self.assertEqual(admin.name, VALID_ADMIN["name"])
            self.assertEqual(admin.username, VALID_ADMIN["username"])
            self.assertEqual(admin.email, VALID_ADMIN["email"])
            self.assertNotEqual(admin.password_hash, VALID_ADMIN["password"])
            self.assertFalse(admin.password_hash.startswith("SecurePass"))
            self.assertTrue(admin.salt)
        finally:
            db.close()

        wrong = self.client.post(
            "/admin/login",
            json={"username": VALID_ADMIN["username"], "password": "WrongPass123"},
        )
        self.assertEqual(wrong.status_code, 401)

        login = self.client.post(
            "/admin/login",
            json={"username": VALID_ADMIN["username"], "password": VALID_ADMIN["password"]},
        )
        self.assertEqual(login.status_code, 200)
        body = login.json()
        self.assertTrue(body["access_token"])
        self.assertEqual(body["role"], "admin")
        self.assertEqual(body["name"], VALID_ADMIN["name"])
        self.assertNotIn("password_hash", body)
        self.assertNotIn("salt", body)

    def test_login_accepts_email(self):
        self.client.post("/admin/setup", json=VALID_ADMIN)

        response = self.client.post(
            "/admin/login",
            json={"username": VALID_ADMIN["email"], "password": VALID_ADMIN["password"]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["access_token"])

    def test_second_admin_registration_is_rejected(self):
        self.assertEqual(self.client.post("/admin/setup", json=VALID_ADMIN).status_code, 201)

        second = dict(VALID_ADMIN)
        second.update(
            {
                "name": "Second Admin",
                "email": "second.admin@example.com",
                "username": "second_admin",
            }
        )

        response = self.client.post("/admin/setup", json=second)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.admin_count(), 1)

    def test_setup_validation_rejects_invalid_fields(self):
        invalid_payloads = [
            {**VALID_ADMIN, "email": "not-an-email"},
            {**VALID_ADMIN, "username": "x"},
            {**VALID_ADMIN, "password": "short1", "confirm_password": "short1"},
            {**VALID_ADMIN, "password": "onlyletters", "confirm_password": "onlyletters"},
            {**VALID_ADMIN, "confirm_password": "DifferentPass123"},
            {**VALID_ADMIN, "name": "A"},
        ]

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post("/admin/setup", json=payload)
                self.assertEqual(response.status_code, 422)

        self.assertEqual(self.admin_count(), 0)

    def test_concurrent_setup_creates_only_one_admin(self):
        second = {
            "name": "Second Admin",
            "email": "second.admin@example.com",
            "username": "second_admin",
            "password": "AnotherPass123",
            "confirm_password": "AnotherPass123",
        }
        barrier = threading.Barrier(2)

        def submit(payload):
            barrier.wait()
            return self.client.post("/admin/setup", json=payload).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, [VALID_ADMIN, second]))

        self.assertEqual(sorted(results), [201, 409])
        self.assertEqual(self.admin_count(), 1)

    def test_admin_survives_new_session(self):
        self.client.post("/admin/setup", json=VALID_ADMIN)

        db = self.session_factory()
        try:
            self.assertEqual(db.query(Admin).count(), 1)
        finally:
            db.close()

        app, session_factory = build_test_app(self.engine)
        client = TestClient(app)
        try:
            response = client.post(
                "/admin/login",
                json={
                    "username": VALID_ADMIN["username"],
                    "password": VALID_ADMIN["password"],
                },
            )
            self.assertEqual(response.status_code, 200)
        finally:
            client.close()


class AdminPersistenceTestCase(unittest.TestCase):
    def test_admin_persists_in_database_file(self):
        handle, path = tempfile.mkstemp(suffix=".db")
        os.close(handle)

        try:
            engine = create_engine(
                f"sqlite:///{path}",
                connect_args={"check_same_thread": False},
            )
            Admin.__table__.create(bind=engine)
            app, _ = build_test_app(engine)
            client = TestClient(app)
            try:
                response = client.post("/admin/setup", json=VALID_ADMIN)
                self.assertEqual(response.status_code, 201)
            finally:
                client.close()
            engine.dispose()

            restarted_engine = create_engine(
                f"sqlite:///{path}",
                connect_args={"check_same_thread": False},
            )
            app, _ = build_test_app(restarted_engine)
            client = TestClient(app)
            try:
                status = client.get("/admin/setup-status").json()
                self.assertTrue(status["admin_exists"])

                response = client.post(
                    "/admin/login",
                    json={
                        "username": VALID_ADMIN["username"],
                        "password": VALID_ADMIN["password"],
                    },
                )
                self.assertEqual(response.status_code, 200)
            finally:
                client.close()
            restarted_engine.dispose()
        finally:
            os.remove(path)


if __name__ == "__main__":
    unittest.main()
