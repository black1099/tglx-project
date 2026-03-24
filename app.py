import os

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from typing import Optional

from session_manager import SessionManager

app = FastAPI(title="Telegram Account Manager")
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))
manager = SessionManager()


class SendCodeRequest(BaseModel):
    phone: str


class LoginRequest(BaseModel):
    phone: str
    code: str
    password: Optional[str] = None


class PhoneRequest(BaseModel):
    phone: str


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.post("/api/send-code")
async def send_code(req: SendCodeRequest):
    phone = req.phone.strip()
    if not phone:
        return {"status": "error", "message": "Phone number is required."}
    return await manager.send_code(phone)


@app.post("/api/login")
async def login(req: LoginRequest):
    phone = req.phone.strip()
    code = req.code.strip()
    if not phone or not code:
        return {"status": "error", "message": "Phone and code are required."}
    return await manager.login(phone, code, req.password)


@app.get("/api/accounts")
async def list_accounts():
    return {"accounts": manager.list_sessions()}


@app.post("/api/messages")
async def get_messages(req: PhoneRequest):
    phone = req.phone.strip()
    if not phone:
        return {"status": "error", "message": "Phone number is required."}
    return await manager.get_messages(phone)


@app.post("/api/disconnect")
async def disconnect(req: PhoneRequest):
    phone = req.phone.strip()
    await manager.disconnect(phone)
    return {"status": "success", "message": f"{phone} disconnected."}


@app.delete("/api/accounts/{phone}")
async def remove_account(phone: str):
    return await manager.remove_session(phone)


if __name__ == "__main__":
    import uvicorn

    # ---- Server Config ----
    HOST = "0.0.0.0"
    PORT = 8080
    # -----------------------

    print(f"Starting server at http://{HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT)
