"""Descriptive IPO calculations using comparable annual prospectus inputs."""


FIELDS = {
    "price": "Offer price (₹ per share)",
    "eps": "Annual diluted EPS (₹)",
    "peer_pe": "Comparable peer median P/E (×)",
    "revenue": "Revenue (₹ crore)",
    "prior": "Previous annual revenue (₹ crore)",
    "profit": "Profit after tax (₹ crore)",
    "debt": "Total debt (₹ crore)",
    "equity": "Book equity (₹ crore)",
}


def analyze_ipo(inputs):
    if not isinstance(inputs, dict) or set(inputs) - FIELDS.keys():
        raise ValueError("Expected an object with recognized IPO fields.")
    for key, value in inputs.items():
        if value is None:
            continue
        if type(value) not in (int, float) or (value != 0 and not 1e-12 <= abs(value) <= 1e18):
            raise ValueError(f"Invalid amount for {key}")
        if key in ("price", "peer_pe") and value <= 0:
            raise ValueError(f"{key} must be positive")
        if key in ("debt", "revenue", "prior") and value < 0:
            raise ValueError(f"{key} cannot be negative")

    def ratio(a, b, scale=1, offset=0):
        if a is not None and b is not None and b > 0:
            return (a / b - offset) * scale
        return None

    price, eps, peer, revenue, prior, profit, debt, equity = map(inputs.get, FIELDS)
    pe = ratio(price, eps)
    growth = ratio(revenue, prior, 100, 1)
    metrics = {
        "Offer P/E (×)": pe,
        "Premium to peer P/E (%)": ratio(pe, peer, 100, 1),
        "Annual revenue growth (%)": growth,
        "Net margin (%)": ratio(profit, revenue, 100),
        "Debt / equity (×)": ratio(debt, equity),
    }
    flags = []
    if profit is not None and profit < 0:
        flags.append("The issuer reported a net loss.")
    if eps is not None and eps <= 0:
        flags.append("Non-positive EPS prevents a meaningful P/E comparison.")
    if equity is not None and equity <= 0:
        flags.append("Non-positive equity prevents a meaningful leverage comparison.")
    if growth is not None and growth < 0:
        flags.append(f"Revenue fell {abs(growth):.2f}% year over year.")
    if debt is not None and equity is not None and debt > equity > 0:
        flags.append("Reported debt exceeds book equity.")
    if pe is not None and peer and pe > peer:
        flags.append("Offer P/E exceeds the supplied peer median. Check peer comparability.")
    return {"inputs": inputs, "metrics": metrics, "flags": flags,
            "missing": [FIELDS[k] for k in FIELDS if inputs.get(k) is None]}

