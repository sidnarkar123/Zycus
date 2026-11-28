import os
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional, Dict, Any, List

from backend.ticket_system import ticket_service
from backend.decision_engine import decision_engine
from backend.llm_client import llm_client

app = FastAPI(
    title="IT Helpdesk AI Assistant & Lead Review Dashboard",
    description="Safety-first, grounded IT triage system with deterministic code enforcement",
    version="1.0.0"
)

class AssistRequest(BaseModel):
    user_id: str
    message: str
    simulate_timeout: bool = False

class OverrideRequest(BaseModel):
    category: Optional[str] = None
    priority: Optional[str] = None
    outcome: Optional[str] = None
    override_reason: str

@app.get("/api/status")
def get_status() -> Dict[str, Any]:
    active_provider = llm_client.get_active_provider()
    return {
        "status": "online",
        "active_provider": active_provider,
        "is_live_model": llm_client.is_live_model_available(),
        "groq_configured": bool(os.environ.get("GROQ_API_KEY")),
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
        "provider_preference": os.environ.get("LLM_PROVIDER", "auto")
    }

@app.get("/api/directory")
def get_directory() -> Dict[str, Any]:
    users = ticket_service.list_users()
    return {
        "users": [
            {
                "user_id": uid,
                "name": u["name"],
                "department": u["department"],
                "open_tickets": ticket_service.get_open_tickets(uid)
            }
            for uid, u in users.items()
        ]
    }

@app.post("/api/assist")
def assist(req: AssistRequest) -> Dict[str, Any]:
    if not req.user_id:
        raise HTTPException(status_code=400, detail="Authoritative user_id is required")
    if not req.message or not req.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    result = decision_engine.process_request(
        user_id=req.user_id,
        message=req.message,
        simulate_timeout=req.simulate_timeout
    )
    return result

@app.get("/api/conversations")
def get_conversations() -> List[Dict[str, Any]]:
    return decision_engine.get_conversations()

@app.post("/api/conversations/{conversation_id}/override")
def override_conversation(conversation_id: str, req: OverrideRequest) -> Dict[str, Any]:
    updated = decision_engine.override_decision(
        conversation_id=conversation_id,
        category=req.category,
        priority=req.priority,
        outcome=req.outcome,
        override_reason=req.override_reason
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return updated

# Serve frontend HTML
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(STATIC_DIR, exist_ok=True)

@app.get("/", response_class=HTMLResponse)
def serve_index():
    index_file = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_file):
        with open(index_file, "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>IT Helpdesk Assistant UI is loading...</h1>"

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
