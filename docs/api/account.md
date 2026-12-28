# Account billing and notifications

[Русская версия](account_RU.md)

The integration reads contract balances and account notifications from `dom.ufanet.ru` and invoices from `smartmoney.ufanet.ru`. All three requests use `Authorization: JWT <UFANET_ACCESS>`.

| Request | Evidence | Fields used by Home Assistant |
|---|---|---|
| `GET /api/v0/contract/` | **Confirmed** | Contract `title` and `balance` |
| `GET smartmoney.ufanet.ru/api/v1/invoices/?page=1` | **Confirmed** for reading invoices | `results` and the presence of `next`. Invoice fields include `name`, `amount`, `status`, `created_at`, `payed_at`, `block_date` and an optional `payment_url`. |
| `GET /api/v1/notifications/?page=1` | **Confirmed** | `title`, `body` and `created_at` from `results`. The presence of `next` indicates another page. |

Android 4.4.0 uses `POST /api/company_service/provider` in its profile flow. The older contract endpoint still returns balances on the tested account. The app's additional detailed billing endpoints returned HTTP 403 for that account. [Verification matrix](STATUS.md)

## Home Assistant services

The response services require a Home Assistant administrator. Select an account with `config_entry_id` or the Home Assistant `device_id` of an associated device. When both are supplied, they must refer to the same entry. With one loaded account, these fields may be omitted. `page` starts at 1.

- `ufanet_intercom.get_billing` returns `contracts`, the paged `invoices`, `page`, `has_more`, `payment_portal` and `last_success`. The latter is the time of the last successful automatic invoice check in UTC, or `null` before the first success. An unavailable section returns `null`, while an empty result returns an empty list. Monetary values are decimal strings when available. `paid_at` is the normalized form of the provider's `payed_at`.
- `ufanet_intercom.get_notifications` returns `notifications`, `page` and `has_more`. The journal is loaded on demand through the corresponding tab or `custom:ufanet-notifications-card`.
- `ufanet_intercom.get_contract_details` returns services, tariffs, paid periods and estimated payment alerts. If the contract index returns HTTP 403, the service returns available balances, `complete: false`, `unavailable_reason: contract_access` and an empty alert list.
- `ufanet_intercom.get_billing_history` reads 1–12 calendar months of operations. It uses a dedicated session with the configured account at `my.ufanet.ru` and disables redirects. A rejected portal login returns `complete: false` and `unavailable_reason: portal_login`. This was the outcome on the tested account.

Cards share a 30-minute on-demand balance cache. Complete details and history responses stay in memory for up to 24 hours. Both intervals are configurable per entry. Manual refresh sends `force: true`. For balances alone, use `get_billing` with `include_invoices: false`.

## Payments and reminders

Home Assistant treats `in_progress` and `failed` as unpaid for the reminder. The first check runs when an account is set up, and the next daily check is due 24 hours after a successful check. A temporary failure schedules one retry after 30 minutes. The schedule and the last confirmed reminder survive restarts. A successful check that finds no unpaid invoices dismisses the reminder.

The billing card links to the Ufanet account. When an `in_progress` invoice already has a valid HTTPS link on `pay.tbank.ru`, the service returns it as `checkout_url`. Checkout and confirmation take place on the payment site. Link handling and unpaid reminders were exercised with fixtures. The live account verified balances, paid invoices and the journal.
