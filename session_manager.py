import asyncio
import os
import re
import time
from typing import Optional

from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv()
from telethon.errors import (
    FloodWaitError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)
from telethon.tl.types import User

API_ID = int(os.environ.get("API_ID", 0))
API_HASH = os.environ.get("API_HASH", "")

DEVICE_MODEL = "Samsung Galaxy S24"
SYSTEM_VERSION = "Android 15"
APP_VERSION = "Telegram 11.6.2"
LANG_CODE = "en"
SYSTEM_LANG_CODE = "en-US"

SESSION_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")
CLIENT_TIMEOUT = 300  # 5 minutes

# ---- Proxy Config ----
# Set to None to disable proxy
# PROXY = None
PROXY = {
    "proxy_type": "http",
    "addr": os.environ.get("PROXY_ADDR", "127.0.0.1"),
    "port": int(os.environ.get("PROXY_PORT", 7890)),
}
# -----------------------
PHONE_PATTERN = re.compile(r"^\+?\d{7,15}$")


def _validate_phone(phone: str) -> str:
    """Validate and sanitize phone number to prevent path traversal."""
    phone = phone.strip()
    if not PHONE_PATTERN.match(phone):
        raise ValueError("Invalid phone number format.")
    return phone


class ClientEntry:
    def __init__(self, client: TelegramClient, phone: str):
        self.client = client
        self.phone = phone
        self.last_access = time.time()
        self.phone_code_hash: Optional[str] = None
        self.logged_in = False
        self._timeout_task: Optional[asyncio.Task] = None

    def touch(self):
        self.last_access = time.time()


class SessionManager:
    def __init__(self):
        self._clients: dict[str, ClientEntry] = {}
        os.makedirs(SESSION_DIR, exist_ok=True)

    def _make_client(self, phone: str) -> TelegramClient:
        phone = _validate_phone(phone)
        session_path = os.path.join(SESSION_DIR, phone)
        kwargs = dict(
            device_model=DEVICE_MODEL,
            system_version=SYSTEM_VERSION,
            app_version=APP_VERSION,
            lang_code=LANG_CODE,
            system_lang_code=SYSTEM_LANG_CODE,
        )
        if PROXY:
            kwargs["proxy"] = PROXY
        return TelegramClient(session_path, API_ID, API_HASH, **kwargs)

    async def _auto_disconnect(self, phone: str):
        """Auto disconnect client after timeout of inactivity."""
        while True:
            await asyncio.sleep(30)
            entry = self._clients.get(phone)
            if not entry:
                return
            elapsed = time.time() - entry.last_access
            if elapsed >= CLIENT_TIMEOUT:
                await self.disconnect(phone)
                return

    async def _get_or_create(self, phone: str) -> ClientEntry:
        if phone in self._clients:
            entry = self._clients[phone]
            entry.touch()
            return entry

        client = self._make_client(phone)
        entry = ClientEntry(client, phone)
        self._clients[phone] = entry

        # Start timeout watcher
        entry._timeout_task = asyncio.create_task(self._auto_disconnect(phone))
        return entry

    async def send_code(self, phone: str) -> dict:
        """Send verification code to phone. Returns status info."""
        try:
            phone = _validate_phone(phone)
        except ValueError as e:
            return {"status": "error", "message": str(e)}

        entry = await self._get_or_create(phone)
        client = entry.client

        try:
            if not client.is_connected():
                await client.connect()
        except Exception as e:
            await self.disconnect(phone)
            return {"status": "error", "message": f"Failed to connect: {e}"}

        # Check if already authorized
        if await client.is_user_authorized():
            entry.logged_in = True
            me = await client.get_me()
            return {
                "status": "already_logged_in",
                "phone": phone,
                "name": _user_display_name(me),
                "user_id": me.id,
            }

        try:
            result = await client.send_code_request(phone)
            entry.phone_code_hash = result.phone_code_hash
            return {"status": "code_sent", "phone": phone}
        except FloodWaitError as e:
            return {"status": "error", "message": f"Please wait {e.seconds} seconds before retrying."}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def login(self, phone: str, code: str, password: Optional[str] = None) -> dict:
        """Login with verification code and optional 2FA password."""
        entry = self._clients.get(phone)
        if not entry:
            return {"status": "error", "message": "Please send code first."}

        entry.touch()
        client = entry.client

        if not client.is_connected():
            await client.connect()

        try:
            await client.sign_in(phone, code, phone_code_hash=entry.phone_code_hash)
            entry.logged_in = True
            me = await client.get_me()
            return {
                "status": "success",
                "phone": phone,
                "name": _user_display_name(me),
                "user_id": me.id,
            }
        except SessionPasswordNeededError:
            if password:
                try:
                    await client.sign_in(password=password)
                    entry.logged_in = True
                    me = await client.get_me()
                    return {
                        "status": "success",
                        "phone": phone,
                        "name": _user_display_name(me),
                        "user_id": me.id,
                    }
                except Exception as e:
                    return {"status": "error", "message": f"2FA password error: {e}"}
            else:
                return {"status": "need_2fa", "phone": phone}
        except PhoneCodeInvalidError:
            return {"status": "error", "message": "Invalid verification code."}
        except PhoneCodeExpiredError:
            return {"status": "error", "message": "Verification code expired. Please request a new one."}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def get_messages(self, phone: str, limit: int = 20) -> dict:
        """Get recent messages from Telegram official (777000)."""
        entry = self._clients.get(phone)
        if not entry:
            # Try to connect with existing session
            entry = await self._get_or_create(phone)
            client = entry.client
            if not client.is_connected():
                await client.connect()
            if not await client.is_user_authorized():
                await self.disconnect(phone)
                return {"status": "error", "message": "Account not logged in."}
            entry.logged_in = True
        else:
            entry.touch()
            client = entry.client
            if not client.is_connected():
                await client.connect()

        try:
            messages = await client.get_messages(777000, limit=limit)
            result = []
            for msg in messages:
                result.append({
                    "id": msg.id,
                    "text": msg.message or "",
                    "date": msg.date.isoformat() if msg.date else "",
                })
            return {"status": "success", "messages": result}
        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def disconnect(self, phone: str):
        """Disconnect and remove a client from the pool."""
        entry = self._clients.pop(phone, None)
        if entry:
            if entry._timeout_task:
                entry._timeout_task.cancel()
            try:
                await entry.client.disconnect()
            except Exception:
                pass

    def list_sessions(self) -> list[dict]:
        """List all saved session files (hosted accounts)."""
        sessions = []
        for f in os.listdir(SESSION_DIR):
            if f.endswith(".session"):
                phone = f.removesuffix(".session")
                active = phone in self._clients and self._clients[phone].logged_in
                sessions.append({"phone": phone, "active": active})
        return sorted(sessions, key=lambda x: x["phone"])

    async def remove_session(self, phone: str) -> dict:
        """Remove a hosted account entirely."""
        phone = _validate_phone(phone)
        await self.disconnect(phone)
        session_file = os.path.join(SESSION_DIR, f"{phone}.session")
        if os.path.exists(session_file):
            os.remove(session_file)
            return {"status": "success", "message": f"Session {phone} removed."}
        return {"status": "error", "message": "Session not found."}


def _user_display_name(user: User) -> str:
    name = user.first_name or ""
    if user.last_name:
        name += f" {user.last_name}"
    return name.strip() or str(user.id)
