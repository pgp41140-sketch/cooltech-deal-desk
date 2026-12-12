"""Website accounts for buyers: sign up (name, email, password, industry) and log in.

Passwords are stored only as salted PBKDF2 hashes, in <output dir>/portal/accounts.json.
Each account is tied to one personal negotiation invite; logging in emails that link again.
Fictional company, for an academic demo only.
"""
import hashlib
import hmac
import secrets

from app.tools import portal_store as store

MIN_PASSWORD = 6


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()


def _key(email: str) -> str:
    return (email or "").strip().lower()


def get(email: str) -> dict | None:
    return store.get("accounts", _key(email))


def sign_up(name: str, email: str, password: str, industry: str) -> dict:
    """Create the account and email the negotiation link. Raises ValueError with a friendly message."""
    from app.agents.lead_gen import EMAIL_RX, lead_gen_agent
    name, key = (name or "").strip(), _key(email)
    if not name:
        raise ValueError("Please enter your name.")
    if not EMAIL_RX.match(key):
        raise ValueError("Please enter a valid email address. Your negotiation link is sent there.")
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Please choose a password of at least {MIN_PASSWORD} characters.")
    if get(key):
        raise ValueError("An account with this email already exists. Please log in instead.")
    invite = lead_gen_agent(name, key, name, industry, "Not specified")
    salt = secrets.token_hex(16)
    store.put("accounts", key, {"name": name, "email": key, "industry": industry, "salt": salt,
                                "password_hash": _hash(password, salt), "invite_token": invite["token"],
                                "created": store.now()})
    return invite


def log_in(email: str, password: str) -> dict:
    """Check the password and email the personal negotiation link again."""
    from app.agents.lead_gen import resend_invite
    acc = get(email)
    if not acc or not hmac.compare_digest(acc["password_hash"], _hash(password or "", acc["salt"])):
        raise ValueError("Email or password is not correct.")
    store.update("accounts", acc["email"], last_login=store.now())
    return resend_invite(acc["invite_token"])
