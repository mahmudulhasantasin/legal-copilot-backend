"""
Opt-in simulated sandbox checkout fallback for demos when SSLCommerz sandbox is unreachable.

Security guarantees:
- Strictly disabled unless BOTH SSLCOMMERZ_IS_SANDBOX=true AND SSLCOMMERZ_ALLOW_MOCK_CHECKOUT=true.
- Every checkout URL is authenticated with an HMAC-SHA256 token bound to reference_code + SECRET_KEY.
- Only payments explicitly marked with session key `MOCK_<reference_code>` can be completed here.
- All rendered HTML values are strictly escaped to prevent XSS.
"""

from __future__ import annotations

import hashlib
import hmac
import html
from decimal import Decimal
from typing import Tuple

MOCK_SESSION_PREFIX = "MOCK_"

ALLOWED_MOCK_CHANNELS: Tuple[str, ...] = (
    "bKash",
    "Nagad",
    "Rocket",
    "VISA",
    "MasterCard",
)


def make_mock_session_key(reference_code: str) -> str:
    return f"{MOCK_SESSION_PREFIX}{reference_code}"


def is_mock_session(session_key: str | None, reference_code: str) -> bool:
    return bool(session_key and hmac.compare_digest(session_key, make_mock_session_key(reference_code)))


def sign_mock_checkout_token(reference_code: str, secret_key: str) -> str:
    """Create a deterministic HMAC-SHA256 token bound to a single payment reference_code."""
    msg = f"mock-checkout:{reference_code}".encode("utf-8")
    return hmac.new(secret_key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_mock_checkout_token(reference_code: str, token: str, secret_key: str) -> bool:
    """Timing-safe verification of the mock checkout token."""
    if not reference_code or not token or not secret_key:
        return False
    expected = sign_mock_checkout_token(reference_code, secret_key)
    return hmac.compare_digest(expected, token.strip())


def normalize_mock_channel(channel: str | None) -> str:
    raw = (channel or "").strip().lower()
    for allowed in ALLOWED_MOCK_CHANNELS:
        if allowed.lower() == raw:
            return allowed
    return "bKash"


def render_mock_checkout_html(
    *,
    reference_code: str,
    token: str,
    package_name: str,
    amount_bdt: Decimal,
    total_credits: int,
    status_value: str,
    submit_action_url: str,
    return_url: str,
) -> str:
    """Render a self-contained, clearly labeled simulated sandbox checkout page."""
    esc_ref = html.escape(reference_code, quote=True)
    esc_token = html.escape(token, quote=True)
    esc_pkg = html.escape(package_name, quote=True)
    esc_amount = html.escape(f"{Decimal(amount_bdt):,.2f}", quote=True)
    esc_credits = html.escape(str(total_credits), quote=True)
    esc_status = html.escape(status_value, quote=True)
    esc_submit = html.escape(submit_action_url, quote=True)
    esc_return = html.escape(return_url, quote=True)

    is_pending = status_value == "PENDING"

    if is_pending:
        channel_options = "\n".join(
            f'<label class="channel"><input type="radio" name="channel" value="{html.escape(ch, quote=True)}"'
            f'{" checked" if i == 0 else ""}><span>{html.escape(ch)}</span></label>'
            for i, ch in enumerate(ALLOWED_MOCK_CHANNELS)
        )
        body_controls = f"""
        <form method="post" action="{esc_submit}">
          <input type="hidden" name="ref" value="{esc_ref}">
          <input type="hidden" name="token" value="{esc_token}">
          <div class="section-label">Simulated Payment Channel</div>
          <div class="channels">{channel_options}</div>
          <div class="actions">
            <button type="submit" name="action" value="success" class="btn btn-success">
              Simulate Payment Success
            </button>
            <button type="submit" name="action" value="fail" class="btn btn-fail">
              Simulate Failed
            </button>
            <button type="submit" name="action" value="cancel" class="btn btn-cancel">
              Cancel &amp; Return
            </button>
          </div>
        </form>"""
    else:
        body_controls = f"""
        <div class="status-box">
          <div class="status-title">Payment already processed</div>
          <div class="status-value">Current status: <strong>{esc_status}</strong></div>
          <a class="btn btn-cancel" href="{esc_return}">Return to ContractMind</a>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <title>Simulated Sandbox Checkout — {esc_ref}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f3f4f6;
      color: #111827;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px;
    }}
    .card {{
      width: 100%;
      max-width: 460px;
      background: #ffffff;
      border-radius: 14px;
      box-shadow: 0 12px 32px rgba(17, 24, 39, 0.12);
      overflow: hidden;
      border: 1px solid #e5e7eb;
    }}
    .banner {{
      background: #fef3c7;
      color: #92400e;
      border-bottom: 1px solid #fcd34d;
      padding: 12px 18px;
      font-size: 13px;
      line-height: 1.45;
      font-weight: 500;
    }}
    .header {{
      background: #0f172a;
      color: #ffffff;
      padding: 18px 20px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .brand {{ font-size: 17px; font-weight: 700; letter-spacing: 0.2px; }}
    .badge {{
      background: #f59e0b;
      color: #111827;
      font-size: 11px;
      font-weight: 700;
      padding: 4px 8px;
      border-radius: 999px;
      text-transform: uppercase;
    }}
    .content {{ padding: 20px; }}
    .summary {{
      background: #f9fafb;
      border: 1px solid #e5e7eb;
      border-radius: 10px;
      padding: 14px 16px;
      margin-bottom: 18px;
    }}
    .row {{
      display: flex;
      justify-content: space-between;
      gap: 12px;
      font-size: 14px;
      padding: 5px 0;
    }}
    .row span:first-child {{ color: #6b7280; }}
    .row strong {{ color: #111827; text-align: right; }}
    .amount {{
      margin-top: 8px;
      padding-top: 10px;
      border-top: 1px dashed #d1d5db;
      font-size: 16px;
    }}
    .section-label {{
      font-size: 12px;
      font-weight: 600;
      color: #4b5563;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      margin-bottom: 8px;
    }}
    .channels {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
      margin-bottom: 18px;
    }}
    .channel {{
      display: flex;
      align-items: center;
      gap: 6px;
      border: 1px solid #d1d5db;
      border-radius: 8px;
      padding: 8px 10px;
      font-size: 13px;
      cursor: pointer;
      user-select: none;
    }}
    .channel:has(input:checked) {{
      border-color: #2563eb;
      background: #eff6ff;
      font-weight: 600;
    }}
    .actions {{
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .btn {{
      display: block;
      width: 100%;
      border: 0;
      border-radius: 9px;
      padding: 12px 14px;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      text-align: center;
      text-decoration: none;
    }}
    .btn-success {{ background: #16a34a; color: #ffffff; }}
    .btn-success:hover {{ background: #15803d; }}
    .btn-fail {{ background: #dc2626; color: #ffffff; }}
    .btn-fail:hover {{ background: #b91c1c; }}
    .btn-cancel {{ background: #e5e7eb; color: #1f2937; }}
    .btn-cancel:hover {{ background: #d1d5db; }}
    .status-box {{
      text-align: center;
      padding: 12px 0 4px;
    }}
    .status-title {{ font-size: 16px; font-weight: 700; margin-bottom: 6px; }}
    .status-value {{ font-size: 14px; color: #4b5563; margin-bottom: 16px; }}
    .footer {{
      padding: 12px 20px 16px;
      font-size: 12px;
      color: #6b7280;
      text-align: center;
      border-top: 1px solid #f3f4f6;
      line-height: 1.4;
    }}
  </style>
</head>
<body>
  <div class="card">
    <div class="banner">
      SSLCommerz Sandbox is temporarily unreachable &mdash; Simulated Sandbox Checkout (Demo Fallback). No real money is charged.
    </div>
    <div class="header">
      <div class="brand">ContractMind</div>
      <div class="badge">Demo Fallback</div>
    </div>
    <div class="content">
      <div class="summary">
        <div class="row"><span>Reference ID</span><strong>{esc_ref}</strong></div>
        <div class="row"><span>Package</span><strong>{esc_pkg}</strong></div>
        <div class="row"><span>Credits</span><strong>{esc_credits} credits</strong></div>
        <div class="row amount"><span>Payable Amount</span><strong>&#2547;{esc_amount} BDT</strong></div>
      </div>
      {body_controls}
    </div>
    <div class="footer">
      Demo-only simulation gated behind <code>SSLCOMMERZ_IS_SANDBOX=true</code> and <code>SSLCOMMERZ_ALLOW_MOCK_CHECKOUT=true</code>. Automatically disabled in live mode.
    </div>
  </div>
</body>
</html>"""
