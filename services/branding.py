"""Consistent public branding defaults for storefronts and manager surfaces."""


def brand_display_name(value, default="Store"):
    """Return the single configured display name, with a neutral fallback."""
    return str(value or "").strip() or default


def brand_display_copy(value, brand_name):
    """Replace legacy visible brand labels without rewriting URLs or identifiers."""
    import re
    text = str(value or "")
    pattern = r"(?<![A-Za-z0-9_.-])(?:Toror\s+Mart|Denmart(?:\s+Supermarket)?)(?![A-Za-z0-9_.-])"
    return re.sub(pattern, str(brand_name or "Store"), text, flags=re.IGNORECASE)
