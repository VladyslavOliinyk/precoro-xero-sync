# Precoro ↔ Xero sync

A FastAPI + PostgreSQL app that connects to a Xero organisation, imports its suppliers and expense accounts, and sends Precoro invoices to Xero as bills. OAuth 2.0 and the API client are written by hand on top of `httpx`.

- [Run it](#run-it) · [Use it](#use-it) · [Tests](#tests)
- [How it works](#how-it-works) · [Decisions](#decisions-and-assumptions)
- [What if the app crashes right after Xero creates the bill?](#what-if-the-app-crashes-right-after-xero-creates-the-bill)
- [Known limitations](#known-limitations) · [Questions to the team](#questions-i-would-ask-the-team) · [What's next](#what-i-would-do-next)

## Run it

You need [uv](https://docs.astral.sh/uv/), Docker, and a free Xero developer account with the Demo Company.

### 1. Register the Xero app

1. At [developer.xero.com](https://developer.xero.com/) open **My Apps** and create a new app of type **Web app**.
2. Set the redirect URI to exactly `http://localhost:8000/auth/callback`.
3. Copy the client ID and generate a client secret.

The app asks for the least it needs: `offline_access`, `accounting.contacts.read`, `accounting.settings.read` and `accounting.invoices`. These are Xero's granular scopes, the only kind available to apps created since 2 March 2026.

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

Postgres listens on port **5433**, so it doesn't clash with a local one. The API's documentation is at <http://localhost:8000/docs>.

## Use it

1. Open <http://localhost:8000/auth/connect> in a browser and allow access to the Demo Company. Use `localhost`, not `127.0.0.1`: the cookie that protects the flow is tied to the host. Everything else can be done from `/docs`.
2. `GET /xero/contacts` lists the contacts. Import some with `POST /suppliers/import`, body `{"contact_ids": ["..."]}`.
3. `POST /custom-fields/12/options/import` imports the expense accounts.
4. Take the invoice in `tests/fixtures/precoro_invoice.json`, put in your `supplier_id` (from `GET /suppliers`) and two `option_id`s (from `GET /custom-fields/12/options`), and send it to `POST /invoices/send`.
5. `GET /invoices/73015/integration` shows the status, the bill's Xero ID and every attempt.

| Endpoint | What it does |
| --- | --- |
| `GET /auth/connect`, `GET /auth/callback` | Start and finish the connection to Xero |
| `GET /connection`, `DELETE /connection` | Show the connection; disconnect, in Xero too |
| `GET /xero/contacts?page=N` | Active contacts, a page at a time, with `already_imported` |
| `POST /suppliers/import`, `POST /suppliers/refresh`, `GET /suppliers` | Import chosen contacts, update the imported ones, list them |
| `POST /custom-fields/12/options/import`, `GET /custom-fields/12/options` | Import expense accounts, list them |
| `POST /invoices/send` | Create or update the bill |
| `GET /invoices/{id}/integration` | Status, bill ID and attempts, newest first |
| `GET /health` | The app and the database are up |

The Demo Company resets itself after 28 days; connect again then.

## Tests

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

The tests need the Postgres container but no Xero credentials: Xero's answers are faked. They use a separate database, `precoro_xero_test`, built by the real migrations.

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

`app/deps.py` wires everything through `Depends`. Everything specific to Xero is in `integrations/xero`, so another accounting system could be added next to it.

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

No transaction is open while the app waits for Xero, except the one that holds the invoice's lock.

## Decisions and assumptions

### Connection and tokens

- **One organisation at a time.** If it is unclear which of several connected organisations the user has just authorised, the app refuses and names them: a guess could put bills in the wrong books. After connecting to a different organisation, the previous one stays connected in Xero until it is removed there.
- **State** is checked against an httpOnly cookie (the same browser finishes the flow) and in the database (issued by us, used once, valid for 10 minutes).
- **Tokens are encrypted** with a key kept outside the database. That protects dumps and backups, not a compromised server.
- **Refresh** happens a minute before expiry, or once after a 401. A row lock lets only one request refresh; the others wait and use the new token. The new access and refresh tokens are saved together.
- **Disconnected** means Xero answered `invalid_grant` to a refresh, or 403 because the user removed the app. Other failures, such as a wrong client secret or an outage, keep the tokens.
- **Disconnecting** always works locally. If Xero can't be reached, the answer has a warning to remove the app there by hand.

### Talking to Xero

- **Retries:** up to 3, for network errors, timeouts and 429, and for 5xx on reads only. Xero remembers an error for its idempotency key, so repeating a failed POST with the same key is pointless, and with a new one could create a duplicate.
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
- **A voided bill is not re-created.** The accountant voided it on purpose, and a second bill could be paid twice. The send fails with that explanation, next to Xero's own message.
- **A paid bill** is left for Xero to decide: it still allows some changes, such as a description. If it refuses, the answer explains why.
- **`note` isn't sent:** Xero documents `Reference` for sales invoices only.
- **The same invoice sent twice at once:** the second request gets 409. A Postgres advisory lock covers the whole send, and Postgres releases it if the app crashes.
- **At most 5 sends run at a time** per process, the number of calls Xero allows in progress per organisation. More get 503 immediately, instead of exhausting the database connections.
- **Status `pending`** means the invoice is being sent, or the app crashed during it. The next send settles it.

## What if the app crashes right after Xero creates the bill?

The bill exists in Xero, but the app doesn't know its ID. What it does know is that something was sent: before calling Xero it commits an attempt as `pending`, with the exact bill.

So an invoice without a linked bill is never simply created. The next send first asks Xero for bills with the number and supplier of this invoice, and with those of every earlier attempt, in case the invoice was corrected since.

- **Nothing found:** a new bill is created.
- **One of them has a `Url` we sent:** it is ours. The app links and updates it.
- **Bills exist, but none is provably ours, or several are:** the app sends nothing and lists them. One may have been entered by hand, and it should be neither overwritten nor doubled. An invoice without a `url` ends here too.

Xero's `Idempotency-Key` alone isn't enough, because Xero remembers it for only 6 minutes. It covers repeats within one attempt.

**A gap remains.** If Xero is still processing the first request when the invoice is sent again, the search finds nothing yet, and both requests could create a bill. See the second item below for how I would close it. Recovery also waits for someone to send the invoice again; in production a background job would pick up `pending` attempts by itself.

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
