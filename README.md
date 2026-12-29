# Precoro ↔ Xero sync

A FastAPI + PostgreSQL app that connects to a Xero organisation, imports its suppliers and expense accounts, and sends Precoro invoices to Xero as bills. OAuth 2.0 and the API client are written by hand on top of `httpx`.

- [How it works](#how-it-works)
- [Set up and run](#set-up-and-run) · [Tests](#tests) · [Try the whole scenario](#try-the-whole-scenario)
- [Result in the Demo Company](#result-in-the-demo-company) · [Scenarios from the task](#scenarios-from-the-task)
- [Decisions and assumptions](#decisions-and-assumptions) · [Known limitations](#known-limitations)
- [Questions I would ask the team](#questions-i-would-ask-the-team) · [What I would do next](#what-i-would-do-next)
- [What if the app crashes right after Xero creates the bill?](#what-if-the-app-crashes-right-after-xero-creates-the-bill)

## How it works

```mermaid
flowchart TD
    api["api: HTTP only"] --> services["services: business logic, transactions"]
    services --> repositories["repositories: database access"]
    services --> xero["integrations/xero: OAuth, tokens, HTTP client, mapping"]
    repositories --> db[("PostgreSQL")]
    xero --> cloud["Xero API"]
    xero -->|tokens| db
```

`app/deps.py` wires everything through `Depends`. Xero's endpoints, field names and error format stay in `integrations/xero`. `BillService` still depends on its types, though: a second accounting system would need a common interface between the services and the integrations first. I didn't design one from a single example.

```
app/
  api/                 routes
  services/            business logic and transactions
  repositories/        database queries
  integrations/xero/   OAuth, token storage, API client, schemas and mapping
  models/              SQLAlchemy tables
  schemas/             request and response bodies, including the Precoro invoice
alembic/               migrations
docker/postgres/       creates the test database
tests/
  unit/                mapping, settings, error format
  integration/         endpoints with a real database and a mocked Xero
  fixtures/            a Precoro invoice and a Xero answer
screenshots/           the result in the Demo Company
```

Sending an invoice:

```mermaid
sequenceDiagram
    participant P as Precoro
    participant A as App
    participant D as PostgreSQL
    participant X as Xero
    P->>A: POST /invoices/send
    A->>D: lock the invoice
    A->>D: save the attempt as pending, commit
    A->>D: find the supplier and accounts
    Note over A: anything missing: failed, nothing is sent
    opt no bill is linked yet
        A->>X: search for a bill from an earlier send
    end
    A->>D: save what is about to be sent, commit
    A->>X: POST /Invoices, Idempotency-Key = attempt ID
    X-->>A: bill or validation errors
    A->>D: save the result and the link, commit
    A-->>P: result
```

No transaction is open while the app waits for Xero, except the one that holds the invoice's lock and, during a token refresh, the one that locks the connection.

## Set up and run

You need Python 3.12 ([uv](https://docs.astral.sh/uv/) downloads it if it's missing), uv, Docker, and a free Xero developer account.

### 1. Register the Xero app

1. Log in to Xero and open the **Demo Company** once, so it is available to connect. It resets itself after 28 days; then connect again and repeat the imports.
2. At [developer.xero.com](https://developer.xero.com/) open **My Apps** and create a new app:

   | Field | Value |
   | --- | --- |
   | App name | Anything without the word "Xero", which isn't allowed |
   | Who will use the app? | **Multiple organisations** |
   | What are you building? | **Web apps, portals or online dashboards** (auth type: Standard OAuth 2.0) |
   | Company or application URL | Any `https` address, such as your GitHub profile; `localhost` isn't accepted here |
   | Redirect URL | Exactly `http://localhost:8000/auth/callback` |

3. Under **Configuration** copy the client ID and choose **Generate a secret**. The secret is shown only once.

Scopes aren't chosen in the portal: the app asks for them when you connect. It asks for the least it needs: `offline_access`, `accounting.contacts.read`, `accounting.settings.read` and `accounting.invoices`. These are Xero's granular scopes, the only kind available to apps created since 2 March 2026.

### 2. Configure

```bash
cp .env.example .env
uv sync
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

In `.env` fill in `XERO_CLIENT_ID`, `XERO_CLIENT_SECRET` and `TOKEN_ENCRYPTION_KEY` (the key printed by the last command, including the final `=`). The other values work as they are.

### 3. Start

```bash
docker compose up -d --wait
uv run alembic upgrade head
uv run uvicorn app.main:create_app --factory
```

Postgres listens on port **5433**, so it doesn't clash with a local one.

## Tests

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

The tests need the Postgres container but no Xero credentials: Xero's answers are faked. They use a separate database, `precoro_xero_test`, built by the real migrations.

## Try the whole scenario

Use `localhost`, not `127.0.0.1`: the cookie that protects the connection flow is tied to the host.

1. **Connect.** Open <http://localhost:8000/auth/connect> in the address bar (not from `/docs`, it redirects to Xero) and allow access to the Demo Company. Do the rest at <http://localhost:8000/docs>. `GET /connection` shows the organisation.
2. **Import suppliers.** Take a `contact_id` from `GET /xero/contacts` and send `{"contact_ids": ["..."]}` to `POST /suppliers/import`. Send it again: the contact is in `already_imported`.
3. **Import accounts** with `POST /custom-fields/12/options/import`.
4. **Send the invoice.** Copy [`precoro_invoice.json`](tests/fixtures/precoro_invoice.json), put in your `supplier_id` (from `GET /suppliers`) and two `option_id`s (from `GET /custom-fields/12/options`), and send it to `POST /invoices/send`. If your Demo Company isn't in US dollars, change `currency` too.
5. **Change and send again.** For example, in the first line set `price` to `199.90` and `net_sum` to `999.50`, then set the invoice's own `net_sum` and `sum` to `1337.50`. The answer says `update`, with the same `xero_invoice_id`.
6. **See the status:** `GET /invoices/73015/integration` has the bill's ID and every attempt, newest first.
7. **Optional:** rename the contact in Xero and call `POST /suppliers/refresh`; void the bill in Xero and send the invoice again; disconnect with `DELETE /connection`.

| Endpoint | What it does |
| --- | --- |
| `GET /auth/connect`, `GET /auth/callback` | Start and finish the connection to Xero |
| `GET /connection`, `DELETE /connection` | Show the connection; disconnect, in Xero too |
| `GET /xero/contacts?page=N` | Active contacts, a page at a time, with `already_imported` |
| `POST /suppliers/import`, `POST /suppliers/refresh`, `GET /suppliers` | Import chosen contacts, update the imported ones, list them |
| `POST /custom-fields/12/options/import`, `GET /custom-fields/12/options` | Import expense accounts, list them |
| `POST /invoices/send` | Create or update the bill |
| `GET /invoices/{id}/integration` | Status, bill ID and attempts |
| `GET /health` | The app and the database are up |

## Result in the Demo Company

### After the first send

The bill awaits payment and has 3 lines on the imported accounts:

![Bill PD-88213 after the first send, awaiting payment, with three lines](screenshots/1-created-bill.png)

The total is 1,287.50, and the history shows it was created and approved through the API:

![Total of 1,287.50 and the history with Created and Approved](screenshots/2-created-total-history.png)

### After sending it again with a new price

The same bill, with the first price changed from 189.90 to 199.90:

![The same bill with the first price changed to 199.90](screenshots/3-updated-bill.png)

The total is now 1,337.50. **Created via precoro-sync** is the link to the invoice in Precoro:

![Total of 1,337.50 and the link to the invoice](screenshots/4-updated-total.png)

The history has a new **Edited** entry on the same bill:

![History with Created, Approved and Edited](screenshots/5-updated-history.png)

## Scenarios from the task

"Seen live" means checked by hand in the Demo Company. Every scenario also has a test.

| Situation | What happens | Seen live | Tests |
| --- | --- | --- | --- |
| First connection | `GET /connection` shows the organisation | Yes | [connect](tests/integration/test_connect.py) |
| Callback's `state` doesn't match | 400, nothing is stored | Yes | [connect](tests/integration/test_connect.py) |
| Access token is over 30 minutes old | Refreshed before the call; the user sees nothing | Yes | [tokens](tests/integration/test_tokens.py) |
| App removed in Xero's settings | Tokens erased, `disconnected`, 409 with the link to connect again. Both signs are handled: a 403 from the API and a rejected refresh | Only Xero's 403 answer | [xero_client](tests/integration/test_xero_client.py), [tokens](tests/integration/test_tokens.py) |
| User disconnects | Removed in Xero; imports and sends answer 409 `not_connected` | Yes, with the contact list | [tokens](tests/integration/test_tokens.py), [send_invoice](tests/integration/test_send_invoice.py) |
| Contacts don't fit on one page | `?page=N` and `page_count`; any contact can be imported by ID | No: the Demo Company has 56 contacts, one page | [suppliers](tests/integration/test_suppliers.py) |
| Contact imported twice | One supplier, reported in `already_imported` | Yes | [suppliers](tests/integration/test_suppliers.py) |
| Contact renamed in Xero | Refresh changes the name, the ID stays | Yes | [suppliers](tests/integration/test_suppliers.py) |
| Accounts imported twice | No duplicates; new accounts are added, names updated | Yes | [accounts](tests/integration/test_accounts.py) |
| Account archived in Xero | Not imported; if it was imported before, it becomes inactive | Yes | [accounts](tests/integration/test_accounts.py) |
| Supplier isn't imported | 422 names the supplier, nothing is sent | Yes | [send_invoice](tests/integration/test_send_invoice.py) |
| Line's account isn't imported | 422 names the line and the option, nothing is sent | Yes | [send_invoice](tests/integration/test_send_invoice.py) |
| Valid invoice | `AUTHORISED` bill, 3 lines, 1,287.50, linked | Yes | [send_invoice](tests/integration/test_send_invoice.py) |
| Sent again after a change | The same bill is updated | Yes | [resend_invoice](tests/integration/test_resend_invoice.py) |
| Bill voided, invoice sent again | 422 with the reason and Xero's message; no new bill ([why](#sending)) | Yes | [resend_invoice](tests/integration/test_resend_invoice.py) |
| Xero answers 429 | Waits for `Retry-After`, then finishes; over 60 seconds it answers at once | No: can't be triggered on demand; faked in tests, as the task asks | [xero_client](tests/integration/test_xero_client.py) |
| Xero refuses the data (400) | Xero's own messages are in `details` | Yes | [xero_client](tests/integration/test_xero_client.py) |
| Xero refuses the bill | `failed`, with the messages in the attempt | Yes | [send_invoice](tests/integration/test_send_invoice.py), [resend_invoice](tests/integration/test_resend_invoice.py) |
| Failed invoice sent again, gets through | `integrated`, both attempts are kept | Yes | [send_invoice](tests/integration/test_send_invoice.py) |
| Update of an integrated invoice fails | `failed`, the bill's ID stays; the next send updates that bill | Yes, without the next send | [resend_invoice](tests/integration/test_resend_invoice.py) |
| Status of an invoice never sent | `not_integrated` | Yes | [resend_invoice](tests/integration/test_resend_invoice.py) |

## Decisions and assumptions

### Connection and tokens

- **One organisation at a time.** If it is unclear which of several connected organisations the user has just authorised, the app refuses and names them: a guess could put bills in the wrong books. After connecting to a different organisation, the previous one stays connected in Xero until it is removed there.
- **State** is checked against an httpOnly cookie (the same browser finishes the flow) and in the database (issued by us, used once, valid for 10 minutes).
- **Tokens are encrypted** with a key kept outside the database. That protects dumps and backups, not a compromised server.
- **Refresh** happens a minute before expiry, or once after a 401. A row lock lets only one request refresh; the others wait and use the new token. The new access and refresh tokens are saved together.
- **Disconnected** means Xero answered `invalid_grant` to a refresh, or 403 because the user removed the app. Other failures, such as a wrong client secret or an outage, keep the tokens.
- **Disconnecting** always works locally. If Xero can't be reached, the answer has a warning to remove the app there by hand.

### Talking to Xero

- **Retries:** up to 3, for network errors, timeouts and 429, and for 5xx on reads only. Xero remembers an error for its idempotency key, so repeating a failed POST with the same key is pointless, and with a new one could create a duplicate. OAuth calls are sent once: a failed refresh keeps the connection, and the next request tries again.
- **429:** the app waits as long as `Retry-After` says, up to 60 seconds. For longer waits, such as the daily limit, it answers at once and says when to try again.
- **Errors** have one format, `{"error": {"code", "message", "details"}}`, with Xero's own messages in `details`.

### Imports

- **All active contacts are listed**, not only those Xero marks as suppliers: it sets that mark only after the first bill.
- **Archived in Xero** later: the supplier or option stays, because invoices may refer to it, but becomes inactive, and an invoice that uses it isn't sent.
- **IDs belong to an organisation:** imported rows and links remember which one they came from.
- **Record of imports:** I took it to mean the imported rows with their creation and update times. There is no separate log of import runs.

### Sending

- **Identity is the invoice's `id`,** not a hash of its content: the content changes when an invoice is corrected, and the corrected invoice must still reach the same bill.
- **Lines refer to the account by `AccountID`,** not by its code, which can be changed or reused in Xero.
- **All problems at once:** every missing supplier, option or account is listed in one answer, and the refusal is kept in the history.
- **Amounts** are accepted as strings and stay `Decimal` or strings all the way. A total that differs from `sum` is a warning, not a failure: the bill does exist.
- **Rounding is Xero's.** The app sends the exact quantity and unit price (Xero keeps up to 4 decimal places of the price), and Xero calculates each line. The lines' own `net_sum` isn't sent or compared, so a different rounding shows up only as a warning about the total.
- **Currency** goes to Xero as it is in the invoice. The app doesn't check that the organisation uses it or that it matches the supplier's default, and sends no exchange rate.
- **An invoice with taxes isn't sent.** Taxes are out of this task, and a bill without them would be approved for a smaller amount. If `tax_sum` isn't zero, the answer is 422 `taxes_not_supported`, and the refusal is kept in the history.
- **A voided bill is not re-created.** The accountant voided it on purpose, and a second bill could be paid twice. The send fails with that explanation, next to Xero's own message, and the link to the bill stays. Xero's refusal doesn't say the bill was voided, so the app reads the bill to find out. The same happens if the bill was voided before the app learned its ID: the search includes voided bills and recognises ours by its `Url`. Without a `url` in the invoice it can't be recognised, and a new bill is created.
- **A paid bill** is left for Xero to decide: it still allows some changes, such as a description. If it refuses, the answer explains why. I covered this with tests only, not in the Demo Company.
- **`note` isn't sent:** Xero documents `Reference` for sales invoices only.
- **The same invoice sent twice at once:** the second request gets 409. A Postgres advisory lock covers the whole send, and Postgres releases it if the app crashes.
- **At most 5 sends run at a time** per process, the number of calls Xero allows in progress per organisation. More get 503 immediately, instead of exhausting the database connections.
- **Status `pending`** means the invoice is being sent, or the app crashed during it. The next send settles the invoice's status; the interrupted attempt stays `pending` in the history, because its outcome is unknown.

## Known limitations

**1. Connecting another organisation during an import**
- *Scenario:* an import waits because Xero answered 429. Meanwhile the user connects a different organisation. The import continues with the new one, and its accounts are stored under the old.
- *Why it's rare:* the switch has to happen within one import, which normally takes seconds, and an app like this seldom changes its organisation. Importing again while connected to the first organisation makes the wrong options inactive.
- *In production:* fix the organisation when the operation starts, and stop if the connection has changed.

**2. Sending again while Xero is still working on the first request**
- *Scenario:* Xero answers a create with a 5xx, or the app crashes, but the request is still being processed. The invoice is sent again at once, the search finds nothing, and a second bill is created.
- *Why it's rare:* it takes a failure and a new send within the same few seconds. I don't know whether Xero ever finishes a request it has answered with an error.
- *In production:* after an unknown result, don't create anything for a few minutes. A background job then searches Xero, and only after that is a new create allowed.

**3. Reconnecting while another request finds out that the old token is dead**
- *Scenario:* the user finishes connecting at the moment another request gets `invalid_grant` for the old token. The new tokens are saved, but the status ends up `disconnected`.
- *Why it's rare:* both have to happen within the same call to Xero. No data is harmed, and connecting once more fixes it.
- *In production:* lock the connection's row before saving the new tokens, as the refresh already does.

**4. An older version of an invoice can overwrite a newer one**
- *Scenario:* an invoice is corrected, and both versions are sent. The older one arrives last, for example after a delayed retry, and the bill goes back to the old amounts.
- *Why it's rare:* here a person sends invoices one by one. With a queue or automatic retries it would be a real risk. The app can't notice it, because the payload has no version or time of change.
- *In production:* have Precoro send a version, and refuse one older than the last sent, or read the current invoice from Precoro just before sending.

The API has no authentication of its own, so don't expose it beyond your machine.

## Questions I would ask the team

1. If a bill was voided in Xero, should sending the invoice again create a new one, or should a person decide?
2. Is Precoro always right? If an accountant edits a bill in Xero, should the next send overwrite the change?
3. Is `url` always present and stable? Recovery after a crash relies on it to recognise our bill.
4. Should a difference in totals stop the integration, or is a warning enough?
5. Can one company connect several Xero organisations?
6. Where should `note` go, if accountants need it?
7. How many invoices arrive at once at peak? That decides how soon a queue is needed.

## What I would do next

- **Background sending** through a queue: retries over hours, respect for the daily limit, recovery of `pending` attempts.
- **Xero webhooks,** to learn about voided bills and renamed contacts without asking.
- **A way to re-create a voided bill** on explicit request, keeping the old link in the history.
- **Several organisations,** each with its own connection; the data is already separated.
- **Authentication** for this API.
- **Key management:** rotation of the encryption key, and a KMS or Vault to store it.
- **PKCE,** if Xero supports it for Web apps with a client secret.
- **Metrics:** failed sends, refresh failures, remaining Xero limits.

## What if the app crashes right after Xero creates the bill?

The bill exists in Xero, but the app doesn't know its ID. What it does know is that something was sent: before calling Xero it commits an attempt as `pending`, with the exact bill.

So an invoice without a linked bill is never simply created. The next send first asks Xero for bills with the number and supplier of this invoice, and with those of every earlier attempt, in case the invoice was corrected since.

- **Nothing found, or only voided bills that aren't ours:** a new bill is created.
- **One of them has a `Url` we sent:** it is ours. The app links and updates it. If it was voided meanwhile, Xero refuses the update and the user is told why; no second bill appears.
- **Bills that aren't voided exist, but none is provably ours, or several are:** the app sends nothing and lists them. One may have been entered by hand, and it should be neither overwritten nor doubled. An invoice without a `url` ends here too.

Xero's `Idempotency-Key` alone isn't enough, because Xero remembers it for only 6 minutes. It covers repeats within one attempt.

**A gap remains.** If Xero is still processing the first request when the invoice is sent again, the search finds nothing yet, and both requests could create a bill. The second [known limitation](#known-limitations) says how I would close it. Recovery also waits for someone to send the invoice again; in production a background job would pick up `pending` attempts by itself.
