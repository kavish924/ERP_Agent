import shutil
import uuid
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

load_dotenv()

from agents.adk_agent import root_agent
from rag.policy_qa import answer_policy_question
from review.review_queue import get_pending_tasks, update_task_status

app = FastAPI(title="Invoice-to-ERP Agent API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)

APP_NAME = "invoice_agent_app"
UPLOAD_DIR = Path("data/uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

session_service = InMemorySessionService()
runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=session_service)


async def _run_agent(prompt: str) -> dict:
    user_id = "web-user"
    session_id = str(uuid.uuid4())  
    await session_service.create_session(app_name=APP_NAME, user_id=user_id, session_id=session_id)

    message = types.Content(role="user", parts=[types.Part(text=prompt)])

    trace = []
    final_text = ""

    async for event in runner.run_async(user_id=user_id, session_id=session_id, new_message=message):
        if event.content and event.content.parts:
            for part in event.content.parts:
                if getattr(part, "text", None):
                    final_text = part.text
                if getattr(part, "function_call", None):
                    trace.append({
                        "type": "tool_call",
                        "name": part.function_call.name,
                        "args": dict(part.function_call.args),
                    })
                if getattr(part, "function_response", None):
                    trace.append({
                        "type": "tool_result",
                        "name": part.function_response.name,
                        "result": part.function_response.response,
                    })

    return {"summary": final_text, "trace": trace}


@app.post("/api/process-invoice")
async def process_invoice(file: UploadFile = File(...)):
    dest_path = UPLOAD_DIR / file.filename
    with open(dest_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    result = await _run_agent(f"Process the invoice at {dest_path.as_posix()}")
    return result


class PolicyQuestion(BaseModel):
    question: str


@app.post("/api/ask-policy")
def ask_policy(payload: PolicyQuestion):
    result = answer_policy_question(payload.question)
    return {"answer": result.answer, "citations": result.citations}


@app.get("/api/review-queue")
def review_queue():
    return get_pending_tasks()


class ReviewAction(BaseModel):
    task_id: str


@app.post("/api/review-queue/approve")
def approve(payload: ReviewAction):
    if not update_task_status(payload.task_id, "approved"):
        raise HTTPException(404, "Task not found")
    return {"status": "approved"}


@app.post("/api/review-queue/reject")
def reject(payload: ReviewAction):
    if not update_task_status(payload.task_id, "rejected"):
        raise HTTPException(404, "Task not found")
    return {"status": "rejected"}


@app.get("/api/health")
def health():
    return {"status": "ok"}