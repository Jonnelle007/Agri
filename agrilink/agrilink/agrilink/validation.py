"""Backend validation. Never trust what the browser sends."""
import math
import re
from datetime import date, timedelta

from . import config


class Invalid(ValueError):
    pass


def text(value, label, low=2, high=80):
    if not isinstance(value, str):
        raise Invalid(f"{label} is required.")
    value = " ".join(value.split())
    if not low <= len(value) <= high:
        raise Invalid(f"{label} must be {low}-{high} characters.")
    return value


def number(value, label, minimum, maximum=1_000_000):
    if isinstance(value, bool):
        raise Invalid(f"{label} must be a number.")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise Invalid(f"{label} must be a number.") from None
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise Invalid(f"{label} must be between {minimum:g} and {maximum:,.0f}.")
    if abs(result * 100 - round(result * 100)) > 1e-6:
        raise Invalid(f"{label} can have at most 2 decimal places.")
    return round(result, 2)


def integer(value, label):
    try:
        if isinstance(value, bool) or int(value) != float(value):
            raise ValueError
        return int(value)
    except (TypeError, ValueError, OverflowError):
        raise Invalid(f"{label} must be a whole number.") from None


def product(data):
    category = data.get("category")
    if category not in config.CATEGORIES:
        raise Invalid("Please choose a valid category.")
    return {
        "name": text(data.get("name"), "Product name", 2, 60),
        "category": category,
        "price": number(data.get("price"), "Price per kg", 0.01),
        "stock": number(data.get("stock"), "Stock (kg)", 0),
    }


def reservation(data):
    contact = text(data.get("contact"), "Contact number", 7, 20)
    if not re.fullmatch(r"\+?[0-9][0-9 \-]*", contact) or not 7 <= len(re.sub(r"\D", "", contact)) <= 15:
        raise Invalid("Contact number must contain 7-15 digits (spaces, dashes and a leading + are allowed).")
    try:
        pickup = date.fromisoformat(str(data.get("pickup_date")))
    except ValueError:
        raise Invalid("Please choose a pickup date.") from None
    if not config.today() <= pickup <= config.today() + timedelta(days=90):
        raise Invalid("Pickup date must be between today and 90 days from now.")
    request_id = str(data.get("request_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9\-]{8,64}", request_id):
        raise Invalid("Missing or invalid request id. Reload the page and try again.")
    return {
        "product_id": integer(data.get("product_id"), "Product"),
        "buyer_name": text(data.get("buyer_name"), "Buyer name"),
        "contact": contact,
        "quantity": number(data.get("quantity"), "Quantity (kg)", 0.1),
        "pickup_date": pickup.isoformat(),
        "request_id": request_id,
    }
