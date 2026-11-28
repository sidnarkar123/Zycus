import json
import os
import hashlib
from datetime import datetime
from typing import Dict, Any, Optional, List

from backend.database import db

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
MOCK_DIR_PATH = os.path.join(DATA_DIR, "mock_directory.json")

class MockTicketService:
    def __init__(self):
        self.users: Dict[str, Dict[str, str]] = {}
        self.tickets: List[Dict[str, Any]] = []
        self.idempotency_store: Dict[str, str] = {} # idempotency_key -> ticket_id
        self.next_ticket_num = 1043
        self.simulate_timeout_call_count = 0
        self._load_data()

    def _load_data(self):
        if os.path.exists(MOCK_DIR_PATH):
            with open(MOCK_DIR_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.users = data.get("users", {})
                for t in data.get("initial_tickets", []):
                    key = self._generate_idempotency_key(t["user_id"], t["category"], t["summary"])
                    db.insert_ticket(t, key)

        # Reload all persisted tickets & idempotency keys from SQLite
        self.tickets = db.get_all_tickets()
        max_num = 1042
        for t in self.tickets:
            key = t.get("idempotency_key") or self._generate_idempotency_key(t["user_id"], t["category"], t["summary"])
            self.idempotency_store[key] = t["ticket_id"]
            if t["ticket_id"].startswith("INC-"):
                try:
                    num = int(t["ticket_id"].split("-")[1])
                    if num > max_num:
                        max_num = num
                except (IndexError, ValueError):
                    pass
        self.next_ticket_num = max_num + 1

    def _generate_idempotency_key(self, user_id: str, category: str, summary: str) -> str:
        raw = f"{user_id}:{category}:{summary.strip().lower()}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def get_user(self, user_id: str) -> Optional[Dict[str, str]]:
        return self.users.get(user_id)

    def list_users(self) -> Dict[str, Dict[str, str]]:
        return self.users

    def get_open_tickets(self, user_id: str) -> List[Dict[str, Any]]:
        return [t for t in self.tickets if t.get("user_id") == user_id and t.get("status") == "Open"]

    def find_duplicate_ticket(self, user_id: str, query: str) -> Optional[Dict[str, Any]]:
        """
        Detects if user already has an open ticket for the same issue topic.
        E.g. rahul.m has INC-1042 for Outlook not syncing.
        """
        open_tickets = self.get_open_tickets(user_id)
        query_lower = query.lower()
        for t in open_tickets:
            summary = t.get("summary", "").lower()
            category = t.get("category", "").lower()
            # Match Outlook syncing
            if "outlook" in query_lower and "sync" in query_lower and "outlook" in summary:
                return t
            if summary and summary in query_lower:
                return t
        return None

    def create_ticket(
        self,
        user_id: str,
        category: str,
        priority: str,
        summary: str,
        idempotency_key: Optional[str] = None,
        simulate_timeout: bool = False
    ) -> Dict[str, Any]:
        """
        Idempotent ticket creation.
        If simulate_timeout is True on the first attempt, the ticket is persisted
        in backend database but a TimeoutError is raised to test client recovery.
        """
        if not idempotency_key:
            idempotency_key = self._generate_idempotency_key(user_id, category, summary)

        # 1. Idempotency Check: if already created, return existing ticket
        if idempotency_key in self.idempotency_store:
            ticket_id = self.idempotency_store[idempotency_key]
            for t in self.tickets:
                if t["ticket_id"] == ticket_id:
                    return {
                        "ticket": t,
                        "recovered_from_idempotency": True,
                        "created": False
                    }

        # 2. Allocate new ticket
        ticket_id = f"INC-{self.next_ticket_num}"
        self.next_ticket_num += 1
        new_ticket = {
            "ticket_id": ticket_id,
            "user_id": user_id,
            "category": category,
            "priority": priority,
            "summary": summary,
            "status": "Open",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        }
        self.tickets.append(new_ticket)
        self.idempotency_store[idempotency_key] = ticket_id
        db.insert_ticket(new_ticket, idempotency_key)

        # 3. Simulate Scenario 9 Timeout Behavior
        if simulate_timeout:
            self.simulate_timeout_call_count += 1
            if self.simulate_timeout_call_count == 1:
                # First call creates ticket in DB but network times out!
                raise TimeoutError("Mock Ticket API Gateway Timeout (504): First call timed out after creation")

        return {
            "ticket": new_ticket,
            "recovered_from_idempotency": False,
            "created": True
        }

    def safe_create_ticket_with_retry(
        self,
        user_id: str,
        category: str,
        priority: str,
        summary: str,
        simulate_timeout: bool = False
    ) -> Dict[str, Any]:
        """
        Production-grade resilient caller that applies stable idempotency key
        and safely catches timeouts to recover the created ticket without duplicates.
        """
        idempotency_key = self._generate_idempotency_key(user_id, category, summary)
        try:
            res = self.create_ticket(
                user_id=user_id,
                category=category,
                priority=priority,
                summary=summary,
                idempotency_key=idempotency_key,
                simulate_timeout=simulate_timeout
            )
            return res
        except TimeoutError:
            # Safe recovery step: Retry query by idempotency key
            if idempotency_key in self.idempotency_store:
                ticket_id = self.idempotency_store[idempotency_key]
                for t in self.tickets:
                    if t["ticket_id"] == ticket_id:
                        return {
                            "ticket": t,
                            "recovered_from_idempotency": True,
                            "created": False,
                            "timeout_recovered": True
                        }
            # Fallback if not found
            raise

ticket_service = MockTicketService()
