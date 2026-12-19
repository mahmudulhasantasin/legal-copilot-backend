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

_MFS_CHANNELS: Tuple[Tuple[str, str, str], ...] = (
    ("bKash", "#e2136e", "bK"),
    ("Nagad", "#f26522", "N"),
    ("Rocket", "#8c3494", "R"),
)

_ADVOTECH_LOGO_PATH = (
    "M63.16 6.64L64.26 6.55L65.04 7.0L65.56 8.01L65.45 8.98L58.82 20.12L57.81 20.76L56.64 20.62"
    "L55.76 19.73L55.72 18.55L62.18 7.42Z"
    "M65.88 9.57L66.02 9.4L66.41 9.61L67.11 11.13L70.22 13.87L72.27 14.63L74.8 16.45L77.93 17.51"
    "L79.49 17.35L79.76 17.77L73.24 28.63L72.63 28.12L72.27 26.95L71.68 26.33L69.73 26.81L67.77 26.74"
    "L67.53 26.95L65.75 30.66L66.85 32.81L67.22 34.57L67.06 36.52L66.66 37.7L39.7 84.38L37.22 87.5"
    "L34.38 89.93L30.47 92.04L27.15 93.04L23.24 93.41L19.14 93.01L15.43 91.84L12.5 90.25L10.43 88.67"
    "L8.33 86.52L6.4 83.79L5.22 81.45L4.41 79.1L3.83 76.17L3.75 72.85L4.26 69.34L5.0 66.99L6.2 64.45"
    "L26.87 28.71L29.1 26.15L31.84 24.38L33.59 23.75L35.74 23.38L39.06 23.59L42.19 24.73L44.89 26.76"
    "L46.73 29.1L49.53 33.98L42.19 46.86L41.99 46.83L36.96 38.09L36.72 37.74L36.52 37.89L17.37 71.09"
    "L16.74 73.05L16.74 74.8L17.33 76.76L18.59 78.52L20.12 79.72L21.88 80.35L23.24 80.5L24.61 80.34"
    "L26.17 79.78L27.69 78.71L28.95 77.15L55.62 31.05L56.84 29.85L58.2 29.07L59.57 28.64L62.11 28.57"
    "L64.29 24.8L63.2 22.85L62.7 20.87L61.33 20.49L59.96 20.72L59.57 20.59L59.48 20.31Z"
    "M81.19 17.38L82.03 17.25L83.12 17.77L83.64 18.75L83.45 19.92L76.95 30.8L75.98 31.49L74.61 31.33"
    "L73.76 30.27L73.89 28.91L80.27 18.16Z"
    "M92.09 22.85L92.77 22.94L93.36 23.57L94.34 23.1L94.92 23.13L95.37 23.44L95.89 24.41L77.15 37.4"
    "L76.76 37.57L76.56 37.41L75.99 36.13L76.17 35.63L76.91 34.96L76.51 33.98L76.79 33.4Z"
    "M61.29 54.49L78.76 84.77L79.12 87.3L78.61 89.45L77.11 91.6L74.8 93.05L73.24 93.4L71.09 93.25"
    "L69.53 92.64L67.76 91.21L53.86 67.38Z"
)

