import pytest
from handler import execute_action, handle_webhook, _hmac_verify, _sync_with_tiktok


# Sample payload used in many tests
DEFAULT_PAYLOAD = {
    "monthly_gross_commission_brl": 15000.0,
    "creator_regime": "Simples Nacional",
    "product_category_ncm": "8517.13.00",
    "has_issuance_invoice": True,
    "platform_fee_pct": 5.0,
    "shipping_subsidy_received_brl": 200.0,
}


def test_calculate_tax_liability_default():
    """Test the primary action with a standard payload."""
    result = execute_action(
        "calculate_brazilian_creator_tax_liability",
        DEFAULT_PAYLOAD,
        tenant_ctx={},
    )
    # Expected tax amounts
    taxable_base = DEFAULT_PAYLOAD["monthly_gross_commission_brl"] - DEFAULT_PAYLOAD[
        "shipping_subsidy_received_brl"
    ]
    pis = round(taxable_base * 0.0065, 2)
    cofins = round(taxable_base * 0.03, 2)
    irrf = round(taxable_base * 0.15, 2)
    expected_liability = round(pis + cofins + irrf, 2)

    assert result["tax_liability_brl"] == expected_liability
    assert result["tax_breakdown"] == {"pis": pis, "cofins": cofins, "irrf": irrf}
    assert isinstance(result["tax_liability_brl"], float)


def test_simulate_net_commission_edge_cases():
    """Test net commission calculation with edge‑case values."""
    # Case 1: Shipping subsidy exceeds gross
    payload = DEFAULT_PAYLOAD.copy()
    payload["monthly_gross_commission_brl"] = 1000.0
    payload["shipping_subsidy_received_brl"] = 1500.0
    payload["platform_fee_pct"] = 10.0
    result = execute_action(
        "simulate_net_commission_after_deductions",
        payload,
        tenant_ctx={},
    )
    assert result["taxable_base_brl"] == 0.0
    assert result["platform_fee_brl"] == 100.0
    assert result["net_commission_brl"] == -100.0

    # Case 2: Zero fee and zero shipping subsidy
    payload = DEFAULT_PAYLOAD.copy()
    payload["platform_fee_pct"] = 0.0
    payload["shipping_subsidy_received_brl"] = 0.0
    result = execute_action(
        "simulate_net_commission_after_deductions",
        payload,
        tenant_ctx={},
    )
    taxable_base = payload["monthly_gross_commission_brl"]
    pis = round(taxable_base * 0.0065, 2)
    cofins = round(taxable_base * 0.03, 2)
    irrf = round(taxable_base * 0.15, 2)
    total_taxes = round(pis + cofins + irrf, 2)
    expected_net = round(taxable_base - 0.0 - total_taxes, 2)
    assert result["net_commission_brl"] == expected_net


def test_generate_fiscal_compliance_badge():
    """Test badge generation for compliant and non‑compliant cases."""
    # Compliant
    payload = DEFAULT_PAYLOAD.copy()
    payload["has_issuance_invoice"] = True
    result = execute_action(
        "generate_fiscal_compliance_badge",
        payload,
        tenant_ctx={},
    )
    assert result == {"badge": "compliant"}

    # Non‑compliant
    payload["has_issuance_invoice"] = False
    result = execute_action(
        "generate_fiscal_compliance_badge",
        payload,
        tenant_ctx={},
    )
    assert result == {"badge": "non-compliant"}


def test_handle_webhook_orders_paid():
    """Webhook handler should process 'orders/paid' events."""
    event_type = "orders/paid"
    payload = DEFAULT_PAYLOAD.copy()
    tenant_ctx = {}
    result = handle_webhook(event_type, payload, tenant_ctx)

    assert result["handled"] is True
    assert result["action"] == "simulate_net_commission_after_deductions"
    assert "net_commission_brl" in result["result"]


def test_boundary_and_invalid_payload(monkeypatch):
    """Test resilience to missing keys, wrong types, and HMAC failure."""
    # Missing key
    incomplete_payload = DEFAULT_PAYLOAD.copy()
    del incomplete_payload["monthly_gross_commission_brl"]
    with pytest.raises(ValueError) as excinfo:
        execute_action("calculate_brazilian_creator_tax_liability", incomplete_payload, {})
    assert "Missing key" in str(excinfo.value)

    # Wrong type
    bad_payload = DEFAULT_PAYLOAD.copy()
    bad_payload["platform_fee_pct"] = "five percent"
    with pytest.raises(ValueError) as excinfo:
        execute_action("simulate_net_commission_after_deductions", bad_payload, {})
    assert "Invalid type" in str(excinfo.value)

    # HMAC verification failure
    def fake_hmac_verify(secret, payload):
        return False

    monkeypatch.setattr("handler._hmac_verify", fake_hmac_verify)
    tenant_ctx = {"hmac_secret": "secret"}
    with pytest.raises(ValueError) as excinfo:
        execute_action("calculate_brazilian_creator_tax_liability", DEFAULT_PAYLOAD, tenant_ctx)
    assert "HMAC verification failed" in str(excinfo.value)

    # Unknown action returns empty dict
    result = execute_action("unknown_action", DEFAULT_PAYLOAD, {})
    assert result == {}

    # Unknown event type handled False
    result = handle_webhook("unknown_event", DEFAULT_PAYLOAD, {})
    assert result["handled"] is False
    assert "error" not in result