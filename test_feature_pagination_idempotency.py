import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth.dependencies import get_current_admin
from database import Base, get_db
from models.models import (
    DuesRecord,
    GrantRecord,
    IdempotencyKey,
    LoanRecord,
    PenaltyRecord,
    SavingsRecord,
    addMember,
)
from routes.finance import router as finance_router
from routes.members import router as members_router
from services.idempotency import hash_request, run_idempotent


def build_test_app(engine):
    session_factory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
    )

    app = FastAPI()
    app.include_router(members_router)
    app.include_router(finance_router)

    def override_get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = lambda: {
        "sub": "admin@example.com",
        "role": "admin",
    }
    return app, session_factory


class FeatureTestCase(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        self.engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        Base.metadata.create_all(bind=self.engine)
        self.app, self.session_factory = build_test_app(self.engine)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.engine.dispose()
        try:
            os.remove(self.db_path)
        except OSError:
            pass

    def seed_member(self, member_id="SJB-001", name="Juan Dela Cruz"):
        db = self.session_factory()
        try:
            db.add(
                addMember(
                    MemberID=member_id,
                    fullname=name,
                    password_hash="x",
                )
            )
            db.commit()
        finally:
            db.close()

    def count(self, model):
        db = self.session_factory()
        try:
            return db.query(model).count()
        finally:
            db.close()

    # --- Idempotency -------------------------------------------------

    def test_savings_same_key_replays_without_duplicate(self):
        self.seed_member()
        payload = {"type": "Deposit", "amount": 150.0, "date": "2026-01-10"}
        headers = {"Idempotency-Key": "savings-key-1"}

        first = self.client.post("/finance/SJB-001/savings", json=payload, headers=headers)
        second = self.client.post("/finance/SJB-001/savings", json=payload, headers=headers)

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(self.count(SavingsRecord), 1)
        self.assertEqual(first.json()["savings"], 150.0)

    def test_same_key_different_payload_is_rejected(self):
        self.seed_member()
        headers = {"Idempotency-Key": "savings-key-mismatch"}
        self.client.post(
            "/finance/SJB-001/savings",
            json={"type": "Deposit", "amount": 100.0, "date": "2026-01-10"},
            headers=headers,
        )
        response = self.client.post(
            "/finance/SJB-001/savings",
            json={"type": "Deposit", "amount": 200.0, "date": "2026-01-10"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.count(SavingsRecord), 1)

    def test_new_key_allows_identical_intentional_transaction(self):
        self.seed_member()
        payload = {"type": "Deposit", "amount": 100.0, "date": "2026-01-10"}
        self.client.post(
            "/finance/SJB-001/savings",
            json=payload,
            headers={"Idempotency-Key": "key-a"},
        )
        second = self.client.post(
            "/finance/SJB-001/savings",
            json=payload,
            headers={"Idempotency-Key": "key-b"},
        )
        self.assertEqual(second.status_code, 200)
        self.assertEqual(self.count(SavingsRecord), 2)

    def test_failed_request_releases_key_for_retry(self):
        self.seed_member()
        headers = {"Idempotency-Key": "withdraw-fail"}
        failed = self.client.post(
            "/finance/SJB-001/savings",
            json={"type": "Withdrawal", "amount": 100.0, "date": "2026-01-10"},
            headers=headers,
        )
        self.assertEqual(failed.status_code, 400)
        self.assertEqual(self.count(IdempotencyKey), 0)

        retry = self.client.post(
            "/finance/SJB-001/savings",
            json={"type": "Deposit", "amount": 50.0, "date": "2026-01-10"},
            headers=headers,
        )
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(self.count(SavingsRecord), 1)

    def test_all_finance_categories_support_idempotency(self):
        self.seed_member()
        cases = [
            ("/finance/SJB-001/loan", {"type": "New Loan", "amount": 1000, "date": "2026-01-01"}),
            ("/finance/SJB-001/dues", {"month": "January", "amount": 100, "date": "2026-01-05"}),
            (
                "/finance/SJB-001/grants",
                {"type": "Deposit", "purpose": "Medical", "amount": 300, "date": "2026-01-06"},
            ),
            (
                "/finance/SJB-001/penalties",
                {"reason": "Late dues", "amount": 50, "status": "Paid", "date": "2026-01-07"},
            ),
            ("/finance/SJB-001/savings", {"type": "Deposit", "amount": 200, "date": "2026-01-08"}),
        ]
        for index, (url, payload) in enumerate(cases):
            with self.subTest(url=url):
                headers = {"Idempotency-Key": f"cat-key-{index}"}
                first = self.client.post(url, json=payload, headers=headers)
                second = self.client.post(url, json=payload, headers=headers)
                self.assertEqual(first.status_code, 200, first.text)
                self.assertEqual(second.status_code, 200)
                self.assertEqual(first.json(), second.json())

        self.assertEqual(self.count(LoanRecord), 1)
        self.assertEqual(self.count(DuesRecord), 1)
        self.assertEqual(self.count(GrantRecord), 1)
        self.assertEqual(self.count(SavingsRecord), 1)

        db = self.session_factory()
        try:
            self.assertEqual(
                db.query(PenaltyRecord)
                .filter(PenaltyRecord.source == "Manual")
                .count(),
                1,
            )
        finally:
            db.close()

    def test_member_creation_idempotency(self):
        payload = {
            "MemberID": "SJB-500",
            "fullname": "Maria Clara",
            "date_joined": "2026-02-01",
            "password": "secret123",
        }
        headers = {"Idempotency-Key": "member-key-1"}
        first = self.client.post("/member/", json=payload, headers=headers)
        second = self.client.post("/member/", json=payload, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json(), second.json())

        db = self.session_factory()
        try:
            self.assertEqual(db.query(addMember).count(), 1)
        finally:
            db.close()

        mismatch = self.client.post(
            "/member/",
            json={**payload, "fullname": "Someone Else"},
            headers=headers,
        )
        self.assertEqual(mismatch.status_code, 409)

    def test_concurrent_idempotent_requests_create_one_record(self):
        self.seed_member()
        headers = {"Idempotency-Key": "concurrent-key"}
        payload = {"type": "Deposit", "amount": 75.0, "date": "2026-01-10"}
        barrier = threading.Barrier(2)

        def submit(_):
            client = TestClient(self.app)
            try:
                barrier.wait()
                return client.post(
                    "/finance/SJB-001/savings", json=payload, headers=headers
                ).status_code
            finally:
                client.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(submit, [1, 2]))

        self.assertIn(200, statuses)
        for status in statuses:
            self.assertIn(status, (200, 409))
        self.assertEqual(self.count(SavingsRecord), 1)

    # --- Members pagination -----------------------------------------

    def seed_members(self, total=25):
        db = self.session_factory()
        try:
            for index in range(1, total + 1):
                db.add(
                    addMember(
                        MemberID=f"SJB-{index:03d}",
                        fullname=f"Member {index:02d}",
                        password_hash="x",
                    )
                )
            db.commit()
        finally:
            db.close()

    def test_members_pagination_and_search(self):
        self.seed_members(25)

        first = self.client.get("/member/", params={"page": 1, "limit": 10})
        self.assertEqual(first.status_code, 200)
        body = first.json()
        self.assertEqual(body["total"], 25)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["limit"], 10)
        self.assertEqual(body["total_pages"], 3)
        self.assertEqual(len(body["items"]), 10)
        self.assertEqual(body["items"][0]["MemberID"], "SJB-001")

        third = self.client.get("/member/", params={"page": 3, "limit": 10}).json()
        self.assertEqual(len(third["items"]), 5)
        self.assertEqual(third["items"][-1]["MemberID"], "SJB-025")

        # No duplicates across pages.
        all_ids = []
        for page in range(1, 4):
            items = self.client.get(
                "/member/", params={"page": page, "limit": 10}
            ).json()["items"]
            all_ids.extend(item["MemberID"] for item in items)
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertEqual(len(all_ids), 25)

        by_id = self.client.get(
            "/member/", params={"page": 1, "limit": 10, "search": "SJB-007"}
        ).json()
        self.assertEqual(by_id["total"], 1)
        self.assertEqual(by_id["items"][0]["MemberID"], "SJB-007")

        by_name = self.client.get(
            "/member/", params={"page": 1, "limit": 10, "search": "member 1"}
        ).json()
        self.assertEqual(by_name["total"], 10)  # Member 10-19

        empty = self.client.get(
            "/member/", params={"page": 1, "limit": 10, "search": "nobody-xyz"}
        ).json()
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["items"], [])
        self.assertEqual(empty["total_pages"], 1)

        # Legacy callers still receive a plain array.
        legacy = self.client.get("/member/")
        self.assertEqual(legacy.status_code, 200)
        self.assertIsInstance(legacy.json(), list)
        self.assertEqual(len(legacy.json()), 25)

    def test_members_empty_database(self):
        body = self.client.get("/member/", params={"page": 1, "limit": 10}).json()
        self.assertEqual(body["total"], 0)
        self.assertEqual(body["items"], [])
        self.assertEqual(body["total_pages"], 1)

    # --- Financial pagination / filtering ---------------------------

    def seed_transactions(self):
        self.seed_member("SJB-001", "Juan Dela Cruz")
        self.seed_member("SJB-002", "Maria Santos")
        db = self.session_factory()
        try:
            for index in range(1, 13):
                db.add(
                    SavingsRecord(
                        member_id="SJB-001" if index % 2 else "SJB-002",
                        type="Deposit",
                        amount=index * 10,
                        date=date(2026, 1, index),
                    )
                )
            db.add(
                LoanRecord(
                    member_id="SJB-001",
                    type="New Loan",
                    amount=500,
                    date=date(2026, 1, 20),
                )
            )
            db.add(
                DuesRecord(
                    member_id="SJB-002",
                    month="January",
                    amount=100,
                    date=date(2026, 1, 21),
                )
            )
            db.add(
                GrantRecord(
                    member_id="SJB-001",
                    type="Deposit",
                    purpose="Medical",
                    amount=300,
                    date=date(2026, 1, 22),
                )
            )
            db.add(
                PenaltyRecord(
                    member_id="SJB-002",
                    reason="Late dues",
                    amount=50,
                    status="Pending",
                    date=date(2026, 1, 23),
                    source="Manual",
                )
            )
            db.commit()
        finally:
            db.close()

    def test_finance_transactions_pagination(self):
        self.seed_transactions()

        first = self.client.get(
            "/finance/transactions", params={"page": 1, "limit": 10}
        )
        self.assertEqual(first.status_code, 200)
        body = first.json()
        self.assertEqual(body["total"], 16)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["limit"], 10)
        self.assertEqual(body["total_pages"], 2)
        self.assertEqual(len(body["items"]), 10)
        self.assertEqual(set(body.keys()), {"items", "total", "page", "limit", "total_pages"})

        second = self.client.get(
            "/finance/transactions", params={"page": 2, "limit": 10}
        ).json()
        self.assertEqual(len(second["items"]), 6)

        keys = [item["key"] for item in body["items"] + second["items"]]
        self.assertEqual(len(keys), len(set(keys)))

        # Sorted by date descending.
        dates = [item["date"] for item in body["items"] + second["items"]]
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_finance_transactions_category_search_and_empty(self):
        self.seed_transactions()

        savings = self.client.get(
            "/finance/transactions",
            params={"page": 1, "limit": 5, "category": "savings"},
        ).json()
        self.assertEqual(savings["total"], 12)
        self.assertEqual(savings["total_pages"], 3)
        self.assertEqual(len(savings["items"]), 5)
        self.assertTrue(all(i["category"] == "savings" for i in savings["items"]))

        by_id = self.client.get(
            "/finance/transactions",
            params={"page": 1, "limit": 50, "search": "SJB-002", "category": "savings"},
        ).json()
        self.assertEqual(by_id["total"], 6)
        self.assertTrue(all(i["memberId"] == "SJB-002" for i in by_id["items"]))

        by_name = self.client.get(
            "/finance/transactions",
            params={"page": 1, "limit": 50, "search": "Juan"},
        ).json()
        self.assertEqual(by_name["total"], 8)

        empty = self.client.get(
            "/finance/transactions",
            params={"page": 1, "limit": 10, "search": "does-not-exist"},
        ).json()
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["items"], [])
        self.assertEqual(empty["total_pages"], 1)

        bad_category = self.client.get(
            "/finance/transactions", params={"category": "unknown"}
        )
        self.assertEqual(bad_category.status_code, 422)

        # Legacy search endpoint still exposes count/transactions.
        legacy = self.client.get("/finance/search", params={"q": "Juan"}).json()
        self.assertEqual(legacy["count"], 8)
        self.assertEqual(len(legacy["transactions"]), 8)
        self.assertEqual(legacy["total"], 8)

    def test_finance_transactions_empty_database(self):
        body = self.client.get(
            "/finance/transactions", params={"page": 1, "limit": 10}
        ).json()
        self.assertEqual(body["total"], 0)
        self.assertEqual(body["items"], [])
        self.assertEqual(body["total_pages"], 1)


if __name__ == "__main__":
    unittest.main()
