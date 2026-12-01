"""Consistent public branding defaults for storefronts and manager surfaces."""


def brand_display_name(value, default="Denmart Supermarket"):
    """Use Denmart Supermarket as the public default while respecting configured custom names."""
    name = str(value or "").strip()
    if not name or name.casefold() == "toror mart":
        return default
    return name


def brand_display_copy(value, brand_name):
    """Make saved public copy follow the current configured display name."""
    import re
    text = str(value or "")
    return re.sub(r"\b(?:Toror\s+Mart|Denmart)\b", str(brand_name or "Denmart Supermarket"), text, flags=re.IGNORECASE)
