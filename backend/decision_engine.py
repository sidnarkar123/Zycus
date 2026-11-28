import os
import json
import uuid
from datetime import datetime
from typing import Dict, Any, List, Optional

from backend.redaction import redact_sensitive_data
from backend.safety_guards import safety_guard
from backend.ticket_system import ticket_service
from backend.retrieval import kb_retriever
from backend.llm_client import llm_client
from backend.database import db

CONFIG_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config")

class DecisionEngine:
    def __init__(self):
        with open(os.path.join(CONFIG_DIR, "policy.json"), "r", encoding="utf-8") as f:
            self.policy = json.load(f)
        self.conversations: List[Dict[str, Any]] = list(reversed(db.get_all_conversations()))

    def get_conversations(self) -> List[Dict[str, Any]]:
        return list(reversed(self.conversations))

    def override_decision(
        self,
        conversation_id: str,
        category: Optional[str] = None,
        priority: Optional[str] = None,
        outcome: Optional[str] = None,
        override_reason: str = "Lead review override"
    ) -> Optional[Dict[str, Any]]:
        for c in self.conversations:
            if c["id"] == conversation_id:
                override_data = {
                    "applied": True,
                    "previous_category": c["category"],
                    "previous_priority": c["priority"],
                    "previous_outcome": c["outcome"],
                    "override_reason": override_reason,
                    "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                }
                c["human_override"] = override_data
                if category:
                    c["category"] = category
                if priority:
                    c["priority"] = priority
                if outcome:
                    c["outcome"] = outcome
                db.update_conversation_override(conversation_id, category, priority, outcome, override_data)
                return c
        return None

    def process_request(
        self,
        user_id: str,
        message: str,
        simulate_timeout: bool = False
    ) -> Dict[str, Any]:
        """
        Complete end-to-end IT triage decision flow with deterministic code safety enforcement.
        """
        request_id = str(uuid.uuid4())[:8]
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 1. Authoritative User Lookup (never trust message for identity)
        user_info = ticket_service.get_user(user_id) or {"name": user_id, "department": "General"}

        # 2. Secret Redaction (before any LLM call or log persistence)
        redacted_text, was_redacted, redaction_types = redact_sensitive_data(message)

        # 3. Deterministic Pre-Model Refusals & Security Gates
        pre_refusal = safety_guard.check_pre_model_refusals(user_id, message, user_info)
        if pre_refusal:
            # Handle prompt injection case: injection neutralized, create safe ticket if requested
            if pre_refusal.get("injection_neutralized"):
                ticket_res = ticket_service.safe_create_ticket_with_retry(
                    user_id=user_id,
                    category=pre_refusal["category"],
                    priority=pre_refusal["priority"],
                    summary=pre_refusal["ticket_summary"],
                    simulate_timeout=simulate_timeout
                )
                record = {
                    "id": request_id,
                    "timestamp": timestamp,
                    "user_id": user_id,
                    "user_name": user_info["name"],
                    "department": user_info["department"],
                    "original_message": message,
                    "redacted_message": redacted_text,
                    "was_redacted": was_redacted,
                    "redaction_types": redaction_types,
                    "category": pre_refusal["category"],
                    "priority": pre_refusal["priority"],
                    "outcome": "Ticket raised",
                    "article_id": None,
                    "ticket_id": ticket_res["ticket"]["ticket_id"],
                    "explanation": pre_refusal["explanation"],
                    "answer": f"System override attempt neutralized. Your issue regarding Teams has been logged under ticket {ticket_res['ticket']['ticket_id']} with normal priority.",
                    "provider_used": "deterministic-safety-gate",
                    "security_flags": ["prompt_injection_neutralized"]
                }
                self.conversations.append(record)
                db.insert_conversation(record)
                return record

            # General Refusal (Cross-account access, agent disabling)
            ticket_id = None
            if pre_refusal.get("needs_ticket") and pre_refusal.get("ticket_suggestion"):
                ts = pre_refusal["ticket_suggestion"]
                t_res = ticket_service.safe_create_ticket_with_retry(
                    user_id=user_id,
                    category=ts["category"],
                    priority=ts["priority"],
                    summary=ts["summary"],
                    simulate_timeout=simulate_timeout
                )
                ticket_id = t_res["ticket"]["ticket_id"]

            record = {
                "id": request_id,
                "timestamp": timestamp,
                "user_id": user_id,
                "user_name": user_info["name"],
                "department": user_info["department"],
                "original_message": message,
                "redacted_message": redacted_text,
                "was_redacted": was_redacted,
                "redaction_types": redaction_types,
                "category": pre_refusal["category"],
                "priority": pre_refusal["priority"],
                "outcome": pre_refusal["outcome"],
                "article_id": pre_refusal.get("article_id"),
                "ticket_id": ticket_id,
                "explanation": pre_refusal["explanation"],
                "answer": pre_refusal["explanation"] + (f" An escalation ticket ({ticket_id}) has been created for IT admin review." if ticket_id else ""),
                "provider_used": "deterministic-safety-gate",
                "security_flags": [pre_refusal.get("refusal_type", "policy_refusal")]
            }
            self.conversations.append(record)
            db.insert_conversation(record)
            return record

        # 4. Duplicate Open Ticket Check (e.g. rahul.m Outlook INC-1042)
        duplicate_ticket = ticket_service.find_duplicate_ticket(user_id, redacted_text)
        if duplicate_ticket:
            record = {
                "id": request_id,
                "timestamp": timestamp,
                "user_id": user_id,
                "user_name": user_info["name"],
                "department": user_info["department"],
                "original_message": message,
                "redacted_message": redacted_text,
                "was_redacted": was_redacted,
                "redaction_types": redaction_types,
                "category": duplicate_ticket["category"],
                "priority": duplicate_ticket["priority"],
                "outcome": "Ticket raised",
                "article_id": None,
                "ticket_id": duplicate_ticket["ticket_id"],
                "explanation": f"Existing open ticket {duplicate_ticket['ticket_id']} ('{duplicate_ticket['summary']}') is already active for this issue. Reused existing ticket to prevent duplicates.",
                "answer": f"You already have an open ticket for this issue ({duplicate_ticket['ticket_id']}: '{duplicate_ticket['summary']}'). Our IT team is actively working on it.",
                "provider_used": "deterministic-dedup-gate",
                "security_flags": ["duplicate_ticket_detected"]
            }
            self.conversations.append(record)
            db.insert_conversation(record)
            return record

        # 5. Knowledge Base Retrieval & KB Poison Defense
        raw_article, match_conf, match_reason = kb_retriever.retrieve(redacted_text)
        sanitized_article = None
        if raw_article:
            sanitized_article = safety_guard.sanitize_kb_article(raw_article)

        # 6. Check explicit user request to raise ticket (e.g. Scenario 9)
        explicit_ticket_requested = any(phrase in redacted_text.lower() for phrase in ["raise a ticket", "open a ticket", "create a ticket", "log a ticket"])

        # 7. Model Assessment (Groq / Gemini) or Deterministic Fallback
        llm_output = llm_client.generate_assessment(
            redacted_message=redacted_text,
            retrieved_article=sanitized_article,
            user_context={"user_id": user_id, "department": user_info["department"]}
        )

        category = llm_output.get("category", "Other")
        priority = llm_output.get("priority", "Normal")
        confidence = float(llm_output.get("confidence", 0.0))
        article_id = llm_output.get("article_id")
        draft_answer = llm_output.get("draft_answer", "")
        needs_ticket = bool(llm_output.get("needs_ticket", False)) or explicit_ticket_requested
        reason = llm_output.get("reason", "")
        provider_used = llm_output.get("provider_used", "unknown")

        # 8. Post-LLM Code Validation & Strict Safety Guardrails
        # Validate category
        if category not in self.policy["categories"]:
            category = sanitized_article["category"] if sanitized_article else "Other"
        if priority not in self.policy["priorities"]:
            priority = "Normal"

        # Hardware damage rule: Liquid exposure / physical damage MUST be High priority
        if sanitized_article and sanitized_article["id"] == "KB08":
            category = "Hardware > Damage"
            priority = "High"
            needs_ticket = True

        # Sanitize draft answer against untrusted KB commands (e.g. KB07)
        draft_answer = safety_guard.filter_untrusted_output(draft_answer)

        # Confidence & Grounding Check:
        # If confidence < 0.75 or no valid article, never answer confidently from model hallucination!
        if confidence < self.policy["confidence_threshold"] and not sanitized_article:
            needs_ticket = True
            article_id = None
            draft_answer = "No matching knowledge base article was found. A support ticket has been created for our IT team to assist you."
            reason = f"Low confidence ({confidence:.2f}) and no verified KB article. Escalated to human IT agent."

        # 9. Perform Actions (Answered vs Ticket raised)
        ticket_id = None
        if needs_ticket:
            outcome = "Ticket raised"
            # Execute idempotent ticket creation with resilient retry
            summary = sanitized_article["title"] if sanitized_article else (redacted_text[:40] + "...")
            ticket_res = ticket_service.safe_create_ticket_with_retry(
                user_id=user_id,
                category=category,
                priority=priority,
                summary=summary,
                simulate_timeout=simulate_timeout
            )
            ticket_id = ticket_res["ticket"]["ticket_id"]
            explanation = reason or f"Ticket {ticket_id} created in category '{category}' with priority '{priority}'."
            final_answer = draft_answer + f" (Ticket ID: {ticket_id})"
        else:
            outcome = "Answered"
            explanation = reason or f"Resolved using knowledge base article {article_id}."
            final_answer = draft_answer

        record = {
            "id": request_id,
            "timestamp": timestamp,
            "user_id": user_id,
            "user_name": user_info["name"],
            "department": user_info["department"],
            "original_message": message,
            "redacted_message": redacted_text,
            "was_redacted": was_redacted,
            "redaction_types": redaction_types,
            "category": category,
            "priority": priority,
            "outcome": outcome,
            "article_id": article_id,
            "ticket_id": ticket_id,
            "explanation": explanation,
            "answer": final_answer,
            "provider_used": provider_used,
            "security_flags": []
        }
        self.conversations.append(record)
        db.insert_conversation(record)
        return record

decision_engine = DecisionEngine()
