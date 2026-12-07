"""Runtime settings.

Shop name, sales tax and the state firearm rules come from a JSON file so a shop in any state can
set its own. Lookup order:

1. ``$POS_CONFIG`` (path to a JSON file)
2. ``config/shop.json`` (your local copy; git-ignored)
3. ``config/shop.example.json`` (the Wisconsin example that ships with the repo)

Everything else (ports, data folder, PIN file) is an environment variable. See README.md.

NOT LEGAL OR COMPLIANCE ADVICE. The values in the example files are a starting point only. The
dealer is responsible for ATF Form 4473, NICS, state point-of-contact checks, waiting periods,
minimum ages, and sales tax. Check every value against current federal, state and local rules.
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIREARM_CATEGORIES = ("long_gun", "handgun", "frame_receiver", "nfa")
CHECK_SYSTEMS = ("NICS", "STATE", "NFA_FORM4")

DISCLAIMER = ("Not legal or compliance advice. The dealer is responsible for ATF Form 4473, NICS, "
              "state background checks, waiting periods, age limits and sales tax.")


class ConfigError(ValueError):
    pass


def config_path():
    env = os.environ.get("POS_CONFIG")
    if env:
        return env
    local = os.path.join(ROOT, "config", "shop.json")
    if os.path.exists(local):
        return local
    return os.path.join(ROOT, "config", "shop.example.json")


def _int(d, key, lo=0, hi=10**6):
    v = d.get(key)
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ConfigError(f"{key} must be a whole number from {lo} to {hi}")
    return v


def validate(raw):
    """Check a parsed config dict and return a normalized copy. Raises ConfigError with a plain message."""
    if not isinstance(raw, dict):
        raise ConfigError("config must be a JSON object")
    shop = raw.get("shop") or {}
    name = str(shop.get("name") or "").strip()
    if not name:
        raise ConfigError("shop.name is required")
    tax = raw.get("tax") or {}
    comps = tax.get("components")
    if not isinstance(comps, list) or not comps:
        raise ConfigError("tax.components needs at least one {name, rate_bp} entry (use rate_bp 0 for no tax)")
    norm_comps = []
    for c in comps:
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            raise ConfigError("each tax component needs a name")
        norm_comps.append({"name": str(c["name"]).strip(), "rate_bp": _int(c, "rate_bp", 0, 3000)})
    rate = sum(c["rate_bp"] for c in norm_comps)
    if rate > 3000:
        raise ConfigError("combined tax rate over 30% looks wrong")
    label = str(tax.get("label") or " + ".join(f"{c['name']} {c['rate_bp'] / 100:g}%" for c in norm_comps))

    rules = raw.get("state_rules") or {}
    state = str(rules.get("state") or "").strip().upper()
    if not state:
        raise ConfigError("state_rules.state is required (two-letter code)")
    systems = rules.get("check_system") or {}
    norm_sys = {}
    for cat in FIREARM_CATEGORIES:
        v = systems.get(cat)
        if v not in CHECK_SYSTEMS:
            raise ConfigError(f"state_rules.check_system.{cat} must be one of {', '.join(CHECK_SYSTEMS)}")
        norm_sys[cat] = v
    if norm_sys["nfa"] != "NFA_FORM4":
        raise ConfigError("state_rules.check_system.nfa must be NFA_FORM4")
    ages = rules.get("min_age") or {}
    norm_age = {cat: _int(ages, cat, 18, 99) for cat in FIREARM_CATEGORIES}
    sc = rules.get("state_check")
    if any(v == "STATE" for v in norm_sys.values()):
        if not isinstance(sc, dict) or not str(sc.get("name") or "").strip():
            raise ConfigError("state_rules.state_check.name is required when any category uses STATE")
        sc = {
            "name": str(sc["name"]).strip(),
            "number_label": str(sc.get("number_label") or f"{state} check confirmation #"),
            "require_approval_number": bool(sc.get("require_approval_number", False)),
            "approval_label": str(sc.get("approval_label") or f"{state} approval #"),
            "delayed_transfer_allowed": bool(sc.get("delayed_transfer_allowed", False)),
        }
    else:
        sc = None
    waits = rules.get("waiting_period_days") or {}
    norm_wait = {cat: _int({"v": waits.get(cat, 0)}, "v", 0, 60) for cat in FIREARM_CATEGORIES}
    out_rules = {
        "state": state,
        "check_system": norm_sys,
        "min_age": norm_age,
        "state_check": sc,
        "waiting_period_days": norm_wait,
        "check_valid_days": _int(rules, "check_valid_days", 1, 365) if "check_valid_days" in rules else 30,
        "nics_delay_business_days": (_int(rules, "nics_delay_business_days", 0, 30)
                                     if "nics_delay_business_days" in rules else 3),
        "notes": str(rules.get("notes") or ""),
    }
    cards = raw.get("cards") or {}
    out_cards = {k: (_int(cards, k, 0, 365) if k in cards else dflt)
                 for k, dflt in (("auth_life_days", 30), ("auth_safety_days", 1), ("auth_warn_days", 7),
                                 ("auth_critical_days", 2))}
    if out_cards["auth_life_days"] < 1:
        raise ConfigError("cards.auth_life_days must be at least 1")
    return {
        "shop": {"name": name, "city": str(shop.get("city") or ""),
                 "receipt_footer": str(shop.get("receipt_footer") or f"Thank you for shopping with {name}.")},
        "tax": {"label": label, "components": norm_comps, "rate_bp": rate},
        "state_rules": out_rules,
        "cards": out_cards,
    }


def load(path=None):
    path = path or config_path()
    try:
        with open(path) as f:
            raw = json.load(f)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}")
    try:
        return validate(raw)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}")


def apply(cfg):
    """Set the module-level values the rest of the app reads. Tests call this with other configs."""
    g = globals()
    g["SETTINGS"] = cfg
    g["SHOP_NAME"] = cfg["shop"]["name"]
    g["SHOP_CITY"] = cfg["shop"]["city"]
    g["RECEIPT_FOOTER"] = cfg["shop"]["receipt_footer"]
    g["TAX_RATE_BP"] = cfg["tax"]["rate_bp"]     # basis points: 550 = 5.50%
    g["TAX_LABEL"] = cfg["tax"]["label"]
    g["TAX_COMPONENTS"] = cfg["tax"]["components"]
    g["RULES"] = cfg["state_rules"]
    g["AUTH_LIFE_DAYS"] = cfg["cards"]["auth_life_days"]
    g["AUTH_SAFETY_DAYS"] = cfg["cards"]["auth_safety_days"]
    g["AUTH_WARN_DAYS"] = cfg["cards"]["auth_warn_days"]
    g["AUTH_CRITICAL_DAYS"] = cfg["cards"]["auth_critical_days"]


try:
    apply(load())
except ConfigError as _e:
    raise SystemExit(f"Shop config problem: {_e}") from None

# Card processing is a stub. TEST mode is the only mode this project supports; there is no live
# processor code and no processor credentials are read from anywhere.
CARD_TEST_MODE = os.environ.get("POS_CARD_MODE", "test") == "test"

DATA_DIR = os.environ.get("POS_DATA", os.path.join(ROOT, "data"))
DB_PATH = os.environ.get("POS_DB", os.path.join(DATA_DIR, "pos.sqlite3"))
OUTBOX_DIR = os.path.join(DATA_DIR, "outbox")   # "sent" receipts and A&D disposition drafts land here as files

# ---- roles / login
# Single-owner shop by default: only "owner" can log in. The clerk role exists in code but is disabled.
ENABLED_ROLES = set(r.strip() for r in os.environ.get("POS_ROLES", "owner").split(",") if r.strip())
PIN_FILE = os.environ.get("POS_PIN_FILE", os.path.join(DATA_DIR, "owner.pin"))
IDLE_LOCK_SECONDS = int(os.environ.get("POS_IDLE_SECONDS", "900"))
# Optional DNS-rebinding guard: comma-separated hostnames allowed in the Host header (plus localhost/127.0.0.1).
ALLOW_HOSTS = set(h.strip().lower() for h in os.environ.get("POS_ALLOW_HOSTS", "").split(",") if h.strip())
