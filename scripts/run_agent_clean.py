import asyncio

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agents.adk_agent import root_agent

APP_NAME = "invoice_agent_app"
USER_ID = "kavish"
SESSION_ID = "test-session-01"


async def main():
    session_service = InMemorySessionService()

    await session_service.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=SESSION_ID,
    )

    runner = Runner(
        agent=root_agent,
        app_name=APP_NAME,
        session_service=session_service,
    )

    message = types.Content(
        role="user",
        parts=[types.Part(text="Process the invoice at data/sample_invoices/clean_happy_path.png")],
    )

    async for event in runner.run_async(
        user_id=USER_ID,
        session_id=SESSION_ID,
        new_message=message,
    ):
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    print(part.text)
                if hasattr(part, "function_call") and part.function_call:
                    print(f"[tool call] {part.function_call.name}({dict(part.function_call.args)})")
                if hasattr(part, "function_response") and part.function_response:
                    print(f"[tool result] {part.function_response.name} -> {part.function_response.response}")


if __name__ == "__main__":
    asyncio.run(main())
