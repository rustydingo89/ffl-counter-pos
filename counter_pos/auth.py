"""Owner PIN login. One enabled role (owner). The clerk role is defined but disabled.

The PIN lives in a file (mode 600), never in code, logs or API output.
"""
import hashlib
import hmac
import os
import secrets
import time

ROLES = {
    "owner": {"*"},
    # Kept for later. Disabled by config (ENABLED_ROLES) and has no PIN file.
    "clerk": {"sell", "tender", "gate", "receipt", "reports_view", "discount_limited"},
}
CLERK_MAX_DISCOUNT_BP = 1000      # 10 %
MAX_FAILS = 5
LOCKOUT_SECONDS = 300


def can(role, perm):
    perms = ROLES.get(role, set())
    return "*" in perms or perm in perms


def ensure_pin_file(path):
    """Create a random 6-digit owner PIN file (mode 600) if missing. Returns True if created. Never returns the PIN."""
    if os.path.exists(path):
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pin = f"{secrets.randbelow(10**6):06d}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(pin + "\n")
    return True


def load_pin(path):
    with open(path) as f:
        pin = f.read().strip()
    if not (pin.isdigit() and 6 <= len(pin) <= 12):
        raise ValueError("PIN file must hold 6-12 digits")
    return pin


def _digest(pin):
    return hashlib.sha256(("counter-pos|" + pin).encode()).digest()


class Auth:
    def __init__(self, pins, enabled_roles, idle_seconds=900, clock=time.time):
        """pins: {role: pin_string}. Only roles in enabled_roles AND with a pin can log in."""
        self.digests = {r: _digest(p) for r, p in pins.items()}
        self.enabled = set(enabled_roles)
        self.idle = idle_seconds
        self.clock = clock
        self.sessions = {}     # token -> {"role", "last"}
        self.fails = 0
        self.locked_until = 0

    def login(self, pin):
        now = self.clock()
        if now < self.locked_until:
            return None, f"Too many wrong PINs. Try again in {int(self.locked_until - now) + 1}s."
        d = _digest(str(pin or ""))
        for role, dig in self.digests.items():
            if role in self.enabled and hmac.compare_digest(d, dig):
                self.fails = 0
                tok = secrets.token_urlsafe(32)
                self.sessions[tok] = {"role": role, "last": now}
                return {"token": tok, "role": role}, None
        self.fails += 1
        if self.fails >= MAX_FAILS:
            self.locked_until = now + LOCKOUT_SECONDS
            self.fails = 0
        return None, "Wrong PIN"

    def check(self, token):
        s = self.sessions.get(token or "")
        if not s:
            return None
        now = self.clock()
        if now - s["last"] > self.idle or s["role"] not in self.enabled:
            self.sessions.pop(token, None)
            return None
        s["last"] = now
        return s

    def logout(self, token):
        self.sessions.pop(token or "", None)