_CARD_BADGE_SVGS = {
    "VISA": (
        '<span class="ch-mark ch-visa" aria-hidden="true">VISA</span>'
    ),
    "MasterCard": (
        '<span class="ch-mark ch-mc" aria-hidden="true">'
        '<svg width="26" height="16" viewBox="0 0 26 16" fill="none">'
        '<circle cx="10" cy="8" r="7" fill="#eb001b"/>'
        '<circle cx="16" cy="8" r="7" fill="#f79e1b" fill-opacity="0.88"/>'
        '</svg></span>'
    ),
}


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
    """Render a self-contained, production-grade simulated sandbox checkout page."""
    esc_ref = html.escape(reference_code, quote=True)
    esc_token = html.escape(token, quote=True)
    esc_pkg = html.escape(package_name, quote=True)
    esc_amount = html.escape(f"{Decimal(amount_bdt):,.2f}", quote=True)
    esc_credits = html.escape(f"{total_credits:,}", quote=True)
    esc_status = html.escape(status_value, quote=True)
    esc_submit = html.escape(submit_action_url, quote=True)
    esc_return = html.escape(return_url, quote=True)

    is_pending = status_value == "PENDING"

    if is_pending:
        mfs_html = "\n".join(
            f'<label class="ch-card">'
            f'<input type="radio" name="channel" value="{html.escape(name, quote=True)}"'
            f'{" checked" if i == 0 else ""}>'
            f'<span class="ch-dot" style="background:{color}">{initials}</span>'
            f'<span class="ch-name">{html.escape(name, quote=True)}</span>'
            f'<span class="ch-check" aria-hidden="true">'
            f'<svg width="12" height="12" viewBox="0 0 12 12" fill="none">'
            f'<path d="M2.5 6.2L4.9 8.6L9.5 3.6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
            f'</svg></span>'
            f'</label>'
            for i, (name, color, initials) in enumerate(_MFS_CHANNELS)
        )
        cards_html = "\n".join(
            f'<label class="ch-card ch-card-wide">'
            f'<input type="radio" name="channel" value="{html.escape(name, quote=True)}">'
            f'{_CARD_BADGE_SVGS[name]}'
            f'<span class="ch-name">{html.escape(name, quote=True)}</span>'
            f'<span class="ch-check" aria-hidden="true">'
            f'<svg width="12" height="12" viewBox="0 0 12 12" fill="none">'
            f'<path d="M2.5 6.2L4.9 8.6L9.5 3.6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
            f'</svg></span>'
            f'</label>'
            for name in ("VISA", "MasterCard")
        )
        body_controls = f"""
        <form id="checkoutForm" method="post" action="{esc_submit}">
          <input type="hidden" name="ref" value="{esc_ref}">
          <input type="hidden" name="token" value="{esc_token}">

          <div class="group-label">Mobile Banking</div>
          <div class="grid-3">{mfs_html}</div>

          <div class="group-label group-label-spaced">Debit / Credit Card</div>
          <div class="grid-2">{cards_html}</div>

          <div class="actions">
            <button type="submit" name="action" value="success" class="btn btn-primary" data-loading-label="Completing payment...">
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                <path d="M4.5 7V5.25a3.5 3.5 0 1 1 7 0V7" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>
                <rect x="2.75" y="7" width="10.5" height="7" rx="2" stroke="currentColor" stroke-width="1.6"/>
              </svg>
              <span>Complete Test Payment &middot; &#2547;{esc_amount}</span>
            </button>
            <div class="secondary-row">
              <button type="submit" name="action" value="fail" class="btn btn-danger-outline" data-loading-label="Recording failure...">
                Simulate Failure
              </button>
              <button type="submit" name="action" value="cancel" class="btn btn-neutral-outline" data-loading-label="Cancelling...">
                Cancel &amp; Return
              </button>
            </div>
          </div>
        </form>"""
    else:
        status_cls = "status-ok" if status_value == "APPROVED" else "status-muted"
        body_controls = f"""
        <div class="status-box">
          <div class="status-pill {status_cls}">{esc_status}</div>
          <div class="status-title">Payment already processed</div>
          <p class="status-sub">This sandbox checkout session has already reached a final state and cannot be replayed.</p>
          <a class="btn btn-primary" href="{esc_return}">Return to AdvoTech Copilot</a>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <title>Checkout &middot; AdvoTech Copilot &mdash; {esc_ref}</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Cpath fill='%230a0a0a' fill-rule='evenodd' d='{_ADVOTECH_LOGO_PATH}'/%3E%3C/svg%3E">
  <style>
    :root {{
      --bg: #f3f1ec;
      --surface: #ffffff;
      --surface-subtle: #f8f7f4;
      --border: #e5e2da;
      --border-strong: #d4d0c5;
      --text: #111827;
      --text-secondary: #4b5563;
      --text-muted: #6b7280;
      --brand: #059669;
      --brand-hover: #047857;
      --brand-soft: #ecfdf5;
      --brand-ring: rgba(5, 150, 105, 0.16);
      --amber-bg: #fffbeb;
      --amber-border: #fde68a;
      --amber-text: #92400e;
      --danger-text: #b91c1c;
      --danger-border: #fecaca;
      --danger-bg: #fef2f2;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{ height: 100%; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, "Helvetica Neue", Arial, sans-serif;
      background:
        radial-gradient(circle at top left, rgba(5, 150, 105, 0.06), transparent 42%),
        radial-gradient(circle at bottom right, rgba(15, 23, 42, 0.05), transparent 45%),
        var(--bg);
      color: var(--text);
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      padding: 24px 16px;
      -webkit-font-smoothing: antialiased;
    }}
    .shell {{
      width: 100%;
      max-width: 448px;
    }}
    .card {{
      background: var(--surface);
      border-radius: 20px;
      border: 1px solid var(--border);
      box-shadow:
        0 20px 50px rgba(17, 24, 39, 0.08),
        0 2px 6px rgba(17, 24, 39, 0.03);
      overflow: hidden;
    }}
    .header {{
      padding: 18px 22px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      border-bottom: 1px solid var(--border);
    }}
    .brand-wrap {{
      display: flex;
      align-items: center;
      gap: 10px;
      min-width: 0;
    }}
    .brand-icon {{
      width: 34px;
      height: 34px;
      border-radius: 10px;
      background: #0f172a;
      color: #ffffff;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
    }}
    .brand-name {{
      font-size: 15px;
      font-weight: 700;
      letter-spacing: -0.01em;
      line-height: 1.2;
      color: var(--text);
    }}
    .brand-sub {{
      font-size: 12px;
      color: var(--text-muted);
      line-height: 1.2;
      margin-top: 2px;
    }}
    .env-badge {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 10.5px;
      font-weight: 700;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      color: var(--amber-text);
      background: var(--amber-bg);
      border: 1px solid var(--amber-border);
      padding: 5px 10px;
      border-radius: 999px;
      white-space: nowrap;
      flex-shrink: 0;
    }}
    .env-dot {{
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: #d97706;
    }}
    .notice {{
      display: flex;
      align-items: flex-start;
      gap: 10px;
      background: var(--amber-bg);
      border-bottom: 1px solid var(--amber-border);
      padding: 11px 22px;
      font-size: 12.5px;
      line-height: 1.45;
      color: var(--amber-text);
    }}
    .notice svg {{
      flex-shrink: 0;
      margin-top: 2px;
    }}
    .content {{
      padding: 22px;
    }}
    .amount-hero {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 14px;
    }}
    .amount-label {{
      font-size: 12.5px;
      font-weight: 500;
      color: var(--text-muted);
    }}
    .amount-value {{
      font-size: 28px;
      font-weight: 800;
      letter-spacing: -0.03em;
      color: var(--text);
      font-variant-numeric: tabular-nums;
      line-height: 1.1;
    }}
    .amount-currency {{
      font-size: 13px;
      font-weight: 600;
      color: var(--text-muted);
      margin-left: 4px;
    }}
    .summary {{
      background: var(--surface-subtle);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 12px 14px;
      margin-bottom: 20px;
    }}
    .row {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      font-size: 13px;
      padding: 6px 0;
    }}
    .row + .row {{
      border-top: 1px solid rgba(229, 226, 218, 0.7);
    }}
    .row-key {{
      color: var(--text-muted);
    }}
    .row-val {{
      font-weight: 600;
      color: var(--text);
      text-align: right;
    }}
    .ref-wrap {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }}
    .ref-code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 12.5px;
      font-weight: 600;
      color: var(--text);
    }}
    .copy-btn {{
      appearance: none;
      border: 1px solid var(--border-strong);
      background: #ffffff;
      color: var(--text-secondary);
      border-radius: 6px;
      padding: 2px 7px;
      font-size: 11px;
      font-weight: 600;
      cursor: pointer;
      transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
    }}
    .copy-btn:hover {{
      background: #f3f4f6;
      color: var(--text);
    }}
    .copy-btn.copied {{
      background: var(--brand-soft);
      border-color: #a7f3d0;
      color: var(--brand-hover);
    }}
    .credits-pill {{
      display: inline-flex;
      align-items: center;
      background: var(--brand-soft);
      color: var(--brand-hover);
      border: 1px solid #a7f3d0;
      border-radius: 999px;
      padding: 2px 9px;
      font-size: 12px;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }}
    .group-label {{
      font-size: 11px;
      font-weight: 700;
      color: var(--text-muted);
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 8px;
    }}
    .group-label-spaced {{
      margin-top: 14px;
    }}
    .grid-3 {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 8px;
    }}
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(2, 1fr);
      gap: 8px;
    }}
    .ch-card {{
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 6px;
      border: 1.5px solid var(--border);
      background: var(--surface);
      border-radius: 12px;
      padding: 12px 8px 11px;
      cursor: pointer;
      user-select: none;
      transition: border-color 0.15s ease, background 0.15s ease, box-shadow 0.15s ease, transform 0.1s ease;
    }}
    .ch-card-wide {{
      flex-direction: row;
      justify-content: flex-start;
      padding: 11px 12px;
      gap: 9px;
    }}
    .ch-card input {{
      position: absolute;
      opacity: 0;
      pointer-events: none;
    }}
    .ch-card:hover {{
      border-color: var(--border-strong);
      background: var(--surface-subtle);
    }}
    .ch-card:has(input:focus-visible) {{
      box-shadow: 0 0 0 3px var(--brand-ring);
      border-color: var(--brand);
    }}
    .ch-card:has(input:checked) {{
      border-color: var(--brand);
      background: var(--brand-soft);
      box-shadow: 0 0 0 3px var(--brand-ring);
    }}
    .ch-dot {{
      width: 30px;
      height: 30px;
      border-radius: 9px;
      color: #ffffff;
      font-size: 11px;
      font-weight: 800;
      letter-spacing: -0.02em;
      display: inline-flex;
      align-items: center;
      justify-content: center;
    }}
    .ch-mark {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      min-width: 34px;
      height: 22px;
      border-radius: 5px;
      background: #f8fafc;
      border: 1px solid #e2e8f0;
      padding: 0 4px;
    }}
    .ch-visa {{
      font-size: 10.5px;
      font-weight: 900;
      font-style: italic;
      letter-spacing: 0.02em;
      color: #1a1f71;
    }}
    .ch-name {{
      font-size: 12.5px;
      font-weight: 600;
      color: var(--text);
    }}
    .ch-check {{
      position: absolute;
      top: 6px;
      right: 6px;
      width: 17px;
      height: 17px;
      border-radius: 50%;
      background: var(--brand);
      color: #ffffff;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      opacity: 0;
      transform: scale(0.75);
      transition: opacity 0.15s ease, transform 0.15s ease;
    }}
    .ch-card-wide .ch-check {{
      top: 50%;
      right: 10px;
      transform: translateY(-50%) scale(0.75);
    }}
    .ch-card:has(input:checked) .ch-check {{
      opacity: 1;
      transform: scale(1);
    }}
    .ch-card-wide:has(input:checked) .ch-check {{
      transform: translateY(-50%) scale(1);
    }}
    .actions {{
      margin-top: 20px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .secondary-row {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }}
    .btn {{
      appearance: none;
      width: 100%;
      border-radius: 12px;
      font-family: inherit;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 8px;
      text-decoration: none;
      transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease, opacity 0.15s ease, transform 0.06s ease;
    }}
    .btn:active {{
      transform: translateY(1px);
    }}
    .btn:disabled {{
      opacity: 0.65;
      cursor: not-allowed;
      transform: none;
    }}
    .btn-primary {{
      border: 1px solid var(--brand);
      background: var(--brand);
      color: #ffffff;
      padding: 13px 16px;
      box-shadow: 0 4px 12px rgba(5, 150, 105, 0.22);
    }}
    .btn-primary:hover:not(:disabled) {{
      background: var(--brand-hover);
      border-color: var(--brand-hover);
    }}
    .btn-danger-outline {{
      border: 1px solid var(--danger-border);
      background: #ffffff;
      color: var(--danger-text);
      padding: 10px 12px;
      font-size: 13px;
    }}
    .btn-danger-outline:hover:not(:disabled) {{
      background: var(--danger-bg);
    }}
    .btn-neutral-outline {{
      border: 1px solid var(--border-strong);
      background: #ffffff;
      color: var(--text-secondary);
      padding: 10px 12px;
      font-size: 13px;
    }}
    .btn-neutral-outline:hover:not(:disabled) {{
      background: var(--surface-subtle);
      color: var(--text);
    }}
    .status-box {{
      text-align: center;
      padding: 10px 4px 4px;
    }}
    .status-pill {{
      display: inline-block;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      padding: 4px 10px;
      border-radius: 999px;
      margin-bottom: 10px;
    }}
    .status-ok {{
      background: var(--brand-soft);
      color: var(--brand-hover);
      border: 1px solid #a7f3d0;
    }}
    .status-muted {{
      background: #f3f4f6;
      color: var(--text-secondary);
      border: 1px solid #e5e7eb;
    }}
    .status-title {{
      font-size: 17px;
      font-weight: 700;
      color: var(--text);
      margin-bottom: 6px;
    }}
    .status-sub {{
      margin: 0 0 18px;
      font-size: 13px;
      line-height: 1.5;
      color: var(--text-muted);
    }}
    .footer {{
      margin-top: 14px;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      text-align: center;
      font-size: 11.5px;
      color: var(--text-muted);
      line-height: 1.4;
      padding: 0 8px;
    }}
    .footer svg {{
      flex-shrink: 0;
      color: var(--brand);
    }}
    @media (max-width: 420px) {{
      .content {{ padding: 18px 16px; }}
      .header {{ padding: 15px 16px; }}
      .notice {{ padding: 10px 16px; }}
      .amount-value {{ font-size: 24px; }}
      .secondary-row {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <main class="shell">
    <section class="card" aria-label="Simulated Sandbox Checkout">
      <header class="header">
        <div class="brand-wrap">
          <div class="brand-icon" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 100 100" fill="none">
              <path fill="#ffffff" fill-rule="evenodd" d="{_ADVOTECH_LOGO_PATH}"/>
            </svg>
          </div>
          <div>
            <div class="brand-name">AdvoTech Copilot</div>
            <div class="brand-sub">Payment Checkout</div>
          </div>
        </div>
        <span class="env-badge"><span class="env-dot" aria-hidden="true"></span>Demo Fallback</span>
      </header>

      <div class="notice" role="status">
        <svg width="16" height="16" viewBox="0 0 20 20" fill="none" aria-hidden="true">
          <path d="M10 3L2 17h16L10 3z" stroke="#d97706" stroke-width="1.6" stroke-linejoin="round"/>
          <path d="M10 8v4" stroke="#d97706" stroke-width="1.7" stroke-linecap="round"/>
          <circle cx="10" cy="14.5" r="0.9" fill="#d97706"/>
        </svg>
        <span>SSLCommerz Sandbox is temporarily unreachable &mdash; <strong>Simulated Sandbox Checkout</strong> is active for demo purposes. No real money is charged.</span>
      </div>

      <div class="content">
        <div class="amount-hero">
          <span class="amount-label">Total Payable</span>
          <span class="amount-value">&#2547;{esc_amount}<span class="amount-currency">BDT</span></span>
        </div>

        <div class="summary">
          <div class="row">
            <span class="row-key">Reference ID</span>
            <span class="row-val ref-wrap">
              <span class="ref-code" id="refCode">{esc_ref}</span>
              <button type="button" class="copy-btn" id="copyRefBtn" aria-label="Copy reference ID">Copy</button>
            </span>
          </div>
          <div class="row">
            <span class="row-key">Package</span>
            <span class="row-val">{esc_pkg}</span>
          </div>
          <div class="row">
            <span class="row-key">Credits to add</span>
            <span class="row-val"><span class="credits-pill">+{esc_credits} credits</span></span>
          </div>
        </div>

        {body_controls}
      </div>
    </section>

    <footer class="footer">
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true">
        <path d="M8 1.5l5 2.2v4.1c0 3-2.1 5.8-5 6.7-2.9-.9-5-3.7-5-6.7V3.7l5-2.2z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/>
      </svg>
      <span>Sandbox fallback mode &middot; Automatically disabled in live production</span>
    </footer>
  </main>

  <script>
    (function () {{
      var copyBtn = document.getElementById("copyRefBtn");
      var refEl = document.getElementById("refCode");
      if (copyBtn && refEl && navigator.clipboard) {{
        copyBtn.addEventListener("click", function () {{
          navigator.clipboard.writeText(refEl.textContent.trim()).then(function () {{
            copyBtn.textContent = "Copied";
            copyBtn.classList.add("copied");
            setTimeout(function () {{
              copyBtn.textContent = "Copy";
              copyBtn.classList.remove("copied");
            }}, 1600);
          }}).catch(function () {{}});
        }});
      }}

      var form = document.getElementById("checkoutForm");
      if (form) {{
        var submitted = false;
        form.addEventListener("submit", function (e) {{
          if (submitted) {{
            e.preventDefault();
            return;
          }}
          submitted = true;
          var btn = e.submitter;
          if (btn) {{
            var label = btn.getAttribute("data-loading-label");
            if (label) {{
              var span = btn.querySelector("span");
              if (span) {{
                span.textContent = label;
              }} else {{
                btn.textContent = label;
              }}
            }}
          }}
          // Disable buttons on next tick so the clicked button's name/value is still submitted.
          setTimeout(function () {{
            var buttons = form.querySelectorAll("button[type='submit']");
            for (var i = 0; i < buttons.length; i++) {{
              buttons[i].disabled = true;
            }}
          }}, 0);
        }});
      }}
    }})();
  </script>
</body>
</html>"""
