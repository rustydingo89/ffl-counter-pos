from decimal import Decimal, ROUND_HALF_UP

def round_half_up(num, den=1):
    """Integer division rounded half-up for non-negative ints."""
    return int((Decimal(num) / Decimal(den)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def fmt(cents):
    sign = "-" if cents < 0 else ""
    c = abs(int(cents))
    return f"{sign}${c // 100:,}.{c % 100:02d}"

def allocate(total, weights):
    """Split `total` cents across weights (largest remainder). Sum is exact."""
    s = sum(weights)
    if s <= 0 or total == 0:
        return [0] * len(weights)
    raw = [Decimal(total) * w / s for w in weights]
    base = [int(r) for r in raw]
    rem = total - sum(base)
    order = sorted(range(len(weights)), key=lambda i: raw[i] - base[i], reverse=True)
    for i in order[:rem]:
        base[i] += 1
    return base
