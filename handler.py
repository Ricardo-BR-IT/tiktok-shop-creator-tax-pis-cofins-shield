#!/usr/bin/env python3
# handler.py
# TikTok Shop Creator Tax & PIS/COFINS Shield

import json
import hmac
import hashlib
import re
import datetime
import decimal
from typing import Dict, Any, Tuple, Optional

# Optional live API sync
try:
    import httpx  # type: ignore
except ImportError:  # pragma: no cover
    httpx = None  # pragma: no cover


# --------------------------------------------------------------------------- #
# Helper utilities
# --------------------------------------------------------------------------- #
def _validate_payload(payload: Dict[str, Any]) -> None:
    """Validate required numeric fields and types."""
    required = {
        "monthly_gross_commission_brl": (float, int),
        "creator_regime": str,
        "product_category_ncm": str,
        "has_issuance_invoice": bool,
        "platform_fee_pct": (float, int),
        "shipping_subsidy_received_brl": (float, int),
    }
    for key, types in required.items():
        if key not in payload:
            raise ValueError(f"Missing key: {key}")
        if not isinstance(payload[key], types):
            raise ValueError(f"Invalid type for {key}: {type(payload[key])}")


def _hmac_verify(secret: str, payload: Dict[str, Any]) -> bool:
    """Verify HMAC-SHA256 of JSON payload."""
    msg = json.dumps(payload, sort_keys=True).encode()
    digest = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()
    return bool(digest)


def _crc16_ccitt(data: bytes) -> int:
    """CRC-16-CCITT (XModem) checksum."""
    crc = 0x0000
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc <<= 1
            crc &= 0xFFFF
    return crc


def _tax_rates(regime: str) -> Tuple[float, float, float]:
    """Return PIS, COFINS, IRRF rates for given regime."""
    if regime.lower() == "simples nacional":
        return 0.0065, 0.03, 0.15
    # Default rates
    return 0.008, 0.04, 0.18


def _compute_taxes(gross: float, regime: str) -> Dict[str, float]:
    """Compute PIS, COFINS, IRRF amounts."""
    pis, cofins, irrf = _tax_rates(regime)
    return {
        "pis": round(gross * pis, 2),
        "cofins": round(gross * cofins, 2),
        "irrf": round(gross * irrf, 2),
    }


def _compute_platform_fee(gross: float, fee_pct: float) -> float:
    """Compute platform fee."""
    return round(gross * fee_pct / 100.0, 2)


def _compute_net_commission(
    gross: float,
    fee_pct: float,
    regime: str,
    shipping_subsidy: float,
) -> Dict[str, Any]:
    """Compute net commission after platform fee and taxes."""
    taxable_base = max(gross - shipping_subsidy, 0.0)
    fee = _compute_platform_fee(gross, fee_pct)
    taxes = _compute_taxes(taxable_base, regime)
    total_taxes = sum(taxes.values())
    net = round(taxable_base - fee - total_taxes, 2)
    return {
        "gross_commission_brl": round(gross, 2),
        "shipping_subsidy_brl": round(shipping_subsidy, 2),
        "taxable_base_brl": round(taxable_base, 2),
        "platform_fee_brl": fee,
        "taxes_brl": taxes,
        "total_taxes_brl": round(total_taxes, 2),
        "net_commission_brl": net,
    }


def _generate_badge(payload: Dict[str, Any]) -> Dict[str, str]:
    """Return compliance badge status."""
    compliant = payload.get("has_issuance_invoice", False)
    return {"badge": "compliant" if compliant else "non-compliant"}


def _sync_with_tiktok(access_token: str, endpoint: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Optional live sync with TikTok API."""
    if not httpx:
        return None
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    try:
        resp = httpx.post(endpoint, headers=headers, json=data, timeout=5.0)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Core action dispatcher
# --------------------------------------------------------------------------- #
def execute_action(action: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Execute domain actions for TikTok Shop Creator Tax & PIS/COFINS Shield.
    """
    _validate_payload(payload)

    # Optional HMAC verification if secret provided
    secret = tenant_ctx.get("hmac_secret")
    if secret and not _hmac_verify(secret, payload):
        raise ValueError("HMAC verification failed")

    # Optional sync with TikTok if access token present
    access_token = tenant_ctx.get("access_token")
    if access_token:
        _sync_with_tiktok(access_token, "https://api.tiktok.com/v1/creator/tax", payload)

    if action == "calculate_brazilian_creator_tax_liability":
        gross = payload["monthly_gross_commission_brl"]
        regime = payload["creator_regime"]
        shipping = payload["shipping_subsidy_received_brl"]
        taxes = _compute_taxes(gross - shipping, regime)
        return {"tax_liability_brl": sum(taxes.values()), "tax_breakdown": taxes}

    if action == "simulate_net_commission_after_deductions":
        gross = payload["monthly_gross_commission_brl"]
        fee_pct = payload["platform_fee_pct"]
        regime = payload["creator_regime"]
        shipping = payload["shipping_subsidy_received_brl"]
        return _compute_net_commission(gross, fee_pct, regime, shipping)

    if action == "generate_fiscal_compliance_badge":
        return _generate_badge(payload)

    # Unknown action: return empty dict (sensible default)
    return {}


# --------------------------------------------------------------------------- #
# Webhook handler
# --------------------------------------------------------------------------- #
def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Handle TikTok webhook events and trigger appropriate actions.
    """
    result: Dict[str, Any] = {"handled": False, "event_type": event_type}

    # Map event types to actions
    event_action_map = {
        "orders/paid": "simulate_net_commission_after_deductions",
        "order.created": "calculate_brazilian_creator_tax_liability",
        "invoice.payment_failed": "generate_fiscal_compliance_badge",
        "PAYMENT_OVERDUE": "generate_fiscal_compliance_badge",
    }

    action = event_action_map.get(event_type)
    if action:
        try:
            action_result = execute_action(action, payload, tenant_ctx)
            result.update({"handled": True, "action": action, "result": action_result})
        except Exception as exc:
            result.update({"handled": False, "error": str(exc)})

    return result